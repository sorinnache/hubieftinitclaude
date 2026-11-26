import { useEffect, useState } from "react";
import { TrendingUp, TrendingDown, Minus, X, Package, LineChart } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Card, Empty, Input, PageLoader, Select, cx, useToast } from "../components/ui";
import { ProductPicker, ShopBadge, useShops, productName } from "./Stock";

const PERIODS = [7, 14, 30, 60, 90];
const nf = (v) => Math.round(Number(v || 0)).toLocaleString("ro-RO");
const dmy = (s) => new Date(s).toLocaleDateString("ro-RO", { day: "numeric", month: "short" });

function Bars({ series, days }) {
  const max = Math.max(1, ...series);
  const [h, setH] = useState(null);
  return (
    <div className="relative">
      <div className="flex h-10 items-end gap-px" onMouseLeave={() => setH(null)}>
        {series.map((v, i) => (
          <div key={i} onMouseEnter={() => setH(i)} className="flex h-full flex-1 items-end">
            <div className={cx("w-full rounded-sm", h === i ? "bg-brand" : "bg-brand/40")} style={{ height: `${Math.max(v ? 8 : 2, (v / max) * 100)}%` }} />
          </div>
        ))}
      </div>
      {h !== null && <div className="absolute -top-6 left-1/2 -translate-x-1/2 whitespace-nowrap rounded bg-slate-900 px-2 py-0.5 text-[11px] text-white">{dmy(days[h])}: {series[h]} buc</div>}
    </div>
  );
}

function Trend({ t }) {
  if (t === null || t === undefined) return <span className="text-xs text-slate-400">fără date anterioare</span>;
  const I = t > 5 ? TrendingUp : t < -5 ? TrendingDown : Minus;
  return <span className={cx("inline-flex items-center gap-1 text-xs font-semibold", t > 5 ? "text-emerald-600" : t < -5 ? "text-red-600" : "text-slate-500")}><I className="h-3.5 w-3.5" />{t > 0 ? "+" : ""}{t}%</span>;
}

