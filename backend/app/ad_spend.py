"""Cheltuiala reală de reclame pe produs, importată din fișier (Excel sau CSV) — pentru modulul Profit produse.

Fișierul vine din platforma de agenți care are acces la conturile de reclame; hub-ul NU se conectează la Meta/Google/TikTok.
Un rând = o sumă cheltuită într-o zi (sau într-o lună) pe un site, pe o platformă, pentru un produs.
Rândurile fără produs (brand, colecții, restul de Performance Max) sunt „reclame generale”: se împart pe toate comenzile.

La reimport, rândurile din fișier ÎNLOCUIESC ce exista pentru același site + platformă + zi (sau lună), deci un export
corectat se poate încărca din nou fără dubluri.

Produsul se recunoaște, în ordine, după: ID produs Shopify, ID variantă Shopify, SKU, link (…/products/handle), nume exact.
Potrivirea se face la calcul, nu la import — un produs necunoscut azi se leagă singur după ce apare în Stocuri.
"""
import calendar
import csv
import io
import re
import unicodedata
from urllib.parse import unquote
from collections import defaultdict
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from . import audit, profit, shopify
from .auth import require_admin
from .db import get_db, new_id, now_iso
from .supplier_invoices import _norm, _num, _read_rows, _text

router = APIRouter(prefix="/profit-produse/reclame", tags=["Profit produse"])
MAX_BYTES = 20 * 1024 * 1024
PLATFORMS = {"facebook": "Meta", "google": "Google", "tiktok": "TikTok", "other": "Altele"}

COLS = {
    "date": ("data", "date", "zi", "day", "ziua"),
    "month": ("luna", "month", "perioada", "period"),
    "shop": ("site", "magazin", "shop", "store"),
    "platform": ("platforma", "platform", "sursa", "source", "canal"),
    "product_id": ("id_produs_shopify", "id produs shopify", "product_id", "id produs", "id_produs", "shopify_product_id"),
    "variant_id": ("id_varianta_shopify", "id varianta shopify", "variant_id", "id varianta", "id_varianta", "shopify_variant_id"),
    "sku": ("sku", "cod produs"),
    "handle": ("link_produs", "link produs", "link", "url", "handle", "url produs"),
    "title": ("produs", "product", "nume produs", "nume_produs", "denumire produs", "title", "product name"),
    "campaign": ("campanie", "campaign", "nume campanie"),
    "amount": ("cheltuiala", "cheltuiala_lei", "cheltuiala lei", "cheltuiala (lei)", "spend", "cost", "amount", "suma", "amount spent"),
    "currency": ("moneda", "currency", "valuta"),
}
_HEAD = {_norm(a): k for k, al in COLS.items() for a in al}


def _platform(v: str) -> str:
    s = _norm(v)
    if any(x in s for x in ("meta", "facebook", "fb", "instagram")):
        return "facebook"
    if any(x in s for x in ("google", "pmax", "performance max", "youtube", "adwords")):
        return "google"
    if "tiktok" in s or "tik tok" in s:
        return "tiktok"
    return "other"


def _shop(v: str) -> Optional[str]:
    s = re.sub(r"[^a-z0-9]", "", _norm(v))
    if not s:
        return shopify.MAIN
    for c in shopify.channels():
        key = c["key"]
        names = {key, re.sub(r"[^a-z0-9]", "", _norm(c.get("label") or "")), re.sub(r"[^a-z0-9]", "", _norm(shopify.site_name(key)))}
        if any(n and (s == n or s.startswith(n) or n.startswith(s)) for n in names):
            return key
    return None


def _hnorm(h: str) -> str:
    """Handle-ul Shopify, adus la aceeași formă indiferent cum vine (cu %C8%9B sau cu ț, litere mari/mici)."""
    return unicodedata.normalize("NFC", unquote(str(h or ""))).strip().strip("/").lower()


def _handle(v: str) -> str:
    s = _text(v).strip()
    m = re.search(r"/products/([^/?#\s]+)", s)
    return _hnorm(m.group(1) if m else s if s and "/" not in s and " " not in s else "")


