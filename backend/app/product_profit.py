"""Profit produse (doar admin): cât câștigă firma din fiecare produs, după TOATE costurile care țin de comandă.

Perioada = comenzile PLASATE în interval (ca în modulul Profit). Pentru fiecare comandă:
  * venit (fără TVA) — doar dacă a fost livrată;
  * cost produse — doar dacă a fost livrată (la refuz marfa se întoarce în stoc) sau pierdută de curier;
  * curier dus + coletare — pentru orice comandă expediată; curier retur — pentru cele refuzate;
  * reclame — pentru ORICE comandă plasată (și anulată, și refuzată): costul mediu pe comandă al lunii, pe site
    (reclamele lunii de pe site / comenzile plasate pe site în luna aceea);
  * comision marketplace — Trendyol, la comenzile livrate.
Într-o comandă cu mai multe produse, venitul și costurile comenzii se împart pe produse după valoarea lor.
Liniile fără stoc (garanții, livrare prioritară) nu sunt produse: valoarea lor se adaugă produselor din comandă.

Comenzile încă nelivrate se estimează cu rata de livrare a produsului (din comenzile lui deja finalizate), ca perioadele
recente să nu arate pierdere doar pentru că banii nu au venit încă.

Rezultatul este CONTRIBUȚIA produsului: nu include costurile fixe ale firmei și impozitul (acelea sunt în modulul Profit).
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException

from . import ad_spend, deliveries, profit, shopify
from . import stock as _stock
from .auth import require_admin
from .db import get_db

router = APIRouter(prefix="/profit-produse", tags=["Profit produse"])
TZ = ZoneInfo("Europe/Bucharest")
FRESH_DAYS = 5         # o comandă neexpediată mai veche de atât nu mai pleacă (neconfirmată la telefon): rămâne doar reclama
MIN_FINAL = 8          # sub atâtea comenzi finalizate, rata produsului nu e de încredere → folosim rata generală
MONEY = ("revenue", "cogs", "ship", "ret", "packing", "ads", "ads_direct", "commission", "profit", "est_profit")


def _bounds(frm: str, to: str) -> tuple[str, str]:
    try:
        a = datetime.fromisoformat(frm).replace(tzinfo=TZ)
        b = datetime.fromisoformat(to).replace(tzinfo=TZ) + timedelta(days=1)
    except ValueError:
        raise HTTPException(400, "Interval invalid")
    if b <= a or (b - a).days > 400:
        raise HTTPException(400, "Interval invalid (maxim 400 de zile)")
    f = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return f(a), f(b)


def _month(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TZ).strftime("%Y-%m")


def _outcome(o: dict, trk: dict, now: datetime, stale_days: int) -> str:
    """delivered | returned | lost | stale | pending (pe drum) | waiting (neexpediată, recentă) |
    unshipped (neexpediată, veche — nu a fost confirmată) | cancelled"""
    fs = [f for f in o.get("fulfillments") or [] if f.get("status") == "SUCCESS"]
    if o.get("delivered_at") and not o.get("cancelled"):
        return "delivered"
    if not fs:
        if o.get("cancelled"):
            return "cancelled"
        made = deliveries._dt(o.get("created_at"))
        return "waiting" if made and now - made <= timedelta(days=FRESH_DAYS) else "unshipped"
    if o.get("shop") == shopify.TRENDYOL:
        return "returned" if o.get("cancelled") else "pending"
    outs = []
    for f in fs:
        if f.get("display") == "DELIVERED":
            outs.append("delivered")
            continue
        r = [t.get("outcome") for t in (trk.get(a) for a in f.get("awbs") or []) if t]
        if "returned" in r:
            outs.append("returned")
        elif "delivered" in r:
            outs.append("delivered")
        elif "lost" in r:
            outs.append("lost")
        elif f.get("display") in ("FAILURE", "NOT_DELIVERED"):
            outs.append("returned")
        else:
            outs.append("pending")
    if "delivered" in outs:
        return "delivered" if not o.get("cancelled") else "returned"
    if "returned" in outs:
        return "returned"
    if "lost" in outs:
        return "lost"
    if o.get("cancelled"):
        return "returned"   # expediată și apoi anulată, fără rezultat de la curier
    ship_at = min((deliveries._dt(f.get("created_at")) for f in fs if deliveries._dt(f.get("created_at"))), default=None)
    return "stale" if ship_at and now - ship_at > timedelta(days=stale_days) else "pending"


GROUPS = ("delivered", "returned", "cancelled", "unshipped", "stale", "pending")
GKEYS = ("gross_product", "gross_shipping", "gross_extras", "vat", "revenue", "cogs", "commission", "ship", "packing", "ret", "ads", "profit")


def _groups() -> dict:
    return {g: {"n": 0, **{k: 0.0 for k in GKEYS}} for g in GROUPS}


def _blank() -> dict:
    return {"groups": _groups(),"orders": 0, "cancelled": 0, "shipped": 0, "delivered": 0, "returned": 0, "lost": 0, "stale": 0, "pending": 0, "unshipped": 0, "waiting": 0,
            "units": 0, "units_delivered": 0, "missing_cost_units": 0,
            # sume exacte pe comandă (pentru praguri): marja la o livrare, costul fix la o expediere, returul
            "_m": 0.0, "_fix": 0.0, "_ret": 0.0, "_w_del": 0, "_w_ship": 0, "_w_ret": 0, "_w": 0,
            **{k: 0.0 for k in MONEY}}


async def compute(frm: str, to: str, shop: Optional[str] = None) -> dict:
    db = get_db()
    a, b = _bounds(frm, to)
    s = await profit.get_settings()
    ds = await deliveries.get_settings()
    now = datetime.now(timezone.utc)
    payer = bool(s["vat_payer"])
    vat = float(s["vat_rate"]) / 100
    by_shop = {**profit.DEFAULTS["vat_rate_by_shop"], **(s.get("vat_rate_by_shop") or {})}

    def vat_of(k_: str) -> float:
        return float(by_shop[k_]) / 100 if k_ != shopify.MAIN and by_shop.get(k_) is not None else vat
    k = 1.0 if payer else 1 + vat
    ret_cost = float(ds.get("return_cost") or 0)
    ty_ship = float(s.get("trendyol_shipping_cost") or 0)
    stale_days = int(ds.get("stale_days") or 30)

    variants = {v["variant_id"]: v for v in await db.stock_variants.find(
        {}, {"_id": 0, "variant_id": 1, "product_id": 1, "product_title": 1, "variant_title": 1, "sku": 1, "image": 1,
             "cost": 1, "cost_history": 1, "untracked": 1, "shop": 1, "handle": 1}).to_list(60000)}
    # cheltuiala reală de reclame pe produs, din fișierele importate (dacă există pentru perioada asta)
    spend = await ad_spend.load(frm, to, shop, ad_spend.resolver(variants))

    sf = shopify.shop_filter(shop) if shop else {}
    orders = await db.profit_orders.find(
        {"created_at": {"$gte": a, "$lt": b}, "test": {"$ne": True}, **sf},
        {"_id": 0, "order_id": 1, "name": 1, "shop": 1, "created_at": 1, "total": 1, "total_original": 1, "lines": 1,
         "items": 1, "fulfillments": 1, "delivered_at": 1, "cancelled": 1, "commission": 1}).to_list(None)
    awbs = list({x for o in orders for f in o.get("fulfillments") or [] for x in (f.get("awbs") or [])})
    trk = {}
    for i in range(0, len(awbs), 5000):
        async for t in db.delivery_tracking.find({"awb": {"$in": awbs[i:i + 5000]}}, {"_id": 0, "awb": 1, "outcome": 1}):
            trk[t["awb"]] = t

    # costul reclamei pe comandă, pe lună și pe site
    months: dict[str, dict] = {}

    async def month_ctx(period: str, shop_key: str) -> dict:
        m = months.setdefault(period, {"inp": await profit._month_inputs(period), "cpa": {}})
        if shop_key not in m["cpa"]:
            ma, mb = profit._month_bounds(period)
            n = await db.profit_orders.count_documents({"created_at": {"$gte": ma, "$lt": mb}, "test": {"$ne": True},
                                                        **shopify.shop_filter(shop_key)})
            manual = profit._ads_for(m["inp"], shop_key)
            # platformele importate din fișier înlocuiesc suma trecută de mână în Profit; din import rămân de împărțit
            # pe comenzi doar reclamele fără produs (brand, colecții, rest Performance Max)
            ads_manual = sum(v for pl, v in manual.items() if (shop_key, period, pl) not in spend["covered"])
            ads_general = spend["general"].get((shop_key, period), 0.0)
            ads = ads_manual + ads_general
            m["cpa"][shop_key] = {"ads": ads, "orders": n, "cpa": ads / n if n else 0.0, "manual": ads_manual,
                                  "general": ads_general, "imported": sorted(pl for pl in ("facebook", "google", "tiktok", "other")
                                                                             if (shop_key, period, pl) in spend["covered"])}
        return m

    # ---- pasul 1: fiecare comandă → părți pe produse
    recs = []
    for o in orders:
        shop_key = o.get("shop") or shopify.MAIN
        out = _outcome(o, trk, now, stale_days)
        lines = o.get("lines") or []
        if out != "delivered" or not lines:
            lines = o.get("items") or lines      # comenzile anulate / refuzate au cantitățile curente pe 0
        prod = [l for l in lines if l.get("variant_id") and not (variants.get(l["variant_id"]) or {}).get("untracked")
                and int(l.get("qty") or 0) > 0]
        if not prod:
            prod = [{"variant_id": "", "qty": 1, "name": "(comenzi fără produs din stoc)", "value": 1.0}]
        # ponderea fiecărui produs în comandă = valoarea lui (preț × bucăți). Un cadou cu preț 0 nu ia nimic din venit.
        ws = [float(l.get("value") or 0) for l in prod]
        if sum(ws) <= 0:
            # comenzi vechi, aduse înainte să salvăm valoarea pe linie: după costul de achiziție (aproape de raportul prețurilor)
            ws = [float(_stock.cost_at(variants.get(l["variant_id"]) or {}, o.get("created_at")) or 0) * int(l.get("qty") or 1)
                  if l.get("variant_id") else 0.0 for l in prod]
        if sum(ws) <= 0:
            ws = [float(l.get("qty") or 1) for l in prod]
        tot_w = sum(ws) or 1.0
        mc = await month_ctx(_month(o["created_at"]), shop_key)
        inp = mc["inp"]
        ov = vat_of(shop_key)
        parcel_cost = float(inp["parcel_cost"] if inp.get("parcel_cost") is not None else s["parcel_cost"])
        shipping = ty_ship if shop_key == shopify.TRENDYOL else \
            float(inp["shipping_cost"] if inp.get("shipping_cost") is not None else s.get("shipping_cost") or 0)
        parcels = sum(1 for f in o.get("fulfillments") or [] if f.get("status") == "SUCCESS")
        total = float(o.get("total") or 0) if out == "delivered" else float(o.get("total_original") or o.get("total") or 0)
        # din ce e făcut totalul plătit de client (cu TVA): produse + alte linii (livrare prioritară, garanție) + taxa de livrare
        has_values = sum(float(l.get("value") or 0) for l in prod) > 0
        lines_val = sum(float(l.get("value") or 0) for l in lines)
        prod_val = sum(float(l.get("value") or 0) for l in prod)
        extras_val = max(0.0, lines_val - prod_val) if has_values else 0.0
        fee_val = (total - lines_val) if has_values else 0.0        # taxa de livrare (minus eventuale reduceri)
        recs.append({
            "has_values": has_values, "extras_val": extras_val, "fee_val": fee_val, "total": total, "vat_rate": ov if payer else 0.0,
            "o": o, "out": out, "shop": shop_key, "prod": prod, "ws": ws, "tot_w": tot_w, "parcels": parcels,
            "revenue": total / (1 + ov) if payer else total,
            "cogs_f": 1.0 if payer else 1 + ov,
            "pack1": parcel_cost * k, "ship1": shipping * k,
            "ret1": (0.0 if shop_key == shopify.TRENDYOL else ret_cost) * k,
            "ads": mc["cpa"][shop_key]["cpa"] * k, "commission": float(o.get("commission") or 0) * k,
        })

    def pid_of(l: dict) -> str:
        v = variants.get(l.get("variant_id")) or {}
        return v.get("product_id") or (f"v{l['variant_id']}" if l.get("variant_id") else "~none")

    # ---- rata de livrare pe produs (din comenzile finalizate) — pentru estimarea celor în curs
    fin = defaultdict(lambda: [0, 0])
    g_del = g_fin = 0
    for r in recs:
        if r["out"] in ("delivered", "returned", "lost"):
            g_fin += 1
            g_del += r["out"] == "delivered"
            for p in {pid_of(l) for l in r["prod"]}:
                fin[p][1] += 1
                fin[p][0] += r["out"] == "delivered"
    g_rate = g_del / g_fin if g_fin else 0.85

    def rate_of(p: str) -> float:
        d, n = fin[p]
        return d / n if n >= MIN_FINAL else g_rate

    # câte comenzi ajung să fie expediate (restul rămân neconfirmate sau se anulează) — pentru cele abia plasate
    sent = defaultdict(lambda: [0, 0])
    gs = [0, 0]
    for r in recs:
        if r["out"] == "waiting":
            continue
        went = r["parcels"] > 0
        gs[1] += 1
        gs[0] += went
        for p in {pid_of(l) for l in r["prod"]}:
            sent[p][1] += 1
            sent[p][0] += went
    g_ship = gs[0] / gs[1] if gs[1] else 1.0

    def ship_of(p: str) -> float:
        a_, n = sent[p]
        return a_ / n if n >= MIN_FINAL else g_ship

    # reclama reală a unui produs se împarte egal pe comenzile care îl conțin (ca să avem un cost pe comandă)
    n_orders = defaultdict(int)
    for r in recs:
        for p in {pid_of(l) for l in r["prod"]}:
            n_orders[p] += 1

    # ---- pasul 2: adunare pe produse
    P: dict[str, dict] = {}
    T = _blank()
    T_orders = defaultdict(int)
    for r in recs:
        o, out = r["o"], r["out"]
        T_orders[out] += 1
        T["_w"] += 1
        T["groups"]["returned" if out == "lost" else "pending" if out == "waiting" else out]["n"] += 1
        T["_w_ship"] += 1 if r["parcels"] > 0 else 0
        T["_w_del"] += 1 if out == "delivered" else 0
        T["_w_ret"] += 1 if out == "returned" else 0
        seen = set()
        for l, w in zip(r["prod"], r["ws"]):
            share = w / r["tot_w"]
            p = pid_of(l)
            v = variants.get(l.get("variant_id")) or {}
            acc = P.get(p)
            if acc is None:
                acc = P[p] = {**_blank(), "id": p, "title": v.get("product_title") or l.get("title") or l.get("name") or "(fără nume)",
                              "image": v.get("image"), "shops": set(), "variants": {}}
            if not acc["image"] and v.get("image"):
                acc["image"] = v["image"]
            acc["shops"].add(r["shop"])
            qty = int(l.get("qty") or 0)
            c = _stock.cost_at(v, o.get("created_at")) if v else None
            unit_cost = float(c) if c and float(c) > 0 else 0.0
            line_cogs = unit_cost * qty * r["cogs_f"]
            # probabilitatea de livrare a comenzii, văzută din acest produs
            # șansa să fie expediată (1 dacă a plecat deja) și șansa să fie livrată
            ps = 1.0 if r["parcels"] > 0 else ship_of(p) if out == "waiting" else 0.0
            pd = 1.0 if out == "delivered" else ps * rate_of(p) if out in ("pending", "waiting") else 0.0
            shipped = r["parcels"] > 0
            n_par = r["parcels"] or ps        # comandă abia plasată: un colet, cu probabilitatea de expediere
            if out in ("pending", "waiting"):
                T["_exp"] = T.get("_exp", 0.0) + pd * share
            rev = r["revenue"] * share
            m_del = rev - line_cogs - r["commission"] * share          # ce rămâne dintr-o livrare, înainte de transport și reclame
            fix = (r["ship1"] + r["pack1"]) * n_par * share            # se plătește la orice expediere
            ret = r["ret1"] * n_par * share                            # se plătește doar la refuz
            ads_direct = spend["direct"].get(p, 0.0) / n_orders[p] * k if p not in seen and p in spend["direct"] else 0.0
            ads = r["ads"] * share + ads_direct
            p_ret = 1.0 if out in ("returned",) else max(0.0, ps - pd) if out in ("pending", "waiting") else 0.0
            if out == "waiting":
                ret = r["ret1"] * share
            vals = {
                "revenue": rev * pd, "cogs": line_cogs * (pd if out != "lost" else 1.0),
                "commission": r["commission"] * share * pd,
                "ship": r["ship1"] * n_par * share, "packing": r["pack1"] * n_par * share, "ret": ret * p_ret, "ads": ads,
            }
            vals["profit"] = vals["revenue"] - vals["cogs"] - vals["commission"] - vals["ship"] - vals["packing"] - vals["ret"] - vals["ads"]
            vals["est_profit"] = vals["profit"] if out in ("pending", "waiting") else 0.0
            vals["ads_direct"] = ads_direct
            gk = "returned" if out == "lost" else "pending" if out == "waiting" else out
            g_add = {k_: vals[k_] for k_ in ("revenue", "cogs", "commission", "ship", "packing", "ret", "ads", "profit")}
            if out == "delivered":
                own = float(l.get("value") or 0) if r["has_values"] else r["total"] * share
                g_add["gross_product"] = own
                g_add["gross_extras"] = r["extras_val"] * share
                g_add["gross_shipping"] = r["fee_val"] * share
                g_add["vat"] = r["total"] * share - rev
            va = acc["variants"].setdefault(l.get("variant_id") or "", {
                "variant_id": l.get("variant_id") or "", "title": v.get("variant_title") or "", "sku": v.get("sku") or l.get("sku") or "",
                "units": 0, "units_delivered": 0, "revenue": 0.0, "profit": 0.0, "unit_cost": unit_cost})
            va["units"] += qty
            va["revenue"] += vals["revenue"]
            va["profit"] += vals["profit"]
            if unit_cost:
                va["unit_cost"] = unit_cost
            for tgt in (acc, T):
                for key in ("revenue", "cogs", "commission", "ship", "packing", "ret", "ads", "ads_direct", "profit", "est_profit"):
                    tgt[key] += vals[key]
                tgt["units"] += qty
                for k_, v_ in g_add.items():
                    tgt["groups"][gk][k_] += v_
                if shipped:
                    tgt["_fix"] += fix
                if out == "delivered":
                    tgt["_m"] += m_del
                    tgt["units_delivered"] += qty
                if out == "returned":
                    tgt["_ret"] += ret
                if not unit_cost and l.get("variant_id"):
                    tgt["missing_cost_units"] += qty
            if out == "delivered":
                va["units_delivered"] += qty
            if p not in seen:                    # o comandă se numără o dată pe produs
                seen.add(p)
                acc["orders"] += 1
                acc[out] += 1
                # numărători pentru „pe o comandă”: o comandă care conține produsul contează o dată
                acc["_w"] += 1
                acc["groups"][gk]["n"] += 1
                acc["_exp"] = acc.get("_exp", 0.0) + (pd if out in ("pending", "waiting") else 0.0)
                acc["_w_ship"] += 1 if shipped else 0
                acc["_w_del"] += 1 if out == "delivered" else 0
                acc["_w_ret"] += 1 if out == "returned" else 0
                if r["parcels"] > 0:
                    acc["shipped"] += 1
    # produse cu reclamă plătită, dar fără nicio comandă în perioadă: pierdere curată
    by_pid = {}
    for v in variants.values():
        if v.get("product_id"):
            by_pid.setdefault(v["product_id"], v)
    for p, amount in spend["direct"].items():
        if n_orders.get(p) or amount <= 0:
            continue
        v = by_pid.get(p) or {}
        acc = P[p] = {**_blank(), "id": p, "title": v.get("product_title") or "(produs necunoscut)", "image": v.get("image"),
                      "shops": {v.get("shop") or shopify.MAIN}, "variants": {}}
        for tgt in (acc, T):
            tgt["ads"] += amount * k
            tgt["ads_direct"] += amount * k
            tgt["profit"] -= amount * k
    for out, n in T_orders.items():
        T[out] += n
    T["orders"] = len(recs)
    T["shipped"] = sum(1 for r in recs if r["parcels"] > 0)

    def finish(x: dict) -> dict:
        final = x["delivered"] + x["returned"] + x["lost"]
        x["rate"] = round(x["delivered"] / final * 100, 1) if final else None
        x["courier"] = x["ship"] + x["ret"]
        x["margin"] = round(x["profit"] / x["revenue"] * 100, 1) if x["revenue"] > 0 else None
        x["profit_per_order"] = round(x["profit"] / x["orders"], 2) if x["orders"] else 0.0
        x["ads_per_order"] = round(x["ads"] / x["_w"], 2) if x["_w"] else 0.0
        x["ads_per_delivered"] = round(x["ads"] / x["_w_del"], 2) if x["_w_del"] else None
        # praguri: cât poate costa reclama pe o comandă plasată și ce rată de livrare e nevoie ca produsul să fie pe zero
        x["be_ads"] = round((x["profit"] + x["ads"]) / x["_w"], 2) if x["_w"] else None
        m = x["_m"] / x["_w_del"] if x["_w_del"] else None            # marja unei livrări
        fixc = x["_fix"] / x["_w_ship"] if x["_w_ship"] else 0.0      # curier + coletare la o expediere
        retc = x["_ret"] / x["_w_ret"] if x["_w_ret"] else 0.0        # curier retur la un refuz
        ads_ship = x["ads"] / x["_w_ship"] if x["_w_ship"] else 0.0   # reclama „dusă” de o comandă expediată
        x["unit"] = {"margin": round(m, 2) if m is not None else None, "fixed": round(fixc, 2), "ret": round(retc, 2),
                     "ads_shipped": round(ads_ship, 2)}
        x["be_rate"] = None
        if m is not None and m + retc > 0:
            x["be_rate"] = round(min(999.0, (fixc + retc + ads_ship) / (m + retc) * 100), 1)
        for g in x["groups"].values():
            for key in GKEYS:
                g[key] = round(g[key], 2)
        x["exp_delivered"] = round(x.get("_exp") or 0.0, 1)
        x["in_progress"] = x["pending"] + x["waiting"]
        for key in list(x):
            if key.startswith("_"):
                del x[key]
        for key in MONEY + ("courier",):
            x[key] = round(x[key], 2)
        return x

    rows = []
    for acc in P.values():
        acc["shops"] = sorted(acc["shops"])
        acc["variants"] = sorted(({**v, "revenue": round(v["revenue"], 2), "profit": round(v["profit"], 2)} for v in acc["variants"].values()),
                                 key=lambda v: -v["units"])
        rows.append(finish(acc))
    rows.sort(key=lambda r: r["profit"])
    T = finish(T)
    losers = [r for r in rows if r["profit"] < 0]
    ads_months = [{"period": p, "shop": sk, **c, "cpa": round(c["cpa"], 2)} for p, m in sorted(months.items()) for sk, c in m["cpa"].items()]
    return {
        "from": frm, "to": to, "shop": shop, "products": rows, "totals": T,
        "losers": {"count": len(losers), "loss": round(sum(r["profit"] for r in losers), 2)},
        "winners": {"count": sum(1 for r in rows if r["profit"] > 0), "profit": round(sum(r["profit"] for r in rows if r["profit"] > 0), 2)},
        "general_rate": round(g_rate * 100, 1), "ads_months": ads_months,
        "ads_import": {"used": bool(spend["covered"]), "direct": round(spend["direct_total"], 2), "general": round(spend["general_range"], 2)},
        "no_ads": sorted({m["period"] for m in ads_months if not m["ads"] and m["shop"] != shopify.TRENDYOL and m["orders"]}),
        "costs": {"return": ret_cost, "trendyol_shipping": ty_ship, "vat_payer": payer},
        "line_values": {"running": bool(s.get("line_values_running")), "done": bool(s.get("line_values_done")),
                        "count": int(s.get("line_values_count") or 0)},
        "sites": shopify.channels(),
    }


@router.get("")
async def product_profit(frm: str, to: str, shop: Optional[str] = None, _: dict = Depends(require_admin)):
    if shop and shop not in shopify.channel_keys():
        raise HTTPException(400, "Site necunoscut")
    return await compute(frm, to, shop or None)
