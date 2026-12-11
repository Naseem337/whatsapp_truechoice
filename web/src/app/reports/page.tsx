"use client";

import { useEffect, useState } from "react";
import AccessDenied from "@/components/AccessDenied";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, MeResponse } from "@/lib/api";

interface ReportsRes {
  date_from: string;
  date_to: string;
  leads_source_score: [string, string, number][];
  marketing_calls: [number, number, number, number][];
  conversion_funnel: [string, number][];
  sales_breakdown: [string, string, string, number, number][];
  lost_reasons: [string, number][];
  stock_aging: [string, string, string, string, number, number][];
  auto_match_funnel: [string, number][];
  audit_logs: { username: string; role: string; what: string; fmt: string; filters: string; row_count: number; created_at: string }[];
}

interface BranchReportsRes {
  branch_id: string;
  branch_name: string;
  date_from: string;
  date_to: string;
  opportunities_by_priority: [string, number][];
  opportunities_by_status: [string, number][];
  assignments_by_mm: [string, number][];
  assignments_by_exec: [string, number][];
  executive_workload: [string, number, number, number][];
  assignment_activity_over_time: [string, number][];
  verified_conversions: [string, string, string, number, string][];
  unverified_sales_count: number;
  lost_opportunities: [string, string, string, string, string][];
}

function BranchReportsBody() {
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [data, setData] = useState<BranchReportsRes | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const qs = new URLSearchParams();
    if (dateFrom) qs.set("date_from", dateFrom);
    if (dateTo) qs.set("date_to", dateTo);
    apiFetch<BranchReportsRes>(`/branch/reports?${qs}`)
      .then((d) => {
        setData(d);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load branch reports"));
  }, [dateFrom, dateTo]);

  function exp(table: string, fmt: "csv" | "xlsx") {
    const qs = new URLSearchParams({ table, format: fmt, date_from: dateFrom, date_to: dateTo });
    downloadExport(`/branch/reports/export?${qs}`, `branch-report-${table}.${fmt}`);
  }

  if (error) return <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div>;
  if (!data) return <div className="text-sm text-slate-500">Loading branch reports…</div>;

  const sections: { id: string; title: string; cols: string[]; rows: (string | number)[][] }[] = [
    { id: "opportunities_by_priority", title: "Opportunities by Priority", cols: ["Priority", "Count"], rows: data.opportunities_by_priority },
    { id: "opportunities_by_status", title: "Opportunities by Status", cols: ["Status", "Count"], rows: data.opportunities_by_status },
    { id: "assignments_by_mm", title: "Assignments by Marketing Manager", cols: ["Marketing Manager", "Count"], rows: data.assignments_by_mm },
    { id: "assignments_by_exec", title: "Assignments by Sales Executive", cols: ["Sales Executive", "Count"], rows: data.assignments_by_exec },
    { id: "executive_workload", title: "Executive Workload", cols: ["Executive", "Active", "Hot", "Verified Conversions"], rows: data.executive_workload },
    { id: "assignment_activity_over_time", title: "Assignment Activity Over Time", cols: ["Date", "Assignments"], rows: data.assignment_activity_over_time },
    { id: "verified_conversions", title: `Verified Conversions (${data.unverified_sales_count} unverified excluded)`, cols: ["Sale ID", "Opportunity", "Vehicle", "Value (INR)", "Verified At"], rows: data.verified_conversions },
    { id: "lost_opportunities", title: "Lost Opportunities", cols: ["Opportunity", "Customer", "Vehicle", "Notes", "Date"], rows: data.lost_opportunities },
  ];

  return (
    <div className="space-y-6">
      <div className="flex gap-2 bg-white p-3 rounded-xl border border-slate-200 flex-wrap items-center justify-between">
        <div className="text-sm font-semibold text-slate-800">Branch: {data.branch_name}</div>
        <div className="flex gap-2 items-center">
          <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm" />
          <input type="date" aria-label="To date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm" />
        </div>
      </div>

      <div className="grid md:grid-cols-2 gap-4">
        {sections.map((sec) => (
          <section key={sec.id} className="bg-white border border-slate-200 rounded-xl overflow-hidden">
            <div className="p-3 border-b flex justify-between items-center bg-slate-50">
              <h2 className="font-semibold text-sm">{sec.title}</h2>
              <div className="space-x-1">
                <button onClick={() => exp(sec.id, "csv")} className="px-2 py-1 text-xs border rounded bg-white">CSV</button>
                <button onClick={() => exp(sec.id, "xlsx")} className="px-2 py-1 text-xs border rounded bg-white">Excel</button>
              </div>
            </div>
            <table className="w-full text-xs text-left">
              <thead className="border-b text-slate-500"><tr>{sec.cols.map((c) => <th key={c} className="p-2">{c}</th>)}</tr></thead>
              <tbody className="divide-y divide-slate-100">
                {sec.rows.length === 0 ? (
                  <tr><td colSpan={sec.cols.length} className="p-3 text-slate-400">No records in range.</td></tr>
                ) : (
                  sec.rows.map((r, i) => <tr key={i}>{r.map((cell, j) => <td key={j} className="p-2">{String(cell)}</td>)}</tr>)
                )}
              </tbody>
            </table>
          </section>
        ))}
      </div>
    </div>
  );
}

