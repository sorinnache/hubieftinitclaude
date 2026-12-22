import { useEffect, useMemo, useState } from "react";
import { Search, AlertTriangle, TrendingUp, TrendingDown, Package, Download, Megaphone, Truck, Wallet, PackageCheck } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Card, Input, Modal, PageLoader, Select, Spinner, cx, useToast } from "../components/ui";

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
        <div className={cx("w-44 shrink-0 font-bold", big && "text-base")}>= Profit din produs</div>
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

function Detail({ r, onClose, generalRate }) {
  const u = r.unit || {};
  const Row = ({ l, v, hint }) => (
    <div className="flex items-baseline justify-between gap-3 py-1.5"><div className="text-slate-600">{l}{hint && <span className="ml-1 text-xs text-slate-400">{hint}</span>}</div><div className="font-semibold tabular">{v}</div></div>
  );
  return (
    <Modal open onClose={onClose} title={r.title} wide>
      <div className="space-y-5 text-sm">
        <div className={cx("rounded-xl p-4 text-sm font-medium", r.profit < 0 ? "bg-red-50 text-red-900" : "bg-emerald-50 text-emerald-900")}>{verdict(r)}</div>
        <div className="grid grid-cols-3 gap-2 text-center sm:grid-cols-6">
          {[["Plasate", r.orders], ["Anulate", r.cancelled], ["Livrate", r.delivered], ["Refuzate", r.returned + r.lost], ["În curs", r.pending], ["Fără rezultat", r.stale]].map(([l, v]) => (
            <div key={l} className="rounded-lg bg-slate-50 px-2 py-2"><div className="text-lg font-bold tabular">{n0(v)}</div><div className="text-[11px] text-slate-500">{l}</div></div>
          ))}
        </div>
        <div>
          <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Unde se duc banii</div>
          <Breakdown x={r} big />
          {r.pending > 0 && <div className="mt-2 text-xs text-slate-500">Include {lei(r.est_profit)} estimat din {r.pending} comenzi încă nelivrate, la rata de livrare {r.rate !== null && r.delivered + r.returned + r.lost >= 8 ? "a produsului" : `generală (${pct(generalRate)})`}.</div>}
          {r.missing_cost_units > 0 && <div className="mt-2 flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />{r.missing_cost_units} bucăți nu au cost de achiziție în Stocuri, deci profitul de aici e mai mare decât în realitate. Completează costul produsului.</div>}
        </div>
        <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Pe o comandă</div>
            <div className="divide-y divide-slate-100">
              <Row l="Rămâne dintr-o livrare" hint="venit − cost produs − comision" v={u.margin !== null && u.margin !== undefined ? lei(u.margin, 2) : "—"} />
              <Row l="Curier + coletare la o expediere" v={lei(u.fixed, 2)} />
              <Row l="Curier retur la un refuz" v={lei(u.ret, 2)} />
              <Row l="Reclamă pe o comandă plasată" v={lei(r.ads_per_order, 2)} />
              <Row l="Reclamă pe o comandă livrată" v={r.ads_per_delivered !== null ? lei(r.ads_per_delivered, 2) : "—"} />
            </div>
          </div>
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Praguri</div>
            <div className="divide-y divide-slate-100">
              <Row l="Profit pe comandă plasată" v={<span className={r.profit_per_order < 0 ? "text-red-600" : "text-emerald-600"}>{lei(r.profit_per_order, 2)}</span>} />
              <Row l="Reclama maximă pe comandă" hint="ca să fie pe zero" v={r.be_ads !== null ? lei(r.be_ads, 2) : "—"} />
              <Row l="Rata de livrare" v={pct(r.rate)} />
              <Row l="Rata de livrare minimă" hint="ca să fie pe zero" v={r.be_rate === null ? "—" : r.be_rate > 100 ? "imposibil (peste 100%)" : pct(r.be_rate)} />
              <Row l="Bucăți livrate" v={n0(r.units_delivered)} />
            </div>
          </div>
        </div>
        {r.variants.length > 1 && (
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Pe variante</div>
            <table className="w-full text-sm">
              <thead><tr className="border-b border-slate-100 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-400"><th className="py-2">Variantă</th><th className="py-2 text-right">Buc. comandate</th><th className="py-2 text-right">Buc. livrate</th><th className="py-2 text-right">Cost / buc.</th><th className="py-2 text-right">Venit</th><th className="py-2 text-right">Profit</th></tr></thead>
              <tbody className="divide-y divide-slate-50">
                {r.variants.map((v) => (
                  <tr key={v.variant_id}><td className="py-2">{v.title || "—"}<span className="ml-2 font-mono text-xs text-slate-400">{v.sku}</span></td><td className="py-2 text-right tabular">{n0(v.units)}</td><td className="py-2 text-right tabular">{n0(v.units_delivered)}</td><td className="py-2 text-right tabular">{v.unit_cost ? lei(v.unit_cost, 2) : <span className="text-amber-600">lipsă</span>}</td><td className="py-2 text-right tabular">{lei(v.revenue)}</td><td className={cx("py-2 text-right font-semibold tabular", v.profit < 0 ? "text-red-600" : "text-emerald-600")}>{lei(v.profit)}</td></tr>
                ))}
              </tbody>
            </table>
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
  const lines = rows.map((r) => [r.title, r.orders, r.cancelled, r.delivered, r.returned + r.lost, r.pending, f(r.rate), f(r.revenue), f(r.cogs), f(r.ads), f(r.ship), f(r.ret), f(r.packing), f(r.commission), f(r.profit), f(r.margin), f(r.profit_per_order), f(r.ads_per_order), f(r.be_ads), f(r.be_rate)].map(esc).join(";"));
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

  useEffect(() => {
    if (!isAdmin) return;
    setLoading(true);
    api(`/profit-produse?frm=${range.from}&to=${range.to}${shop ? `&shop=${shop}` : ""}`).then(setD).catch((e) => toast.error(e.message)).finally(() => setLoading(false));
  }, [range.from, range.to, shop, isAdmin]); // eslint-disable-line

  const rows = useMemo(() => {
    if (!d) return [];
    const s = q.trim().toLowerCase();
    const m = Number(min) || 0;
    let r = d.products.filter((x) => x.orders >= m && (view === "all" || (view === "loss" ? x.profit < 0 : x.profit > 0)));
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
        <div className="text-[11px] font-semibold uppercase tracking-widest text-slate-400">Modul · Profit produse · doar admin</div>
        <h1 className="mt-1 text-2xl font-bold tracking-tight sm:text-3xl">Profit pe produse</h1>
        <div className="mt-1 max-w-4xl text-sm text-slate-500">
          Cât rămâne din fiecare produs după costul lui, reclame, curier, refuzuri și coletare. Se iau comenzile plasate în perioadă; sumele sunt fără TVA.
          Nu include costurile fixe ale firmei și impozitul — acelea sunt în modulul Profit.
        </div>
      </div>

      {d.line_values.running && <div className="mb-4 flex items-center gap-2 rounded-xl bg-sky-50 px-4 py-3 text-sm text-sky-900"><Spinner className="h-4 w-4" /> Se aduc din Shopify valorile pe produs ale comenzilor vechi ({n0(d.line_values.count)} până acum). Până termină, în comenzile cu mai multe produse banii se împart după numărul de bucăți, nu după preț.</div>}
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
          <Kpi icon={PackageCheck} label="Rata de livrare" value={pct(T.rate)} sub={`${n0(T.returned + T.lost)} refuzate · ${n0(T.pending)} în curs · ${n0(T.cancelled)} anulate`} />
          <Kpi icon={TrendingDown} label="Produse pe pierdere" value={n0(d.losers.count)} tone={d.losers.count ? "red" : undefined} sub={d.losers.count ? `pierd împreună ${lei(Math.abs(d.losers.loss))} · ${n0(d.winners.count)} produse pe plus` : "niciun produs pe minus"} />
        </div>

        <Card className="mt-5 p-5">
          <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
            <div className="font-semibold">Unde se duc banii — toate produsele</div>
            {T.pending > 0 && <div className="text-xs text-slate-500">include {lei(T.est_profit)} estimat din {n0(T.pending)} comenzi încă nelivrate</div>}
          </div>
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
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular">{pct(r.rate)}{r.pending > 0 && <div className="text-[11px] text-slate-400">{n0(r.pending)} în curs</div>}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular">{lei(r.revenue)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular text-slate-600">{lei(r.cogs)}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular text-slate-600">{lei(r.ads)}<div className="text-[11px] text-slate-400">{lei(r.ads_per_order)} / com.</div></td>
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
            <li><b>Reclame:</b> fiecare comandă plasată (și cele anulate sau refuzate) primește costul mediu pe comandă din luna ei, pe site-ul ei: reclamele introduse în Profit împărțite la comenzile plasate. Hub-ul nu știe cât ai cheltuit pe reclama fiecărui produs în parte.</li>
            <li><b>Venit și cost produs:</b> doar pentru comenzile livrate. La refuz produsul se întoarce în stoc, dar rămân curierul dus, curierul retur, coletarea și reclama.</li>
            <li><b>Comenzi cu mai multe produse:</b> venitul, curierul, coletarea și reclama se împart pe produse după valoarea lor în comandă.</li>
            <li><b>Comenzi încă nelivrate:</b> se estimează cu rata de livrare a produsului (sau rata generală, {pct(d.general_rate)}, dacă produsul are sub 8 comenzi finalizate).</li>
          </ul>
          {d.ads_months.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2 text-xs">
              {d.ads_months.map((m) => <span key={m.period + m.shop} className="rounded-full bg-slate-100 px-2.5 py-1">{monthName(m.period)} · {m.shop}: <b>{lei(m.cpa, 2)}</b> reclamă / comandă ({lei(m.ads)} la {n0(m.orders)} comenzi)</span>)}
            </div>
          )}
        </Card>
      </div>
      {open && <Detail r={open} generalRate={d.general_rate} onClose={() => setOpen(null)} />}
    </div>
  );
}
