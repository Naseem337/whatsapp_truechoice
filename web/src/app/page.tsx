"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, MeResponse } from "@/lib/api";

interface OverviewPayload {
  overview: {
    leads_today: number;
    hot: number;
    warm: number;
    cold: number;
    followups: number;
    overdue: number;
    sold_month: number;
    sla_count: number;
    forwarded: number;
  };
}

interface BranchOverviewPayload {
  branch_id: string;
  branch_name: string;
  counts: {
    active_opportunities: number;
    hot_opportunities: number;
    new_assignments_today: number;
    assignments_in_range: number;
    active_executives: number;
    available_branch_inventory: number;
    pending_followups: number | null;
    followups_due_today?: number | null;
    overdue_followups: number | null;
    scheduled_visits_test_drives: number;
    bookings: number;
    verified_conversions: number;
    lost_cancelled_opportunities: number;
    pending_handoffs: number;
  };
  unsupported_metrics: string[];
  executives: {
    employee_id: string;
    username: string;
    name: string;
    phone: string;
    active_opportunities: number;
    hot_opportunities: number;
    verified_conversions: number;
  }[];
  recent_activity: {
    assignment_id: string;
    lead_id: string;
    event_type: string;
    customer_name: string;
    vehicle_title: string;
    original_mm_name: string;
    from_exec_name: string;
    to_exec_name: string;
    actor_name: string;
    reason: string;
    created_at: string;
  }[];
}

