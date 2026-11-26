"""Estimare vânzări: pentru produsele alese de tine, cât s-a vândut în perioada anterioară (toate canalele,
în bucăți din produsul de bază — pachetele și seturile Trendyol sunt desfăcute) și cât e de așteptat în perioada următoare."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from . import audit, shopify, stock
from .auth import get_current_user, require_admin
from .db import get_db

router = APIRouter(prefix="/forecast", tags=["Estimare vânzări"])
TZ = ZoneInfo("Europe/Bucharest")


def _z(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _selected() -> list[str]:
    doc = await get_db().settings.find_one({"key": "forecast"}, {"_id": 0}) or {}
    return [str(x) for x in doc.get("variant_ids") or []]


@router.get("")
async def forecast(days: int = 30, horizon: int = 30, _: dict = Depends(get_current_user)):
    db = get_db()
    days, horizon = max(3, min(int(days), 180)), max(1, min(int(horizon), 365))
    sel = await _selected()
    now = datetime.now(TZ)
    end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)  # până la sfârșitul zilei de azi
    start = end - timedelta(days=days)
    prev_start = start - timedelta(days=days)
    labels = {c["key"]: c["label"] for c in shopify.channels()}
    allv = {v["variant_id"]: v async for v in db.stock_variants.find({}, {
        "_id": 0, "variant_id": 1, "product_title": 1, "variant_title": 1, "sku": 1, "image": 1, "on_hand": 1,
        "bundle": 1, "is_bundle": 1, "shop": 1})}
    # pachet → componente (bucăți din fiecare)
    comps = {vid: [(str(c["variant_id"]), int(c.get("qty") or 1)) for c in v.get("bundle") or [] if c.get("variant_id")]
             for vid, v in allv.items() if v.get("bundle")}

    def base_units(vid: str, qty: int):
        if vid in comps:
            for cid, cq in comps[vid]:
                yield cid, qty * cq
        else:
            yield vid, qty

    selset = set(sel)
    daily = {v: defaultdict(int) for v in sel}      # zi → bucăți
    by_ch = {v: defaultdict(int) for v in sel}      # canal → bucăți (perioada analizată)
    prev = defaultdict(int)                          # perioada de dinainte (pentru tendință)
    orders_n = defaultdict(int)
    first_data: dict[str, str] = {}                  # de când avem comenzi pe fiecare canal
    async for o in db.profit_orders.find({"created_at": {"$gte": _z(prev_start), "$lt": _z(end)}, "test": {"$ne": True},
                                          "cancelled": {"$ne": True}}, {"_id": 0, "created_at": 1, "lines": 1, "shop": 1}):
        ch = o.get("shop") or shopify.MAIN
        in_period = o["created_at"] >= _z(start)
        day = datetime.fromisoformat(o["created_at"].replace("Z", "+00:00")).astimezone(TZ).strftime("%Y-%m-%d")
        seen = set()
        for li in o.get("lines") or []:
            if not li.get("variant_id"):
                continue
            for vid, q in base_units(str(li["variant_id"]), int(li.get("qty") or 0)):
                if vid not in selset or q <= 0:
                    continue
                if in_period:
                    daily[vid][day] += q
                    by_ch[vid][ch] += q
                    seen.add(vid)
                else:
                    prev[vid] += q
        for vid in seen:
            orders_n[vid] += 1
    async for d in db.profit_orders.aggregate([{"$match": {"test": {"$ne": True}}},
                                               {"$group": {"_id": {"$ifNull": ["$shop", shopify.MAIN]}, "first": {"$min": "$created_at"}}}]):
        first_data[d["_id"]] = d["first"]

    reserved = await stock.reserved_map()
    day_list = [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
    rows = []
    for vid in sel:
        v = allv.get(vid)
        if not v:
            continue
        sold = sum(daily[vid].values())
        per_day = sold / days
        est = per_day * horizon
        on_hand = max(int(v.get("on_hand") or 0), 0)
        res = int((reserved.get(vid) or {}).get("qty") or 0)
        avail = max(on_hand - res, 0)
        p = prev[vid]
        rows.append({
            "variant_id": vid, "product_title": v.get("product_title"), "variant_title": v.get("variant_title"),
            "sku": v.get("sku"), "image": v.get("image"), "shop": v.get("shop") or shopify.MAIN,
            "sold": sold, "orders": orders_n[vid], "per_day": round(per_day, 2), "prev_sold": p,
            "trend": round((sold - p) / p * 100) if p else None,
            "estimate": round(est), "on_hand": on_hand, "reserved": res, "available": avail,
            "days_left": round(avail / per_day, 1) if per_day > 0 else None,
            "to_produce": max(0, round(est) - avail),
            "channels": [{"key": k, "label": labels.get(k, k.upper()), "qty": q} for k, q in sorted(by_ch[vid].items(), key=lambda x: -x[1])],
            "series": [daily[vid].get(d, 0) for d in day_list],
        })
    return {"days": days, "horizon": horizon, "from": start.strftime("%Y-%m-%d"), "to": (end - timedelta(days=1)).strftime("%Y-%m-%d"),
            "day_list": day_list, "products": rows, "selected": sel,
            "data_since": [{"key": k, "label": labels.get(k, k.upper()), "first": first_data.get(k)} for k in labels if first_data.get(k)]}


class Selection(BaseModel):
    variant_ids: list[str]


@router.put("/products")
async def set_products(body: Selection, request: Request, user: dict = Depends(require_admin)):
    ids = list(dict.fromkeys(str(x) for x in body.variant_ids if x))[:200]
    await get_db().settings.update_one({"key": "forecast"}, {"$set": {"variant_ids": ids}}, upsert=True)
    await audit.log(resource_type="stock", resource_id="forecast", action="stock.forecast_products", actor=user,
                    details={"count": len(ids)}, ip=audit.client_ip(request))
    return {"selected": ids}