def _day_or_month(v) -> tuple[Optional[str], Optional[str]]:
    """→ (zi 'YYYY-MM-DD' sau None, lună 'YYYY-MM' sau None)"""
    if isinstance(v, datetime):
        return v.date().isoformat(), v.strftime("%Y-%m")
    if isinstance(v, date):
        return v.isoformat(), v.strftime("%Y-%m")
    s = _text(v)
    if not s:
        return None, None
    m = re.fullmatch(r"(\d{4})[-./](\d{1,2})", s) or None
    if m:
        return None, f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"(\d{1,2})[-./](\d{4})", s)
    if m:
        return None, f"{int(m.group(2)):04d}-{int(m.group(1)):02d}"
    for f in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            d = datetime.strptime(s[:10], f).date()
            return d.isoformat(), d.strftime("%Y-%m")
        except ValueError:
            pass
    return None, None


def _rows_of(data: bytes, filename: str) -> list[list]:
    if data[:4] == b"PK\x03\x04" or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return _read_rows(data, filename)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1250", errors="replace")
    first = text.split("\n", 1)[0]
    delim = max((";", ",", "\t"), key=first.count)
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim)]


def _sheets(data: bytes, filename: str) -> dict[str, list[list]]:
    """Toate foile unui .xlsx (exportul agenților are mai multe); pentru .xls / CSV, o singură „foaie”."""
    if data[:4] == b"PK\x03\x04":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    return {"": _rows_of(data, filename)}


_SPEND_COL = re.compile(r"^cheltuiala\s+(.+)$")
_PERIOD = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\s*[–—-]\s*(\d{1,2})\.(\d{1,2})\.(\d{4})")


