import { useEffect, useMemo, useRef, useState } from "react";
import { Search, AlertTriangle, TrendingUp, TrendingDown, Package, Download, Megaphone, Truck, Wallet, PackageCheck, Upload, Trash2, CheckCircle2 } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Button, Card, Input, Modal, PageLoader, Select, Spinner, cx, useToast } from "../components/ui";

const LUNI = ["Ianuarie", "Februarie", "Martie", "Aprilie", "Mai", "Iunie", "Iulie", "August", "Septembrie", "Octombrie", "Noiembrie", "Decembrie"];
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const lei = (v, dec = 0) => `${Number(v || 0).toLocaleString("ro-RO", { minimumFractionDigits: dec, maximumFractionDigits: dec })} lei`;
const n0 = (v) => Number(v || 0).toLocaleString("ro-RO", { maximumFractionDigits: 0 });
const pct = (v) => (v === null || v === undefined ? "—" : `${Number(v).toLocaleString("ro-RO", { maximumFractionDigits: 1 })}%`);
const monthName = (p) => { const [y, m] = p.split("-"); return `${LUNI[Number(m) - 1]} ${y}`; };

function presets() {
  const t = new Date();
  const first = new Date(t.getFullYear(), t.getMonth(), 1);
  const prevFirst = new Date(t.getFullYear(), t.getMonth() - 1, 1);
  const prevLast = new Date(t.getFullYear(), t.getMonth(), 0);
  const back = (n) => { const d = new Date(t); d.setDate(d.getDate() - n + 1); return d; };
  return [
    { k: "prev", label: `${LUNI[prevFirst.getMonth()]}`, from: iso(prevFirst), to: iso(prevLast) },
    { k: "cur", label: `${LUNI[t.getMonth()]} (luna curentă)`, from: iso(first), to: iso(t) },
    { k: "30", label: "Ultimele 30 de zile", from: iso(back(30)), to: iso(t) },
    { k: "90", label: "Ultimele 90 de zile", from: iso(back(90)), to: iso(t) },
  ];
}

const COSTS = [
  { k: "cogs", label: "Cost produse", tone: "bg-slate-500" },
  { k: "ads", label: "Reclame", tone: "bg-violet-500" },
  { k: "ship", label: "Curier (dus)", tone: "bg-sky-500" },
  { k: "ret", label: "Curier retur (refuzuri)", tone: "bg-orange-500" },
  { k: "packing", label: "Coletare", tone: "bg-teal-500" },
  { k: "commission", label: "Comision marketplace", tone: "bg-pink-500" },
];

function Breakdown({ x, big }) {
  const rev = x.revenue || 0;
  const w = (v) => `${Math.max(0, Math.min(100, rev > 0 ? (v / rev) * 100 : 0))}%`;
  const rows = COSTS.filter((c) => x[c.k] > 0.005);
  return (
    <div className="space-y-2 text-sm">
      <div className="flex items-center gap-3">
        <div className="w-44 shrink-0 font-medium">Venit (fără TVA)</div>
        <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-emerald-500" style={{ width: rev > 0 ? "100%" : 0 }} /></div>
        <div className="w-28 shrink-0 text-right font-semibold tabular">{lei(rev)}</div>
        <div className="w-14 shrink-0 text-right text-xs text-slate-400 tabular">100%</div>
      </div>
      {rows.map((c) => (
        <div key={c.k} className="flex items-center gap-3">
          <div className="w-44 shrink-0 text-slate-600">− {c.label}</div>
          <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100"><div className={cx("h-full rounded-full", c.tone)} style={{ width: w(x[c.k]) }} /></div>
          <div className="w-28 shrink-0 text-right tabular text-slate-700">{lei(x[c.k])}</div>
          <div className="w-14 shrink-0 text-right text-xs text-slate-400 tabular">{rev > 0 ? pct((x[c.k] / rev) * 100) : "—"}</div>
        </div>
      ))}
      <div className="flex items-center gap-3 border-t border-slate-200 pt-2">
        <div className={cx("w-44 shrink-0 font-bold", big && "text-base")}>= Profit</div>
        <div className="flex-1" />
        <div className={cx("w-28 shrink-0 text-right font-bold tabular", big && "text-base", x.profit < 0 ? "text-red-600" : "text-emerald-600")}>{lei(x.profit)}</div>
        <div className="w-14 shrink-0 text-right text-xs font-semibold tabular text-slate-500">{pct(x.margin)}</div>
      </div>
    </div>
  );
}

function Kpi({ icon: Icon, label, value, sub, tone }) {
  return (
    <Card className="p-4">
      <div className="flex items-center gap-2 text-xs font-medium text-slate-500"><Icon className="h-4 w-4" />{label}</div>
      <div className={cx("mt-1 text-2xl font-bold tabular tracking-tight", tone === "red" && "text-red-600", tone === "green" && "text-emerald-600")}>{value}</div>
      <div className="mt-0.5 text-xs text-slate-500">{sub}</div>
    </Card>
  );
}