export default function ReportsPage() {
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [data, setData] = useState<ReportsRes | null>(null);

  useEffect(() => {
    const qs = new URLSearchParams({ date_from: dateFrom, date_to: dateTo });
    apiFetch<ReportsRes>(`/reports?${qs}`).then((d) => {
      setData(d);
      if (!dateFrom) setDateFrom(d.date_from);
      if (!dateTo) setDateTo(d.date_to);
    }).catch(() => {});
  }, [dateFrom, dateTo]);

  function exp(table: string, fmt: "csv" | "xlsx") {
    const df = data?.date_from || dateFrom;
    const dt = data?.date_to || dateTo;
    downloadExport(`/reports/export?table=${table}&format=${fmt}&date_from=${df}&date_to=${dt}`, `report-${table}.${fmt}`);
  }

  return (
    <Shell title="Reports">
      {(me: MeResponse) =>
        me.user.role === "branch_manager" || me.user.role === "sales_manager" ? (
          <BranchReportsBody />
        ) : !me.user.is_admin ? (
          <AccessDenied
            title="Reports Restricted"
            message="Reports access is restricted to Admin and Branch Manager."
          />
        ) : !data ? (
          <div className="text-sm text-slate-500">Loading reports…</div>
        ) : (
          <div className="space-y-6">
            <div className="flex gap-2 bg-white p-3 rounded-xl border border-slate-200 flex-wrap items-center">
              <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm" />
              <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm" />
            </div>

            <div className="grid md:grid-cols-2 gap-4">
              {[
                { id: "leads_source_score", title: "Leads by source & score", cols: ["Source", "Score", "Count"], rows: data.leads_source_score },
                { id: "marketing_calls", title: "Marketing calls", cols: ["Made", "Connected", "Rate %", "Avg 1st call (m)"], rows: data.marketing_calls },
                { id: "conversion_funnel", title: "Conversion funnel", cols: ["Stage", "Count"], rows: data.conversion_funnel },
                { id: "auto_match_funnel", title: "Auto-match funnel", cols: ["Step", "Count"], rows: data.auto_match_funnel },
                { id: "sales_breakdown", title: "Sales breakdown", cols: ["Branch", "Exec", "Model", "Sold", "Revenue"], rows: data.sales_breakdown },
                { id: "lost_reasons", title: "Lost reasons", cols: ["Reason", "Count"], rows: data.lost_reasons },
              ].map((sec) => (
                <section key={sec.id} className="bg-white border border-slate-200 rounded-xl overflow-hidden">
                  <div className="p-3 border-b flex justify-between items-center bg-slate-50">
                    <h2 className="font-semibold text-sm">{sec.title}</h2>
                    <div className="space-x-1">
                      <button onClick={() => exp(sec.id, "csv")} className="px-2 py-1 text-xs border rounded bg-white">CSV</button>
                      <button onClick={() => exp(sec.id, "xlsx")} className="px-2 py-1 text-xs border rounded bg-white">Excel</button>
                    </div>
                  </div>
                  <table className="w-full text-xs text-left">
                    <thead className="border-b text-slate-500"><tr>{sec.cols.map((c) => <th key={c} className="p-2">{c}</th>)}</tr></thead>
                    <tbody className="divide-y divide-slate-100">
                      {sec.rows.map((r, i) => <tr key={i}>{r.map((cell, j) => <td key={j} className="p-2">{String(cell)}</td>)}</tr>)}
                    </tbody>
                  </table>
                </section>
              ))}
            </div>

            {me.user.is_admin ? (
              <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
                <div className="p-3 border-b bg-slate-50 font-semibold text-sm">Export Audit Log</div>
                <table className="w-full text-xs text-left">
                  <thead className="border-b text-slate-500"><tr><th className="p-2">When</th><th className="p-2">User</th><th className="p-2">Export</th><th className="p-2">Format</th><th className="p-2">Rows</th></tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    {data.audit_logs.map((a, i) => (
                      <tr key={i}><td className="p-2">{a.created_at.slice(0, 16)}</td><td className="p-2">{a.username}</td><td className="p-2">{a.what}</td><td className="p-2">{a.fmt}</td><td className="p-2">{a.row_count}</td></tr>
                    ))}
                  </tbody>
                </table>
              </section>
            ) : null}
          </div>
        )
      }
    </Shell>
  );
}