def _parse_summary(sheets: dict[str, list[list]], filename: str) -> Optional[tuple[list[dict], list[str]]]:
    """Exportul lunar „cheltuială pe produs” făcut de agenți: un rând pe produs, câte o coloană „Cheltuială <platformă>”,
    rândul „Nealocat” (reclame fără produs) și rândul TOTAL. Perioada e scrisă în foaia „Pe platformă”."""
    target = None
    for rows in sheets.values():
        for i, r in enumerate(rows[:15]):
            names = [_norm(c) for c in r]
            plat = {j: _SPEND_COL.match(n).group(1) for j, n in enumerate(names) if _SPEND_COL.match(n)}
            plat = {j: p for j, p in plat.items() if not p.startswith("total")}
            if "produs" in names and plat:
                target = (rows, i, names.index("produs"), names.index("link") if "link" in names else None, plat)
                break
        if target:
            break
    if not target:
        return None
    rows, hi, c_prod, c_link, plat = target
    # perioada: „Perioada: 01.11.2026 – 30.11.2026” oriunde în fișier; altfel luna din numele fișierului
    start = end = None
    for rs in sheets.values():
        for r in rs:
            for c in r:
                m = _PERIOD.search(c) if isinstance(c, str) and "erioada" in c else None
                if m:
                    start, end = date(int(m[3]), int(m[2]), int(m[1])), date(int(m[6]), int(m[5]), int(m[4]))
    if not start:
        m = re.search(r"(20\d{2})[-_.](\d{2})(?!\d)", filename or "")
        if not m:
            raise HTTPException(400, "Nu găsesc perioada exportului. Fișierul trebuie să aibă rândul „Perioada: ZZ.LL.AAAA – ZZ.LL.AAAA” sau luna în nume (…_2026-11.xlsx).")
        y, mo = int(m[1]), int(m[2])
        start, end = date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])
    if (start.year, start.month) != (end.year, end.month) or end < start:
        raise HTTPException(400, f"Exportul acoperă {start:%d.%m.%Y} – {end:%d.%m.%Y}. Încarcă fișiere pe câte o lună (sau o parte dintr-o singură lună).")
    month = start.strftime("%Y-%m")
    full = start.day == 1 and end.day == calendar.monthrange(end.year, end.month)[1]
    days = [date(start.year, start.month, d).isoformat() for d in range(start.day, end.day + 1)]
    # site-ul: din linkurile produselor, apoi din „client …”, apoi din numele fișierului
    shop = None
    for r in rows[hi + 1:]:
        m = re.match(r"https?://(?:www\.)?([^/]+)/", _text(r[c_link])) if c_link is not None and c_link < len(r) else None
        if m:
            shop = _shop(m.group(1))
            break
    if not shop:
        blob = " ".join(c for rs in sheets.values() for r in rs for c in r if isinstance(c, str) and "client" in c.lower())
        m = re.search(r"client\s+([\w.-]+)", blob)
        shop = _shop(m.group(1)) if m else _shop((filename or "").split("_")[0])
    if not shop:
        raise HTTPException(400, "Nu pot afla pentru ce site este exportul (din linkurile produselor sau din rândul „client …”).")

    out, errors = [], []
    sums, stated = defaultdict(float), {}

    def add(platform: str, ident: dict, amount: float, label: str):
        if full:
            out.append({"date": f"{month}-01", "gran": "month", "month": month, "shop": shop, "platform": platform,
                        "ident": ident, "campaign": label, "amount": round(amount, 4)})
        else:   # o parte de lună: împărțim egal pe zilele ei, ca să se lege corect de perioada aleasă în hub
            for d in days:
                out.append({"date": d, "gran": "day", "month": month, "shop": shop, "platform": platform,
                            "ident": ident, "campaign": label, "amount": round(amount / len(days), 4)})

    for n, r in enumerate(rows[hi + 1:], start=hi + 2):
        name = _text(r[c_prod]) if c_prod < len(r) else ""
        if not name:
            continue
        key = _norm(name)
        vals = {plat[j]: _num(r[j]) if j < len(r) else 0.0 for j in plat}
        if key == "total":
            stated = vals
            continue
        general = key.startswith("nealocat")
        link = _text(r[c_link]) if c_link is not None and c_link < len(r) else ""
        ident = {} if general else {k: v for k, v in {"handle": _handle(link), "title": name}.items() if v}
        for pname, amount in vals.items():
            if amount > 0:
                platform = _platform(pname)
                sums[pname] += amount
                add(platform, ident, amount, "reclame fără produs (Nealocat)" if general else "")
    for pname, tot in stated.items():
        if abs(tot - sums.get(pname, 0.0)) > 1:
            errors.append(f"Atenție: la {pname} rândul TOTAL spune {tot:.2f} lei, dar rândurile adunate dau {sums.get(pname, 0.0):.2f} lei")
    return out, errors


def parse(data: bytes, filename: str = "") -> tuple[list[dict], list[str]]:
    sheets = _sheets(data, filename)
    summary = _parse_summary(sheets, filename)
    if summary is not None:
        return summary
    rows = next(iter(sheets.values()))
    head_i, cols = None, {}
    for i, r in enumerate(rows[:30]):
        m = {}
        for j, c in enumerate(r):
            k = _HEAD.get(_norm(c))
            if k and k not in m:
                m[k] = j
        if "amount" in m and ("date" in m or "month" in m):
            head_i, cols = i, m
            break
    if head_i is None:
        raise HTTPException(400, "Nu am găsit coloanele obligatorii „data” (sau „luna”) și „cheltuiala”. Descarcă modelul și folosește exact numele de coloane din el.")

    def g(r, k):
        j = cols.get(k)
        return r[j] if j is not None and j < len(r) else None

    out, errors = [], []
    for n, r in enumerate(rows[head_i + 1:], start=head_i + 2):
        if not any(_text(c) for c in r):
            continue
        amount = _num(g(r, "amount"))
        day, month = _day_or_month(g(r, "date"))
        if not month:
            _, month = _day_or_month(g(r, "month"))
            day = None
        if not month:
            errors.append(f"Rândul {n}: data lipsește sau nu e în formatul AAAA-LL-ZZ")
            continue
        if amount <= 0:
            if _text(g(r, "amount")) not in ("", "0", "0.0", "0,00", "0.00"):
                errors.append(f"Rândul {n}: cheltuiala „{_text(g(r, 'amount'))}” nu e o sumă pozitivă")
            continue
        cur = _norm(g(r, "currency"))
        if cur and cur not in ("ron", "lei", "leu"):
            errors.append(f"Rândul {n}: moneda „{_text(g(r, 'currency'))}” — sumele trebuie să fie în lei")
            continue
        shop = _shop(_text(g(r, "shop")))
        if not shop:
            errors.append(f"Rândul {n}: site necunoscut „{_text(g(r, 'shop'))}”")
            continue
        ident = {"product_id": re.sub(r"\D", "", _text(g(r, "product_id")).split("/")[-1]),
                 "variant_id": re.sub(r"\D", "", _text(g(r, "variant_id")).split("/")[-1]),
                 "sku": _text(g(r, "sku")), "handle": _handle(g(r, "handle")), "title": _text(g(r, "title"))}
        out.append({"date": day or f"{month}-01", "gran": "day" if day else "month", "month": month, "shop": shop,
                    "platform": _platform(_text(g(r, "platform"))), "ident": {k: v for k, v in ident.items() if v},
                    "campaign": _text(g(r, "campaign"))[:200], "amount": amount})
    return out, errors