function verdict(r) {
  if (r.orders === 0) return "";
  const per = Math.abs(r.profit_per_order).toLocaleString("ro-RO", { maximumFractionDigits: 0 });
  if (r.profit < 0) {
    let t = `Produsul pierde bani: în medie ${per} lei la fiecare comandă plasată.`;
    if (r.be_ads !== null && r.be_ads > 0) t += ` Ar fi pe zero dacă reclama ar costa cel mult ${lei(r.be_ads)} pe comandă (acum costă ${lei(r.ads_per_order)}).`;
    else if (r.be_ads !== null) t += " Pierde chiar și fără costul reclamei: prețul nu acoperă produsul, curierul și refuzurile.";
    if (r.be_rate !== null && r.be_rate <= 100 && r.rate !== null) t += ` Sau dacă rata de livrare ar fi cel puțin ${pct(r.be_rate)} (acum e ${pct(r.rate)}).`;
    return t;
  }
  let t = `Produsul aduce în medie ${per} lei profit la fiecare comandă plasată.`;
  if (r.be_ads !== null) t += ` Rămâne pe plus cât timp reclama costă sub ${lei(r.be_ads)} pe comandă (acum costă ${lei(r.ads_per_order)}).`;
  if (r.be_rate !== null && r.rate !== null) t += ` Rata de livrare minimă ca să nu piardă: ${pct(r.be_rate)} (acum ${pct(r.rate)}).`;
  return t;
}

const sgn = (v, dec = 2) => `${v > 0.004 ? "+" : v < -0.004 ? "−" : ""}${Math.abs(Number(v || 0)).toLocaleString("ro-RO", { minimumFractionDigits: dec, maximumFractionDigits: dec })} lei`;
const tone = (v) => (v < -0.004 ? "text-red-600" : v > 0.004 ? "text-emerald-600" : "text-slate-500");

