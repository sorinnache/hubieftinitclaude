"""Facturi furnizori: documentele primite de la furnizori, importate din raportul SmartBill „Documente furnizor”
(Excel). O factură se identifică prin seria și numărul documentului (plus CIF-ul furnizorului); la un import nou,
cele care există deja sunt ignorate. Plata se marchează de mână, integral sau parțial."""
import io
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel

from . import audit
from .auth import require_admin
from .db import get_db, new_id, now_iso

router = APIRouter(prefix="/supplier-invoices", tags=["Facturi furnizori"])
TZ = ZoneInfo("Europe/Bucharest")
MAX_BYTES = 15 * 1024 * 1024

# antetul coloanelor din raportul SmartBill → câmpul nostru
COLS = {
    "document furnizor": "document", "denumire furnizor": "supplier", "cif": "cif", "data doc": "doc_date",
    "data scadentei": "due_date", "categoria": "category", "valoare fara tva": "net", "tva": "vat",
    "valoare totala": "total", "moneda": "currency", "observatii": "notes", "nir": "nir",
}


def _today() -> str:
    return datetime.now(TZ).date().isoformat()


def _norm(s) -> str:
    s = str(s or "").strip().lower()
    for a, b in (("ă", "a"), ("â", "a"), ("î", "i"), ("ș", "s"), ("ş", "s"), ("ț", "t"), ("ţ", "t")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s)


def doc_key(document: str, cif: str) -> str:
    """Identificatorul unic: seria și numărul documentului (fără spații, litere mari) + CIF-ul furnizorului."""
    d = re.sub(r"\s+", "", str(document or "")).upper()
    c = re.sub(r"\D", "", str(cif or ""))
    return f"{d}|{c}"


def _num(v) -> float:
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = str(v or "").strip().replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." in s:      # 1.234,56
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return round(float(s), 2)
    except ValueError:
        return 0.0