# ------------------------------------------------------------------ potrivirea cu produsele din hub
def resolver(variants: dict):
    """variants: {variant_id: doc din stock_variants}. → funcție (ident) → product_id sau None."""
    by_pid, by_sku, by_handle, by_title = set(), {}, {}, {}
    for vid, v in variants.items():
        pid = v.get("product_id")
        if not pid:
            continue
        by_pid.add(pid)
        if v.get("sku"):
            by_sku.setdefault(v["sku"].strip().lower(), pid)
        if v.get("handle"):
            by_handle.setdefault(_hnorm(v["handle"]), pid)
        if v.get("product_title"):
            by_title.setdefault(_norm(v["product_title"]), pid)

    def find(ident: dict) -> Optional[str]:
        if not ident:
            return None
        if ident.get("product_id") in by_pid:
            return ident["product_id"]
        v = variants.get(ident.get("variant_id") or "")
        if v and v.get("product_id"):
            return v["product_id"]
        # unii exportă ID-ul variantei în coloana de produs (ID-ul din catalogul Meta este al variantei)
        v = variants.get(ident.get("product_id") or "")
        if v and v.get("product_id"):
            return v["product_id"]
        return by_sku.get((ident.get("sku") or "").strip().lower()) or by_handle.get(ident.get("handle") or "") \
            or by_title.get(_norm(ident.get("title") or "")) or None
    return find


def _overlap(row: dict, frm: str, to: str) -> float:
    """Cât din rând cade în intervalul [frm, to] (zile calendaristice): 1 sau 0 pentru o zi, proporțional pentru o lună."""
    if row["gran"] == "day":
        return 1.0 if frm <= row["date"] <= to else 0.0
    y, m = map(int, row["month"].split("-"))
    n = calendar.monthrange(y, m)[1]
    a, b = max(frm, f"{row['month']}-01"), min(to, f"{row['month']}-{n:02d}")
    if a > b:
        return 0.0
    return ((date.fromisoformat(b) - date.fromisoformat(a)).days + 1) / n


async def load(frm: str, to: str, shop: Optional[str], find) -> dict:
    """Ce are nevoie calculul de profit:
       covered  — {(site, lună, platformă)} pentru care există import (acolo suma introdusă de mână în Profit nu se mai folosește)
       general  — {(site, lună): reclame fără produs în TOATĂ luna} (se împart pe comenzile lunii)
       direct   — {product_id: reclame pe produs în intervalul ales}
    """
    db = get_db()
    q: dict = {"month": {"$gte": frm[:7], "$lte": to[:7]}}
    if shop:
        q["shop"] = shop
    covered, general, direct = set(), defaultdict(float), defaultdict(float)
    direct_total = general_range = 0.0
    async for r in db.ad_spend.find(q, {"_id": 0}):
        covered.add((r["shop"], r["month"], r["platform"]))
        pid = find(r.get("ident") or {})
        if pid:
            part = r["amount"] * _overlap(r, frm, to)
            if part:
                direct[pid] += part
                direct_total += part
        else:
            general[(r["shop"], r["month"])] += r["amount"]
            general_range += r["amount"] * _overlap(r, frm, to)
    return {"covered": covered, "general": general, "direct": direct, "direct_total": direct_total, "general_range": general_range}


