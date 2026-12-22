"""Modul Profit (doar admin).

Pe fiecare lună (ora României):
  * Vânzări = comenzile LIVRATE în luna respectivă (fulfillment cu status DELIVERED, după data livrării),
    la valoarea curentă a comenzii (după eventualele rambursări / produse scoase).
  * Cost marfă = cantitatea livrată × costul (COGS) din Shopify, fără TVA.
  * Cost coletare = numărul de colete expediate în lună (toate fulfillment-urile, inclusiv cele refuzate
    ulterior) × cost per colet; opțional și ridicările de retur chemate din hub.
  * Reclame Facebook / Google / TikTok, costuri fixe lunare și alte costuri — introduse manual.
  * TVA și impozit (pe profit sau micro) după setări.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import audit, shopify
from .auth import require_admin
from .db import get_db, now_iso

log = logging.getLogger("profit")
router = APIRouter(prefix="/profit", tags=["Profit"])
TZ = ZoneInfo("Europe/Bucharest")

DEFAULTS = {
    "vat_payer": True, "vat_rate": 21.0,
    "vat_rate_by_shop": {"stimul": 11.0, "trendyol": 11.0},
    "trendyol_shipping_cost": 0.0,  # ce îți reține Trendyol pentru livrare, per colet, fără TVA  # cota de TVA a produselor vândute pe celelalte site-uri
    "tax_regime": "profit",  # profit | micro | none
    "profit_tax_rate": 16.0, "micro_rate": 1.0,
    "parcel_cost": 0.0, "shipping_cost": 0.0, "include_return_pickups": True,
    "fixed_costs": [],  # [{name, amount}]
    "backfill_from": "2026-01",
}

# v2: + AWB-uri, adresă (județ/telefon), valoarea inițială și cantitățile inițiale (pentru Analiza livrări —
# comenzile refuzate sunt de obicei anulate/rambursate, iar valoarea „curentă” ajunge la 0).
QUERY_VERSION = 2
ORDERS_QUERY = """
query P($q: String!, $after: String) {
  orders(first: 25, after: $after, query: $q, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id name createdAt updatedAt cancelledAt test
      currentTotalPriceSet { shopMoney { amount } }
      totalPriceSet { shopMoney { amount } }
      shippingAddress { name phone city province provinceCode }
      lineItems(first: 15) { nodes { name title sku quantity currentQuantity variant { id } originalUnitPriceSet { shopMoney { amount } } } }
      fulfillments(first: 4) { createdAt status displayStatus deliveredAt trackingInfo(first: 2) { number } }
    }
  }
}
"""


def _tail(gid) -> str:
    return str(gid or "").split("/")[-1]


async def get_settings() -> dict:
    doc = await get_db().settings.find_one({"key": "profit"}, {"_id": 0}) or {}
    return {**DEFAULTS, **doc}


async def _set(**f):
    await get_db().settings.update_one({"key": "profit"}, {"$set": f}, upsert=True)


# ------------------------------------------------------------------ sincronizare comenzi
def _unit(li: dict) -> float:
    """Prețul de listă al unei bucăți (cu TVA). Îl folosim doar ca pondere, ca să împărțim valoarea comenzii pe produse."""
    try:
        return float((((li.get("originalUnitPriceSet") or {}).get("shopMoney") or {}).get("amount")) or 0)
    except (TypeError, ValueError):
        return 0.0


async def _save(node: dict):
    lines = []
    for li in (node.get("lineItems") or {}).get("nodes") or []:
        q = int(li.get("currentQuantity") or 0)
        if q <= 0:
            continue
        lines.append({"variant_id": _tail((li.get("variant") or {}).get("id")), "qty": q,
                      "name": li.get("name") or "", "sku": li.get("sku") or "", "value": round(_unit(li) * q, 2)})
    items = []  # cantitățile inițiale (rămân și după anularea/rambursarea comenzii)
    for li in (node.get("lineItems") or {}).get("nodes") or []:
        q = int(li.get("quantity") or 0)
        if q > 0:
            items.append({"variant_id": _tail((li.get("variant") or {}).get("id")), "qty": q,
                          "title": li.get("title") or li.get("name") or "", "name": li.get("name") or "",
                          "sku": li.get("sku") or "", "value": round(_unit(li) * q, 2)})
    fuls = [{"created_at": f.get("createdAt"), "status": f.get("status"), "display": f.get("displayStatus"),
             "delivered_at": f.get("deliveredAt"),
             "awbs": [str(t["number"]).strip() for t in (f.get("trackingInfo") or []) if t and t.get("number")]}
            for f in node.get("fulfillments") or []]
    delivered = sorted(f["delivered_at"] for f in fuls if f["delivered_at"] and (f["display"] == "DELIVERED"))
    ship = node.get("shippingAddress") or {}
    await get_db().profit_orders.update_one({"order_id": _tail(node["id"])}, {"$set": {
        "order_id": _tail(node["id"]), "name": node["name"], "shop": shopify.current(), "created_at": node.get("createdAt"),
        "updated_at": node.get("updatedAt"), "cancelled": bool(node.get("cancelledAt")), "test": bool(node.get("test")),
        "total": float(((node.get("currentTotalPriceSet") or {}).get("shopMoney") or {}).get("amount") or 0),
        "total_original": float(((node.get("totalPriceSet") or {}).get("shopMoney") or {}).get("amount") or 0),
        "lines": lines, "items": items, "fulfillments": fuls, "delivered_at": delivered[0] if delivered else None,
        "ship": {"name": ship.get("name") or "", "phone": ship.get("phone") or "", "city": ship.get("city") or "",
                 "county": ship.get("province") or ship.get("provinceCode") or ""},
        "synced_at": now_iso(),
    }}, upsert=True)


async def _fetch(q: str, progress_key: Optional[str] = None, shops: Optional[list] = None) -> int:
    n = 0
    for shop_key in shops or shopify.shop_keys():
        with shopify.use(shop_key):
            after = None
            while True:
                data = await shopify.graphql(ORDERS_QUERY, {"q": q, "after": after})
                conn = data["orders"]
                for node in conn["nodes"]:
                    await _save(node)
                    n += 1
                if progress_key:
                    await _set(**{progress_key: n})
                if not conn["pageInfo"]["hasNextPage"]:
                    break
                after = conn["pageInfo"]["endCursor"]
    return n


_lock = asyncio.Lock()


async def sync(full_recent: bool = False) -> dict:
    async with _lock:
        s = await get_settings()
        now = datetime.now(timezone.utc)
        out = {}
        # o versiune nouă a interogării (câmpuri noi) => se aduc din nou toate comenzile, o singură dată
        if not s.get("backfill_done_from") or s.get("backfill_done_from") != s["backfill_from"] \
                or s.get("query_version") != QUERY_VERSION:
            since = f"{s['backfill_from']}-01T00:00:00+02:00"
            await _set(backfill_running=True, backfill_count=0, backfill_started=now_iso())
            out["backfill"] = await _fetch(f"created_at:>='{since}'", "backfill_count")
            await _set(backfill_running=False, backfill_done_from=s["backfill_from"], backfill_done_at=now_iso(),
                       query_version=QUERY_VERSION,
                       shops_done=shopify.shop_keys(),
                       cursor=now.strftime("%Y-%m-%dT%H:%M:%SZ"), last_recent=now_iso())
            return out
        # magazin conectat ulterior: îi aducem o singură dată tot istoricul de comenzi
        done = s.get("shops_done") or [shopify.MAIN]
        new = [k for k in shopify.shop_keys() if k not in done]
        if new:
            since = f"{s['backfill_from']}-01T00:00:00+02:00"
            await _set(backfill_running=True, backfill_count=0, backfill_started=now_iso())
            out["backfill_new_shop"] = await _fetch(f"created_at:>='{since}'", "backfill_count", new)
            await _set(backfill_running=False, shops_done=done + new, backfill_done_at=now_iso())
        cursor = s.get("cursor") or now.strftime("%Y-%m-%dT%H:%M:%SZ")
        since = (datetime.fromisoformat(cursor.replace("Z", "+00:00")) - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        out["updated"] = await _fetch(f"updated_at:>'{since}'")
        # valoarea fiecărui produs din comandă (pentru Profit produse): comenzile vechi se aduc din nou, o singură dată
        if not s.get("line_values_done"):
            since_all = f"{s['backfill_from']}-01T00:00:00+02:00"
            await _set(line_values_running=True, line_values_count=0)
            try:
                out["line_values"] = await _fetch(f"created_at:>='{since_all}'", "line_values_count")
                await _set(line_values_done=now_iso())
            finally:
                await _set(line_values_running=False)
        await _set(cursor=now.strftime("%Y-%m-%dT%H:%M:%SZ"), last_sync=now_iso(), last_error=None)
        # statusul de livrare nu modifică mereu data comenzii — reîmprospătăm periodic ultimele 40 de zile
        last_recent = s.get("last_recent")
        if full_recent or not last_recent or \
                datetime.fromisoformat(last_recent.replace("Z", "+00:00")) < now - timedelta(hours=4):
            since = (now - timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
            out["recent"] = await _fetch(f"created_at:>'{since}' fulfillment_status:shipped")
            await _set(last_recent=now_iso())
        return out


async def sync_loop():
    await asyncio.sleep(90)
    while True:
        try:
            if await shopify._shop():
                await sync()
        except Exception as e:  # noqa: BLE001
            log.error("sync profit: %s", e)
            await _set(last_error=str(e)[:300], last_error_at=now_iso(), backfill_running=False)
        await asyncio.sleep(600)


# ------------------------------------------------------------------ calcul
def _month_bounds(period: str) -> tuple[str, str]:
    y, m = map(int, period.split("-"))
    start = datetime(y, m, 1, tzinfo=TZ)
    end = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=TZ)
    f = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return f(start), f(end)


async def _month_inputs(period: str) -> dict:
    doc = await get_db().profit_months.find_one({"period": period}, {"_id": 0}) or {}
    return {"ads_facebook": 0.0, "ads_google": 0.0, "ads_tiktok": 0.0, "other_costs": 0.0, "other_note": "",
            "parcel_cost": None, "shipping_cost": None, "fixed_costs": None, **doc}


def _ads_for(inp: dict, shop: Optional[str]) -> dict:
    """Reclame pe site. Câmpurile vechi ads_facebook/google/tiktok sunt ale magazinului principal;
    celelalte magazine sunt în ads_by_shop. Fără `shop` = totalul pe firmă."""
    main = {"facebook": float(inp.get("ads_facebook") or 0), "google": float(inp.get("ads_google") or 0),
            "tiktok": float(inp.get("ads_tiktok") or 0)}
    other = inp.get("ads_by_shop") or {}
    g = lambda k: {c: float((other.get(k) or {}).get(c) or 0) for c in ("facebook", "google", "tiktok")}  # noqa: E731
    if shop == shopify.MAIN:
        return main
    if shop:
        return g(shop)
    tot = dict(main)
    for k in other:
        for c, v in g(k).items():
            tot[c] += v
    return tot


async def compute(period: str, settings: Optional[dict] = None, detail: bool = False, shop: Optional[str] = None) -> dict:
    """shop=None → total pe firmă. shop=cheie → doar acel site: vânzări, cost produse, coletare, livrare și reclamele lui;
    costurile fixe, „alte costuri” și impozitul sunt ale firmei și NU se împart pe site-uri (rezultatul = contribuția site-ului)."""
    db = get_db()
    s = settings or await get_settings()
    inp = await _month_inputs(period)
    sf = shopify.shop_filter(shop)
    a, b = _month_bounds(period)
    vat = float(s["vat_rate"]) / 100
    by_shop = {**DEFAULTS["vat_rate_by_shop"], **(s.get("vat_rate_by_shop") or {})}

    def vat_of(shop_key) -> float:  # cota de TVA a produselor de pe site-ul comenzii
        k_ = shop_key or shopify.MAIN
        return float(by_shop[k_]) / 100 if k_ != shopify.MAIN and by_shop.get(k_) is not None else vat
    payer = bool(s["vat_payer"])
    revenue_sum, cogs_sum, commission_sum = 0.0, 0.0, 0.0
    costs = {v["variant_id"]: v for v in await db.stock_variants.find(
        {}, {"_id": 0, "variant_id": 1, "cost": 1, "cost_history": 1, "product_title": 1, "variant_title": 1, "sku": 1,
             "untracked": 1}).to_list(50000)}

    from . import stock as _stock
    # vânzări: comenzile PLASATE în lună care au ajuns la statusul DELIVERED (oricând au fost livrate)
    gross, orders_delivered, cogs_net, missing = 0.0, 0, 0.0, {}
    placed = await db.profit_orders.count_documents({"created_at": {"$gte": a, "$lt": b}, "test": {"$ne": True}, **sf})
    async for o in db.profit_orders.find({"created_at": {"$gte": a, "$lt": b}, "delivered_at": {"$ne": None},
                                          "cancelled": False, "test": {"$ne": True}, **sf},
                                         {"_id": 0, "total": 1, "lines": 1, "created_at": 1, "shop": 1, "commission": 1}):
        orders_delivered += 1
        commission_sum += float(o.get("commission") or 0)
        gross += o["total"]
        ov = vat_of(o.get("shop"))
        revenue_sum += o["total"] / (1 + ov) if payer else o["total"]
        cogs_before = cogs_net
        for l in o["lines"]:
            if not l["variant_id"]:
                continue  # linii fără produs (ex. Livrare prioritară)
            v = costs.get(l["variant_id"]) or {}
            c = _stock.cost_at(v, o.get("created_at")) if v else None  # costul mediu valabil la data comenzii
            if c is None or float(c) <= 0:
                if v.get("untracked"):
                    continue  # garanții / servicii marcate „nu urmări stocul”
                k = l["variant_id"] or l["name"]
                m = missing.setdefault(k, {"title": v.get("product_title") or l["name"], "sku": v.get("sku") or l["sku"],
                                           "qty": 0, "variant_id": l["variant_id"]})
                m["qty"] += l["qty"]
                continue
            cogs_net += float(c) * l["qty"]
        cogs_sum += (cogs_net - cogs_before) * (1.0 if payer else 1 + ov)

    # (costul produselor se adună pe comandă, ca la neplătitor să primească TVA-ul site-ului ei)
    # colete trimise pentru comenzile plasate în lună (toate, inclusiv cele refuzate ulterior)
    parcels, shipped_orders, ty_parcels = 0, 0, 0
    async for o in db.profit_orders.find({"created_at": {"$gte": a, "$lt": b}, "fulfillments.status": "SUCCESS",
                                          "test": {"$ne": True}, **sf}, {"_id": 0, "fulfillments": 1, "shop": 1}):
        n = sum(1 for f in o["fulfillments"] if f["status"] == "SUCCESS")
        parcels += n
        if o.get("shop") == shopify.TRENDYOL:
            ty_parcels += n  # pleacă cu curierul Trendyol, nu pe contul nostru GLS
        shipped_orders += 1 if n else 0
    return_pickups = 0
    if s.get("include_return_pickups") and shop in (None, shopify.MAIN):
        a_loc = datetime.fromisoformat(a.replace("Z", "+00:00")).isoformat()
        b_loc = datetime.fromisoformat(b.replace("Z", "+00:00")).isoformat()
        async for sh in db.shipments.find({"ref_type": "return", "status": {"$nin": ["cancelled"]}}, {"_id": 0, "created_at": 1}):
            ca = sh.get("created_at") or ""
            try:
                t = datetime.fromisoformat(ca.replace("Z", "+00:00"))
            except ValueError:
                continue
            if datetime.fromisoformat(a_loc) <= t < datetime.fromisoformat(b_loc):
                return_pickups += 1

    parcel_cost = float(inp["parcel_cost"] if inp["parcel_cost"] is not None else s["parcel_cost"])
    shipping_cost = float(inp["shipping_cost"] if inp.get("shipping_cost") is not None else s.get("shipping_cost") or 0)
    fixed_list = inp["fixed_costs"] if inp["fixed_costs"] is not None else s["fixed_costs"]
    fixed = sum(float(f.get("amount") or 0) for f in fixed_list)
    ads = _ads_for(inp, shop)
    ads_total = sum(ads.values())
    other = float(inp["other_costs"] or 0)
    if shop:  # costurile firmei nu se împart pe site-uri
        fixed, fixed_list, other = 0.0, [], 0.0

    revenue = revenue_sum
    vat_collected = gross - revenue if payer else 0.0
    k = 1.0 if payer else (1 + vat)  # neplătitor: TVA-ul de la furnizori devine cost
    cogs = cogs_sum
    packing = parcels * parcel_cost * k  # coletare (ambalare) — doar coletele trimise
    ty_ship = float(s.get("trendyol_shipping_cost") or 0)
    courier = ((parcels - ty_parcels + return_pickups) * shipping_cost + ty_parcels * ty_ship) * k  # GLS (+ ridicări retur) + livrarea reținută de Trendyol
    marketplace = commission_sum * k  # comisionul Trendyol pentru comenzile livrate
    ads_cost = ads_total * k
    other = other * k  # „alte costuri” se introduc fără TVA
    total_costs = cogs + packing + courier + marketplace + ads_cost + fixed + other
    pbt = revenue - total_costs
    regime = s["tax_regime"] if not shop else "site"
    if regime == "profit":
        tax = max(pbt, 0) * float(s["profit_tax_rate"]) / 100
        tax_label = f"Impozit pe profit {float(s['profit_tax_rate']):g}%"
    elif regime == "micro":
        tax = revenue * float(s["micro_rate"]) / 100
        tax_label = f"Impozit micro {float(s['micro_rate']):g}% din venituri"
    elif regime == "site":
        tax, tax_label = 0.0, "Impozitul se calculează doar pe total firmă"
    else:
        tax, tax_label = 0.0, "Fără impozit"
    net = pbt - tax
    r2 = lambda x: round(x, 2)  # noqa: E731
    out = {
        "period": period, "gross_sales": r2(gross), "revenue": r2(revenue), "vat_collected": r2(vat_collected),
        "orders_delivered": orders_delivered, "orders_placed": placed, "aov": r2(gross / orders_delivered) if orders_delivered else 0,
        "parcels": parcels, "shipped_orders": shipped_orders, "return_pickups": return_pickups,
        "parcel_cost": parcel_cost, "shipping_cost": shipping_cost, "cogs": r2(cogs), "packing": r2(packing),
        "courier": r2(courier), "marketplace": r2(marketplace), "ty_parcels": ty_parcels, "ty_shipping_cost": ty_ship, "ads": {k2: r2(v * k) for k2, v in ads.items()},
        "ads_total": r2(ads_cost), "fixed": r2(fixed), "fixed_list": fixed_list, "other": r2(other),
        "other_note": inp.get("other_note") or "", "total_costs": r2(total_costs), "profit_before_tax": r2(pbt),
        "tax": r2(tax), "tax_label": tax_label, "net_profit": r2(net),
        "margin": r2(net / revenue * 100) if revenue else 0,
        "roas": r2(gross / ads_total) if ads_total else None,
        "missing_cost": sorted(missing.values(), key=lambda m: -m["qty"]),
        "inputs": {k2: inp.get(k2) for k2 in ("ads_facebook", "ads_google", "ads_tiktok", "other_costs", "other_note",
                                              "parcel_cost", "shipping_cost", "fixed_costs", "ads_by_shop")},
        "vat_payer": payer, "vat_rate": (vat_of(shop) if shop else vat) * 100, "vat_rates": {x["key"]: vat_of(x["key"]) * 100 for x in shopify.shops()},
        "shop": shop, "shops": shopify.channels(),
        "stock_end": await _stock_end(period) if not shop else None,
    }
    return out


async def _stock_end(period: str) -> Optional[dict]:
    """Valoarea stocului din depozit la sfârșitul lunii (fără TVA, la cost de achiziție) — informativ, nu intră în profit.
    Luna încheiată: situația salvată automat în ultima zi a lunii. Luna curentă: valoarea de acum."""
    db = get_db()
    snap = await db.stock_snapshots.find_one({"period": period, "kind": {"$in": ["auto", "late"]}},
                                             {"_id": 0, "value": 1, "as_of": 1, "kind": 1, "units": 1, "missing_cost": 1},
                                             sort=[("created_at", -1)])
    if snap:
        return {**snap, "source": "auto"}
    now = datetime.now(TZ)
    if period == now.strftime("%Y-%m"):
        from .stock import NOT_BUNDLE, STOCK_STATUSES  # import local: evităm importurile circulare
        value, units, missing = 0.0, 0, 0
        async for v in db.stock_variants.find({"status": STOCK_STATUSES, "deleted": {"$ne": True}, "untracked": {"$ne": True},
                                               "on_hand": {"$gt": 0}, **NOT_BUNDLE}, {"_id": 0, "on_hand": 1, "cost": 1}):
            units += int(v["on_hand"])
            c = v.get("cost")
            if c is not None and float(c) > 0:
                value += int(v["on_hand"]) * float(c)
            else:
                missing += 1
        return {"value": round(value, 2), "units": units, "missing_cost": missing, "as_of": now.isoformat(), "source": "live"}
    snap = await db.stock_snapshots.find_one({"period": period}, {"_id": 0, "value": 1, "as_of": 1, "kind": 1, "units": 1,
                                                                  "missing_cost": 1}, sort=[("created_at", -1)])
    return {**snap, "source": "manual"} if snap else None


def _periods(n: int = 12) -> list[str]:
    now = datetime.now(TZ)
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        out.append(f"{y}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out


# ------------------------------------------------------------------ API
@router.get("/summary")
async def summary(months: int = 12, shop: Optional[str] = None, _: dict = Depends(require_admin)):
    s = await get_settings()
    start = s["backfill_from"]
    periods = [p for p in _periods(months) if p >= start]
    shop = shop if shop in shopify.channel_keys() else None
    rows = [await compute(p, s, shop=shop) for p in periods]
    for r in rows:
        r.pop("fixed_list", None)
    return {"months": rows, "settings": s, "shops": shopify.channels(), "shop": shop,
            "orders_synced": await get_db().profit_orders.count_documents({})}


@router.get("/month/{period}")
async def month(period: str, shop: Optional[str] = None, _: dict = Depends(require_admin)):
    try:
        _month_bounds(period)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Lună invalidă")
    return await compute(period, detail=True, shop=shop if shop in shopify.channel_keys() else None)


class FixedCost(BaseModel):
    name: str
    amount: float = Field(ge=0)


class MonthInputs(BaseModel):
    ads_facebook: float = Field(default=0, ge=0)
    ads_google: float = Field(default=0, ge=0)
    ads_tiktok: float = Field(default=0, ge=0)
    other_costs: float = Field(default=0, ge=0)
    other_note: str = ""
    parcel_cost: Optional[float] = Field(default=None, ge=0)
    shipping_cost: Optional[float] = Field(default=None, ge=0)
    fixed_costs: Optional[list[FixedCost]] = None
    ads_by_shop: dict[str, dict[str, float]] = {}  # reclamele celorlalte site-uri: {"stimul": {"facebook": .., "google": .., "tiktok": ..}}


@router.put("/month/{period}")
async def save_month(period: str, body: MonthInputs, request: Request, user: dict = Depends(require_admin)):
    _month_bounds(period)
    data = body.model_dump()
    await get_db().profit_months.update_one({"period": period}, {"$set": {"period": period, **data,
                                                                         "updated_at": now_iso(), "updated_by": user["name"]}},
                                            upsert=True)
    await audit.log(resource_type="profit", resource_id=period, action="profit.month", actor=user, details=data,
                    ip=audit.client_ip(request))
    return await compute(period, detail=True)


class ProfitSettings(BaseModel):
    vat_payer: bool
    vat_rate: float = Field(ge=0, le=50)
    vat_rate_by_shop: dict[str, float] = {}
    tax_regime: str
    profit_tax_rate: float = Field(ge=0, le=50)
    micro_rate: float = Field(ge=0, le=10)
    parcel_cost: float = Field(ge=0)
    shipping_cost: float = Field(default=0, ge=0)
    trendyol_shipping_cost: float = Field(default=0, ge=0)
    include_return_pickups: bool = True
    fixed_costs: list[FixedCost] = []
    backfill_from: str


@router.put("/settings")
async def save_settings(body: ProfitSettings, request: Request, user: dict = Depends(require_admin)):
    if body.tax_regime not in ("profit", "micro", "none"):
        raise HTTPException(400, "Regim de impozitare invalid")
    try:
        datetime.strptime(body.backfill_from, "%Y-%m")
    except ValueError:
        raise HTTPException(400, "Luna de început trebuie să fie de forma AAAA-LL")
    data = body.model_dump()
    await _set(**data)
    await audit.log(resource_type="settings", resource_id="profit", action="profit.settings", actor=user, details=data,
                    ip=audit.client_ip(request))
    return await get_settings()


@router.post("/sync")
async def manual_sync(_: dict = Depends(require_admin)):
    if _lock.locked():
        raise HTTPException(409, "Sincronizarea comenzilor rulează deja (la prima pornire poate dura câteva minute).")
    asyncio.create_task(_bg_sync())
    return {"ok": True}


async def _bg_sync():
    try:
        from . import stock  # costurile (COGS) vin din lista de produse — le reîmprospătăm întâi
        try:
            await stock.sync_products()
        except Exception as e:  # noqa: BLE001
            log.error("sync produse/COGS: %s", e)
        await sync(full_recent=True)
    except Exception as e:  # noqa: BLE001
        log.error("sync profit manual: %s", e)
        await _set(last_error=str(e)[:300], last_error_at=now_iso(), backfill_running=False)
