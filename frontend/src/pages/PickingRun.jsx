import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { X, ScanLine, Package, Ban, HelpCircle, History, Boxes } from "lucide-react";
import { api } from "../lib/api";
import { cx } from "../components/ui";

// Ecran pentru colegii de la coletat care nu citesc româna: poze mari, cifre mari, culori.
// Textele fixe sunt în engleză + nepaleză; numele produsului rămâne ca pe etichetă.

let ctx;
function beep(kind) {
  try {
    ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
    const tones = kind === "ok" ? [[880, 0], [1320, 0.09]] : kind === "warn" ? [[660, 0], [660, 0.16]] : [[220, 0], [180, 0.18], [150, 0.36]];
    tones.forEach(([f, t]) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = f; o.type = kind === "ok" ? "sine" : "square";
      g.gain.setValueAtTime(0.2, ctx.currentTime + t); g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + t + (kind === "ok" ? 0.12 : 0.28));
      o.connect(g); g.connect(ctx.destination); o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + (kind === "ok" ? 0.13 : 0.3));
    });
  } catch { /* fără sunet */ }
}
const hm = (iso) => new Date(iso).toLocaleTimeString("ro-RO", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Bucharest" });

function Qty({ qty, size }) {
  const many = qty > 1;
  return (
    <div className={cx("flex shrink-0 items-center justify-center rounded-2xl font-black tabular-nums leading-none shadow-md", many ? "bg-amber-400 text-slate-900" : "bg-emerald-600 text-white",
      size === "xl" ? "h-40 w-56 text-[110px]" : size === "lg" ? "h-24 w-32 text-7xl" : "h-16 w-24 text-5xl")}>
      <span className={cx("mr-1 font-bold opacity-70", size === "xl" ? "text-5xl" : size === "lg" ? "text-4xl" : "text-2xl")}>×</span>{qty}
    </div>
  );
}

function ItemCard({ it, big, dense }) {
  const many = it.qty > 1;
  if (big) {
    return (
      <div className={cx("flex flex-1 items-stretch overflow-hidden rounded-3xl bg-white shadow-sm ring-2", many ? "ring-amber-400" : "ring-slate-200")}>
        <div className="flex w-1/2 shrink-0 items-center justify-center bg-white p-3">
          {it.image ? <img src={it.image} alt="" className="max-h-[62vh] w-full object-contain" /> : <Package className="h-40 w-40 text-slate-200" />}
        </div>
        <div className="flex min-w-0 flex-1 flex-col justify-center gap-4 p-6">
          <Qty qty={it.qty} size="xl" />
          <div className="min-w-0">
            <div className="line-clamp-4 text-3xl font-bold leading-tight text-slate-900">{it.title || "—"}</div>
            {it.sku && <div className="mt-1 font-mono text-xl text-slate-500">{it.sku}</div>}
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className={cx("relative flex flex-col overflow-hidden rounded-3xl bg-white shadow-sm ring-2", many ? "ring-amber-400" : "ring-slate-200")}>
      <div className="absolute left-3 top-3 z-10"><Qty qty={it.qty} size={dense ? "md" : "lg"} /></div>
      <div className={cx("flex w-full items-center justify-center bg-white p-2", dense ? "h-[26vh]" : "h-[44vh]")}>
        {it.image ? <img src={it.image} alt="" className="h-full w-full object-contain" /> : <Package className="h-24 w-24 text-slate-200" />}
      </div>
      <div className="border-t border-slate-100 px-4 py-3">
        <div className={cx("font-bold leading-tight text-slate-900", dense ? "line-clamp-2 text-base" : "line-clamp-2 text-xl")}>{it.title || "—"}</div>
        {it.sku && <div className="mt-0.5 font-mono text-sm text-slate-500">{it.sku}</div>}
      </div>
    </div>
  );
}

export default function PickingRun() {
  const nav = useNavigate();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState(null); // {state: ok|cancelled|notfound|error, data, code}
  const [stats, setStats] = useState({ parcels: 0, units: 0 });
  const ref = useRef(null);

  const load = () => api("/depozit/picking").then(setStats).catch(() => {});
  useEffect(() => { load(); }, []);
  // scannerul „tastează” codul și apasă Enter — ținem mereu cursorul în câmp
  useEffect(() => {
    const f = () => ref.current?.focus();
    f();
    const i = setInterval(() => { if (document.activeElement !== ref.current && !busy) f(); }, 800);
    return () => clearInterval(i);
  }, [busy]);

  const submit = async (e) => {
    e?.preventDefault();
    const c = code.trim();
    if (!c || busy) return;
    setBusy(true); setCode("");
    try {
      const r = await api("/depozit/picking/scan", { method: "POST", body: { code: c } });
      if (r.cancelled) { beep("bad"); setLast({ state: "cancelled", data: r, code: c }); }
      else { beep(r.previous ? "warn" : "ok"); setLast({ state: "ok", data: r, code: c }); }
      load();
    } catch (err) {
      beep("bad"); setLast({ state: err.status === 404 ? "notfound" : "error", code: c, error: err.message });
    } finally { setBusy(false); setTimeout(() => ref.current?.focus(), 30); }
  };

  const d = last?.data;
  const n = d?.items?.length || 0;
  return (
    <div className="fixed inset-0 z-40 flex flex-col bg-slate-100" onClick={() => ref.current?.focus()}>
      <div className="flex items-center gap-4 border-b border-slate-200 bg-white px-4 pb-3 pt-[max(12px,env(safe-area-inset-top))]">
        <button onClick={() => nav("/depozit")} className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl text-slate-500 hover:bg-slate-100" aria-label="Închide"><X className="h-6 w-6" /></button>
        <form onSubmit={submit} className="relative min-w-0 flex-1">
          <ScanLine className="pointer-events-none absolute left-4 top-1/2 h-7 w-7 -translate-y-1/2 text-brand" />
          <input ref={ref} value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" autoFocus inputMode="none"
            placeholder={busy ? "…" : "SCAN AWB  ·  AWB स्क्यान गर्नुहोस्"}
            className="h-14 w-full rounded-2xl border-0 pl-14 pr-4 font-mono text-2xl tracking-wider ring-2 ring-inset ring-brand/50 outline-none placeholder:font-sans placeholder:text-lg placeholder:tracking-normal focus:ring-brand" />
        </form>
        <div className="shrink-0 text-right leading-tight">
          <div className="text-3xl font-black tabular-nums text-slate-900">{stats.parcels}</div>
          <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">today · आज</div>
        </div>
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-4">
        {!last && (
          <div className="flex flex-1 flex-col items-center justify-center text-center text-slate-400">
            <ScanLine className="h-40 w-40" strokeWidth={1.2} />
            <div className="mt-6 text-5xl font-black tracking-tight text-slate-500">SCAN AWB</div>
            <div className="mt-3 text-3xl font-semibold">AWB स्क्यान गर्नुहोस्</div>
          </div>
        )}

        {last?.state === "notfound" && (
          <div className="flex flex-1 flex-col items-center justify-center rounded-3xl bg-red-600 p-8 text-center text-white">
            <HelpCircle className="h-40 w-40" strokeWidth={1.5} />
            <div className="mt-4 text-6xl font-black">NOT FOUND</div>
            <div className="mt-3 text-4xl font-bold">फेला परेन</div>
            <div className="mt-6 rounded-xl bg-white/15 px-5 py-2 font-mono text-3xl">{last.code}</div>
            <div className="mt-6 text-2xl font-semibold">Scan again · फेरि स्क्यान गर्नुहोस्</div>
          </div>
        )}

        {last?.state === "error" && (
          <div className="flex flex-1 flex-col items-center justify-center rounded-3xl bg-red-600 p-8 text-center text-white">
            <HelpCircle className="h-32 w-32" strokeWidth={1.5} />
            <div className="mt-4 text-5xl font-black">ERROR · Scan again</div>
            <div className="mt-3 text-3xl font-bold">फेरि स्क्यान गर्नुहोस्</div>
            <div className="mt-6 font-mono text-xl opacity-80">{last.code} · {last.error}</div>
          </div>
        )}

        {last?.state === "cancelled" && (
          <div className="flex flex-1 flex-col items-center justify-center rounded-3xl bg-red-600 p-8 text-center text-white">
            <Ban className="h-44 w-44" strokeWidth={2} />
            <div className="mt-4 text-7xl font-black">STOP</div>
            <div className="mt-3 text-5xl font-black">DO NOT PACK · CANCELLED</div>
            <div className="mt-4 text-4xl font-bold">प्याक नगर्नुहोस् · अर्डर रद्द भयो</div>
            <div className="mt-6 rounded-xl bg-white/15 px-5 py-2 font-mono text-2xl">{d.order_name} · AWB {d.awb}</div>
          </div>
        )}

        {last?.state === "ok" && (
          <div key={d.id} className="flex min-h-0 flex-1 flex-col">
            <div className={cx("mb-4 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-3xl px-6 py-4 text-white", d.kind === "exchange" ? "bg-violet-600" : "bg-emerald-600")}>
              <div className="flex items-center gap-3">
                <Boxes className="h-12 w-12" />
                <div className="text-7xl font-black tabular-nums leading-none">{d.units}</div>
                <div className="text-xl font-bold leading-tight">PCS<br /><span className="font-semibold opacity-90">वटा</span></div>
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2 text-3xl font-black">
                  {d.order_name}
                  {d.kind === "exchange" && <span className="rounded-lg bg-white px-2.5 py-1 text-base font-black uppercase tracking-wider text-violet-700">Exchange</span>}
                  {d.site && <span className="rounded-lg bg-white/20 px-2.5 py-1 text-base font-bold uppercase tracking-wider">{d.site}</span>}
                  {d.parcels > 1 && <span className="rounded-lg bg-amber-400 px-2.5 py-1 text-base font-black text-slate-900">{d.parcels} AWB</span>}
                </div>
                <div className="mt-0.5 truncate text-lg font-medium opacity-90">AWB {d.awb}{d.customer && ` · ${d.customer}`}{d.city && ` · ${d.city}`}</div>
              </div>
            </div>

            {d.previous && (
              <div className="mb-4 flex items-center gap-3 rounded-2xl bg-amber-400 px-5 py-3 text-slate-900">
                <History className="h-8 w-8 shrink-0" />
                <div className="text-2xl font-black">ALREADY SCANNED · पहिले नै स्क्यान भइसकेको</div>
                <div className="ml-auto text-xl font-bold tabular-nums">{hm(d.previous.at)} · {d.previous.by}</div>
              </div>
            )}

            {n === 0 ? (
              <div className="flex flex-1 flex-col items-center justify-center rounded-3xl bg-amber-400 p-8 text-center text-slate-900">
                <HelpCircle className="h-32 w-32" strokeWidth={1.5} />
                <div className="mt-4 text-5xl font-black">NO PRODUCTS · ASK MANAGER</div>
                <div className="mt-3 text-3xl font-bold">म्यानेजरलाई सोध्नुहोस्</div>
              </div>
            ) : n === 1 ? (
              <ItemCard it={d.items[0]} big />
            ) : (
              <div className={cx("grid gap-4", n === 2 ? "grid-cols-2" : n === 3 ? "grid-cols-3" : "grid-cols-2 md:grid-cols-3 xl:grid-cols-4")}>
                {d.items.map((it, i) => <ItemCard key={`${it.variant_id}-${i}`} it={it} dense={n > 3} />)}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
