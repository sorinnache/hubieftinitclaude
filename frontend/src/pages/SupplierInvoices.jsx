import { useEffect, useMemo, useRef, useState } from "react";
import { Upload, Check, Undo2, Trash2, ReceiptText, X, Search } from "lucide-react";
import { api } from "../lib/api";
import { Button, Card, Empty, Field, Input, Modal, PageLoader, cx, useToast } from "../components/ui";

const lei = (v) => Number(v || 0).toLocaleString("ro-RO", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const dmy = (s) => (s ? s.split("-").reverse().join(".") : "—");
const TABS = [
  { key: "open", label: "De plată" },
  { key: "overdue", label: "Restante" },
  { key: "paid", label: "Plătite" },
  { key: "all", label: "Toate" },
];

function Due({ r }) {
  if (r.state === "paid") return <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">Plătită {dmy(r.paid_at)}</span>;
  const d = r.days;
  if (d < 0) return <span className="rounded-full bg-red-50 px-2 py-0.5 text-[11px] font-semibold text-red-700">Depășită cu {-d} {d === -1 ? "zi" : "zile"}</span>;
  if (d === 0) return <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700">Scadentă azi</span>;
  if (d <= 7) return <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700">În {d} {d === 1 ? "zi" : "zile"}</span>;
  return <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">În {d} zile</span>;
}

function Stat({ label, value, sub, tone }) {
  return (
    <Card className="p-4">
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className={cx("mt-1 text-2xl font-bold tabular-nums tracking-tight", tone === "red" && "text-red-600", tone === "amber" && "text-amber-600", tone === "green" && "text-emerald-600")}>{lei(value)} <span className="text-sm font-semibold text-slate-400">lei</span></div>
      <div className="mt-0.5 text-xs text-slate-500">{sub}</div>
    </Card>
  );
}

function PayModal({ rows, today, onClose, onDone }) {
  const toast = useToast();
  const one = rows.length === 1 ? rows[0] : null;
  const [date, setDate] = useState(today);
  const [amount, setAmount] = useState(one ? String(one.rest) : "");
  const [busy, setBusy] = useState(false);
  const sum = rows.reduce((a, r) => a + r.rest, 0);
  const submit = async () => {
    setBusy(true);
    try {
      const body = { ids: rows.map((r) => r.id), date };
      const a = Number(String(amount).replace(",", "."));
      if (one && Math.abs(a - one.rest) > 0.005) body.amount = a;
      await api("/supplier-invoices/pay", { method: "POST", body });
      toast.success(one ? "Plata a fost înregistrată" : `${rows.length} facturi marcate ca plătite`);
      onDone();
    } catch (e) { toast.error(e.message); }
    setBusy(false);
  };
  return (
    <Modal open onClose={onClose} title={one ? `Plată · ${one.document}` : `Marchează ${rows.length} facturi ca plătite`}
      footer={<><Button variant="outline" onClick={onClose}>Renunță</Button><Button onClick={submit} loading={busy}><Check className="h-4 w-4" /> Confirmă plata</Button></>}>
      <div className="space-y-4 text-sm">
        {one ? (
          <div className="rounded-lg bg-slate-50 p-3">
            <div className="font-semibold">{one.supplier}</div>
            <div className="mt-0.5 text-slate-500">Total {lei(one.total)} {one.currency}{one.paid_amount ? ` · plătit deja ${lei(one.paid_amount)}` : ""} · rest {lei(one.rest)}</div>
          </div>
        ) : (
          <div className="rounded-lg bg-slate-50 p-3">Se marchează integral ca plătite <b>{rows.length}</b> facturi, în total <b>{lei(sum)} lei</b>.</div>
        )}
        <div className="grid grid-cols-2 gap-3">
          <Field label="Data plății"><Input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>
          {one && <Field label="Suma plătită" hint="Lasă restul întreg sau scrie o sumă mai mică pentru plată parțială."><Input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>}
        </div>
      </div>
    </Modal>
  );
}

export default function SupplierInvoices() {
  const toast = useToast();
  const fileRef = useRef(null);
  const [d, setD] = useState(null);
  const [tab, setTab] = useState("open");
  const [q, setQ] = useState("");
  const [sup, setSup] = useState(null);
  const [sel, setSel] = useState(() => new Set());
  const [payRows, setPayRows] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  const load = () => api("/supplier-invoices").then(setD).catch((e) => toast.error(e.message));
  useEffect(() => { load(); }, []); // eslint-disable-line

  const upload = async (file) => {
    setBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      setResult(await api("/supplier-invoices/import", { method: "POST", form }));
      await load();
    } catch (e) { toast.error(e.message); }
    setBusy(false);
    if (fileRef.current) fileRef.current.value = "";
  };

  const rows = useMemo(() => {
    if (!d) return [];
    const s = q.trim().toLowerCase();
    let r = d.invoices.filter((x) => (tab === "all" ? true : tab === "paid" ? x.state === "paid" : tab === "overdue" ? x.state === "overdue" : x.state !== "paid"));
    if (sup) r = r.filter((x) => x.supplier_key === sup);
    if (s) r = r.filter((x) => `${x.document} ${x.supplier} ${x.cif}`.toLowerCase().includes(s));
    if (tab === "paid") r = [...r].sort((a, b) => (b.paid_at || "").localeCompare(a.paid_at || ""));
    if (tab === "all") r = [...r].sort((a, b) => b.doc_date.localeCompare(a.doc_date));
    return r;
  }, [d, tab, q, sup]);

  if (!d) return <PageLoader />;
  const S = d.summary;
  const payable = rows.filter((r) => r.state !== "paid");
  const chosen = payable.filter((r) => sel.has(r.id));
  const allOn = payable.length > 0 && chosen.length === payable.length;
  const toggle = (id) => setSel((p) => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const done = () => { setPayRows(null); setSel(new Set()); load(); };
  const unpay = async (r) => {
    if (!window.confirm(`Anulezi plata pentru ${r.document}? Factura revine la „De plată”.`)) return;
    try { await api(`/supplier-invoices/${r.id}/unpay`, { method: "POST" }); load(); } catch (e) { toast.error(e.message); }
  };
  const remove = async (r) => {
    if (!window.confirm(`Ștergi ${r.document} (${r.supplier}) din listă? Nu va mai fi adusă înapoi nici la importurile următoare.`)) return;
    try { await api(`/supplier-invoices/${r.id}`, { method: "DELETE" }); load(); } catch (e) { toast.error(e.message); }
  };
  const supName = sup && (d.suppliers.find((x) => x.key === sup)?.supplier || d.invoices.find((x) => x.supplier_key === sup)?.supplier);

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[11px] font-semibold uppercase tracking-widest text-slate-400">Modul · Facturi furnizori</div>
          <h1 className="mt-1 text-2xl font-bold tracking-tight sm:text-3xl">Facturi furnizori</h1>
          <div className="mt-1 text-sm text-slate-500">
            Importate din raportul SmartBill „Documente furnizor”. Facturile care există deja (aceeași serie și număr) sunt ignorate la import.
            {d.last_import && <> Ultimul import: {new Date(d.last_import.created_at).toLocaleString("ro-RO", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}.</>}
          </div>
        </div>
        <div>
          <input ref={fileRef} type="file" accept=".xls,.xlsx" className="hidden" onChange={(e) => e.target.files[0] && upload(e.target.files[0])} />
          <Button onClick={() => fileRef.current?.click()} loading={busy}><Upload className="h-4 w-4" /> Încarcă fișier SmartBill</Button>
        </div>
      </div>

      {result && (
        <Card className="mb-4 border-l-4 border-emerald-500 p-4">
          <div className="flex items-start justify-between gap-3">
            <div className="text-sm">
              <div className="font-semibold">Import terminat: {result.added} facturi noi adăugate ({lei(result.value)} lei), {result.skipped} ignorate pentru că existau deja.</div>
              <div className="mt-0.5 text-slate-500">{result.filename} · {result.rows} rânduri citite</div>
              {result.errors?.length > 0 && <ul className="mt-2 list-disc pl-5 text-red-600">{result.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
            </div>
            <button onClick={() => setResult(null)} className="rounded p-1 text-slate-400 hover:bg-slate-100" aria-label="Închide"><X className="h-4 w-4" /></button>
          </div>
        </Card>
      )}

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Total de plată" value={S.open} sub={`${S.open_count} facturi neplătite`} />
        <Stat label="Restante (scadență depășită)" value={S.overdue} sub={`${S.overdue_count} facturi`} tone={S.overdue_count ? "red" : undefined} />
        <Stat label="Scadente în următoarele 7 zile" value={S.soon} sub={`${S.soon_count} facturi`} tone={S.soon_count ? "amber" : undefined} />
        <Stat label="Plătit luna aceasta" value={S.paid_month} sub="după data plății" tone="green" />
      </div>

      <div className="grid grid-cols-1 gap-4 2xl:grid-cols-[1fr_320px]">
        <Card className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 p-3">
            <div className="flex rounded-lg bg-slate-100 p-0.5">
              {TABS.map((t) => (
                <button key={t.key} onClick={() => { setTab(t.key); setSel(new Set()); }}
                  className={cx("rounded-md px-3 py-1.5 text-sm font-medium", tab === t.key ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-700")}>
                  {t.label}{t.key === "overdue" && S.overdue_count > 0 && <span className="ml-1.5 rounded-full bg-red-500 px-1.5 text-[10px] font-bold text-white">{S.overdue_count}</span>}
                </button>
              ))}
            </div>
            <div className="relative min-w-[180px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" />
              <Input className="w-full pl-9" placeholder="Caută după document, furnizor sau CIF" value={q} onChange={(e) => setQ(e.target.value)} />
            </div>
            {sup && <button onClick={() => setSup(null)} className="inline-flex items-center gap-1 rounded-full bg-brand/10 px-3 py-1.5 text-xs font-semibold text-brand">{supName} <X className="h-3.5 w-3.5" /></button>}
            {chosen.length > 0 && <Button size="sm" onClick={() => setPayRows(chosen)}><Check className="h-4 w-4" /> Marchează plătite ({chosen.length}) · {lei(chosen.reduce((a, r) => a + r.rest, 0))} lei</Button>}
          </div>
          {rows.length === 0 ? (
            <Empty icon={ReceiptText} title={d.invoices.length ? "Nicio factură aici" : "Nu ai importat încă nicio factură"}>
              {d.invoices.length ? "Schimbă filtrul sau căutarea." : "În SmartBill deschide Rapoarte → Documente furnizor, exportă în Excel și încarcă fișierul cu butonul de sus."}
            </Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-100 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                    <th className="w-9 py-2.5 pl-4"><input type="checkbox" className="accent-brand" checked={allOn} disabled={!payable.length} onChange={() => setSel(allOn ? new Set() : new Set(payable.map((r) => r.id)))} aria-label="Selectează tot" /></th>
                    <th className="px-3 py-2.5">Document</th>
                    <th className="px-3 py-2.5">Furnizor</th>
                    <th className="px-3 py-2.5">Data</th>
                    <th className="px-3 py-2.5">Scadență</th>
                    <th className="px-3 py-2.5 text-right">Total</th>
                    <th className="px-3 py-2.5 text-right">Rest de plată</th>
                    <th className="px-3 py-2.5 pr-4"></th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className={cx("border-b border-slate-50 last:border-0", r.state === "overdue" && "bg-red-50/40")}>
                      <td className="py-2.5 pl-4">{r.state !== "paid" && <input type="checkbox" className="accent-brand" checked={sel.has(r.id)} onChange={() => toggle(r.id)} aria-label={`Selectează ${r.document}`} />}</td>
                      <td className="px-3 py-2.5 font-medium">{r.document}</td>
                      <td className="px-3 py-2.5">
                        <button onClick={() => setSup(r.supplier_key)} className="text-left hover:text-brand hover:underline">{r.supplier}</button>
                        <div className="text-[11px] text-slate-400">{r.cif}</div>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-slate-600">{dmy(r.doc_date)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5"><div className="text-slate-600">{dmy(r.due_date)}</div><Due r={r} /></td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums">{lei(r.total)}{r.currency !== "RON" && <span className="ml-1 text-[11px] text-slate-400">{r.currency}</span>}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular-nums">
                        {r.state === "paid" ? <span className="font-normal text-slate-400">—</span> : lei(r.rest)}
                        {r.state !== "paid" && r.paid_amount > 0 && <div className="text-[11px] font-normal text-slate-400">plătit {lei(r.paid_amount)}</div>}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 pr-4 text-right">
                        {r.state === "paid"
                          ? <button onClick={() => unpay(r)} title="Anulează plata" className="rounded p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"><Undo2 className="h-4 w-4" /></button>
                          : <Button size="sm" variant="outline" onClick={() => setPayRows([r])}><Check className="h-3.5 w-3.5" /> Plătită</Button>}
                        <button onClick={() => remove(r)} title="Șterge din listă" className="ml-1 rounded p-1.5 text-slate-300 hover:bg-red-50 hover:text-red-600"><Trash2 className="h-4 w-4" /></button>
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t border-slate-200 bg-slate-50 text-sm font-semibold">
                    <td colSpan={5} className="px-4 py-2.5">{rows.length} documente</td>
                    <td className="px-3 py-2.5 text-right tabular-nums">{lei(rows.reduce((a, r) => a + r.total, 0))}</td>
                    <td className="px-3 py-2.5 text-right tabular-nums">{lei(rows.reduce((a, r) => a + r.rest, 0))}</td>
                    <td></td>
                  </tr>
                </tfoot>
              </table>
            </div>
          )}
        </Card>

        <Card title="De plată pe furnizori" className="self-start">
          {d.suppliers.length === 0 ? <div className="p-5 text-sm text-slate-500">Nicio factură neplătită.</div> : (
            <div className="divide-y divide-slate-50">
              {d.suppliers.map((s) => (
                <button key={s.key} onClick={() => { setSup(sup === s.key ? null : s.key); if (tab === "paid") setTab("open"); }}
                  className={cx("flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-sm hover:bg-slate-50", sup === s.key && "bg-brand/5")}>
                  <div className="min-w-0">
                    <div className="truncate font-medium">{s.supplier}</div>
                    <div className="text-[11px] text-slate-400">{s.count} {s.count === 1 ? "factură" : "facturi"}{s.overdue > 0 && <span className="text-red-600"> · restant {lei(s.overdue)}</span>}</div>
                  </div>
                  <div className="shrink-0 font-semibold tabular-nums">{lei(s.rest)}</div>
                </button>
              ))}
            </div>
          )}
        </Card>
      </div>

      {payRows && <PayModal rows={payRows} today={d.today} onClose={() => setPayRows(null)} onDone={done} />}
    </div>
  );
}