# ------------------------------------------------------------------ rute
async def _variants() -> dict:
    return {v["variant_id"]: v async for v in get_db().stock_variants.find(
        {}, {"_id": 0, "variant_id": 1, "product_id": 1, "product_title": 1, "sku": 1, "handle": 1})}


@router.get("")
async def overview(_: dict = Depends(require_admin)):
    """Ce s-a importat: pe lună, site și platformă — total, cât e pe produse, cât e general și cât e trecut de mână în Profit."""
    db = get_db()
    find = resolver(await _variants())
    groups: dict[tuple, dict] = {}
    unmatched: dict[str, dict] = {}
    async for r in db.ad_spend.find({}, {"_id": 0}):
        k = (r["month"], r["shop"], r["platform"])
        g = groups.setdefault(k, {"month": r["month"], "shop": r["shop"], "platform": r["platform"], "total": 0.0, "on_products": 0.0,
                                  "general": 0.0, "unmatched": 0.0, "rows": 0, "first": r["date"], "last": r["date"],
                                  "gran": r["gran"], "imported_at": r.get("created_at")})
        g["rows"] += 1
        g["total"] += r["amount"]
        g["first"], g["last"] = min(g["first"], r["date"]), max(g["last"], r["date"])
        g["imported_at"] = max(g["imported_at"] or "", r.get("created_at") or "")
        ident = r.get("ident") or {}
        if not ident:
            g["general"] += r["amount"]
        elif find(ident):
            g["on_products"] += r["amount"]
        else:
            g["unmatched"] += r["amount"]
            label = ident.get("title") or ident.get("handle") or ident.get("sku") or ident.get("product_id") or ident.get("variant_id")
            u = unmatched.setdefault(str(label), {"label": str(label), "ident": ident, "amount": 0.0, "rows": 0})
            u["amount"] += r["amount"]
            u["rows"] += 1
    manual_cache: dict[tuple, dict] = {}
    out = []
    for g in sorted(groups.values(), key=lambda x: (x["month"], x["shop"], x["platform"]), reverse=True):
        mk = (g["month"], g["shop"])
        if mk not in manual_cache:
            manual_cache[mk] = profit._ads_for(await profit._month_inputs(g["month"]), g["shop"])
        g["manual"] = round(float(manual_cache[mk].get(g["platform"]) or 0), 2) if g["platform"] != "other" else None
        for key in ("total", "on_products", "general", "unmatched"):
            g[key] = round(g[key], 2)
        g["site"] = shopify.site_name(g["shop"])
        g["platform_label"] = PLATFORMS[g["platform"]]
        out.append(g)
    last = await db.ad_spend_imports.find_one({}, {"_id": 0}, sort=[("created_at", -1)])
    return {"groups": out, "last_import": last,
            "unmatched": sorted(({**u, "amount": round(u["amount"], 2)} for u in unmatched.values()), key=lambda u: -u["amount"])[:100]}


