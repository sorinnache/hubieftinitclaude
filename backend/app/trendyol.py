"""Trendyol (marketplace): comenzile se prelucrează direct în Trendyol, cu AWB-urile curierilor Trendyol.
Hub-ul doar le citește: rezervă/scade stocul comun și le pune în Profit ca un canal separat („TRENDYOL”).
Hub-ul NU scrie nimic în Trendyol (stocul din Trendyol rămâne setat manual acolo)."""
import asyncio
import base64
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from . import audit, config, shopify, stock
from .auth import get_current_user, require_admin
from .db import get_db, now_iso

log = logging.getLogger("trendyol")
router = APIRouter(prefix="/trendyol", tags=["Trendyol"])
KEY = shopify.TRENDYOL
BASE = "https://apigw.trendyol.com/integration/order/sellers"
SHIPPED = {"Shipped", "Delivered", "AtCollectionPoint", "UnDelivered", "Returned"}
CANCELLED = {"Cancelled", "UnSupplied"}
PENDING = {"Awaiting", "Verified"}  # plata nu e confirmată încă — nu rezervă stoc


def configured() -> bool:
    return bool(config.TRENDYOL_SELLER_ID and config.TRENDYOL_API_KEY and config.TRENDYOL_API_SECRET)


def _iso(ms) -> Optional[str]:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ms else None
    except (TypeError, ValueError):
        return None


async def _get(params: dict) -> dict:
    auth = base64.b64encode(f"{config.TRENDYOL_API_KEY}:{config.TRENDYOL_API_SECRET}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "User-Agent": f"{config.TRENDYOL_SELLER_ID} - SelfIntegration",
               "storeFrontCode": config.TRENDYOL_STOREFRONT, "Accept": "application/json"}
    url = f"{BASE}/{config.TRENDYOL_SELLER_ID}/v2/orders"
    for attempt in range(4):
        async with httpx.AsyncClient(timeout=40) as cli:
            r = await cli.get(url, params=params, headers=headers)
        if r.status_code in (429, 500, 502, 503, 504):
            await asyncio.sleep(3 + attempt * 3)
            continue
        if r.status_code in (401, 403):
            raise RuntimeError(f"Trendyol a refuzat autentificarea ({r.status_code}). Verifică Seller ID, API Key și API Secret.")
        if r.status_code >= 400:
            raise RuntimeError(f"Trendyol {r.status_code}: {r.text[:200]}")
        return r.json()
    raise RuntimeError("Trendyol nu a răspuns după 4 încercări")


async def get_settings() -> dict:
    return await get_db().settings.find_one({"key": "trendyol"}, {"_id": 0}) or {}


async def _set(**f):
    await get_db().settings.update_one({"key": "trendyol"}, {"$set": f}, upsert=True)


# ------------------------------------------------------------------ legarea produselor
async def _resolve(line: dict, cache: dict) -> tuple[Optional[str], int]:
    """Produsul din Trendyol → (produsul din stocul hub-ului, câte bucăți din el conține o unitate vândută).
    Legare manuală, apoi cod de bare, apoi SKU. Ex.: „set 10 pungi” = 10 buc din produsul de bază."""
    db = get_db()
    bc = str(line.get("barcode") or "").strip()
    sc = str(line.get("stockCode") or "").strip()
    k = bc or sc
    if not k:
        return None, 1
    if k in cache:
        return cache[k]
    doc = await db.trendyol_products.find_one({"key": k}, {"_id": 0})
    vid = (doc or {}).get("variant_id")
    auto = False
    if not vid and not (doc or {}).get("manual"):
        cands = [x for x in (bc, sc) if x]
        v = await db.stock_variants.find_one({"deleted": {"$ne": True}, "$or": [{"barcode": {"$in": cands}}, {"sku": {"$in": cands}}]},
                                             {"_id": 0, "variant_id": 1})
        vid, auto = (v or {}).get("variant_id"), bool(v)
    await db.trendyol_products.update_one({"key": k}, {"$set": {
        "key": k, "barcode": bc, "stock_code": sc, "name": line.get("productName") or "", "last_seen": now_iso(),
        **({"variant_id": vid, "auto": True} if auto else {})}}, upsert=True)
    cache[k] = (vid, max(1, int((doc or {}).get("pack_qty") or 1)))
    return cache[k]