def _date(v) -> str | None:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v or "").strip()
    if not s:
        return None
    for f in ("%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10], f).date().isoformat()
        except ValueError:
            pass
    return None


def _text(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v if v is not None else "").strip()


def _read_rows(data: bytes, filename: str) -> list[list]:
    """Rândurile primei foi, indiferent dacă fișierul e .xls (vechi) sau .xlsx."""
    if data[:4] == b"PK\x03\x04":
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        import xlrd
        book = xlrd.open_workbook(file_contents=data)
        sh = book.sheet_by_index(0)
        out = []
        for r in range(sh.nrows):
            row = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                    except Exception:
                        row.append(cell.value)
                else:
                    row.append(cell.value)
            out.append(row)
        return out
    raise HTTPException(400, "Fișierul nu este un Excel (.xls sau .xlsx). Încarcă raportul „Documente furnizor” exportat din SmartBill.")


def parse(data: bytes, filename: str = "") -> tuple[list[dict], list[str]]:
    rows = _read_rows(data, filename)
    head_i, cols = None, {}
    for i, r in enumerate(rows[:40]):
        m = {COLS[_norm(c)]: j for j, c in enumerate(r) if _norm(c) in COLS}
        if "document" in m and "total" in m:
            head_i, cols = i, m
            break
    if head_i is None:
        raise HTTPException(400, "Nu am găsit coloanele „Document furnizor” și „Valoare totală”. Încarcă raportul „Documente furnizor” exportat din SmartBill.")

    def g(r, k):
        j = cols.get(k)
        return r[j] if j is not None and j < len(r) else None

    out, errors = [], []
    for n, r in enumerate(rows[head_i + 1:], start=head_i + 2):
        document = _text(g(r, "document"))
        if not document or _norm(document).startswith("total"):
            continue
        supplier = _text(g(r, "supplier"))
        doc_date = _date(g(r, "doc_date"))
        if not supplier or not doc_date:
            errors.append(f"Rândul {n} ({document}): lipsește furnizorul sau data documentului")
            continue
        cif = _text(g(r, "cif")).upper().replace(" ", "")
        out.append({
            "key": doc_key(document, cif), "document": document, "supplier": supplier, "cif": cif,
            "doc_date": doc_date, "due_date": _date(g(r, "due_date")) or doc_date,
            "net": _num(g(r, "net")), "vat": _num(g(r, "vat")), "total": _num(g(r, "total")),
            "currency": (_text(g(r, "currency")) or "RON").upper(), "category": _text(g(r, "category")),
            "notes": _text(g(r, "notes")), "nir": _text(g(r, "nir")),
        })
    return out, errors


def _sup_key(d: dict) -> str:
    return re.sub(r"\D", "", d.get("cif") or "") or _norm(d.get("supplier"))


def _view(d: dict, today: str) -> dict:
    total, paid_amt = float(d.get("total") or 0), float(d.get("paid_amount") or 0)
    rest = 0.0 if d.get("paid") else round(total - paid_amt, 2)
    due = d.get("due_date") or d.get("doc_date")
    days = (date.fromisoformat(due) - date.fromisoformat(today)).days if due else None
    if d.get("paid"):
        st = "paid"
    elif days is not None and days < 0:
        st = "overdue"
    elif paid_amt:
        st = "partial"
    else:
        st = "unpaid"
    return {**d, "rest": rest, "days": days, "state": st, "supplier_key": _sup_key(d)}


@router.get("")
async def list_invoices(_: dict = Depends(require_admin)):
    db = get_db()
    today = _today()
    rows = [_view(d, today) async for d in db.supplier_invoices.find({"deleted": {"$ne": True}}, {"_id": 0})]
    rows.sort(key=lambda r: (r["due_date"] or "", r["doc_date"]))
    open_rows = [r for r in rows if r["state"] != "paid"]
    soon = (date.fromisoformat(today) + timedelta(days=7)).isoformat()
    month = today[:7]
    sup: dict[str, dict] = {}
    for r in open_rows:
        s = sup.setdefault(r["supplier_key"], {"key": r["supplier_key"], "supplier": r["supplier"], "count": 0, "rest": 0.0,
                                               "overdue": 0.0, "oldest_due": r["due_date"]})
        s["count"] += 1
        s["rest"] = round(s["rest"] + r["rest"], 2)
        if r["state"] == "overdue":
            s["overdue"] = round(s["overdue"] + r["rest"], 2)
        s["oldest_due"] = min(s["oldest_due"] or r["due_date"], r["due_date"] or s["oldest_due"])
    last = await db.supplier_invoice_imports.find_one({}, {"_id": 0}, sort=[("created_at", -1)])
    return {
        "today": today,
        "invoices": rows,
        "suppliers": sorted(sup.values(), key=lambda s: -s["rest"]),
        "summary": {
            "open": round(sum(r["rest"] for r in open_rows), 2), "open_count": len(open_rows),
            "overdue": round(sum(r["rest"] for r in open_rows if r["state"] == "overdue"), 2),
            "overdue_count": sum(1 for r in open_rows if r["state"] == "overdue"),
            "soon": round(sum(r["rest"] for r in open_rows if r["state"] != "overdue" and (r["due_date"] or "") <= soon), 2),
            "soon_count": sum(1 for r in open_rows if r["state"] != "overdue" and (r["due_date"] or "") <= soon),
            "paid_month": round(sum(float(p.get("amount") or 0) for r in rows for p in r.get("payments") or []
                                    if (p.get("date") or "")[:7] == month), 2),
        },
        "last_import": last,
    }


@router.post("/import")
async def import_file(request: Request, file: UploadFile = File(...), user: dict = Depends(require_admin)):
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(400, "Fișierul este prea mare (maxim 15 MB)")
    try:
        items, errors = parse(data, file.filename or "")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Nu am putut citi fișierul. Încarcă raportul „Documente furnizor” exportat din SmartBill, nemodificat.")
    db = get_db()
    existing = {d["key"] async for d in db.supplier_invoices.find({}, {"_id": 0, "key": 1})}
    import_id, now = new_id(), now_iso()
    added, skipped, docs = [], 0, []
    for it in items:
        if it["key"] in existing:      # există deja (din alt import sau de două ori în același fișier) → se ignoră
            skipped += 1
            continue
        existing.add(it["key"])
        docs.append({**it, "id": new_id(), "paid": False, "paid_amount": 0.0, "payments": [], "paid_at": None,
                     "import_id": import_id, "created_at": now})
        added.append(it["document"])
    if docs:
        await db.supplier_invoices.insert_many([dict(d) for d in docs])
    rec = {"id": import_id, "filename": (file.filename or "")[:200], "rows": len(items), "added": len(docs), "skipped": skipped,
           "errors": errors[:50], "value": round(sum(d["total"] for d in docs), 2), "by": user.get("name") or user.get("email"),
           "created_at": now}
    await db.supplier_invoice_imports.insert_one(dict(rec))
    await audit.log(resource_type="supplier_invoices", resource_id=import_id, action="imported", actor=user,
                    details={"filename": rec["filename"], "added": rec["added"], "skipped": skipped}, ip=audit.client_ip(request))
    return rec


class PayIn(BaseModel):
    ids: list[str]
    amount: float | None = None    # doar pentru o singură factură: plată parțială
    date: str | None = None


@router.post("/pay")
async def pay(body: PayIn, request: Request, user: dict = Depends(require_admin)):
    db = get_db()
    ids = [str(i) for i in body.ids][:500]
    if not ids:
        raise HTTPException(400, "Alege cel puțin o factură")
    if body.amount is not None and len(ids) != 1:
        raise HTTPException(400, "Plata parțială se face pe o singură factură")
    pay_date = _date(body.date) or _today()
    n = 0
    async for d in db.supplier_invoices.find({"id": {"$in": ids}}, {"_id": 0}):
        if d.get("paid"):
            continue
        total, already = float(d.get("total") or 0), float(d.get("paid_amount") or 0)
        rest = round(total - already, 2)
        amount = rest if body.amount is None else round(float(body.amount), 2)
        if body.amount is not None and (amount <= 0 or amount > rest + 0.005):
            raise HTTPException(400, f"Suma trebuie să fie între 0,01 și {rest:.2f} (restul de plată)")
        new_paid = round(already + amount, 2)
        done = abs(total - new_paid) < 0.01
        await db.supplier_invoices.update_one({"id": d["id"]}, {
            "$set": {"paid_amount": new_paid, "paid": done, "paid_at": pay_date if done else None},
            "$push": {"payments": {"amount": amount, "date": pay_date, "by": user.get("name") or user.get("email"), "at": now_iso()}}})
        await audit.log(resource_type="supplier_invoices", resource_id=d["id"], action="paid" if done else "paid_partial", actor=user,
                        details={"document": d["document"], "supplier": d["supplier"], "amount": amount, "date": pay_date},
                        ip=audit.client_ip(request))
        n += 1
    return {"updated": n}


@router.post("/{iid}/unpay")
async def unpay(iid: str, request: Request, user: dict = Depends(require_admin)):
    db = get_db()
    d = await db.supplier_invoices.find_one({"id": iid}, {"_id": 0})
    if not d:
        raise HTTPException(404, "Factura nu există")
    await db.supplier_invoices.update_one({"id": iid}, {"$set": {"paid": False, "paid_amount": 0.0, "payments": [], "paid_at": None}})
    await audit.log(resource_type="supplier_invoices", resource_id=iid, action="unpaid", actor=user,
                    details={"document": d["document"], "supplier": d["supplier"]}, ip=audit.client_ip(request))
    return {"ok": True}


@router.delete("/{iid}")
async def delete(iid: str, request: Request, user: dict = Depends(require_admin)):
    db = get_db()
    d = await db.supplier_invoices.find_one({"id": iid}, {"_id": 0})
    if not d:
        raise HTTPException(404, "Factura nu există")
    # rămâne în bază ca „ascunsă”, ca să nu fie adusă înapoi de următorul import
    await db.supplier_invoices.update_one({"id": iid}, {"$set": {"deleted": True}})
    await audit.log(resource_type="supplier_invoices", resource_id=iid, action="deleted", actor=user,
                    details={"document": d["document"], "supplier": d["supplier"], "total": d.get("total")}, ip=audit.client_ip(request))
    return {"ok": True}