@router.post("/import")
async def import_file(request: Request, file: UploadFile = File(...), user: dict = Depends(require_admin)):
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(400, "Fișierul este prea mare (maxim 20 MB)")
    try:
        items, errors = parse(data, file.filename or "")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Nu am putut citi fișierul. Folosește modelul descărcat de aici (Excel sau CSV).")
    if not items:
        raise HTTPException(400, "Fișierul nu are niciun rând valid. " + (" · ".join(errors[:3]) if errors else ""))
    db = get_db()
    import_id, now = new_id(), now_iso()
    # ce înlocuim: aceeași zi (sau lună) pe același site și platformă; o lună întreagă șterge zilele ei și invers
    day_keys = {(i["shop"], i["platform"], i["date"]) for i in items if i["gran"] == "day"}
    month_keys = {(i["shop"], i["platform"], i["month"]) for i in items if i["gran"] == "month"}
    removed = 0
    for sh, pl, mo in month_keys:
        removed += (await db.ad_spend.delete_many({"shop": sh, "platform": pl, "month": mo})).deleted_count
    by_sp: dict[tuple, set] = defaultdict(set)
    for sh, pl, d in day_keys:
        by_sp[(sh, pl)].add(d)
    for (sh, pl), days in by_sp.items():
        removed += (await db.ad_spend.delete_many({"shop": sh, "platform": pl, "gran": "day", "date": {"$in": sorted(days)}})).deleted_count
        removed += (await db.ad_spend.delete_many({"shop": sh, "platform": pl, "gran": "month",
                                                   "month": {"$in": sorted({d[:7] for d in days})}})).deleted_count
    await db.ad_spend.insert_many([{**i, "id": new_id(), "import_id": import_id, "created_at": now} for i in items])
    find = resolver(await _variants())
    total = sum(i["amount"] for i in items)
    matched = sum(i["amount"] for i in items if i["ident"] and find(i["ident"]))
    general = sum(i["amount"] for i in items if not i["ident"])
    rec = {"id": import_id, "filename": (file.filename or "")[:200], "rows": len(items), "replaced": removed, "total": round(total, 2),
           "on_products": round(matched, 2), "general": round(general, 2), "unmatched": round(total - matched - general, 2),
           "from": min(i["date"] for i in items), "to": max(i["date"] for i in items), "errors": errors[:50], "error_count": len(errors),
           "by": user.get("name") or user.get("email"), "created_at": now}
    await db.ad_spend_imports.insert_one(dict(rec))
    await audit.log(resource_type="ad_spend", resource_id=import_id, action="imported", actor=user,
                    details={"filename": rec["filename"], "rows": rec["rows"], "total": rec["total"]}, ip=audit.client_ip(request))
    return rec


@router.delete("")
async def delete_group(month: str, shop: str, platform: str, request: Request, user: dict = Depends(require_admin)):
    if not re.fullmatch(r"\d{4}-\d{2}", month) or platform not in PLATFORMS:
        raise HTTPException(400, "Parametri invalizi")
    n = (await get_db().ad_spend.delete_many({"month": month, "shop": shop, "platform": platform})).deleted_count
    await audit.log(resource_type="ad_spend", resource_id=f"{month}/{shop}/{platform}", action="deleted", actor=user,
                    details={"rows": n}, ip=audit.client_ip(request))
    return {"deleted": n}


