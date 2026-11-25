"use client";
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Car, Search, ChevronDown, ChevronUp, ShieldOff, ShieldAlert, ShieldCheck,
  Upload, Plus, LoaderCircle, X, RefreshCw, AlertCircle,
} from 'lucide-react';

const API = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
const VEHICLE_TYPES = ['Car', 'Motorcycle', 'Scooter', 'Truck', 'Bus', 'Auto', 'Other'];

function ago(iso) {
  if (!iso) return '—';
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

async function api(path, options = {}) {
  const res = await fetch(`${API}${path}`, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
  return body;
}

function StatCard({ label, count, colorClass }) {
  return (
    <div className="bg-[#141b2d] rounded-xl border border-[#1e293b] p-6 flex flex-col justify-between h-32">
      <div className={`text-4xl font-bold ${colorClass}`}>{count}</div>
      <div className="text-[#64748b] text-sm font-medium">{label}</div>
    </div>
  );
}

function RegBadge({ reg }) {
  if (reg === 'REGISTERED') return <span className="flex items-center gap-1.5 text-emerald-500 text-xs font-semibold"><ShieldCheck className="w-3.5 h-3.5" /> Registered</span>;
  if (reg === 'BLACKLISTED') return <span className="flex items-center gap-1.5 text-red-500 text-xs font-semibold"><ShieldAlert className="w-3.5 h-3.5" /> Blacklisted</span>;
  return <span className="flex items-center gap-1.5 text-amber-500 text-xs font-semibold"><ShieldAlert className="w-3.5 h-3.5" /> Unknown</span>;
}

function PlateTag({ children }) {
  return <span className="text-white font-bold bg-[#1e293b] px-2 py-1 rounded text-sm tracking-wider border border-[#334155] whitespace-nowrap">{children}</span>;
}

function ActionButtons({ v, onBlacklist, onUnblacklist, onRegister, busy }) {
  const base = 'px-3 py-1.5 rounded text-xs font-semibold border disabled:opacity-50';
  return (
    <div className="flex items-center justify-end gap-2">
      {v.registration === 'UNKNOWN' && (
        <button disabled={busy} onClick={() => onRegister(v)} className={`${base} border-emerald-500/30 text-emerald-400 hover:bg-emerald-500/10`}>
          <span className="flex items-center gap-1.5"><Plus className="w-3.5 h-3.5" /> Register</span>
        </button>
      )}
      {v.registration === 'BLACKLISTED' ? (
        <button disabled={busy} onClick={() => onUnblacklist(v.plate)} className={`${base} border-red-500/30 text-red-500 bg-red-500/10 hover:bg-red-500/20`}>
          <span className="flex items-center gap-1.5"><ShieldOff className="w-3.5 h-3.5" /> Unblacklist</span>
        </button>
      ) : (
        <button disabled={busy} onClick={() => onBlacklist(v.plate)} className={`${base} border-[#334155] text-[#94a3b8] hover:text-white hover:border-[#64748b]`}>
          <span className="flex items-center gap-1.5"><ShieldAlert className="w-3.5 h-3.5" /> Blacklist</span>
        </button>
      )}
    </div>
  );
}

export default function Vehicles() {
  const [vehicles, setVehicles] = useState([]);
  const [loadError, setLoadError] = useState(null);
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [form, setForm] = useState({ plate: '', owner: '', vehicle_type: 'Car' });
  const [formError, setFormError] = useState(null);
  const [analysis, setAnalysis] = useState({ state: 'idle' }); // idle | running | done | error
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef(null);

  const load = useCallback(async () => {
    try {
      setVehicles(await api('/api/vehicles'));
      setLoadError(null);
    } catch (e) {
      setLoadError(e.message === 'Failed to fetch'
        ? `Can't reach the API at ${API} — is uvicorn running?`
        : e.message);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const act = async (fn) => {
    setBusy(true);
    try { await fn(); await load(); } catch (e) { setLoadError(e.message); } finally { setBusy(false); }
  };
  const blacklist = (plate) => act(() => api(`/api/vehicles/${plate}/blacklist`, { method: 'POST' }));
  const unblacklist = (plate) => act(() => api(`/api/vehicles/${plate}/blacklist`, { method: 'DELETE' }));
  const openRegister = (v) => {
    setForm({ plate: v.display || v.plate, owner: v.owner || '', vehicle_type: v.vehicle_type || 'Car' });
    setFormError(null);
    setFormOpen(true);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const submitForm = async (e) => {
    e.preventDefault();
    setFormError(null);
    setBusy(true);
    try {
      await api('/api/vehicles', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(form),
      });
      setForm({ plate: '', owner: '', vehicle_type: 'Car' });
      setFormOpen(false);
      await load();
    } catch (err) {
      setFormError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const analyze = async (file) => {
    if (!file) return;
    const isVideo = file.type.startsWith('video/');
    setAnalysis({ state: 'running', name: file.name, isVideo });
    const data = new FormData();
    data.append('file', file);
    try {
      const result = await api('/api/plates/recognize', { method: 'POST', body: data });
      setAnalysis({ state: 'done', name: file.name, result });
      await load();
    } catch (e) {
      setAnalysis({ state: 'error', name: file.name, error: e.message === 'Failed to fetch' ? `Can't reach the API at ${API}` : e.message });
    }
  };

  const q = query.trim().toUpperCase().replace(/\s+/g, '');
  const shown = vehicles.filter((v) => !q || v.plate.includes(q) || (v.owner || '').toUpperCase().includes(q));
  const count = (reg) => vehicles.filter((v) => v.registration === reg).length;

  return (
    <div className="p-8">
      <div className="grid grid-cols-1 md:grid-cols-4 gap-6 mb-4">
        <StatCard label="Seen in Last 24h" count={vehicles.filter((v) => v.seen_24h > 0).length} colorClass="text-blue-500" />
        <StatCard label="Registered" count={count('REGISTERED')} colorClass="text-emerald-500" />
        <StatCard label="Unknown" count={count('UNKNOWN')} colorClass="text-amber-500" />
        <StatCard label="Blacklisted" count={count('BLACKLISTED')} colorClass="text-red-500" />
      </div>

      <div className="flex items-center gap-6 mb-6 text-xs">
        <span className="text-[#94a3b8] font-medium">Color key:</span>
        <div className="flex items-center gap-1.5"><div className="w-2 h-2 rounded-full bg-emerald-500"></div><span className="text-emerald-500">Registered</span></div>
        <div className="flex items-center gap-1.5"><div className="w-2 h-2 rounded-full bg-amber-500"></div><span className="text-amber-500">Unknown</span></div>
        <div className="flex items-center gap-1.5"><div className="w-2 h-2 rounded-full bg-red-500"></div><span className="text-red-500">Blacklisted</span></div>
      </div>

      {loadError && (
        <div className="mb-6 flex items-center gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-400">
          <AlertCircle className="w-4 h-4 shrink-0" /> {loadError}
          <button onClick={load} className="ml-auto flex items-center gap-1 text-xs text-red-300 hover:text-white"><RefreshCw className="w-3.5 h-3.5" /> Retry</button>
        </div>
      )}

      {/* Photo / video analysis */}
      <div
        onClick={() => analysis.state !== 'running' && fileInput.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => { e.preventDefault(); setDragging(false); analyze(e.dataTransfer.files?.[0]); }}
        className={`rounded-xl border border-dashed p-6 mb-6 flex flex-col items-center justify-center text-center transition-colors ${analysis.state === 'running' ? 'cursor-wait' : 'cursor-pointer'} ${dragging ? 'bg-blue-500/10 border-blue-500' : 'bg-[#141b2d] border-[#1e293b] hover:bg-[#1e293b]/30'}`}
      >
        <input ref={fileInput} type="file" accept="image/*,video/*" className="hidden"
          onChange={(e) => { analyze(e.target.files?.[0]); e.target.value = ''; }} />
        {analysis.state === 'running' ? (
          <>
            <LoaderCircle className="w-6 h-6 text-blue-500 mb-2 animate-spin" />
            <p className="text-blue-400 font-medium text-sm">Reading plates in {analysis.name}…</p>
            <p className="text-[#64748b] text-xs mt-1">{analysis.isVideo ? 'Videos are sampled at 2 frames/s — this can take a minute.' : 'The first run also loads the OCR model.'}</p>
          </>
        ) : (
          <>
            <Upload className="w-6 h-6 text-blue-500 mb-2" />
            <p className="text-blue-400 font-medium text-sm">Plate Recognition <span className="text-[#64748b] font-normal">— drop or choose a photo or video to detect & log number plates</span></p>
          </>
        )}
      </div>

      {analysis.state === 'error' && (
        <div className="mb-6 flex items-center gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-400">
          <AlertCircle className="w-4 h-4 shrink-0" /> {analysis.name}: {analysis.error}
          <button onClick={() => setAnalysis({ state: 'idle' })} className="ml-auto text-red-300 hover:text-white"><X className="w-4 h-4" /></button>
        </div>
      )}

      {analysis.state === 'done' && (
        <div className="bg-[#141b2d] rounded-xl border border-[#1e293b] p-5 mb-6">
          <div className="flex items-center justify-between mb-4">
            <div className="text-sm text-white font-semibold">
              {analysis.name}
              <span className="text-[#64748b] font-normal ml-2">
                {analysis.result.source === 'video'
                  ? `${analysis.result.frames_analyzed} frames from ${analysis.result.duration_s ?? '?'}s of video`
                  : 'photo'} · {(analysis.result.processing_ms / 1000).toFixed(1)}s
                {!analysis.result.logged && ' · not saved (database unavailable)'}
              </span>
            </div>
            <button onClick={() => setAnalysis({ state: 'idle' })} className="text-[#64748b] hover:text-white"><X className="w-4 h-4" /></button>
          </div>
          {analysis.result.plates.length === 0 ? (
            <p className="text-[#94a3b8] text-sm">No number plate found. Try a closer or sharper shot of the plate.</p>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              {analysis.result.annotated_image && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={analysis.result.annotated_image} alt="Detected plates" className="w-full rounded-lg border border-[#1e293b]" />
              )}
              <div className="flex flex-col gap-3">
                {analysis.result.plates.map((p) => (
                  <div key={p.plate} className={`rounded-lg border p-4 ${p.registration === 'BLACKLISTED' ? 'border-red-500/30 bg-red-500/5' : p.registration === 'UNKNOWN' ? 'border-amber-500/30 bg-amber-500/5' : 'border-emerald-500/30 bg-emerald-500/5'}`}>
                    <div className="flex items-center justify-between gap-3">
                      <PlateTag>{p.display}</PlateTag>
                      <RegBadge reg={p.registration} />
                    </div>
                    <div className="mt-3 text-xs text-[#94a3b8] flex flex-wrap gap-x-4 gap-y-1">
                      {p.owner && <span className="text-white">{p.owner}{p.vehicle_type ? ` · ${p.vehicle_type}` : ''}</span>}
                      <span>{Math.round(p.confidence * 100)}% confidence</span>
                      {analysis.result.source === 'video' && <span>seen in {p.frames_seen} frames · first at {p.video_time_s}s</span>}
                      {p.corrections > 0 && <span>{p.corrections} character{p.corrections > 1 ? 's' : ''} corrected</span>}
                    </div>
                    <div className="mt-3">
                      <ActionButtons v={p} busy={busy} onRegister={openRegister}
                        onBlacklist={(plate) => act(async () => { await api(`/api/vehicles/${plate}/blacklist`, { method: 'POST' }); setAnalysis((a) => ({ ...a, result: { ...a.result, plates: a.result.plates.map((x) => x.plate === plate ? { ...x, registration: 'BLACKLISTED' } : x) } })); })}
                        onUnblacklist={(plate) => act(async () => { const r = await api(`/api/vehicles/${plate}/blacklist`, { method: 'DELETE' }); setAnalysis((a) => ({ ...a, result: { ...a.result, plates: a.result.plates.map((x) => x.plate === plate ? { ...x, registration: r.registration } : x) } })); })} />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      <div className="bg-[#141b2d] rounded-xl border border-[#1e293b] flex flex-col mb-6">
        <div className="flex items-center justify-between gap-4 p-4 border-b border-[#1e293b]">
          <button onClick={() => { setFormOpen(!formOpen); setFormError(null); }} className="flex items-center gap-2 text-blue-400 hover:text-blue-300 text-sm font-semibold transition-colors">
            <Plus className="w-4 h-4" />
            Add Known Vehicle to Database
            {formOpen ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
          <div className="flex items-center gap-2 bg-[#0b0f19] border border-[#1e293b] rounded-lg px-3 py-1.5">
            <Search className="w-4 h-4 text-[#64748b]" />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search plate or owner"
              className="bg-transparent text-sm text-white placeholder-[#64748b] outline-none w-48" />
          </div>
        </div>

        {formOpen && (
          <form onSubmit={submitForm} className="p-4 border-b border-[#1e293b] grid grid-cols-1 md:grid-cols-4 gap-3 items-start">
            <input required value={form.plate} onChange={(e) => setForm({ ...form, plate: e.target.value })} placeholder="Plate, e.g. MH 12 AB 1234"
              className="bg-[#0b0f19] border border-[#1e293b] rounded-lg px-3 py-2 text-sm text-white placeholder-[#64748b] outline-none focus:border-blue-500" />
            <input value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })} placeholder="Owner name"
              className="bg-[#0b0f19] border border-[#1e293b] rounded-lg px-3 py-2 text-sm text-white placeholder-[#64748b] outline-none focus:border-blue-500" />
            <select value={form.vehicle_type} onChange={(e) => setForm({ ...form, vehicle_type: e.target.value })}
              className="bg-[#0b0f19] border border-[#1e293b] rounded-lg px-3 py-2 text-sm text-white outline-none focus:border-blue-500">
              {VEHICLE_TYPES.map((t) => <option key={t}>{t}</option>)}
            </select>
            <button disabled={busy} className="bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-sm font-semibold rounded-lg px-4 py-2">Save vehicle</button>
            {formError && <p className="md:col-span-4 text-red-400 text-xs">{formError}</p>}
          </form>
        )}

        <div className="w-full overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[#1e293b] text-[#64748b] text-[10px] tracking-widest font-bold uppercase">
                <th className="p-4 pl-6 font-semibold">License Plate</th>
                <th className="p-4 font-semibold">Owner</th>
                <th className="p-4 font-semibold">Type</th>
                <th className="p-4 font-semibold">Registration</th>
                <th className="p-4 font-semibold">Last Seen</th>
                <th className="p-4 font-semibold">Times Seen</th>
                <th className="p-4 pr-6 font-semibold text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              {shown.length === 0 && (
                <tr><td colSpan={7} className="p-8 text-center text-sm text-[#64748b]">
                  {vehicles.length === 0 ? 'No vehicles yet. Upload a photo or video above, or add a known vehicle.' : 'No vehicles match your search.'}
                </td></tr>
              )}
              {shown.map((v) => (
                <tr key={v.plate} className={`border-b border-[#1e293b]/50 hover:bg-[#1e293b]/30 transition-colors ${v.registration === 'BLACKLISTED' ? 'bg-red-500/5' : v.registration === 'UNKNOWN' ? 'bg-amber-500/5' : ''}`}>
                  <td className="p-4 pl-6"><PlateTag>{v.display}</PlateTag></td>
                  <td className={`p-4 text-sm font-medium ${v.owner ? 'text-white' : 'text-[#94a3b8]'}`}>{v.owner || 'Unknown'}</td>
                  <td className="p-4 text-[#94a3b8] text-sm"><span className="flex items-center gap-2"><Car className="w-4 h-4" /> {v.vehicle_type || '—'}</span></td>
                  <td className="p-4"><RegBadge reg={v.registration} /></td>
                  <td className="p-4 text-[#94a3b8] text-sm">{ago(v.last_seen)}</td>
                  <td className="p-4 text-[#94a3b8] text-sm">{v.times_seen}</td>
                  <td className="p-4 pr-6">
                    <ActionButtons v={v} busy={busy} onBlacklist={blacklist} onUnblacklist={unblacklist} onRegister={openRegister} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