export default function Forecast() {
  const toast = useToast();
  const { isAdmin } = useAuth();
  const shops = useShops();
  const [days, setDays] = useState(30);
  const [horizon, setHorizon] = useState(30);
  const [d, setD] = useState(null);
  const load = () => api(`/forecast?days=${days}&horizon=${horizon || 1}`).then(setD).catch((e) => toast.error(e.message));
  useEffect(() => { load(); }, [days, horizon]); // eslint-disable-line
  const save = async (ids) => {
    try { await api("/forecast/products", { method: "PUT", body: { variant_ids: ids } }); load(); } catch (e) { toast.error(e.message); }
  };
  if (!d) return <PageLoader />;
  const totals = d.products.reduce((a, r) => ({ sold: a.sold + r.sold, est: a.est + r.estimate, prod: a.prod + r.to_produce }), { sold: 0, est: 0, prod: 0 });
  return (
    <div>
      <div className="mb-6">
        <div className="text-[11px] font-semibold uppercase tracking-widest text-slate-400">Modul · Estimare vânzări</div>
        <h1 className="mt-1 text-2xl font-bold tracking-tight sm:text-3xl">Estimare vânzări</h1>
        <div className="mt-1 text-sm text-slate-500">Doar produsele alese de tine. Vânzările sunt în bucăți din produsul de bază, de pe toate canalele (pachetele și seturile sunt desfăcute); comenzile anulate nu se numără.</div>
      </div>

      <Card className="mb-4 p-4">
        <div className="grid grid-cols-1 gap-3 md:grid-cols-[220px_220px_1fr]">
          <label className="text-sm">
            <div className="mb-1 text-xs font-medium text-slate-500">Mă bazez pe vânzările din</div>
            <Select value={days} onChange={(e) => setDays(Number(e.target.value))}>{PERIODS.map((p) => <option key={p} value={p}>ultimele {p} zile</option>)}</Select>
          </label>
          <label className="text-sm">
            <div className="mb-1 text-xs font-medium text-slate-500">Estimez pentru următoarele (zile)</div>
            <div className="flex gap-2">
              <Input type="number" min={1} max={365} value={horizon} onChange={(e) => setHorizon(Math.min(365, Math.max(0, Number(e.target.value) || 0)))} className="w-24 text-right" />
              <div className="flex flex-1 gap-1">{[14, 30, 60, 90].map((p) => <button key={p} onClick={() => setHorizon(p)} className={cx("flex-1 rounded-lg text-xs font-semibold ring-1", horizon === p ? "bg-slate-900 text-white ring-slate-900" : "bg-white text-slate-600 ring-slate-200 hover:bg-slate-50")}>{p}</button>)}</div>
            </div>
          </label>
          {isAdmin && (
            <label className="text-sm">
              <div className="mb-1 text-xs font-medium text-slate-500">Adaugă produs în analiză</div>
              <ProductPicker exclude={d.selected} placeholder="Caută produsul de bază (nume sau SKU)…" onPick={(r) => save([...d.selected, r.variant_id])} />
            </label>
          )}
        </div>
        <div className="mt-3 text-xs text-slate-500">
          Perioada analizată: {dmy(d.from)} – {dmy(d.to)}. Estimare = media pe zi × numărul de zile. „De produs” = estimare − stocul disponibil acum.
          {d.data_since.length > 0 && <> Comenzi disponibile în hub: {d.data_since.map((x) => `${x.label} din ${dmy(x.first)}`).join(" · ")}.</>}
        </div>
      </Card>

      {d.products.length === 0 ? (
        <Card><Empty icon={LineChart} title="Niciun produs ales">{isAdmin ? "Caută mai sus produsele pentru care vrei estimare. Alege produsul de bază (ex. punga de 1 kg), nu pachetele." : "Administratorul alege produsele analizate."}</Empty></Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/60 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  <th className="px-4 py-3">Produs</th>
                  <th className="px-4 py-3 text-right">Vândut în {d.days} zile</th>
                  <th className="px-4 py-3 text-right">Medie / zi</th>
                  <th className="px-4 py-3" style={{ minWidth: 180 }}>Vânzări pe zile</th>
                  <th className="px-4 py-3 text-right">Estimare {d.horizon} zile</th>
                  <th className="px-4 py-3 text-right">Stoc disponibil</th>
                  <th className="px-4 py-3 text-right">De produs</th>
                  <th className="w-10" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {d.products.map((r) => (
                  <tr key={r.variant_id} className="align-middle">
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-3">
                        <div className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-slate-50">{r.image ? <img src={r.image} alt="" className="h-full w-full object-contain" /> : <Package className="h-5 w-5 text-slate-300" />}</div>
                        <div className="min-w-0">
                          <div className="line-clamp-2 font-medium">{productName(r)}<ShopBadge shop={r.shop} shops={shops} /></div>
                          <div className="mt-0.5 flex flex-wrap gap-1 text-[11px] text-slate-500">
                            {r.channels.length ? r.channels.map((c) => <span key={c.key} className="rounded bg-slate-100 px-1.5 py-0.5">{c.label} {nf(c.qty)}</span>) : <span>nicio vânzare în perioadă</span>}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right"><div className="text-lg font-bold tabular">{nf(r.sold)}</div><div><Trend t={r.trend} /></div></td>
                    <td className="whitespace-nowrap px-4 py-3 text-right tabular">{r.per_day.toLocaleString("ro-RO", { maximumFractionDigits: 1 })}</td>
                    <td className="px-4 py-3"><Bars series={r.series} days={d.day_list} /></td>
                    <td className="whitespace-nowrap px-4 py-3 text-right"><span className="text-xl font-bold tabular text-brand">{nf(r.estimate)}</span></td>
                    <td className="whitespace-nowrap px-4 py-3 text-right tabular">
                      <div className="font-semibold">{nf(r.available)}</div>
                      <div className={cx("text-xs", r.days_left !== null && r.days_left < d.horizon ? "text-red-600" : "text-slate-500")}>{r.days_left === null ? "—" : `ajunge ${r.days_left.toLocaleString("ro-RO")} zile`}</div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right">{r.to_produce > 0 ? <span className="inline-flex min-w-[3.5rem] justify-center rounded-lg bg-red-600 px-2 py-1 text-lg font-bold tabular text-white">{nf(r.to_produce)}</span> : <span className="text-sm text-emerald-600">stoc suficient</span>}</td>
                    <td className="pr-3">{isAdmin && <button title="Scoate din analiză" onClick={() => save(d.selected.filter((x) => x !== r.variant_id))} className="rounded p-1.5 text-slate-300 hover:bg-red-50 hover:text-red-600"><X className="h-4 w-4" /></button>}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="border-t border-slate-200 bg-slate-50/60 text-sm font-semibold">
                  <td className="px-4 py-3">Total {d.products.length} produse</td>
                  <td className="px-4 py-3 text-right tabular">{nf(totals.sold)}</td><td /><td />
                  <td className="px-4 py-3 text-right tabular text-brand">{nf(totals.est)}</td><td />
                  <td className="px-4 py-3 text-right tabular">{nf(totals.prod)}</td><td />
                </tr>
              </tfoot>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}