# ------------------------------------------------------------------ un colet (package) din Trendyol
async def process(pkg: dict, stock_settings: dict, start_at: str, cache: dict) -> None:
    db = get_db()
    pid = f"ty{pkg.get('shipmentPackageId') or pkg.get('id')}"
    status = pkg.get("status") or pkg.get("shipmentPackageStatus") or ""
    name = f"TY-{pkg.get('orderNumber')}"
    created = _iso(pkg.get("orderDate")) or now_iso()
    hist = sorted((h for h in pkg.get("packageHistories") or [] if h.get("createdDate")), key=lambda h: h["createdDate"])
    shipped_at = next((_iso(h["createdDate"]) for h in hist if h.get("status") in SHIPPED), None)
    delivered_at = next((_iso(h["createdDate"]) for h in hist if h.get("status") == "Delivered"), None)
    is_shipped = status in SHIPPED or bool(shipped_at)
    if is_shipped and not shipped_at:
        shipped_at = _iso(pkg.get("lastModifiedDate")) or created
    cancelled = status in CANCELLED
    if status == "Delivered" and not delivered_at:
        delivered_at = _iso(pkg.get("lastModifiedDate")) or shipped_at

    lines, items, commission, vat_rates, unmapped = [], [], 0.0, [], 0
    for li in pkg.get("lines") or []:
        qty = int(li.get("quantity") or 0)
        if qty <= 0:
            continue
        sold = qty
        vid, pack = await _resolve(li, cache)
        qty = sold * pack  # bucăți din produsul de bază (un set de 10 pungi vândut = 10 buc)
        unmapped += 0 if vid else 1
        gross = float(li.get("lineGrossAmount") or 0) or float(li.get("lineUnitPrice") or 0) * sold
        net_line = gross - float(li.get("lineSellerDiscount") or 0)  # ce plătește clientul + reducerea suportată de Trendyol
        rate = float(li.get("commission") or 0)
        commission += net_line * rate / 100
        if li.get("vatRate") is not None:
            vat_rates.append(float(li["vatRate"]))
        row = {"variant_id": vid or "", "qty": qty, "name": li.get("productName") or "", "title": li.get("productName") or "",
               "sku": li.get("stockCode") or li.get("barcode") or "", "line_id": str(li.get("lineId") or ""),
               "commission_rate": rate, "sold_qty": sold, "pack_qty": pack, "value": round(net_line, 2)}
        items.append(row)
        if not cancelled:
            lines.append(row)
    total = float(pkg.get("packageTotalPrice") or 0) or float(pkg.get("packageGrossAmount") or 0)
    ship = pkg.get("shipmentAddress") or {}
    awb = str(pkg.get("cargoTrackingNumber") or "").strip()
    fuls = [{"created_at": shipped_at, "status": "SUCCESS", "display": "DELIVERED" if status == "Delivered" else status.upper(),
             "delivered_at": delivered_at, "awbs": [awb] if awb else [], "courier": pkg.get("cargoProviderName") or ""}] if is_shipped else []
    await db.profit_orders.update_one({"order_id": pid}, {"$set": {
        "order_id": pid, "name": name, "shop": KEY, "channel": "trendyol", "created_at": created,
        "updated_at": _iso(pkg.get("lastModifiedDate")) or created, "cancelled": cancelled, "test": False,
        "total": 0.0 if cancelled else total, "total_original": total, "lines": lines, "items": items, "fulfillments": fuls,
        "delivered_at": delivered_at if status == "Delivered" else None, "commission": round(commission, 2),
        "vat_rate": (max(set(vat_rates), key=vat_rates.count) if vat_rates else None), "ty_status": status,
        "unmapped": unmapped, "courier": pkg.get("cargoProviderName") or "",
        "ship": {"name": ship.get("fullName") or f"{ship.get('firstName') or ''} {ship.get('lastName') or ''}".strip(),
                 "phone": ship.get("phone") or "", "city": ship.get("city") or "", "county": ship.get("countyName") or ship.get("district") or ""},
        "synced_at": now_iso(),
    }}, upsert=True)

    # ---- stoc: aceeași logică ca la comenzile Shopify (rezervare, scădere la expediere, revenire la anulare)
    if is_shipped and (shipped_at or "") < start_at and not await db.stock_orders.find_one({"order_id": pid}, {"_id": 1}):
        return  # expediat înainte de conectarea Trendyol — deja reflectat în inventar
    confirm = (stock_settings.get("confirm_tags") or [""])[0]
    node = {
        "id": pid, "name": name, "createdAt": created, "updatedAt": _iso(pkg.get("lastModifiedDate")) or created,
        "cancelledAt": created if cancelled else None, "closed": False,
        "tags": [confirm] if confirm and status not in PENDING else [],
        "displayFulfillmentStatus": "FULFILLED" if is_shipped else "UNFULFILLED",
        "lineItems": {"nodes": [{"id": f"{pid}-{r['line_id'] or i}", "quantity": r["qty"],
                                 "unfulfilledQuantity": 0 if is_shipped else r["qty"],
                                 "variant": {"id": r["variant_id"]} if r["variant_id"] else None}
                                for i, r in enumerate(items)]},
        "fulfillments": [{"createdAt": shipped_at, "status": "SUCCESS"}] if is_shipped else [],
    }
    with shopify.use(KEY):
        await stock.process_order(node, stock_settings)


