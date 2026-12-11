"use client";

import { useEffect, useRef, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport } from "@/lib/api";

interface EmpRow {
  employee_id: string;
  username: string;
  name: string;
  role: string;
  branch_name: string;
  active: boolean;
  metrics: Record<string, number | null>;
}

interface RankRow {
  employee_id: string;
  name: string;
  branch_name: string;
  value: number;
}

export default function EmployeesPage() {
  const [roleFilter, setRoleFilter] = useState("sales_executive");
  const [preset, setPreset] = useState("last_30_days");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [items, setItems] = useState<EmpRow[]>([]);
  const [rankings, setRankings] = useState<Record<string, RankRow[]>>({});
  const [err, setErr] = useState("");
  const seqRef = useRef(0);

  async function load(pNum = page) {
    const seq = ++seqRef.current;
    setErr("");
    try {
      const p = new URLSearchParams({ preset, role_filter: roleFilter, page: String(pNum), page_size: "25" });
      if (dateFrom && dateTo) {
        p.set("date_from", dateFrom);
        p.set("date_to", dateTo);
      }
      if (q.trim()) p.set("q", q.trim());
      const res = await apiFetch<{ items: EmpRow[]; rankings: Record<string, RankRow[]>; total_pages: number }>(`/analytics/employees?${p.toString()}`);
      if (seq !== seqRef.current) return;
      setItems(res.items || []);
      setRankings(res.rankings || {});
      setTotalPages(res.total_pages || 1);
    } catch (e: unknown) {
      if (seq !== seqRef.current) return;
      setErr(e instanceof Error ? e.message : "Failed to load employee analytics");
    }
  }

  useEffect(() => {
    load(1);
    setPage(1);
  }, [roleFilter, preset]);

  return (
    <Shell title="Employee Performance & Independent Rankings">
      {(me) => (
        <div className="space-y-4 text-xs">
          <div className="bg-white border rounded-xl p-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {(["sales_executive", "branch_manager", ...(me.user.is_admin ? ["marketing_manager"] : [])] as string[]).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setRoleFilter(r)}
                  className={`px-3 py-1.5 rounded-lg border font-medium ${roleFilter === r ? "bg-zinc-900 text-white border-zinc-900" : "bg-white text-slate-700"}`}
                >
                  {r.replace("_", " ").replace(/\b\w/g, (c) => c.toUpperCase())}
                </button>
              ))}
              <select aria-label="Date preset" value={preset} onChange={(e) => setPreset(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
                <option value="today">Today</option>
                <option value="last_7_days">Last 7 days</option>
                <option value="last_30_days">Last 30 days</option>
                <option value="this_month">This month</option>
              </select>
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search employee…" className="px-2.5 py-1.5 border rounded-lg" />
              <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="px-2 py-1.5 border rounded-lg" />
              <input type="date" aria-label="To date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="px-2 py-1.5 border rounded-lg" />
              <button type="button" onClick={() => load(1)} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-medium">Search</button>
            </div>
            <button
              type="button"
              onClick={() => downloadExport(`/analytics/export?dataset=employees&role_filter=${encodeURIComponent(roleFilter)}&preset=${encodeURIComponent(preset)}&format=csv`, "employees.csv").catch((e) => setErr(e.message))}
              className="px-3 py-1.5 border rounded-lg font-medium hover:bg-slate-50"
            >
              Export CSV
            </button>
          </div>

          <div className="p-2.5 rounded-lg bg-slate-50 border text-slate-600">
            Rankings are displayed independently per metric within comparable roles (no combined performance score or incentive calculation).
          </div>

          {err ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl">{err}</div> : null}

          <div className="grid md:grid-cols-3 gap-3">
            {roleFilter === "sales_executive" ? (
              <>
                <RankCard title="Verified Sales (Exec)" rows={rankings.sales_executive_verified_sales || []} />
                <RankCard title="Contact Activity (Exec)" rows={rankings.sales_executive_contact_activity || []} />
                <RankCard title="Follow-ups Completed (Exec)" rows={rankings.sales_executive_followups_completed || []} />
              </>
            ) : roleFilter === "marketing_manager" ? (
              <>
                <RankCard title="Unique Opportunities Forwarded (MM)" rows={rankings.marketing_manager_unique_forwarded || []} />
                <RankCard title="Attributed Verified Sales (MM)" rows={rankings.marketing_manager_verified_sales || []} />
              </>
            ) : (
              <>
                <RankCard title="Support Resolved (BM)" rows={rankings.branch_manager_support_resolved || []} />
                <RankCard title="Verification Turnaround Min (BM)" rows={rankings.branch_manager_verification_turnaround_min || []} />
              </>
            )}
          </div>

          <div className="bg-white border rounded-xl overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-slate-50 border-b text-slate-600">
                <tr>
                  <th className="p-3">Employee</th>
                  <th className="p-3">Branch</th>
                  <th className="p-3">Status</th>
                  <th className="p-3">Metrics</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((e) => (
                  <tr key={e.employee_id}>
                    <td className="p-3 font-semibold">{e.name} <div className="text-[11px] font-normal text-slate-400">{e.employee_id} · {e.role}</div></td>
                    <td className="p-3">{e.branch_name || "—"}</td>
                    <td className="p-3">{e.active ? "Active" : "Inactive"}</td>
                    <td className="p-3">
                      <div className="flex flex-wrap gap-2">
                        {Object.entries(e.metrics).map(([k, v]) => (
                          <span key={k} className="px-2 py-0.5 bg-slate-100 rounded text-[11px]">
                            {k.replace(/_/g, " ")}: <strong>{v === null ? "N/A" : v}</strong>
                          </span>
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Shell>
  );
}

function RankCard({ title, rows }: { title: string; rows: RankRow[] }) {
  return (
    <div className="bg-white border rounded-xl p-3 space-y-1.5">
      <div className="font-bold text-slate-800">{title}</div>
      {rows.length === 0 ? (
        <div className="text-slate-400">No recorded data</div>
      ) : (
        rows.slice(0, 5).map((r, i) => (
          <div key={r.employee_id} className="flex justify-between border-b border-slate-100 pb-1">
            <span>#{i + 1} {r.name} {r.branch_name ? `(${r.branch_name})` : ""}</span>
            <strong>{r.value}</strong>
          </div>
        ))
      )}
    </div>
  );
}
