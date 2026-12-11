"use client";

import { useEffect, useRef, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport } from "@/lib/api";

interface BranchRow {
  branch_id: string;
  branch_name: string;
  responsible_bm: { employee_id: string; name: string; username: string } | null;
  active_executives: number;
  current_assigned_opportunities: number;
  period_assignments: number;
  hot_opportunities: number;
  vehicle_unavailable_opportunities: number;
  contact_activity: number;
  pending_followups: number;
  overdue_followups: number;
  showroom_visits: number;
  test_drives: number;
  submitted_sales: number;
  pending_verification: number;
  rejected_submissions: number;
  verified_sales: number;
  verified_sale_amount_paise: number;
  missing_amount_count: number;
  available_vehicles: number;
  reserved_vehicles: number;
  sold_vehicles: number;
  unresolved_support_requests: number;
}

export default function BranchesPage() {
  const [preset, setPreset] = useState("last_30_days");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [q, setQ] = useState("");
  const [sortBy, setSortBy] = useState("verified_sales");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [items, setItems] = useState<BranchRow[]>([]);
  const [detail, setDetail] = useState<{ branch: BranchRow; executives: { employee_id: string; name: string; metrics: Record<string, number> }[] } | null>(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);
  const seqRef = useRef(0);

  async function load(pNum = page) {
    const seq = ++seqRef.current;
    setLoading(true);
    setErr("");
    try {
      const p = new URLSearchParams({ preset, sort_by: sortBy, page: String(pNum), page_size: "25" });
      if (dateFrom && dateTo) {
        p.set("date_from", dateFrom);
        p.set("date_to", dateTo);
      }
      if (q.trim()) p.set("q", q.trim());
      const res = await apiFetch<{ items: BranchRow[]; total_pages: number }>(`/analytics/branches?${p.toString()}`);
      if (seq !== seqRef.current) return;
      setItems(res.items || []);
      setTotalPages(res.total_pages || 1);
    } catch (e: unknown) {
      if (seq !== seqRef.current) return;
      setErr(e instanceof Error ? e.message : "Failed to load branch analytics");
    } finally {
      if (seq === seqRef.current) setLoading(false);
    }
  }

  useEffect(() => {
    load(1);
    setPage(1);
  }, [preset, sortBy]);

  async function openBranch(bid: string) {
    try {
      const res = await apiFetch<{ branch: BranchRow; executives: { employee_id: string; name: string; metrics: Record<string, number> }[] }>(
        `/analytics/branches/${encodeURIComponent(bid)}?preset=${encodeURIComponent(preset)}`
      );
      setDetail(res);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to load branch detail");
    }
  }

  return (
    <Shell title="Branch Performance">
      {() => (
        <div className="space-y-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2 bg-white border rounded-xl p-3">
            <div className="flex flex-wrap items-center gap-2">
              <select aria-label="Date preset" value={preset} onChange={(e) => setPreset(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
                <option value="today">Today</option>
                <option value="last_7_days">Last 7 days</option>
                <option value="last_30_days">Last 30 days</option>
                <option value="this_month">This month</option>
              </select>
              <select aria-label="Sort branches" value={sortBy} onChange={(e) => setSortBy(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
                <option value="verified_sales">Sort: Verified Sales</option>
                <option value="period_assignments">Sort: Assignments</option>
                <option value="current_assigned_opportunities">Sort: Active Opps</option>
                <option value="available_vehicles">Sort: Available Stock</option>
                <option value="branch_name">Sort: Name</option>
              </select>
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search branch…" className="px-2.5 py-1.5 border rounded-lg" />
              <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="px-2 py-1.5 border rounded-lg" />
              <input type="date" aria-label="To date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="px-2 py-1.5 border rounded-lg" />
              <button type="button" onClick={() => load(1)} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-medium">Search</button>
            </div>
            <button
              type="button"
              onClick={() => downloadExport(`/analytics/export?dataset=branches&preset=${encodeURIComponent(preset)}&format=csv`, "branches.csv").catch((e) => setErr(e.message))}
              className="px-3 py-1.5 border rounded-lg font-medium hover:bg-slate-50"
            >
              Export CSV
            </button>
          </div>

          {err ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl">{err}</div> : null}

          <div className="bg-white border rounded-xl overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-slate-50 border-b text-slate-600">
                <tr>
                  <th className="p-3">Branch</th>
                  <th className="p-3">Responsible BM</th>
                  <th className="p-3">Execs</th>
                  <th className="p-3">Active / Assigned</th>
                  <th className="p-3">Follow-ups (Overdue)</th>
                  <th className="p-3">Submitted / Pending / Rej</th>
                  <th className="p-3">Verified (Amount)</th>
                  <th className="p-3">Stock (Avail/Res/Sold)</th>
                  <th className="p-3">Support</th>
                  <th className="p-3"></th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((b) => (
                  <tr key={b.branch_id} className="hover:bg-slate-50">
                    <td className="p-3 font-semibold text-slate-900">{b.branch_name} <div className="text-[11px] font-normal text-slate-400">{b.branch_id}</div></td>
                    <td className="p-3">{b.responsible_bm?.name || "Unassigned"}</td>
                    <td className="p-3">{b.active_executives}</td>
                    <td className="p-3">{b.current_assigned_opportunities} / {b.period_assignments}</td>
                    <td className="p-3">{b.pending_followups} ({b.overdue_followups})</td>
                    <td className="p-3">{b.submitted_sales} / {b.pending_verification} / {b.rejected_submissions}</td>
                    <td className="p-3 font-semibold text-emerald-700">
                      {b.verified_sales} (₹{Math.round((b.verified_sale_amount_paise || 0) / 100).toLocaleString()})
                    </td>
                    <td className="p-3">{b.available_vehicles} / {b.reserved_vehicles} / {b.sold_vehicles}</td>
                    <td className="p-3">{b.unresolved_support_requests}</td>
                    <td className="p-3">
                      <button type="button" onClick={() => openBranch(b.branch_id)} className="px-2.5 py-1 border rounded hover:bg-slate-100 font-medium">Drill-down</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {detail ? (
            <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
              <div className="bg-white rounded-2xl border max-w-2xl w-full max-h-[90vh] overflow-y-auto p-5 space-y-3">
                <div className="flex justify-between items-center border-b pb-2">
                  <div className="font-bold text-sm">{detail.branch.branch_name} — Executive Workload</div>
                  <button type="button" onClick={() => setDetail(null)} className="px-2.5 py-1 border rounded">Close</button>
                </div>
                <div className="space-y-2">
                  {detail.executives.map((ex) => (
                    <div key={ex.employee_id} className="p-3 border rounded-lg flex justify-between">
                      <span className="font-semibold">{ex.name}</span>
                      <span>Active: {ex.metrics.current_active_opportunities} · Contacts: {ex.metrics.contact_attempts} · Verified Sales: {ex.metrics.verified_sales}</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : null}
        </div>
      )}
    </Shell>
  );
}
