"use client";

import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport } from "@/lib/api";

interface AiPayload {
  summary: {
    total_requests: number;
    successful_requests: number;
    failed_requests: number;
    fallback_attempts: number;
    recovered_failures: number;
    input_tokens: number;
    output_tokens: number;
    cached_input_tokens: number;
    usage_unknown_count: number;
    usage_coverage_pct: number | null;
    estimated_cost_usd_micros: number | null;
    cost_covered_requests: number;
    cost_unknown_pricing_count: number;
    cost_coverage_pct: number | null;
    avg_latency_ms: number | null;
  };
  cost_disclaimer: string;
  providers: { provider: string; model: string; requests: number; success: number; failed: number; input_tokens: number; output_tokens: number; estimated_cost_usd_micros: number | null; unknown_pricing_count: number; unknown_usage_count: number }[];
  failures: { event_id: string; provider: string; model: string; number_id: string; error_category: string; safe_error_summary: string; created_at: string }[];
}

interface WaPayload {
  accounts: {
    number_id: string;
    label: string;
    display_phone: string;
    config_status: string;
    assigned_mm: { mm_name: string } | null;
    conversation_count: number;
    unread_conversation_count: number;
    inbound_messages: number;
    ai_outbound_messages: number;
    human_outbound_messages: number;
    delivery_failures: number;
    pending_assistance_count: number;
    last_recorded_activity: string | null;
  }[];
  unresolved_attribution_count: number;
}

