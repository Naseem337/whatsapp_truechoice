"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface ExecWorkload {
  employee_id: string;
  username: string;
  name: string;
  phone: string;
  branch_id: string;
  branch_name: string;
  active: boolean;
  active_opportunities: number;
  hot_opportunities: number;
  pending_followups: number | null;
  verified_conversions: number;
  last_activity_at: string | null;
}

export default function ExecutivesPage() {
  const [rows, setRows] = useState<ExecWorkload[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    setLoading(true);
    apiFetch<{ executives: ExecWorkload[] }>("/branch/executives")
      .then((d) => {
        setRows(d.executives || []);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load executives"))
      .finally(() => setLoading(false));
  }, []);

  return (
    <Shell title="Sales Executives Workload">
      {() => (
        <div className="space-y-4">
          {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div> : null}
          {loading ? (
            <div className="text-sm text-slate-500">Loading executives…</div>
          ) : rows.length === 0 ? (
            <div className="p-6 bg-white border border-slate-200 rounded-xl text-sm text-slate-500">No active sales executives found in your branch.</div>
          ) : (
            <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                  <tr>
                    <th className="p-3">Executive</th>
                    <th className="p-3">Phone</th>
                    <th className="p-3">Status</th>
                    <th className="p-3">Active Opps</th>
                    <th className="p-3">Hot Opps</th>
                    <th className="p-3">Pending Follow-ups</th>
                    <th className="p-3">Verified Conversions</th>
                    <th className="p-3">Last Activity</th>
                    <th className="p-3">Drill-Down</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.map((ex) => (
                    <tr key={ex.employee_id}>
                      <td className="p-3 font-medium text-slate-900">{ex.name}</td>
                      <td className="p-3 text-slate-600">{ex.phone || "—"}</td>
                      <td className="p-3">
                        <span className="px-2 py-0.5 rounded-full text-xs bg-emerald-50 text-emerald-700">
                          {ex.active ? "Active" : "Inactive"}
                        </span>
                      </td>
                      <td className="p-3 font-semibold">{ex.active_opportunities}</td>
                      <td className="p-3">{ex.hot_opportunities}</td>
                      <td className="p-3 text-slate-400">{ex.pending_followups ?? "N/A (Phase 7)"}</td>
                      <td className="p-3">{ex.verified_conversions}</td>
                      <td className="p-3 text-xs text-slate-500">{ex.last_activity_at ? ex.last_activity_at.slice(0, 16).replace("T", " ") : "—"}</td>
                      <td className="p-3">
                        <Link
                          href={`/opportunities?exec_username=${encodeURIComponent(ex.username)}`}
                          className="px-2.5 py-1 text-xs rounded border border-slate-300 hover:bg-slate-100"
                        >
                          View Opportunities
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Shell>
  );
}
