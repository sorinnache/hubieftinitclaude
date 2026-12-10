"""Picking (coletare): în depozit se scanează AWB-ul și pe ecran apare exact ce se pune în colet —
poză mare, cantitate mare, fără text de citit (colegii de la coletat nu știu română).

Ce se arată = produsele fizice: pachetele sunt desfăcute în componente, produsul surpriză / înlocuitorii apar ca
produsul care pleacă efectiv, iar seturile Trendyol ca bucăți din produsul de bază. Dacă stocul a scăzut deja pentru
comandă, se folosesc mișcările de stoc (exact ce a ieșit); altfel se calculează din produsele comenzii.
Scanarea NU schimbă stocul — doar se notează cine și când a coletat.
"""
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import shopify
from .auth import get_current_user
from .db import get_db, new_id, now_iso
from .refused import _find_order, _shipped, _variants_of_code
from .stock import _allocate, _title, _variant

router = APIRouter(prefix="/depozit/picking", tags=["Picking"])
TZ = ZoneInfo("Europe/Bucharest")


async def _item(vid: str, qty: int, fallback: str = "", sku: str = "") -> dict:
    v = await _variant(vid) if vid else None
    v = v or {}
    return {"variant_id": vid or "", "qty": int(qty), "title": _title(v) or fallback, "sku": v.get("sku") or sku or "",
            "barcode": v.get("barcode") or "", "image": v.get("image")}


async def _merge(pairs: list[tuple[str, int, str, str]]) -> list[dict]:
    """Adună cantitățile pe produs și păstrează ordinea din comandă."""
    order, acc, meta = [], {}, {}
    for vid, qty, name, sku in pairs:
        k = vid or f"~{name}"
        if k not in acc:
            order.append(k)
            acc[k], meta[k] = 0, (vid, name, sku)
        acc[k] += int(qty)
    return [await _item(meta[k][0], acc[k], meta[k][1], meta[k][2]) for k in order if acc[k] > 0]


async def _from_lines(lines: list[dict]) -> list[dict]:
    """Din produsele comenzii: pachet → componente, produs cu înlocuitori / surpriză → ce are stoc (ca la scăderea stocului)."""
    pairs = []
    for li in lines:
        vid, qty = str(li.get("variant_id") or ""), int(li.get("qty") or li.get("quantity") or 0)
        if qty <= 0:
            continue
        name, sku = li.get("name") or li.get("title") or "", li.get("sku") or ""
        if not vid or not await _variant(vid):
            pairs.append(("", qty, name, sku))  # produs care nu e în stocuri: îl arătăm cu numele din comandă
            continue
        for tvid, delta, _ in await _allocate(vid, -qty):
            if delta:
                pairs.append((tvid, -int(delta), name, sku))
    return await _merge(pairs)


async def _order_items(order: dict) -> tuple[list[dict], str]:
    shipped = await _shipped(order["order_id"])
    if shipped:
        # ordinea din comandă întâi, apoi restul
        return await _merge([(vid, n, "", "") for vid, n in shipped.items()]), "miscari"
    lines = order.get("lines") or order.get("items") or []
    return await _from_lines(lines), "comanda"


async def _exchange(code: str) -> Optional[dict]:
    """AWB de schimb emis din hub: pleacă de la noi produsul nou."""
    db = get_db()
    cands = _variants_of_code(code)
    sh = await db.shipments.find_one({"kind": "exchange", "awb": {"$in": cands}}, {"_id": 0, "tracking": 0}) or \
        await db.shipments.find_one({"kind": "exchange", "all_awbs": {"$in": cands}}, {"_id": 0, "tracking": 0})
    return sh


class ScanBody(BaseModel):
    code: str


@router.post("/scan")
async def scan(body: ScanBody, user: dict = Depends(get_current_user)):
    db = get_db()
    code = (body.code or "").strip()
    if len(code) < 6:
        raise HTTPException(400, "short")
    res: dict
    sh = await _exchange(code)
    if sh:
        ret = await db.returns.find_one({"id": sh["ref_id"]}, {"_id": 0, "customer_name": 1, "order_number": 1}) or {}
        items = await _from_lines([{"variant_id": i.get("variant_id"), "qty": i.get("qty"), "name": i.get("title") or ""}
                                   for i in sh.get("items") or []])
        res = {"key": f"x{sh['id']}", "awb": sh["awb"], "order_name": sh.get("ref_number") or "", "kind": "exchange",
               "customer": ret.get("customer_name") or (sh.get("delivery_address") or {}).get("name") or "",
               "city": (sh.get("delivery_address") or {}).get("city") or "", "shop": "", "site": "",
               "cancelled": sh.get("status") == "cancelled", "items": items, "source": "schimb", "parcels": int(sh.get("parcel_count") or 1)}
    else:
        order, awb = await _find_order(code)
        if not order:
            raise HTTPException(404, "not_found")
        items, source = await _order_items(order)
        fuls = order.get("fulfillments") or []
        mine = next((f for f in fuls if awb in (f.get("awbs") or [])), None)
        shop = order.get("shop") or shopify.MAIN
        res = {"key": order["order_id"], "awb": awb, "order_name": order.get("name") or "", "kind": "order",
               "customer": (order.get("ship") or {}).get("name") or "", "city": (order.get("ship") or {}).get("city") or "",
               "shop": shop, "site": shopify.site_name(shop) if shop != shopify.MAIN else "",
               "cancelled": bool(order.get("cancelled")) or bool(mine and mine.get("status") not in (None, "SUCCESS")),
               "items": items, "source": source,
               "parcels": sum(len(f.get("awbs") or []) for f in fuls if f.get("status") in (None, "SUCCESS")) or 1}
    res["units"] = sum(i["qty"] for i in res["items"])
    prev = await db.picking_scans.find_one({"key": res["key"], "awb": res["awb"]}, {"_id": 0}, sort=[("created_at", 1)])
    res["previous"] = {"by": prev["by"], "at": prev["created_at"]} if prev else None
    res["id"] = new_id()
    await db.picking_scans.insert_one({
        "id": res["id"], "key": res["key"], "awb": res["awb"], "code": code, "order_name": res["order_name"], "kind": res["kind"],
        "shop": res["shop"], "cancelled": res["cancelled"], "units": res["units"], "repeat": bool(prev),
        "items": [{"qty": i["qty"], "title": i["title"], "sku": i["sku"]} for i in res["items"]],
        "by": user["name"], "created_at": now_iso()})
    return res


@router.get("")
async def today(_: dict = Depends(get_current_user)):
    """Ce s-a scanat azi la coletare (fiecare colet o singură dată)."""
    db = get_db()
    start = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    rows = await db.picking_scans.find({"created_at": {"$gte": start.isoformat()}, "repeat": {"$ne": True}},
                                       {"_id": 0}).sort("created_at", -1).to_list(3000)
    ok = [r for r in rows if not r.get("cancelled")]
    by: dict[str, int] = {}
    for r in ok:
        by[r["by"]] = by.get(r["by"], 0) + 1
    return {"parcels": len(ok), "units": sum(int(r.get("units") or 0) for r in ok),
            "by": sorted(({"name": k, "parcels": v} for k, v in by.items()), key=lambda x: -x["parcels"]),
            "items": rows[:60]}