async def _fetch(start: datetime, end: datetime, stock_settings: dict, start_at: str, keep: bool = True) -> int:
    n, cache, page = 0, {}, 0
    while True:
        data = await _get({"startDate": int(start.timestamp() * 1000), "endDate": int(end.timestamp() * 1000), "page": page,
                           "size": 200, "orderByField": "PackageLastModifiedDate", "orderByDirection": "ASC"})
        for pkg in data.get("content") or []:
            if keep:  # păstrăm coletul brut, ca să-l putem reprocesa după ce legi un produs
                await get_db().trendyol_packages.update_one(
                    {"id": pkg.get("shipmentPackageId") or pkg.get("id")},
                    {"$set": {"id": pkg.get("shipmentPackageId") or pkg.get("id"), "pkg": pkg, "at": now_iso()}}, upsert=True)
            await process(pkg, stock_settings, start_at, cache)
            n += 1
        page += 1
        if page >= int(data.get("totalPages") or 0):
            return n


_lock = asyncio.Lock()


async def sync(days_back: Optional[int] = None) -> dict:
    """Aduce coletele modificate de la ultima sincronizare (la prima rulare: ultimele 30 de zile)."""
    async with _lock:
        s = await get_settings()
        ss = await stock.get_settings()
        now = datetime.now(timezone.utc)
        start_at = (ss.get("shop_start") or {}).get(KEY)
        if not start_at:  # de acum Trendyol scade din stoc
            start_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            await stock._set_settings(shop_start={**(ss.get("shop_start") or {}), KEY: start_at})
            ss = await stock.get_settings()
        cursor = s.get("cursor")
        if days_back or not cursor:
            frm = now - timedelta(days=days_back or 30)
        else:
            frm = datetime.fromisoformat(cursor.replace("Z", "+00:00")) - timedelta(minutes=15)
        n = 0
        while frm < now:  # Trendyol acceptă ferestre de maximum 2 săptămâni
            to = min(frm + timedelta(days=13), now)
            n += await _fetch(frm, to, ss, start_at)
            frm = to
        await _set(cursor=now.strftime("%Y-%m-%dT%H:%M:%SZ"), last_sync=now_iso(), last_error=None, last_count=n)
        old = (now - timedelta(days=60)).isoformat()
        await get_db().trendyol_packages.delete_many({"at": {"$lt": old}})
        return {"packages": n}


