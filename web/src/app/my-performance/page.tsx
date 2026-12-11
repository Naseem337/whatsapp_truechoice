"use client";

import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

export default function MyPerformancePage() {
  const [preset, setPreset] = useState("last_30_days");
  const [data, setData] = useState<{ name: string; role: string; branch_name: string; metrics: Record<string, number | null>; date_range: { date_from: string; date_to: string } } | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    setErr("");
    apiFetch<{ name: string; role: string; branch_name: string; metrics: Record<string, number | null>; date_range: { date_from: string; date_to: string } }>(`/analytics/me?preset=${encodeURIComponent(preset)}`)
      .then(setData)
      .catch((e: unknown) => setErr(e instanceof Error ? e.message : "Failed to load personal performance"));
  }, [preset]);

  return (
    <Shell title="My Performance">
      {() => (
        <div className="space-y-4 text-xs">
          <div className="bg-white border rounded-xl p-3 flex items-center justify-between">
            <div>
              <div className="font-bold text-sm text-slate-900">{data?.name || "My Performance"}</div>
              <div className="text-slate-500">{data ? `${data.role} · ${data.date_range.date_from} to ${data.date_range.date_to}` : "Loading…"}</div>
            </div>
            <select aria-label="Date preset" value={preset} onChange={(e) => setPreset(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
              <option value="today">Today</option>
              <option value="last_7_days">Last 7 days</option>
              <option value="last_30_days">Last 30 days</option>
              <option value="this_month">This month</option>
            </select>
          </div>
          {err ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl">{err}</div> : null}
          {data ? (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              {Object.entries(data.metrics).map(([k, v]) => (
                <div key={k} className="bg-white border rounded-xl p-3">
                  <div className="text-slate-500 capitalize">{k.replace(/_/g, " ")}</div>
                  <div className="text-xl font-bold text-slate-900 mt-1">
                    {v === null ? "Not recorded" : k.includes("paise") ? `₹${Math.round(v / 100).toLocaleString()}` : v}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      )}
    </Shell>
  );
}