// „Socoteala”: câte comenzi din fiecare fel × cât aduce sau costă una = profitul perioadei
function Tally({ x, generalRate, total }) {
  const g = x.groups;
  const rows = [
    { k: "delivered", label: "Comenzi livrate", note: "ai încasat banii; scazi costul produsului, curierul, coletarea și reclama" },
    { k: "returned", label: "Comenzi refuzate", note: "nu ai încasat nimic; produsul s-a întors în stoc, dar ai plătit curierul, coletarea și reclama" },
    { k: "cancelled", label: "Comenzi anulate înainte de expediere", note: "ai plătit doar reclama care a adus comanda" },
    { k: "unshipped", label: "Comenzi neexpediate (neconfirmate)", note: "nu au plecat din depozit; ai plătit doar reclama care a adus comanda" },
    { k: "stale", label: "Expediate de mult, fără rezultat de la curier", note: "socotite ca neîncasate: curier, coletare și reclamă plătite" },
    { k: "pending", label: "Comenzi în curs (estimare)", note: `pe drum la curier sau plasate în ultimele zile; din ${n0(g.pending.n)} se vor livra probabil ${n0(x.exp_delivered)}` },
  ].filter((r) => g[r.k].n > 0);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-400">
            <th className="py-2 pr-3">Ce s-a întâmplat cu comenzile</th><th className="px-3 py-2 text-right">Comenzi</th><th className="whitespace-nowrap px-3 py-2 text-right">În medie, una</th><th className="py-2 pl-3 text-right">Total</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((r) => (
            <tr key={r.k}>
              <td className="py-2.5 pr-3"><div className="font-medium text-slate-900">{r.label}</div><div className="text-xs text-slate-500">{r.note}</div></td>
              <td className="whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular">{n0(g[r.k].n)}</td>
              <td className={cx("whitespace-nowrap px-3 py-2.5 text-right tabular", tone(g[r.k].profit))}>{sgn(g[r.k].profit / g[r.k].n)}</td>
              <td className={cx("whitespace-nowrap py-2.5 pl-3 text-right font-semibold tabular", tone(g[r.k].profit))}>{sgn(g[r.k].profit, 0)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr className="border-t-2 border-slate-300">
            <td className="py-3 pr-3 text-base font-bold">{total ? "Profit din toate produsele" : "Profit din produs"}</td>
            <td className="px-3 py-3 text-right font-semibold tabular">{n0(x.orders)}</td>
            <td className={cx("whitespace-nowrap px-3 py-3 text-right font-semibold tabular", tone(x.profit))}>{sgn(x.profit_per_order)}</td>
            <td className={cx("whitespace-nowrap py-3 pl-3 text-right text-base font-bold tabular", tone(x.profit))}>{sgn(x.profit, 0)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

function Ladder({ title, sub, lines, result, resultLabel }) {
  return (
    <div className="rounded-xl ring-1 ring-slate-200">
      <div className="border-b border-slate-100 px-4 py-3"><div className="font-semibold">{title}</div>{sub && <div className="text-xs text-slate-500">{sub}</div>}</div>
      <div className="px-4 py-2 text-sm">
        {lines.filter(Boolean).map((l, i) => l.rule
          ? <div key={i} className={cx("flex items-baseline justify-between gap-3 border-t border-slate-200 py-1.5 font-semibold", l.soft && "text-slate-700")}><span>{l.label}</span><span className="tabular">{l.value}</span></div>
          : <div key={i} className="flex items-baseline justify-between gap-3 py-1"><span className={cx("text-slate-600", l.indent && "pl-3")}>{l.label}{l.hint && <span className="ml-1 text-xs text-slate-400">{l.hint}</span>}</span><span className={cx("tabular", l.minus ? "text-slate-800" : "text-slate-800")}>{l.value}</span></div>)}
      </div>
      <div className={cx("flex items-baseline justify-between gap-3 rounded-b-xl px-4 py-3 font-bold", result < -0.004 ? "bg-red-50 text-red-700" : "bg-emerald-50 text-emerald-700")}><span>{resultLabel}</span><span className="tabular">{sgn(result)}</span></div>
    </div>
  );
}

function zeroHint(r) {
  const parts = [];
  if (r.be_ads !== null) {
    if (r.be_ads <= 0) return "Pierde chiar și fără reclamă: prețul nu acoperă produsul, curierul și refuzurile. Are nevoie de preț mai mare sau de vândut în set.";
    parts.push(`reclama costă sub ${lei(r.be_ads)} pe comandă (acum ${lei(r.ads_per_order)})`);
  }
  if (r.be_rate !== null && r.be_rate <= 100 && r.rate !== null) parts.push(`rata de livrare e peste ${pct(r.be_rate)} (acum ${pct(r.rate)})`);
  if (!parts.length) return "";
  return `${r.profit < 0 ? "Ar ieși pe zero dacă" : "Rămâne pe plus cât timp"} ${parts.join(" sau ")}.`;
}

function Detail({ r, onClose, generalRate }) {
  const d = r.groups.delivered, f = r.groups.returned;
  const a = (v, n) => (n ? v / n : 0);
  const m = (v) => `−${lei(v, 2)}`;
  const loss = r.profit < 0;
  const gross = d.gross_product + d.gross_shipping + d.gross_extras;
  const courier = r.ship + r.ret + r.packing;
  const costs = [
    { label: "Costul produselor livrate", v: r.cogs },
    { label: "Curier și coletare", hint: "la toate coletele trimise, și cele refuzate", v: courier },
    { label: "Reclame", hint: r.ads_direct > 0 ? `la toate comenzile plasate, și cele neexpediate · ` + `${lei(r.ads_direct)} cheltuială reală pe produs (din import)${r.ads - r.ads_direct > 0.5 ? ` + ${lei(r.ads - r.ads_direct)} partea lui din reclamele generale` : ""}` : "media pe site, la toate comenzile plasate (și cele neexpediate) — nu costul real al produsului", v: r.ads },
    { label: "Comision marketplace", v: r.commission },
  ].filter((c) => c.v > 0.5);
  const top = costs.reduce((x, c) => (c.v > (x?.v || 0) ? c : x), null);
  return (
    <Modal open onClose={onClose} title={r.title} wide>
      <div className="space-y-5 text-sm">
        {/* verdictul, dintr-o privire */}
        <div className={cx("rounded-2xl px-5 py-5 text-center", loss ? "bg-red-50" : "bg-emerald-50")}>
          <div className={cx("inline-block rounded-full px-3 py-1 text-xs font-bold uppercase tracking-wider text-white", loss ? "bg-red-600" : "bg-emerald-600")}>{loss ? "Pe pierdere" : "Profitabil"}</div>
          <div className={cx("mt-2 text-4xl font-black tabular tracking-tight sm:text-5xl", loss ? "text-red-600" : "text-emerald-600")}>{sgn(r.profit, 0)}</div>
          <div className="mt-1 text-slate-600">{loss ? "pierdere" : "profit"} în perioada aleasă · <b>{sgn(r.profit_per_order)}</b> la fiecare comandă plasată</div>
        </div>

        <div className="grid grid-cols-3 gap-2 text-center sm:grid-cols-5">
          {[["Comenzi plasate", r.orders], ["Neexpediate", r.unshipped + r.cancelled], ["Livrate", r.delivered], ["Refuzate", r.returned + r.lost], ["Rată de livrare", pct(r.rate)]].map(([l, v]) => (
            <div key={l} className="rounded-xl bg-slate-50 px-2 py-2.5"><div className="text-xl font-bold tabular">{typeof v === "number" ? n0(v) : v}</div><div className="text-xs text-slate-500">{l}</div></div>
          ))}
        </div>

        {/* banii: ce a intrat, ce a ieșit, ce a rămas */}
        <div className="rounded-2xl ring-1 ring-slate-200">
          <div className="flex items-baseline justify-between gap-3 px-5 py-3">
            <div><div className="font-semibold">Ai încasat de la clienți</div><div className="text-xs text-slate-500">fără TVA, cu tot cu taxa de livrare plătită de client</div></div>
            <div className="text-lg font-bold tabular">{lei(r.revenue)}</div>
          </div>
          {costs.map((c) => (
            <div key={c.label} className="flex items-baseline justify-between gap-3 border-t border-slate-100 px-5 py-2.5">
              <div className="text-slate-700">− {c.label}{c === top && costs.length > 1 && <span className="ml-2 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">cel mai mare cost</span>}{c.hint && <div className="text-xs text-slate-400">{c.hint}</div>}</div>
              <div className="tabular text-slate-800">{lei(c.v)}</div>
            </div>
          ))}
          <div className={cx("flex items-baseline justify-between gap-3 rounded-b-2xl px-5 py-3 text-base font-bold", loss ? "bg-red-50 text-red-700" : "bg-emerald-50 text-emerald-700")}>
            <div>= {loss ? "Pierdere" : "Profit"}</div><div className="tabular">{sgn(r.profit, 0)}</div>
          </div>
        </div>

        {/* de ce */}
        <div className="grid grid-cols-2 gap-3">
          <div className="rounded-xl bg-slate-50 px-4 py-3">
            <div className="text-xs text-slate-500">La o comandă livrată</div>
            <div className={cx("text-xl font-bold tabular", tone(a(d.profit, d.n)))}>{d.n ? sgn(a(d.profit, d.n)) : "—"}</div>
          </div>
          <div className="rounded-xl bg-slate-50 px-4 py-3">
            <div className="text-xs text-slate-500">La o comandă refuzată</div>
            <div className={cx("text-xl font-bold tabular", tone(a(f.profit, f.n)))}>{f.n ? sgn(a(f.profit, f.n)) : "—"}</div>
          </div>
        </div>
        {zeroHint(r) && <div className="text-slate-700">{zeroHint(r)}</div>}
        {r.unshipped + r.cancelled > 0 && <div className="text-xs text-slate-500">{n0(r.unshipped + r.cancelled)} comenzi nu au plecat din depozit ({n0(r.unshipped)} neconfirmate, {n0(r.cancelled)} anulate). Pentru ele ai plătit doar reclama; rata de livrare se calculează din comenzile expediate.</div>}
        {r.in_progress > 0 && <div className="text-xs text-slate-500">{n0(r.in_progress)} comenzi sunt în curs (pe drum sau plasate în ultimele zile); pentru ele am estimat rezultatul ({sgn(r.est_profit, 0)} din total e estimare).</div>}
        {r.missing_cost_units > 0 && <div className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{r.missing_cost_units} bucăți nu au cost de achiziție în Stocuri, deci profitul real e mai mic decât cel de aici.</div>}

        {/* pentru cine vrea să verifice calculul */}
        <details className="rounded-xl ring-1 ring-slate-200">
          <summary className="cursor-pointer select-none px-4 py-3 font-medium text-slate-700">Vezi calculul în detaliu</summary>
          <div className="space-y-5 border-t border-slate-100 px-4 py-4">
            <Tally x={r} generalRate={generalRate} />
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {d.n > 0 && (
                <Ladder title="O comandă livrată" sub={`media celor ${n0(d.n)} comenzi livrate`} result={a(d.profit, d.n)} resultLabel="Rămâne la o comandă livrată"
                  lines={[
                    { label: "Clientul plătește pentru produs", value: lei(a(d.gross_product, d.n), 2) },
                    Math.abs(d.gross_shipping) > 0.5 && { label: d.gross_shipping >= 0 ? "+ taxa de livrare plătită de client" : "− reduceri", value: lei(a(d.gross_shipping, d.n), 2) },
                    d.gross_extras > 0.5 && { label: "+ alte taxe", hint: "livrare prioritară, garanție", value: lei(a(d.gross_extras, d.n), 2) },
                    { rule: true, soft: true, label: "Încasezi (cu TVA)", value: lei(a(gross, d.n), 2) },
                    d.vat > 0.5 && { label: "− TVA, merge la stat", value: m(a(d.vat, d.n)) },
                    { rule: true, label: "Venit fără TVA", value: lei(a(d.revenue, d.n), 2) },
                    { label: "− costul produsului", hint: "fără TVA", value: m(a(d.cogs, d.n)) },
                    { label: "− curierul plătit de tine", value: m(a(d.ship, d.n)) },
                    d.packing > 0.5 && { label: "− coletarea", value: m(a(d.packing, d.n)) },
                    { label: "− reclama", value: m(a(d.ads, d.n)) },
                    d.commission > 0.5 && { label: "− comisionul marketplace", value: m(a(d.commission, d.n)) },
                  ]} />
              )}
              {f.n > 0 && (
                <Ladder title="O comandă refuzată" sub={`media celor ${n0(f.n)} comenzi refuzate`} result={a(f.profit, f.n)} resultLabel="Pierzi la o comandă refuzată"
                  lines={[
                    { label: "Încasezi", value: lei(0, 2) },
                    { label: "Costul produsului", hint: "se întoarce în stoc", value: f.cogs > 0.5 ? m(a(f.cogs, f.n)) : lei(0, 2) },
                    { rule: true, label: "Rămâi cu cheltuielile:", value: "" },
                    { label: "− curierul dus", value: m(a(f.ship, f.n)) },
                    { label: "− curierul retur", hint: f.ret < 0.5 ? "nesetat în Analiza livrări" : "", value: m(a(f.ret, f.n)) },
                    f.packing > 0.5 && { label: "− coletarea", value: m(a(f.packing, f.n)) },
                    { label: "− reclama", value: m(a(f.ads, f.n)) },
                  ]} />
              )}
            </div>
            {r.variants.length > 1 && (
              <table className="w-full text-sm">
                <thead><tr className="border-b border-slate-100 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-400"><th className="py-2">Variantă</th><th className="py-2 text-right">Buc. livrate</th><th className="py-2 text-right">Cost / buc.</th><th className="py-2 text-right">Profit</th></tr></thead>
                <tbody className="divide-y divide-slate-50">
                  {r.variants.map((v) => (
                    <tr key={v.variant_id}><td className="py-2">{v.title || "—"}<span className="ml-2 font-mono text-xs text-slate-400">{v.sku}</span></td><td className="py-2 text-right tabular">{n0(v.units_delivered)}</td><td className="py-2 text-right tabular">{v.unit_cost ? lei(v.unit_cost, 2) : <span className="text-amber-600">lipsă</span>}</td><td className={cx("py-2 text-right font-semibold tabular", v.profit < 0 ? "text-red-600" : "text-emerald-600")}>{lei(v.profit)}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
            <div className="text-xs text-slate-500">{r.ads_direct > 0 ? `Reclama: ${lei(r.ads_direct)} cheltuială reală din import, împărțită egal pe comenzile produsului, plus partea lui din reclamele generale. În total ${lei(r.ads_per_order, 2)} pe comandă plasată.` : `Reclama e media lunii pe site (${lei(r.ads_per_order, 2)} pe comandă plasată), nu costul real al reclamei acestui produs.`}</div>
          </div>
        </details>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- import cheltuieli de reclame pe produs
function AdsImport({ onClose, onChanged }) {
  const toast = useToast();
  const fileRef = useRef(null);
  const [o, setO] = useState(null);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(null);
  const load = () => api("/profit-produse/reclame").then(setO).catch((e) => toast.error(e.message));
  useEffect(() => { load(); }, []); // eslint-disable-line
  const upload = async (file) => {
    setBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      setRes(await api("/profit-produse/reclame/import", { method: "POST", form }));
      await load(); onChanged();
    } catch (e) { toast.error(e.message); }
    setBusy(false);
    if (fileRef.current) fileRef.current.value = "";
  };
  const model = async () => {
    try {
      const r = await fetch("/api/profit-produse/reclame/model", { credentials: "include" });
      if (!r.ok) throw new Error("Nu am putut descărca modelul");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await r.blob());
      a.download = "model-cheltuieli-reclame-pe-produs.xlsx";
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { toast.error(e.message); }
  };
  const del = async (g) => {
    if (!window.confirm(`Ștergi cheltuielile importate pentru ${monthName(g.month)} · ${g.site} · ${g.platform_label}? Luna revine la suma trecută de mână în Profit.`)) return;
    try { await api(`/profit-produse/reclame?month=${g.month}&shop=${g.shop}&platform=${g.platform}`, { method: "DELETE" }); await load(); onChanged(); } catch (e) { toast.error(e.message); }
  };
  return (
    <Modal open onClose={onClose} title="Reclame pe produse — import din fișier" wide>
      <div className="space-y-5 text-sm">
        <p className="text-slate-600">Încarcă exportul lunar „cheltuială pe produs” făcut de agenți (fișierul Excel cu foile „Pe produs”, „Pe platformă”, „Nealocat”), câte un fișier pe lună și pe site. Pentru lunile importate, fiecare produs primește costul lui real de reclamă, nu media pe site. Rândul „Nealocat” se împarte pe toate comenzile lunii.</p>
        <div className="flex flex-wrap gap-2">
          <input ref={fileRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={(e) => e.target.files[0] && upload(e.target.files[0])} />
          <Button onClick={() => fileRef.current?.click()} loading={busy}><Upload className="h-4 w-4" /> Încarcă fișier</Button>
          <Button variant="outline" onClick={model} title="Format alternativ, pe zile: un rând pe zi, platformă și produs"><Download className="h-4 w-4" /> Model alternativ (pe zile)</Button>
        </div>

        {res && (
          <div className="rounded-xl bg-emerald-50 p-4 text-emerald-900">
            <div className="flex items-center gap-2 font-semibold"><CheckCircle2 className="h-4 w-4" /> Import terminat: {n0(res.rows)} rânduri, {lei(res.total, 2)} · {res.from} – {res.to}</div>
            <div className="mt-1">Pe produse: <b>{lei(res.on_products, 2)}</b> · reclame generale: <b>{lei(res.general, 2)}</b>{res.unmatched > 0 && <> · produs nerecunoscut: <b>{lei(res.unmatched, 2)}</b></>}{res.replaced > 0 && <> · au fost înlocuite {n0(res.replaced)} rânduri mai vechi</>}</div>
            {res.error_count > 0 && <div className="mt-2 text-red-700"><b>{res.error_count} rânduri sărite:</b><ul className="mt-1 list-disc pl-5">{res.errors.slice(0, 8).map((e, i) => <li key={i}>{e}</li>)}</ul></div>}
          </div>
        )}

        {!o ? <Spinner className="h-5 w-5" /> : o.groups.length === 0 ? (
          <div className="rounded-xl bg-slate-50 p-4 text-slate-600">Nu ai importat încă nimic. Încarcă aici exportul lunar primit de la agenți.</div>
        ) : (
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Ce este importat</div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="border-b border-slate-200 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-400"><th className="py-2 pr-3">Lună · site · platformă</th><th className="px-3 py-2 text-right">Importat</th><th className="px-3 py-2 text-right">Pe produse</th><th className="px-3 py-2 text-right">Generale</th><th className="px-3 py-2 text-right">Trecut în Profit</th><th></th></tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {o.groups.map((g) => {
                    const diff = g.manual ? Math.abs(g.total - g.manual) / g.manual : 0;
                    return (
                      <tr key={g.month + g.shop + g.platform}>
                        <td className="py-2 pr-3"><div className="font-medium">{monthName(g.month)} · {g.platform_label}</div><div className="text-xs text-slate-500">{g.site} · {g.gran === "month" ? "total pe lună" : `${g.first.slice(8)}–${g.last.slice(8)} ale lunii`} · {n0(g.rows)} rânduri</div></td>
                        <td className="whitespace-nowrap px-3 py-2 text-right font-semibold tabular">{lei(g.total)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular">{lei(g.on_products)}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular">{lei(g.general + g.unmatched)}{g.unmatched > 0 && <div className="text-[11px] text-amber-700">{lei(g.unmatched)} nerecunoscut</div>}</td>
                        <td className="whitespace-nowrap px-3 py-2 text-right tabular">{g.manual === null ? "—" : lei(g.manual)}{g.manual > 0 && diff > 0.05 && <div className="text-[11px] text-amber-700">diferă cu {pct(diff * 100)}</div>}</td>
                        <td className="py-2 pl-2 text-right"><button onClick={() => del(g)} title="Șterge acest import" className="rounded p-1.5 text-slate-300 hover:bg-red-50 hover:text-red-600"><Trash2 className="h-4 w-4" /></button></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="mt-2 text-xs text-slate-500">„Trecut în Profit” este suma introdusă de mână în modulul Profit pentru aceeași lună și platformă. În Profit produse, pentru lunile importate se folosește importul; modulul Profit rămâne neschimbat. Dacă cele două diferă mult, exportul e incomplet sau suma din Profit e greșită.</div>
          </div>
        )}

        {o?.unmatched?.length > 0 && (
          <div className="rounded-xl bg-amber-50 p-4 text-amber-900">
            <div className="font-semibold">Produse nerecunoscute ({o.unmatched.length})</div>
            <div className="mt-1 text-xs">Cheltuiala lor e tratată ca reclamă generală până când identificatorul se potrivește cu un produs din Stocuri (ID Shopify, SKU, link sau nume exact).</div>
            <ul className="mt-2 max-h-40 space-y-0.5 overflow-y-auto text-xs">
              {o.unmatched.map((u) => <li key={u.label} className="flex justify-between gap-3"><span className="truncate font-mono">{u.label}</span><span className="shrink-0 tabular">{lei(u.amount, 2)}</span></li>)}
            </ul>
          </div>
        )}
      </div>
    </Modal>
  );
}

function exportCsv(rows, range) {
  const head = ["Produs", "Comenzi plasate", "Anulate", "Livrate", "Refuzate", "In curs", "Rata livrare %", "Venit fara TVA", "Cost produse", "Reclame", "Curier dus", "Curier retur", "Coletare", "Comision", "Profit", "Marja %", "Profit pe comanda", "Reclama pe comanda", "Reclama maxima pe comanda", "Rata minima de livrare %"];
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const f = (v) => (v === null || v === undefined ? "" : Number(v).toFixed(2).replace(".", ","));
  const lines = rows.map((r) => [r.title, r.orders, r.cancelled, r.delivered, r.returned + r.lost, r.in_progress, f(r.rate), f(r.revenue), f(r.cogs), f(r.ads), f(r.ship), f(r.ret), f(r.packing), f(r.commission), f(r.profit), f(r.margin), f(r.profit_per_order), f(r.ads_per_order), f(r.be_ads), f(r.be_rate)].map(esc).join(";"));
  const blob = new Blob(["\ufeff" + [head.map(esc).join(";"), ...lines].join("\n")], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `profit-produse_${range.from}_${range.to}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

const SORTS = { profit: "Profit", revenue: "Venit", orders: "Comenzi", margin: "Marjă", profit_per_order: "Profit / comandă", rate: "Rată livrare", ads: "Reclame" };

export default function ProductProfit() {
  const { isAdmin } = useAuth();
  const toast = useToast();
  const P = useMemo(presets, []);
  const [range, setRange] = useState({ k: "prev", from: P[0].from, to: P[0].to });
  const [shop, setShop] = useState("");
  const [d, setD] = useState(null);
  const [loading, setLoading] = useState(false);
  const [q, setQ] = useState("");
  const [view, setView] = useState("all");
  const [min, setMin] = useState("5");
  const [sort, setSort] = useState({ k: "profit", dir: 1 });
  const [open, setOpen] = useState(null);
  const [all, setAll] = useState(false);
  const [adsOpen, setAdsOpen] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!isAdmin) return;
    setLoading(true);
    api(`/profit-produse?frm=${range.from}&to=${range.to}${shop ? `&shop=${shop}` : ""}`).then(setD).catch((e) => toast.error(e.message)).finally(() => setLoading(false));
  }, [range.from, range.to, shop, isAdmin, tick]); // eslint-disable-line

  const rows = useMemo(() => {
    if (!d) return [];
    const s = q.trim().toLowerCase();
    const m = Number(min) || 0;
    let r = d.products.filter((x) => (x.orders >= m || (x.orders === 0 && x.ads_direct > 0)) && (view === "all" || (view === "loss" ? x.profit < 0 : x.profit > 0)));
    if (s) r = r.filter((x) => `${x.title} ${x.variants.map((v) => v.sku).join(" ")}`.toLowerCase().includes(s));
    const g = (x) => (x[sort.k] === null || x[sort.k] === undefined ? -Infinity : x[sort.k]);
    return [...r].sort((a, b) => (g(a) - g(b)) * sort.dir);
  }, [d, q, view, min, sort]);

  if (!isAdmin) return <Card className="p-6 text-sm text-slate-500">Modulul Profit produse este disponibil doar pentru administratori.</Card>;
  if (!d) return <PageLoader />;
  const T = d.totals;
  const shown = all ? rows : rows.slice(0, 40);
  const Th = ({ k, children, right = true }) => (
    <th className={cx("whitespace-nowrap px-3 py-2.5", right && "text-right")}>
      <button onClick={() => setSort((s) => ({ k, dir: s.k === k ? -s.dir : k === "profit" || k === "profit_per_order" || k === "margin" || k === "rate" ? 1 : -1 }))} className={cx("hover:text-slate-700", sort.k === k && "text-slate-900")}>
        {children}{sort.k === k && (sort.dir === 1 ? " ↑" : " ↓")}
      </button>
    </th>
  );

  return (
    <div>
      <div className="mb-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-widest text-slate-400">Modul · Profit produse · doar admin</div>
            <h1 className="mt-1 text-2xl font-bold tracking-tight sm:text-3xl">Profit pe produse</h1>
          </div>
          <Button variant="outline" onClick={() => setAdsOpen(true)}><Megaphone className="h-4 w-4" /> Reclame pe produse · import</Button>
        </div>
        <div className="mt-1 max-w-4xl text-sm text-slate-500">
          Cât rămâne din fiecare produs după costul lui, reclame, curier, refuzuri și coletare. Se iau comenzile plasate în perioadă; sumele sunt fără TVA.
          Nu include costurile fixe ale firmei și impozitul — acelea sunt în modulul Profit.
        </div>
      </div>

      {d.line_values.running && <div className="mb-4 flex items-center gap-2 rounded-xl bg-sky-50 px-4 py-3 text-sm text-sky-900"><Spinner className="h-4 w-4" /> Se aduc din Shopify valorile pe produs ale comenzilor vechi ({n0(d.line_values.count)} până acum). Până termină, în comenzile cu mai multe produse banii se împart după numărul de bucăți, nu după preț.</div>}
      {d.ads_import.used
        ? <div className="mb-4 flex items-start gap-2 rounded-xl bg-emerald-50 px-4 py-3 text-sm text-emerald-900"><CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" /><div>În perioada aleasă se folosește cheltuiala reală de reclame din import: <b>{lei(d.ads_import.direct)}</b> pe produse și <b>{lei(d.ads_import.general)}</b> reclame generale, împărțite pe comenzi. Lunile sau platformele neimportate rămân pe media din Profit.</div></div>
        : <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl bg-slate-100 px-4 py-3 text-sm text-slate-700"><Megaphone className="h-4 w-4 shrink-0" /><span>Costul reclamei este acum media pe site, aceeași pentru orice produs.</span><button onClick={() => setAdsOpen(true)} className="font-semibold text-brand hover:underline">Importă cheltuiala reală pe produs</button></div>}
      {d.no_ads.length > 0 && <div className="mb-4 flex items-start gap-2 rounded-xl bg-amber-50 px-4 py-3 text-sm text-amber-900"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /><div>Pentru <b>{d.no_ads.map(monthName).join(", ")}</b> nu sunt introduse reclamele în modulul Profit, așa că produsele din acea lună apar fără cost de reclamă și par mai profitabile decât sunt. Introdu sumele în Profit → luna respectivă.</div></div>}

      <Card className="mb-5 flex flex-wrap items-center gap-2 p-3">
        {P.map((p) => (
          <button key={p.k} onClick={() => setRange({ k: p.k, from: p.from, to: p.to })}
            className={cx("rounded-lg px-3 py-1.5 text-sm font-medium ring-1 ring-inset", range.k === p.k ? "bg-brand-50 text-brand ring-brand/30" : "text-slate-600 ring-slate-200 hover:bg-slate-50")}>{p.label}</button>
        ))}
        <div className="flex w-full flex-wrap items-center gap-2 sm:ml-auto sm:w-auto">
          {d.sites.length > 1 && (
            <Select className="h-9 w-40" value={shop} onChange={(e) => setShop(e.target.value)}>
              <option value="">Toate site-urile</option>
              {d.sites.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
            </Select>
          )}
          <Input type="date" className="h-9 w-36 min-w-0" value={range.from} max={range.to} onChange={(e) => e.target.value && setRange({ k: "custom", from: e.target.value, to: range.to })} />
          <span className="text-slate-400">–</span>
          <Input type="date" className="h-9 w-36 min-w-0" value={range.to} min={range.from} onChange={(e) => e.target.value && setRange({ k: "custom", from: range.from, to: e.target.value })} />
          {loading && <Spinner className="h-4 w-4" />}
        </div>
      </Card>

      <div className={cx("transition-opacity", loading && "opacity-60")}>
        <div className="grid grid-cols-2 gap-3 xl:grid-cols-5">
          <Kpi icon={Wallet} label="Venit (fără TVA)" value={lei(T.revenue)} sub={`${n0(T.delivered)} comenzi livrate din ${n0(T.orders)} plasate`} />
          <Kpi icon={T.profit < 0 ? TrendingDown : TrendingUp} label="Profit din produse" value={lei(T.profit)} tone={T.profit < 0 ? "red" : "green"} sub={`marjă ${pct(T.margin)} · ${lei(T.profit_per_order, 2)} / comandă plasată`} />
          <Kpi icon={Megaphone} label="Reclame" value={lei(T.ads)} sub={`${lei(T.ads_per_order, 2)} / comandă plasată · ${T.ads_per_delivered !== null ? lei(T.ads_per_delivered, 2) : "—"} / livrată`} />
          <Kpi icon={PackageCheck} label="Rata de livrare" value={pct(T.rate)} sub={`din cele expediate · ${n0(T.returned + T.lost)} refuzate · ${n0(T.unshipped + T.cancelled)} neexpediate · ${n0(T.in_progress)} în curs`} />
          <Kpi icon={TrendingDown} label="Produse pe pierdere" value={n0(d.losers.count)} tone={d.losers.count ? "red" : undefined} sub={d.losers.count ? `pierd împreună ${lei(Math.abs(d.losers.loss))} · ${n0(d.winners.count)} produse pe plus` : "niciun produs pe minus"} />
        </div>

        <Card className="mt-5 p-5">
          <div className="mb-3 font-semibold">Unde se duc banii din venit — toate produsele</div>
          <Breakdown x={T} />
        </Card>

        <Card className="mt-5 overflow-hidden">
          <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 p-3">
            <div className="flex rounded-lg bg-slate-100 p-0.5">
              {[["all", "Toate"], ["loss", "Pe pierdere"], ["win", "Pe plus"]].map(([k, l]) => (
                <button key={k} onClick={() => { setView(k); setAll(false); }} className={cx("rounded-md px-3 py-1.5 text-sm font-medium", view === k ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-700")}>{l}</button>
              ))}
            </div>
            <div className="relative min-w-[180px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-slate-400" />
              <Input className="w-full pl-9" placeholder="Caută produs sau SKU" value={q} onChange={(e) => setQ(e.target.value)} />
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-600">minim <Input className="h-9 w-16 text-center" inputMode="numeric" value={min} onChange={(e) => setMin(e.target.value.replace(/\D/g, ""))} /> comenzi</label>
            <button onClick={() => exportCsv(rows, range)} className="inline-flex h-9 items-center gap-1.5 rounded-lg px-3 text-sm font-medium text-slate-600 ring-1 ring-inset ring-slate-300 hover:bg-slate-50"><Download className="h-4 w-4" /> Export</button>
          </div>
          {rows.length === 0 ? <div className="p-8 text-center text-sm text-slate-500">Niciun produs pentru filtrul ales.</div> : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-100 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                    <th className="px-4 py-2.5 text-left">Produs</th>
                    <Th k="orders">Comenzi</Th><Th k="rate">Livrare</Th><Th k="revenue">Venit</Th>
                    <th className="whitespace-nowrap px-3 py-2.5 text-right">Cost produse</th><Th k="ads">Reclame</Th>
                    <th className="whitespace-nowrap px-3 py-2.5 text-right">Curier + coletare</th>
                    <Th k="profit">Profit</Th><Th k="margin">Marjă</Th><Th k="profit_per_order">Profit / comandă</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-50">
                  {shown.map((r) => (
                    <tr key={r.id} onClick={() => setOpen(r)} className={cx("cursor-pointer hover:bg-slate-50", r.profit < 0 && "bg-red-50/40")}>
                      <td className="px-4 py-2.5">
                        <div className="flex items-center gap-3">
                          <div className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-white ring-1 ring-slate-200">{r.image ? <img src={r.image} alt="" className="h-full w-full object-contain" loading="lazy" /> : <Package className="h-4 w-4 text-slate-300" />}</div>
                          <div className="min-w-0">
                            <div className="max-w-[320px] truncate font-medium">{r.title}</div>
                            <div className="text-[11px] text-slate-400">{r.shops.filter((s) => s !== "ieftinit").map((s) => <span key={s} className="mr-1.5 font-semibold uppercase">{s}</span>)}{r.missing_cost_units > 0 && <span className="text-amber-600">lipsește costul la {r.missing_cost_units} buc.</span>}</div>
                          </div>
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular">{n0(r.orders)}<div className="text-[11px] text-slate-400">{n0(r.delivered)} livrate</div></td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular">{pct(r.rate)}<div className="text-[11px] text-slate-400">{r.unshipped + r.cancelled > 0 && `${n0(r.unshipped + r.cancelled)} neexped.`}{r.in_progress > 0 && ` ${n0(r.in_progress)} în curs`}</div></td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular">{lei(r.revenue)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular text-slate-600">{lei(r.cogs)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular text-slate-600">{lei(r.ads)}<div className="text-[11px] text-slate-400">{r.orders > 0 ? `${lei(r.ads_per_order)} / com.` : "fără comenzi"}{r.ads_direct > 0 && <span className="ml-1 rounded bg-emerald-100 px-1 font-semibold text-emerald-700">real</span>}</div></td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular text-slate-600">{lei(r.ship + r.ret + r.packing)}</td>
                      <td className={cx("whitespace-nowrap px-3 py-2.5 text-right font-bold tabular", r.profit < 0 ? "text-red-600" : "text-emerald-600")}>{lei(r.profit)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular">{pct(r.margin)}</td>
                      <td className={cx("whitespace-nowrap px-3 py-2.5 text-right font-semibold tabular", r.profit_per_order < 0 ? "text-red-600" : "text-slate-700")}>{lei(r.profit_per_order, 2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-4 border-t border-slate-100 px-4 py-2.5 text-xs text-slate-500">
            <span>{rows.length} produse · click pe un produs pentru detalii</span>
            {rows.length > 40 && <button onClick={() => setAll(!all)} className="font-semibold text-brand hover:underline">{all ? "Arată mai puține" : `Arată toate cele ${rows.length}`}</button>}
          </div>
        </Card>

        <Card className="mt-5 p-5 text-sm text-slate-600">
          <div className="mb-2 flex items-center gap-2 font-semibold text-slate-900"><Truck className="h-4 w-4" /> Cum se calculează</div>
          <ul className="list-disc space-y-1 pl-5">
            <li><b>Reclame, cu import:</b> cheltuiala din fișier merge direct la produsul ei. Reclamele fără produs (brand, colecții) se împart pe toate comenzile lunii de pe acel site.</li>
            <li><b>Reclame, fără import:</b> fiecare comandă plasată (și cele anulate sau refuzate) primește costul mediu pe comandă din luna ei: reclamele introduse în Profit împărțite la comenzile plasate pe site.</li>
            <li><b>Venit și cost produs:</b> doar pentru comenzile livrate. La refuz produsul se întoarce în stoc, dar rămân curierul dus, curierul retur, coletarea și reclama.</li>
            <li><b>Comenzi cu mai multe produse:</b> venitul, curierul, coletarea și reclama se împart pe produse după valoarea lor în comandă.</li>
            <li><b>Comenzi neexpediate:</b> cele anulate și cele rămase neconfirmate (neexpediate de peste 5 zile) costă doar reclama care le-a adus. Rata de livrare se calculează din comenzile expediate.</li>
            <li><b>Comenzi în curs:</b> cele pe drum la curier se estimează cu rata de livrare a produsului (sau rata generală, {pct(d.general_rate)}, dacă produsul are sub 8 comenzi finalizate); cele plasate în ultimele 5 zile, și cu șansa de a fi expediate.</li>
          </ul>
          {d.ads_months.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2 text-xs">
              {d.ads_months.map((m) => <span key={m.period + m.shop} className="rounded-full bg-slate-100 px-2.5 py-1">{monthName(m.period)} · {m.shop}: <b>{lei(m.cpa, 2)}</b> {m.imported?.length ? "reclame generale" : "reclamă"} / comandă ({lei(m.ads)} la {n0(m.orders)} comenzi{m.imported?.length ? " · restul e pe produse, din import" : ""})</span>)}
            </div>
          )}
        </Card>
      </div>
      {open && <Detail r={open} generalRate={d.general_rate} onClose={() => setOpen(null)} />}
      {adsOpen && <AdsImport onClose={() => setAdsOpen(false)} onChanged={() => setTick((t) => t + 1)} />}
    </div>
  );
}