async def loop():
    await asyncio.sleep(75)
    while True:
        try:
            if configured():
                await sync()
        except Exception as e:  # noqa: BLE001
            log.error("sync trendyol: %s", e)
            await _set(last_error=str(e)[:300], last_error_at=now_iso())
        await asyncio.sleep(180)


async def status() -> dict:
    s = await get_settings()
    return {"configured": configured(), "seller_id": config.TRENDYOL_SELLER_ID, "last_sync": s.get("last_sync"),
            "error": s.get("last_error"), "ok": configured() and bool(s.get("last_sync")) and not s.get("last_error"),
            "unmapped": await get_db().trendyol_products.count_documents({"variant_id": {"$in": [None, ""]}}) if configured() else 0}


# ------------------------------------------------------------------ API
@router.get("/products")
async def products(_: dict = Depends(get_current_user)):
    """Produsele văzute în comenzile Trendyol și produsul din stoc cu care sunt legate."""
    db = get_db()
    rows = await db.trendyol_products.find({}, {"_id": 0}).sort("name", 1).to_list(5000)
    vids = [r["variant_id"] for r in rows if r.get("variant_id")]
    vs = {v["variant_id"]: v async for v in db.stock_variants.find({"variant_id": {"$in": vids}}, {
        "_id": 0, "variant_id": 1, "product_title": 1, "variant_title": 1, "sku": 1, "image": 1, "on_hand": 1})}
    for r in rows:
        r["variant"] = vs.get(r.get("variant_id"))
    rows.sort(key=lambda r: (bool(r.get("variant_id")), (r.get("name") or "").lower()))
    return {"products": rows, "status": await status()}


class LinkBody(BaseModel):
    variant_id: Optional[str] = None
    pack_qty: int = 1  # câte bucăți din produsul din stoc scade o unitate vândută pe Trendyol


@router.put("/products/{key}")
async def link(key: str, body: LinkBody, request: Request, user: dict = Depends(require_admin)):
    db = get_db()
    doc = await db.trendyol_products.find_one({"key": key}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Produs Trendyol necunoscut")
    if body.variant_id and not await db.stock_variants.find_one({"variant_id": body.variant_id}, {"_id": 1}):
        raise HTTPException(400, "Produsul din stoc nu există")
    await db.trendyol_products.update_one({"key": key}, {"$set": {"variant_id": body.variant_id or None, "manual": True,
                                                                  "pack_qty": max(1, min(int(body.pack_qty or 1), 1000)),
                                                                  "auto": False, "linked_by": user["name"], "linked_at": now_iso()}})
    await audit.log(resource_type="stock", resource_id=key, action="stock.trendyol_link", actor=user,
                    details={"trendyol": doc.get("name"), "variant_id": body.variant_id, "pack_qty": body.pack_qty}, ip=audit.client_ip(request))
    # reprocesăm coletele care conțin produsul: rezervările și scăderile din stoc se pun la zi
    ss = await stock.get_settings()
    start_at = (ss.get("shop_start") or {}).get(KEY) or "9999"
    n = 0
    async for p in db.trendyol_packages.find({"$or": [{"pkg.lines.barcode": key}, {"pkg.lines.stockCode": key}]}, {"_id": 0, "pkg": 1}):
        await process(p["pkg"], ss, start_at, {})
        n += 1
    return {"ok": True, "reprocessed": n}


@router.post("/sync")
async def manual_sync(_: dict = Depends(require_admin)):
    if not configured():
        raise HTTPException(400, "Trendyol nu este conectat (lipsesc TRENDYOL_SELLER_ID / TRENDYOL_API_KEY / TRENDYOL_API_SECRET)")
    try:
        return await sync(days_back=30)
    except Exception as e:  # noqa: BLE001
        await _set(last_error=str(e)[:300], last_error_at=now_iso())
        raise HTTPException(502, str(e)[:300])