function BranchOverviewBody() {
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [data, setData] = useState<BranchOverviewPayload | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    const qs = new URLSearchParams();
    if (dateFrom) qs.set("date_from", dateFrom);
    if (dateTo) qs.set("date_to", dateTo);
    const q = qs.toString() ? `?${qs.toString()}` : "";
    apiFetch<BranchOverviewPayload>(`/branch/overview${q}`)
      .then((res) => {
        setData(res);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load branch overview"))
      .finally(() => setLoading(false));
  }, [dateFrom, dateTo]);

  useEffect(() => {
    load();
  }, [load]);

  if (error) return <div className="p-4 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div>;
  if (loading && !data) return <div className="text-sm text-slate-500">Loading branch overview…</div>;
  if (!data) return null;

  const c = data.counts;
  const cards = [
    { label: "Active Opportunities", value: c.active_opportunities, href: "/opportunities" },
    { label: "Hot Opportunities", value: c.hot_opportunities, href: "/opportunities?priority=hot" },
    { label: "New Assignments Today", value: c.new_assignments_today, href: "/opportunities" },
    { label: "Assignments in Range", value: c.assignments_in_range, href: "/opportunities" },
    { label: "Active Executives", value: c.active_executives, href: "/executives" },
    { label: "Available Branch Inventory", value: c.available_branch_inventory, href: "/stock" },
    { label: "Verified Conversions", value: c.verified_conversions, href: "/reports" },
    { label: "Visits & Test Drives", value: c.scheduled_visits_test_drives, href: "/opportunities" },
    { label: "Bookings", value: c.bookings, href: "/opportunities" },
    { label: "Lost / Cancelled", value: c.lost_cancelled_opportunities, href: "/opportunities?status=lost" },
    { label: "Pending Handoffs", value: c.pending_handoffs, href: "/notifications" },
    { label: "Pending Follow-ups", value: c.pending_followups ?? "N/A", href: "/followups" },
    { label: "Follow-ups Due Today", value: c.followups_due_today ?? "N/A", href: "/followups" },
    { label: "Overdue Follow-ups", value: c.overdue_followups ?? "N/A", href: "/followups" },
  ];

  return (
    <div className="space-y-6">
      <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-xs uppercase text-slate-500 font-semibold">Authorized Branch</div>
          <div className="text-base font-bold text-slate-900">{data.branch_name}</div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-sm" />
          <input type="date" aria-label="To date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-sm" />
          <button onClick={load} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg text-sm">Apply</button>
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {cards.map((card) => (
          <Link key={card.label} href={card.href} className="bg-white border border-slate-200 rounded-xl p-4 hover:border-slate-300 transition">
            <div className="text-xs text-slate-500">{card.label}</div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{String(card.value)}</div>
          </Link>
        ))}
      </div>

      <div className="grid md:grid-cols-2 gap-4">
        <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
          <div className="p-3 border-b bg-slate-50 flex justify-between items-center">
            <h2 className="font-semibold text-sm">Executive Workload</h2>
            <Link href="/executives" className="text-xs text-zinc-700 underline">View all</Link>
          </div>
          {data.executives.length === 0 ? (
            <div className="p-4 text-sm text-slate-500">No active sales executives in this branch.</div>
          ) : (
            <table className="w-full text-xs text-left">
              <thead className="border-b text-slate-500">
                <tr><th className="p-2.5">Executive</th><th className="p-2.5">Active</th><th className="p-2.5">Hot</th><th className="p-2.5">Verified</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.executives.map((ex) => (
                  <tr key={ex.employee_id}>
                    <td className="p-2.5 font-medium">
                      <Link href={`/opportunities?exec_username=${encodeURIComponent(ex.username)}`} className="underline">{ex.name}</Link>
                    </td>
                    <td className="p-2.5">{ex.active_opportunities}</td>
                    <td className="p-2.5">{ex.hot_opportunities}</td>
                    <td className="p-2.5">{ex.verified_conversions}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <section className="bg-white border border-slate-200 rounded-xl overflow-hidden">
          <div className="p-3 border-b bg-slate-50 flex justify-between items-center">
            <h2 className="font-semibold text-sm">Recent Assignment Activity</h2>
            <Link href="/opportunities" className="text-xs text-zinc-700 underline">Branch Leads</Link>
          </div>
          {data.recent_activity.length === 0 ? (
            <div className="p-4 text-sm text-slate-500">No assignment activity recorded yet.</div>
          ) : (
            <div className="divide-y divide-slate-100 max-h-80 overflow-y-auto">
              {data.recent_activity.map((ev) => (
                <div key={ev.assignment_id} className="p-3 text-xs space-y-1">
                  <div className="flex justify-between gap-2">
                    <span className="font-semibold text-slate-900">
                      {ev.event_type === "reassignment" ? "Reassigned" : "Assigned"} · {ev.customer_name}
                    </span>
                    <span className="text-slate-400">{ev.created_at.slice(0, 16).replace("T", " ")}</span>
                  </div>
                  <div className="text-slate-700">
                    {ev.vehicle_title} → <span className="font-medium">{ev.to_exec_name}</span>
                    {ev.from_exec_name ? ` (from ${ev.from_exec_name})` : ""}
                  </div>
                  <div className="text-slate-500">
                    MM: {ev.original_mm_name || "—"} {ev.reason ? `· Reason: ${ev.reason}` : ""}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function OverviewBody() {
  const [data, setData] = useState<OverviewPayload | null>(null);
  useEffect(() => {
    apiFetch<OverviewPayload>("/overview").then(setData).catch(() => {});
  }, []);

  if (!data) return <div className="text-sm text-slate-500">Loading metrics…</div>;
  const o = data.overview;
  const cards = [
    { label: "Leads today", value: o.leads_today, href: "/leads?tab=hot" },
    { label: "Hot leads", value: o.hot, href: "/leads?tab=hot" },
    { label: "Follow-ups", value: o.followups, href: "/leads?tab=followups" },
    { label: "Overdue", value: o.overdue, href: "/leads?tab=followups" },
    { label: "Forwarded", value: o.forwarded, href: "/leads?tab=forwarded" },
    { label: "Sold this month", value: o.sold_month, href: "/leads?tab=closed" },
  ];
  return (
    <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
      {cards.map((c) => (
        <Link key={c.label} href={c.href} className="bg-white border border-slate-200 rounded-xl p-4 hover:border-slate-300">
          <div className="text-xs text-slate-500">{c.label}</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{c.value}</div>
        </Link>
      ))}
    </div>
  );
}

interface ExecDashboardPayload {
  branch_name: string;
  counts: {
    active_opportunities: number;
    newly_assigned: number;
    hot_opportunities: number;
    contact_attempted: number;
    customers_contacted: number;
    followups_due_today: number;
    overdue_followups: number;
    upcoming_showroom_visits: number;
    upcoming_test_drives: number;
    under_negotiation: number;
    pending_notifications: number;
    verified_conversions: number;
    lost_cancelled: number;
  };
}

function ExecDashboardBody() {
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [data, setData] = useState<ExecDashboardPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    const qs = new URLSearchParams();
    if (dateFrom) qs.set("date_from", dateFrom);
    if (dateTo) qs.set("date_to", dateTo);
    const q = qs.toString() ? `?${qs.toString()}` : "";
    apiFetch<ExecDashboardPayload>(`/exec/dashboard${q}`)
      .then((res) => {
        setData(res);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load executive dashboard"))
      .finally(() => setLoading(false));
  }, [dateFrom, dateTo]);

  useEffect(() => {
    load();
  }, [load]);

  if (error) return <div className="p-4 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div>;
  if (loading && !data) return <div className="text-sm text-slate-500">Loading your dashboard…</div>;
  if (!data) return null;

  const c = data.counts;
  const cards = [
    { label: "My Active Opportunities", value: c.active_opportunities, href: "/opportunities" },
    { label: "Newly Assigned", value: c.newly_assigned, href: "/opportunities" },
    { label: "My Hot Opportunities", value: c.hot_opportunities, href: "/opportunities?priority=hot" },
    { label: "Contact Attempted", value: c.contact_attempted, href: "/opportunities?status=contact_attempted" },
    { label: "Customers Contacted", value: c.customers_contacted, href: "/opportunities?status=contacted" },
    { label: "Follow-ups Due Today", value: c.followups_due_today, href: "/followups" },
    { label: "Overdue Follow-ups", value: c.overdue_followups, href: "/followups" },
    { label: "Upcoming Showroom Visits", value: c.upcoming_showroom_visits, href: "/appointments" },
    { label: "Upcoming Test Drives", value: c.upcoming_test_drives, href: "/appointments" },
    { label: "Under Negotiation", value: c.under_negotiation, href: "/opportunities?status=negotiation" },
    { label: "Pending Notifications", value: c.pending_notifications, href: "/notifications" },
    { label: "Verified Conversions", value: c.verified_conversions, href: "/opportunities?status=converted_sold" },
  ];

  return (
    <div className="space-y-5">
      <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-xs uppercase text-slate-500 font-semibold">Sales Executive Workspace</div>
          <div className="text-base font-bold text-slate-900">{data.branch_name || "Assigned Branch"}</div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-sm" />
          <input type="date" aria-label="To date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-sm" />
          <button onClick={load} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg text-sm">Apply</button>
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {cards.map((card) => (
          <Link key={card.label} href={card.href} className="bg-white border border-slate-200 rounded-xl p-4 hover:border-slate-300 transition">
            <div className="text-xs text-slate-500">{card.label}</div>
            <div className="text-2xl font-bold text-slate-900 mt-1">{card.value}</div>
          </Link>
        ))}
      </div>
    </div>
  );
}

function AdminOverviewBody() {
  const [preset, setPreset] = useState("last_30_days");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [branchId, setBranchId] = useState("");
  const [branches, setBranches] = useState<{ branch_id: string; branch_name: string }[]>([]);
  const [ov, setOv] = useState<{
    date_range: { date_from: string; date_to: string; timezone: string };
    metrics: Record<string, number | null>;
  } | null>(null);
  const [conv, setConv] = useState<{
    cohort_definition: string;
    stage_volumes: Record<string, number | null>;
    sales_oversight: Record<string, number | null>;
  } | null>(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    let active = true;
    setLoading(true);
    setErr("");
    const p = new URLSearchParams({ preset });
    if (dateFrom && dateTo) {
      p.set("date_from", dateFrom);
      p.set("date_to", dateTo);
    }
    if (branchId) p.set("branch_id", branchId);
    Promise.all([
      apiFetch<{ date_range: { date_from: string; date_to: string; timezone: string }; metrics: Record<string, number | null> }>(`/analytics/overview?${p.toString()}`),
      apiFetch<{ cohort_definition: string; stage_volumes: Record<string, number | null>; sales_oversight: Record<string, number | null> }>(`/analytics/conversions?${p.toString()}`),
      apiFetch<{ items: { branch_id: string; branch_name: string }[] }>(`/analytics/branches?preset=${encodeURIComponent(preset)}`),
    ])
      .then(([o, cv, br]) => {
        if (!active) return;
        setOv(o);
        setConv(cv);
        setBranches(br.items || []);
      })
      .catch((e: unknown) => {
        if (active) setErr(e instanceof Error ? e.message : "Failed to load Admin overview");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [preset, dateFrom, dateTo, branchId]);

  useEffect(() => {
    const cancel = load();
    return cancel;
  }, [load]);

  const m = ov?.metrics;
  const fmt = (v: number | null | undefined) => (v === null || v === undefined ? "Not recorded" : v.toLocaleString());
  const fmtInr = (paise: number | null | undefined) =>
    paise === null || paise === undefined ? "Not recorded" : `₹${Math.round(paise / 100).toLocaleString()}`;
  const fmtUsd = (micros: number | null | undefined) =>
    micros === null || micros === undefined ? "Unavailable" : `$${(micros / 1_000_000).toFixed(4)}`;

  const cards = m
    ? [
        { label: "Unique Customers", value: fmt(m.unique_customers), href: "/leads" },
        { label: "WhatsApp Conversations", value: fmt(m.whatsapp_conversations), href: "/inbox" },
        { label: "Active Conversations (Period)", value: fmt(m.active_conversations), href: "/inbox" },
        { label: "AI Qualified (Hot / Warm / Cold)", value: `${fmt(m.hot_qualifications)} / ${fmt(m.warm_qualifications)} / ${fmt(m.cold_qualifications)}`, href: "/ai-leads" },
        { label: "Qualifications Awaiting Review", value: fmt(m.qualifications_awaiting_review), href: "/ai-leads" },
        { label: "Assigned Opportunities (Period)", value: fmt(m.assigned_opportunities_period), href: "/opportunities" },
        { label: "Active Opportunities", value: fmt(m.active_opportunities), href: "/opportunities" },
        { label: "Available / Reserved / Sold Stock", value: `${fmt(m.available_vehicles)} / ${fmt(m.reserved_vehicles)} / ${fmt(m.sold_inventory)}`, href: "/stock" },
        { label: "Pending Sale Verification", value: fmt(m.pending_sale_verification), href: "/sales?status=pending_verification" },
        { label: "Rejected Sale Submissions", value: fmt(m.rejected_sale_submissions), href: "/sales?status=rejected" },
        { label: "Verified Sales (Period)", value: fmt(m.verified_sales), href: "/sales?status=verified" },
        { label: "Verified Sale Amount (Known)", value: `${fmtInr(m.recorded_verified_sale_amount_paise)} (${fmt(m.verified_sales_amount_known)} known, ${fmt(m.verified_sales_amount_missing)} missing)`, href: "/sales?status=verified" },
        { label: "Overdue Follow-ups", value: fmt(m.overdue_followups), href: "/opportunities" },
        { label: "Unresolved Support", value: fmt(m.unresolved_support_requests), href: "/support" },
        { label: "Pending Closure Approvals", value: fmt(m.pending_closure_approvals), href: "/support" },
        { label: "Pending WA Assistance", value: fmt(m.pending_whatsapp_assistance), href: "/whatsapp-assistance" },
        { label: "Active Operational Alerts", value: fmt(m.active_operational_alerts), href: "/alerts" },
        { label: "AI Requests / Failures (Est. Cost)", value: `${fmt(m.ai_provider_requests)} / ${fmt(m.ai_failed_requests)} (${fmtUsd(m.ai_estimated_cost_usd_micros)})`, href: "/ai-analytics" },
      ]
    : [];

  return (
    <div className="space-y-5">
      <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
        <div>
          <div className="uppercase text-slate-500 font-semibold">Tenant-Wide Admin Command Center</div>
          <div className="text-sm font-bold text-slate-900">
            {ov ? `${ov.date_range.date_from} to ${ov.date_range.date_to} (${ov.date_range.timezone})` : "Loading…"}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label="Date preset" value={preset} onChange={(e) => { setPreset(e.target.value); setDateFrom(""); setDateTo(""); }} className="px-2.5 py-1.5 border rounded-lg bg-white">
            <option value="today">Today</option>
            <option value="yesterday">Yesterday</option>
            <option value="last_7_days">Last 7 days</option>
            <option value="last_30_days">Last 30 days</option>
            <option value="this_month">This month</option>
            <option value="previous_month">Previous month</option>
          </select>
          <select aria-label="Branch filter" value={branchId} onChange={(e) => setBranchId(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
            <option value="">All Branches</option>
            {branches.map((b) => (
              <option key={b.branch_id} value={b.branch_id}>{b.branch_name}</option>
            ))}
          </select>
          <input type="date" aria-label="Custom from date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="px-2 py-1.5 border rounded-lg" />
          <input type="date" aria-label="Custom to date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="px-2 py-1.5 border rounded-lg" />
          <button type="button" onClick={load} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-medium">Apply</button>
        </div>
      </div>

      {err ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-xs">{err}</div> : null}
      {loading && !ov ? <div className="text-sm text-slate-500">Loading Admin overview…</div> : null}

      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3">
        {cards.map((card) => (
          <Link key={card.label} href={card.href} className="bg-white border border-slate-200 rounded-xl p-4 hover:border-slate-400 transition">
            <div className="text-xs text-slate-500">{card.label}</div>
            <div className="text-lg font-bold text-slate-900 mt-1">{card.value}</div>
          </Link>
        ))}
      </div>

      {conv ? (
        <div className="bg-white border border-slate-200 rounded-xl p-4 space-y-2 text-xs">
          <div className="font-bold text-sm text-slate-900">Canonical Conversion Cohort</div>
          <div className="text-slate-500">{conv.cohort_definition}</div>
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3 pt-1">
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <div className="text-slate-500">Conversations (Unit)</div>
              <div className="text-base font-bold">{fmt(conv.stage_volumes.conversations_unit)}</div>
            </div>
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <div className="text-slate-500">Qualifications (Unit)</div>
              <div className="text-base font-bold">{fmt(conv.stage_volumes.qualifications_unit)}</div>
            </div>
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <div className="text-slate-500">Forwarded Cohort</div>
              <div className="text-base font-bold">{fmt(conv.stage_volumes.forwarded_opportunities_cohort)}</div>
            </div>
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <div className="text-slate-500">Verified in Cohort</div>
              <div className="text-base font-bold">{fmt(conv.stage_volumes.verified_in_cohort)}</div>
            </div>
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <div className="text-slate-500">Cohort Conversion Rate</div>
              <div className="text-base font-bold">{conv.stage_volumes.cohort_verified_conversion_rate_pct !== null ? `${conv.stage_volumes.cohort_verified_conversion_rate_pct}%` : "N/A"}</div>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default function HomePage() {
  return (
    <Shell title="Overview">
      {(me: MeResponse) =>
        me.user.role === "sales_executive" || me.user.role === "salesman" ? (
          <ExecDashboardBody />
        ) : me.user.role === "branch_manager" || me.user.role === "sales_manager" ? (
          <BranchOverviewBody />
        ) : me.user.is_admin ? (
          <AdminOverviewBody />
        ) : (
          <OverviewBody />
        )
      }
    </Shell>
  );
}
