"use client";

import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface AuditRow {
  audit_id: string;
  actor_name: string;
  actor_role: string;
  action: string;
  lead_id: string;
  vehicle_id: string;
  branch_id: string;
  previous_value: string;
  updated_value: string;
  remarks: string;
  created_at: string;
}

export default function AuditLogsPage() {
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ items: AuditRow[]; total: number; total_pages: number } | null>(null);
  const [err, setErr] = useState("");

  async function load(p = page) {
    setErr("");
    try {
      const qs = new URLSearchParams({ page: String(p), page_size: "25" });
      if (actor.trim()) qs.set("actor", actor.trim());
      if (action.trim()) qs.set("action", action.trim());
      if (q.trim()) qs.set("q", q.trim());
      const res = await apiFetch<{ items: AuditRow[]; total: number; total_pages: number }>(`/audit-logs?${qs.toString()}`);
      setData(res);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to load audit logs");
    }
  }

  useEffect(() => {
    load(1);
  }, []);

  return (
    <Shell title="System Audit Logs (Read-Only)">
      {() => (
        <div className="space-y-4 text-xs">
          <div className="bg-white border rounded-xl p-3 flex flex-wrap items-center gap-2">
            <input value={actor} onChange={(e) => setActor(e.target.value)} placeholder="Filter actor…" className="px-2.5 py-1.5 border rounded-lg" />
            <input value={action} onChange={(e) => setAction(e.target.value)} placeholder="Filter action (e.g. sale.verify)…" className="px-2.5 py-1.5 border rounded-lg" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search lead, vehicle, remarks…" className="px-2.5 py-1.5 border rounded-lg" />
            <button type="button" onClick={() => { setPage(1); load(1); }} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-medium">Filter</button>
          </div>

          {err ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl">{err}</div> : null}

          <div className="bg-white border rounded-xl overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-slate-50 border-b text-slate-600">
                <tr>
                  <th className="p-3">Timestamp</th>
                  <th className="p-3">Actor</th>
                  <th className="p-3">Action</th>
                  <th className="p-3">Entity</th>
                  <th className="p-3">Change / Remarks</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {(data?.items || []).map((a) => (
                  <tr key={a.audit_id}>
                    <td className="p-3 whitespace-nowrap text-slate-500">{a.created_at.slice(0, 19).replace("T", " ")}</td>
                    <td className="p-3 font-medium">{a.actor_name} <span className="text-slate-400">({a.actor_role})</span></td>
                    <td className="p-3 font-mono">{a.action}</td>
                    <td className="p-3">{a.lead_id || a.vehicle_id || a.branch_id || "—"}</td>
                    <td className="p-3">{a.previous_value ? `${a.previous_value} → ${a.updated_value}` : a.updated_value} {a.remarks ? `(${a.remarks})` : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {data && data.total_pages > 1 ? (
            <div className="flex justify-between items-center">
              <button disabled={page <= 1} onClick={() => { setPage(page - 1); load(page - 1); }} className="px-3 py-1 border rounded disabled:opacity-40">Prev</button>
              <span>Page {page} of {data.total_pages} ({data.total} records)</span>
              <button disabled={page >= data.total_pages} onClick={() => { setPage(page + 1); load(page + 1); }} className="px-3 py-1 border rounded disabled:opacity-40">Next</button>
            </div>
          ) : null}
        </div>
      )}
    </Shell>
  );
}