export default function AiAnalyticsPage() {
  const [preset, setPreset] = useState("last_30_days");
  const [providerF, setProviderF] = useState("");
  const [numberF, setNumberF] = useState("");
  const [ai, setAi] = useState<AiPayload | null>(null);
  const [wa, setWa] = useState<WaPayload | null>(null);
  const [err, setErr] = useState("");

  async function load() {
    setErr("");
    try {
      const p = new URLSearchParams({ preset });
      if (providerF) p.set("provider", providerF);
      if (numberF) p.set("number_id", numberF);
      const [aRes, wRes] = await Promise.all([
        apiFetch<AiPayload>(`/analytics/ai?${p.toString()}`),
        apiFetch<WaPayload>(`/analytics/whatsapp?${p.toString()}`),
      ]);
      setAi(aRes);
      setWa(wRes);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to load AI & WhatsApp analytics");
    }
  }

  useEffect(() => {
    load();
  }, [preset, providerF, numberF]);

  const s = ai?.summary;
  const fmtUsd = (m: number | null | undefined) => (m === null || m === undefined ? "Unavailable" : `$${(m / 1_000_000).toFixed(6)}`);

  return (
    <Shell title="AI & WhatsApp Operational Monitoring">
      {() => (
        <div className="space-y-4 text-xs">
          <div className="bg-white border rounded-xl p-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <select aria-label="Date preset" value={preset} onChange={(e) => setPreset(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
                <option value="today">Today</option>
                <option value="last_7_days">Last 7 days</option>
                <option value="last_30_days">Last 30 days</option>
                <option value="this_month">This month</option>
              </select>
              <input value={providerF} onChange={(e) => setProviderF(e.target.value)} placeholder="Filter provider (e.g. deepseek)…" className="px-2.5 py-1.5 border rounded-lg" />
              <select aria-label="WhatsApp account filter" value={numberF} onChange={(e) => setNumberF(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
                <option value="">All Authorized Accounts</option>
                {(wa?.accounts || []).map((a) => (
                  <option key={a.number_id} value={a.number_id}>{a.label} ({a.display_phone})</option>
                ))}
              </select>
              <button type="button" onClick={load} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-medium">Apply</button>
            </div>
            <button
              type="button"
              onClick={() => downloadExport(`/analytics/export?dataset=ai_providers&preset=${encodeURIComponent(preset)}&format=csv`, "ai-providers.csv").catch((e) => setErr(e.message))}
              className="px-3 py-1.5 border rounded-lg font-medium"
            >
              Export AI CSV
            </button>
          </div>

          {ai ? (
            <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-900">
              {ai.cost_disclaimer} Monitoring only — global AI settings and provider credentials are protected.
            </div>
          ) : null}
          {err ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl">{err}</div> : null}

          {s ? (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="bg-white border rounded-xl p-3"><div className="text-slate-500">Provider Requests</div><div className="text-xl font-bold">{s.total_requests}</div><div className="text-[11px] text-slate-400">{s.successful_requests} ok / {s.failed_requests} failed</div></div>
              <div className="bg-white border rounded-xl p-3"><div className="text-slate-500">Recorded Input / Output Tokens</div><div className="text-lg font-bold">{s.input_tokens.toLocaleString()} / {s.output_tokens.toLocaleString()}</div><div className="text-[11px] text-slate-400">Usage coverage: {s.usage_coverage_pct !== null ? `${s.usage_coverage_pct}%` : "N/A"} ({s.usage_unknown_count} unknown)</div></div>
              <div className="bg-white border rounded-xl p-3"><div className="text-slate-500">Estimated Provider Cost</div><div className="text-xl font-bold">{fmtUsd(s.estimated_cost_usd_micros)}</div><div className="text-[11px] text-slate-400">Missing pricing: {s.cost_unknown_pricing_count}</div></div>
              <div className="bg-white border rounded-xl p-3"><div className="text-slate-500">Avg Latency</div><div className="text-xl font-bold">{s.avg_latency_ms !== null ? `${s.avg_latency_ms} ms` : "Not recorded"}</div><div className="text-[11px] text-slate-400">Fallbacks: {s.fallback_attempts} (Recovered: {s.recovered_failures})</div></div>
            </div>
          ) : null}

          <div className="bg-white border rounded-xl p-4 space-y-2">
            <div className="font-bold text-sm">Provider & Model Breakdown</div>
            <table className="w-full text-left border-collapse">
              <thead className="bg-slate-50 border-b"><tr><th className="p-2">Provider</th><th className="p-2">Model</th><th className="p-2">Req (Ok/Fail)</th><th className="p-2">Tokens In/Out</th><th className="p-2">Est. Cost (USD)</th></tr></thead>
              <tbody className="divide-y">
                {(ai?.providers || []).map((p, i) => (
                  <tr key={i}>
                    <td className="p-2 font-medium">{p.provider}</td>
                    <td className="p-2">{p.model}</td>
                    <td className="p-2">{p.requests} ({p.success}/{p.failed})</td>
                    <td className="p-2">{p.input_tokens.toLocaleString()} / {p.output_tokens.toLocaleString()}</td>
                    <td className="p-2">{fmtUsd(p.estimated_cost_usd_micros)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="bg-white border rounded-xl p-4 space-y-2">
            <div className="font-bold text-sm">WhatsApp Account Monitoring (Unresolved attribution: {wa?.unresolved_attribution_count ?? 0})</div>
            <div className="space-y-2">
              {(wa?.accounts || []).map((a) => (
                <div key={a.number_id} className="p-3 border rounded-lg flex flex-wrap justify-between gap-2">
                  <div>
                    <div className="font-semibold">{a.label} ({a.display_phone}) — Config: {a.config_status}</div>
                    <div className="text-slate-500">Assigned MM: {a.assigned_mm?.mm_name || "Unassigned"} · Last recorded activity: {a.last_recorded_activity || "None"}</div>
                  </div>
                  <div className="text-right">
                    <div>Convs: {a.conversation_count} (Unread: {a.unread_conversation_count})</div>
                    <div>In: {a.inbound_messages} · AI Out: {a.ai_outbound_messages} · Human Out: {a.human_outbound_messages} · Failures: {a.delivery_failures}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="bg-white border rounded-xl p-4 space-y-2">
            <div className="font-bold text-sm">Recorded AI Failures (Sanitized)</div>
            {(ai?.failures || []).length === 0 ? <div className="text-slate-400">No recorded failures in period.</div> : (
              <div className="space-y-1.5">
                {ai!.failures.map((f) => (
                  <div key={f.event_id} className="p-2 border rounded bg-red-50/40">
                    <span className="font-semibold text-red-700">{f.error_category}</span> · {f.provider} {f.model} · {f.safe_error_summary} <span className="text-slate-400">({f.created_at.slice(0, 16)})</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </Shell>
  );
}