@router.get("/model")
async def template(_: dict = Depends(require_admin)):
    """Modelul de fișier pentru export (Excel): foaia „Cheltuieli” cu exemple și foaia „Instructiuni”."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Cheltuieli"
    head = ["data", "site", "platforma", "id_produs_shopify", "id_varianta_shopify", "sku", "link_produs", "produs", "campanie", "cheltuiala"]
    ws.append(head)
    ex = [
        ["2026-11-03", "ieftinit", "meta", "9512345678901", "", "", "https://ieftinit.ro/products/aeroterma-pe-motorina-campion", "Aerotermă pe motorină CAMPION", "CONV | Aeroterma | Video 3", 412.37],
        ["2026-11-03", "ieftinit", "meta", "", "61086180180298", "", "", "", "Catalog DPA | Retargetare", 58.10],
        ["2026-11-03", "ieftinit", "google", "", "", "CMP1478", "", "", "PMax | Scule", 96.44],
        ["2026-11-03", "ieftinit", "google", "", "", "", "", "", "PMax | Scule (rest neatribuit pe produs)", 31.20],
        ["2026-11-03", "stimul", "tiktok", "", "", "", "https://stimul.ro/products/stimul-pentru-ouat", "", "Spark | Ouat", 140.00],
        ["2026-11-03", "ieftinit", "meta", "", "", "", "", "", "Brand | Awareness", 25.00],
    ]
    for r in ex:
        ws.append(r)
    font = Font(name="Arial", size=10)
    for row in ws.iter_rows():
        for c in row:
            c.font = font
    for c in ws[1]:
        c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F2937")
        c.alignment = Alignment(vertical="center")
    for col, w in zip("ABCDEFGHIJ", (12, 10, 11, 18, 19, 12, 52, 34, 40, 12)):
        ws.column_dimensions[col].width = w
    for r in range(2, len(ex) + 2):
        ws.cell(r, 10).number_format = "0.00"
        for cc in (4, 5):
            ws.cell(r, cc).number_format = "@"
    ws.freeze_panes = "A2"

    wi = wb.create_sheet("Instructiuni")
    lines = [
        ("Ce este fișierul", "Cheltuiala de reclame pe produs, pe zile. Se încarcă în hub la Profit produse → Reclame pe produse."),
        ("Un rând", "O sumă cheltuită într-o zi, pe un site, pe o platformă, pentru un produs (opțional și pe o campanie)."),
        ("Rândurile de exemplu", "Rândurile 2–7 din foaia „Cheltuieli” sunt exemple. Șterge-le și pune rândurile reale. Numele coloanelor rămân exact așa."),
        ("data  (obligatoriu)", "Ziua, în formatul AAAA-LL-ZZ (2026-11-03). Dacă ai doar totalul pe lună, scrie luna: AAAA-LL (2026-11)."),
        ("site  (obligatoriu)", "ieftinit sau stimul."),
        ("platforma  (obligatoriu)", "meta, google sau tiktok. Orice altceva intră la „altele”."),
        ("Produsul — completează CEL PUȚIN UNA", "id_produs_shopify (ID-ul numeric al produsului), id_varianta_shopify (ID-ul numeric al variantei; este ID-ul din catalogul Meta), sku, link_produs (linkul paginii de produs, cu /products/…) sau produs (numele exact din Shopify). Hub-ul le încearcă în această ordine."),
        ("Reclame fără produs", "Brand, colecții, pagina principală, restul de Performance Max care nu e raportat pe produs: lasă GOALE toate coloanele de produs. Suma se împarte pe toate comenzile site-ului din luna respectivă."),
        ("campanie  (opțional)", "Numele campaniei sau al reclamei. Nu intră în calcul, e doar pentru verificare."),
        ("cheltuiala  (obligatoriu)", "Suma în lei, fără TVA, cum apare în platforma de reclame. Număr simplu: 412.37 (fără „lei”, fără separator de mii). Conturile în altă monedă se convertesc în lei înainte de export."),
        ("Totalul trebuie să iasă", "Suma tuturor rândurilor dintr-o zi, pe o platformă și un site, trebuie să fie egală cu totalul cheltuit în contul de reclame în ziua aceea. Ce nu se poate lega de un produs se pune pe un rând fără produs."),
        ("Catalog (Meta)", "Exportă cheltuiala defalcată pe produs (breakdown „Product ID”) și pune ID-ul în id_varianta_shopify."),
        ("Performance Max (Google)", "Exportă costul pe produs din raportul de Shopping (item ID = SKU sau ID variantă). Diferența până la costul total al campaniei se pune pe un rând fără produs."),
        ("Reimport", "Poți încărca din nou aceeași perioadă: rândurile noi ÎNLOCUIESC ce exista pentru același site + platformă + zi. De aceea fiecare fișier trebuie să conțină TOATE rândurile zilelor pe care le include."),
        ("Format fișier", "Excel (.xlsx) sau CSV (UTF-8, separator virgulă sau punct și virgulă), cu aceleași nume de coloane."),
    ]
    wi.append(["Câmp / regulă", "Explicație"])
    for a, b in lines:
        wi.append([a, b])
    for row in wi.iter_rows():
        for c in row:
            c.font = Font(name="Arial", size=10, bold=(c.column == 1 or c.row == 1))
            c.alignment = Alignment(wrap_text=True, vertical="top")
    wi.column_dimensions["A"].width = 36
    wi.column_dimensions["B"].width = 120
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="model-cheltuieli-reclame-pe-produs.xlsx"'})
