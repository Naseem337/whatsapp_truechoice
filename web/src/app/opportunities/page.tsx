"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, MeResponse } from "@/lib/api";

interface OpportunityRow {
  lead_id: string;
  customer_name: string;
  phone: string;
  vehicle_id: string;
  vehicle_title: string;
  vehicle_price: number | null;
  branch_id: string;
  branch_name: string;
  priority: string;
  status: string;
  original_mm_name: string;
  original_mm_phone: string;
  original_mm_username?: string;
  initial_exec_name?: string;
  initial_exec_phone?: string;
  current_exec_name: string;
  current_exec_username: string;
  current_exec_phone: string;
  requirements_text: string;
  conversation_summary: string;
  notes: string;
  assigned_at: string | null;
  updated_at?: string | null;
  conversion_status?: string;
  sale_verification_status?: string;
  vehicle_unavailable?: number;
  handoff_count?: number;
  branch_manager?: { name: string; phone: string; branch_name: string } | null;
}

interface EligibleExec {
  username: string;
  name: string;
  phone: string;
  branch_name: string;
}

interface OpportunityDetailPayload {
  opportunity: OpportunityRow;
  assignment_history: {
    assignment_id: string;
    from_exec_name?: string;
    to_exec_name?: string;
    assigned_by_name?: string;
    assigned_by_role?: string;
    reason?: string;
    created_at: string;
  }[];
  status_history: {
    id: string;
    previous_status: string;
    new_status: string;
    actor_name: string;
    actor_role: string;
    remarks: string;
    created_at: string;
  }[];
  handoffs?: {
    handoff_id: string;
    reason: string;
    summary: string;
    routing_status: string;
    created_at: string;
  }[];
  conversion?: {
    sale_id: string;
    status: string;
    final_sale_value_paise: number;
    verified_at: string | null;
  } | null;
  notifications?: {
    notification_id: string;
    title: string;
    body: string;
    is_read: number;
    created_at: string;
  }[];
  activities?: {
    activity_id: string;
    actor_name: string;
    actor_role: string;
    actor_source: string;
    activity_type: string;
    summary: string;
    created_at: string;
  }[];
  followups?: {
    followup_id: string;
    followup_type: string;
    purpose: string;
    due_at: string;
    status: string;
  }[];
  appointments?: {
    appointment_id: string;
    appointment_type: string;
    scheduled_at: string;
    status: string;
    outcome_notes: string;
  }[];
  ai_status?: string;
}

function OpportunitiesInner({ me }: { me: MeResponse }) {
  const isBranchMgr = me.user.role === "branch_manager" || me.user.role === "sales_manager";
  const isSalesExec = me.user.role === "sales_executive" || me.user.role === "salesman";
  const [items, setItems] = useState<OpportunityRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [statusFilter, setStatusFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [branchFilter, setBranchFilter] = useState("");
  const [execFilter, setExecFilter] = useState("");
  const [mmFilter, setMmFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  const [banner, setBanner] = useState("");
  const [loading, setLoading] = useState(true);
  const [execOptions, setExecOptions] = useState<EligibleExec[]>([]);

  const [detail, setDetail] = useState<OpportunityDetailPayload | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [reassignTarget, setReassignTarget] = useState<OpportunityRow | null>(null);
  const [branchExecs, setBranchExecs] = useState<EligibleExec[]>([]);
  const [targetExec, setTargetExec] = useState("");
  const [reassignReason, setReassignReason] = useState("");
  const [reassigning, setReassigning] = useState(false);

  // Phase 7 Sales Executive action states inside Detail Modal
  const [contactMethod, setContactMethod] = useState("phone_call");
  const [contactOutcome, setContactOutcome] = useState("customer_contacted");
  const [contactNotes, setContactNotes] = useState("");
  const [fuDueAt, setFuDueAt] = useState("");
  const [fuType, setFuType] = useState("call");
  const [fuPurpose, setFuPurpose] = useState("");
  const [apptType, setApptType] = useState("showroom_visit");
  const [apptAt, setApptAt] = useState("");
  const [apptNotes, setApptNotes] = useState("");
  const [negNote, setNegNote] = useState("");
  const [negType, setNegType] = useState("negotiation");
  const [closureOutcome, setClosureOutcome] = useState("lost");
  const [closureReason, setClosureReason] = useState("");
  const [waAssistReason, setWaAssistReason] = useState("");
  const [reopenReason, setReopenReason] = useState("");
  const [actionBusy, setActionBusy] = useState(false);

  // Phase 9A Submit Sale modal state
  const [saleModalOpen, setSaleModalOpen] = useState(false);
  const [saleVehicleId, setSaleVehicleId] = useState("");
  const [saleDate, setSaleDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [saleAmountInr, setSaleAmountInr] = useState("");
  const [saleRef, setSaleRef] = useState("");
  const [saleNotes, setSaleNotes] = useState("");
  const [saleReplReason, setSaleReplReason] = useState("");
  const [eligibleVehicles, setEligibleVehicles] = useState<{ vehicle_id: string; title: string; price: number }[]>([]);
  const [vehicleSearchQ, setVehicleSearchQ] = useState("");
  const [saleBusy, setSaleBusy] = useState(false);

  async function openSaleModal(opp: OpportunityRow) {
    setSaleVehicleId(opp.vehicle_id || "");
    setSaleDate(new Date().toISOString().slice(0, 10));
    setSaleAmountInr("");
    setSaleRef("");
    setSaleNotes("");
    setSaleReplReason("");
    setVehicleSearchQ("");
    setSaleModalOpen(true);
    try {
      const res = await apiFetch<{ items: { vehicle_id: string; title: string; price: number }[] }>(
        `/opportunities/${encodeURIComponent(opp.lead_id)}/eligible-vehicles?page_size=50`
      );
      setEligibleVehicles(res.items || []);
    } catch {
      setEligibleVehicles([]);
    }
  }

  const seqRef = useRef(0);
  const initAppliedRef = useRef(false);

  useEffect(() => {
    if (initAppliedRef.current || typeof window === "undefined") return;
    initAppliedRef.current = true;
    const sp = new URLSearchParams(window.location.search);
    if (sp.get("exec_username")) setExecFilter(sp.get("exec_username") || "");
    if (sp.get("priority")) setPriorityFilter(sp.get("priority") || "");
    if (sp.get("status")) setStatusFilter(sp.get("status") || "");
    const lid = sp.get("lead_id");
    if (lid) openDetail(lid);
  }, []);

  useEffect(() => {
    if (!isBranchMgr) return;
    apiFetch<{ executives: EligibleExec[] }>("/branch/executives")
      .then((d) => setExecOptions(d.executives || []))
      .catch(() => {});
  }, [isBranchMgr]);

  const load = useCallback(() => {
    const seq = ++seqRef.current;
    setLoading(true);
    if (isBranchMgr || isSalesExec) {
      const params = new URLSearchParams({ page: String(page), page_size: "25" });
      if (search.trim()) params.set("search", search.trim());
      if (priorityFilter) params.set("priority", priorityFilter);
      if (statusFilter) params.set("status", statusFilter);
      if (isBranchMgr && execFilter) params.set("exec_username", execFilter);
      if (isBranchMgr && mmFilter.trim()) params.set("mm_username", mmFilter.trim());
      if (dateFrom) params.set("date_from", dateFrom);
      if (dateTo) params.set("date_to", dateTo);
      const endpoint = isSalesExec ? "/exec/opportunities" : "/branch/opportunities";
      apiFetch<{
        opportunities: OpportunityRow[];
        total: number;
        page: number;
        total_pages: number;
      }>(`${endpoint}?${params.toString()}`)
        .then((d) => {
          if (seq !== seqRef.current) return;
          setItems(d.opportunities || []);
          setTotal(d.total ?? 0);
          setTotalPages(d.total_pages || 1);
          setError("");
        })
        .catch((e: unknown) => {
          if (seq !== seqRef.current) return;
          setError(e instanceof Error ? e.message : "Failed to load branch opportunities");
        })
        .finally(() => {
          if (seq === seqRef.current) setLoading(false);
        });
    } else {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      const qs = params.toString() ? `?${params.toString()}` : "";
      apiFetch<{ opportunities: OpportunityRow[] }>(`/opportunities${qs}`)
        .then((d) => {
          if (seq !== seqRef.current) return;
          setItems(d.opportunities || []);
          setTotal((d.opportunities || []).length);
          setTotalPages(1);
          setError("");
        })
        .catch((e: unknown) => {
          if (seq !== seqRef.current) return;
          setError(e instanceof Error ? e.message : "Failed to load opportunities");
        })
        .finally(() => {
          if (seq === seqRef.current) setLoading(false);
        });
    }
  }, [isBranchMgr, isSalesExec, page, search, priorityFilter, statusFilter, execFilter, mmFilter, dateFrom, dateTo]);

  useEffect(() => {
    load();
  }, [load]);

  async function openDetail(leadId: string) {
    setDetailLoading(true);
    setError("");
    try {
      const res = await apiFetch<OpportunityDetailPayload>(`/opportunities/${encodeURIComponent(leadId)}`);
      setDetail(res);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to load opportunity detail");
    } finally {
      setDetailLoading(false);
    }
  }

  async function openReassign(opp: OpportunityRow) {
    setReassignTarget(opp);
    setTargetExec("");
    setReassignReason("");
    setError("");
    try {
      if (isBranchMgr) {
        const res = await apiFetch<{ executives: EligibleExec[] }>("/branch/executives");
        setBranchExecs((res.executives || []).filter((ex) => ex.username !== opp.current_exec_username));
      } else {
        const data = await apiFetch<{ vehicles: { branch: string; eligible_executives: EligibleExec[] }[] }>(
          `/inventory/eligible?q=${encodeURIComponent(opp.branch_name || "")}`
        );
        const execMap = new Map<string, EligibleExec>();
        for (const v of data.vehicles || []) {
          if (!opp.branch_name || v.branch.toLowerCase() === opp.branch_name.toLowerCase()) {
            for (const ex of v.eligible_executives || []) {
              if (ex.username !== opp.current_exec_username) execMap.set(ex.username, ex);
            }
          }
        }
        setBranchExecs(Array.from(execMap.values()));
      }
    } catch {
      setBranchExecs([]);
    }
  }

  async function submitReassign(e: React.FormEvent) {
    e.preventDefault();
    if (!reassignTarget || !targetExec || !reassignReason.trim()) {
      setError("Target executive and reassignment reason are required.");
      return;
    }
    setReassigning(true);
    try {
      await apiFetch(`/opportunities/${encodeURIComponent(reassignTarget.lead_id)}/reassign`, {
        method: "POST",
        body: JSON.stringify({
          target_exec_username: targetExec,
          reason: reassignReason.trim(),
        }),
      });
      setBanner(`Reassigned ${reassignTarget.lead_id} to ${targetExec}.`);
      setReassignTarget(null);
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Reassignment failed.");
    } finally {
      setReassigning(false);
    }
  }

  const branchNames = Array.from(new Set(items.map((o) => o.branch_name).filter(Boolean)));
  const mmUsernames = Array.from(new Set(items.map((o) => o.original_mm_username).filter(Boolean) as string[]));
  const visible = isBranchMgr || isSalesExec
    ? items
    : items.filter((o) => {
        if (branchFilter && o.branch_name !== branchFilter) return false;
        if (priorityFilter && o.priority !== priorityFilter) return false;
        if (search.trim()) {
          const needle = search.trim().toLowerCase();
          const hay = `${o.customer_name} ${o.phone} ${o.vehicle_title} ${o.current_exec_name} ${o.lead_id}`.toLowerCase();
          if (!hay.includes(needle)) return false;
        }
        return true;
      });

  const expQs = new URLSearchParams({
    search,
    priority: priorityFilter,
    status: statusFilter,
    exec_username: execFilter,
    mm_username: mmFilter,
    date_from: dateFrom,
    date_to: dateTo,
  }).toString();

  return (
    <div className="space-y-4">
      <div className="bg-white border border-slate-200 rounded-xl p-3 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-sm font-semibold text-slate-800">
            {me.user.role === "marketing_manager"
              ? "My Forwarded Hot Leads"
              : me.user.role === "sales_executive"
              ? "My Assigned Leads"
              : isBranchMgr
              ? `Branch Hot Lead Assignments (${total})`
              : "All Tenant Hot Lead Assignments"}
          </div>
          {isBranchMgr ? (
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => downloadExport(`/branch/opportunities/export?format=csv&${expQs}`, "branch-opportunities.csv")}
                className="px-2.5 py-1 text-xs rounded border border-slate-300 bg-white"
              >
                CSV
              </button>
              <button
                type="button"
                onClick={() => downloadExport(`/branch/opportunities/export?format=xlsx&${expQs}`, "branch-opportunities.xlsx")}
                className="px-2.5 py-1 text-xs rounded border border-slate-300 bg-white"
              >
                Excel
              </button>
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap gap-2">
          <input
            type="text"
            value={search}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }}
            placeholder="Search customer, phone, vehicle, exec…"
            className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm flex-1 min-w-[200px]"
          />
          {!isBranchMgr ? (
            <select
              aria-label="Branch filter"
              value={branchFilter}
              onChange={(e) => setBranchFilter(e.target.value)}
              className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
            >
              <option value="">All Branches</option>
              {branchNames.map((b) => (
                <option key={b} value={b}>{b}</option>
              ))}
            </select>
          ) : null}
          <select
            aria-label="Priority filter"
            value={priorityFilter}
            onChange={(e) => { setPriorityFilter(e.target.value); setPage(1); }}
            className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
          >
            <option value="">All Priorities</option>
            <option value="hot">Hot</option>
            <option value="warm">Warm</option>
            <option value="cold">Cold</option>
          </select>
          <select
            aria-label="Status filter"
            value={statusFilter}
            onChange={(e) => { setStatusFilter(e.target.value); setPage(1); }}
            className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
          >
            <option value="">All Statuses</option>
            <option value="assigned">Assigned</option>
            <option value="contact_attempted">Contact Attempted</option>
            <option value="contacted">Contacted</option>
            <option value="follow_up">Follow-up</option>
            <option value="visit_scheduled">Visit Scheduled</option>
            <option value="test_drive">Test Drive</option>
            <option value="negotiation">Negotiation</option>
            <option value="converted_sold">Converted / Sold</option>
            <option value="lost">Lost</option>
          </select>
          {isBranchMgr ? (
            <>
              <select
                aria-label="Executive filter"
                value={execFilter}
                onChange={(e) => { setExecFilter(e.target.value); setPage(1); }}
                className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
              >
                <option value="">All Executives</option>
                {execOptions.map((ex) => (
                  <option key={ex.username} value={ex.username}>{ex.name}</option>
                ))}
              </select>
              <select
                aria-label="Marketing Manager filter"
                value={mmFilter}
                onChange={(e) => { setMmFilter(e.target.value); setPage(1); }}
                className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
              >
                <option value="">All Marketing Managers</option>
                {mmUsernames.map((m) => (
                  <option key={m} value={m}>{m}</option>
                ))}
              </select>
              <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => { setDateFrom(e.target.value); setPage(1); }} className="px-2 py-1.5 border border-slate-300 rounded-lg text-sm" />
              <input type="date" aria-label="To date" value={dateTo} onChange={(e) => { setDateTo(e.target.value); setPage(1); }} className="px-2 py-1.5 border border-slate-300 rounded-lg text-sm" />
            </>
          ) : null}
        </div>
      </div>

      {banner ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg text-sm">{banner}</div> : null}
      {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-lg text-sm">{error}</div> : null}

      {loading && !visible.length ? (
        <div className="text-sm text-slate-500">Loading opportunities…</div>
      ) : (
        <div className="grid gap-3">
          {visible.map((o) => (
            <div key={o.lead_id} className="bg-white border border-slate-200 rounded-xl p-4 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-semibold text-slate-900">{o.customer_name || o.phone}</span>
                  <span className="ml-2 text-xs text-slate-500">{o.phone}</span>
                </div>
                <div className="flex items-center gap-2 text-xs flex-wrap">
                  <span className="px-2 py-0.5 rounded bg-red-50 text-red-700 font-semibold uppercase">{o.priority}</span>
                  <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700">{o.status}</span>
                  {o.conversion_status && o.conversion_status !== "none" ? (
                    <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700">{o.conversion_status}</span>
                  ) : null}
                  <span className="text-slate-400">{o.lead_id}</span>
                  <button
                    type="button"
                    onClick={() => openDetail(o.lead_id)}
                    className="px-2.5 py-1 rounded border border-slate-300 hover:bg-slate-50 font-medium text-slate-700"
                  >
                    Details
                  </button>
                  {me.user.role !== "sales_executive" && !["sold", "converted_sold", "lost", "cancelled"].includes(o.status) ? (
                    <button
                      type="button"
                      onClick={() => openReassign(o)}
                      className="px-2.5 py-1 rounded border border-slate-300 hover:bg-slate-50 font-medium text-slate-700"
                    >
                      Reassign
                    </button>
                  ) : null}
                </div>
              </div>
              <div className="text-sm text-slate-700">
                <span className="font-medium">{o.vehicle_title || o.vehicle_id}</span>
                {o.vehicle_unavailable ? (
                  <span className="ml-2 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-amber-100 text-amber-800 border border-amber-200">
                    Vehicle Unavailable
                  </span>
                ) : null}
                {o.vehicle_price ? <span className="text-slate-500"> · ₹{o.vehicle_price.toLocaleString()}</span> : null}
                {o.branch_name ? <span className="text-slate-500"> · Branch: {o.branch_name}</span> : null}
                {o.assigned_at ? <span className="text-slate-400 text-xs"> · Assigned: {o.assigned_at.slice(0, 16).replace("T", " ")}</span> : null}
              </div>
              <div className="grid md:grid-cols-3 gap-2 text-xs text-slate-600 pt-1 border-t border-slate-100">
                <div>
                  <span className="font-semibold">Forwarded By:</span> {o.original_mm_name || "—"}
                  {o.original_mm_phone ? ` (${o.original_mm_phone})` : ""}
                </div>
                <div>
                  <span className="font-semibold">Current Executive:</span> {o.current_exec_name || "—"}
                  {o.current_exec_phone ? ` (${o.current_exec_phone})` : ""}
                  {o.initial_exec_name && o.initial_exec_name !== o.current_exec_name ? (
                    <span className="text-slate-400"> · Initial: {o.initial_exec_name}</span>
                  ) : null}
                </div>
                <div>
                  <span className="font-semibold">Branch Manager:</span>{" "}
                  {o.branch_manager ? `${o.branch_manager.name}${o.branch_manager.phone ? ` (${o.branch_manager.phone})` : ""}` : "—"}
                </div>
              </div>
              {o.requirements_text || o.notes ? (
                <div className="text-xs text-slate-500">
                  {o.requirements_text ? <div>Requirements: {o.requirements_text}</div> : null}
                  {o.notes ? <div>Notes: {o.notes}</div> : null}
                </div>
              ) : null}
            </div>
          ))}
          {!visible.length ? (
            <div className="bg-white border border-slate-200 rounded-xl p-6 text-center text-sm text-slate-400">
              No opportunities found.
            </div>
          ) : null}
        </div>
      )}

      {(isBranchMgr || isSalesExec) && totalPages > 1 ? (
        <div className="flex items-center justify-between text-xs text-slate-600">
          <span>Page {page} of {totalPages} ({total} opportunities)</span>
          <div className="space-x-2">
            <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="px-2.5 py-1 border rounded disabled:opacity-40">Prev</button>
            <button disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="px-2.5 py-1 border rounded disabled:opacity-40">Next</button>
          </div>
        </div>
      ) : null}

      {detailLoading ? (
        <div className="fixed inset-0 z-50 bg-black/30 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl p-5 text-sm">Loading opportunity details…</div>
        </div>
      ) : detail ? (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <div className="bg-white rounded-2xl border border-slate-200 max-w-2xl w-full max-h-[90vh] overflow-y-auto p-5 space-y-4">
            <div className="flex items-start justify-between gap-2 border-b pb-3">
              <div>
                <div className="text-base font-bold text-slate-900">
                  {detail.opportunity.customer_name || detail.opportunity.phone} — {detail.opportunity.vehicle_title}
                </div>
                <div className="text-xs text-slate-500">
                  {detail.opportunity.lead_id} · {detail.opportunity.phone} · Branch: {detail.opportunity.branch_name}
                </div>
              </div>
              <button onClick={() => setDetail(null)} className="px-2.5 py-1 text-xs border rounded-lg">Close</button>
            </div>

            <div className="grid sm:grid-cols-2 gap-3 text-xs">
              <div className="p-3 bg-slate-50 rounded-lg space-y-1">
                <div className="font-semibold text-slate-700">Attribution & Contacts</div>
                <div>Forwarding MM: {detail.opportunity.original_mm_name || "—"} ({detail.opportunity.original_mm_phone || "—"})</div>
                <div>Initial Exec: {detail.opportunity.initial_exec_name || "—"}</div>
                <div>Current Exec: {detail.opportunity.current_exec_name || "—"} ({detail.opportunity.current_exec_phone || "—"})</div>
              </div>
              <div className="p-3 bg-slate-50 rounded-lg space-y-1">
                <div className="font-semibold text-slate-700">Opportunity Summary</div>
                <div>Priority: {detail.opportunity.priority} · Status: {detail.opportunity.status} · AI: {detail.ai_status || "active"}</div>
                {detail.opportunity.vehicle_unavailable ? (
                  <div className="text-amber-700 font-semibold">⚠ Vehicle Unavailable — sold on another opportunity. Review or choose an alternative.</div>
                ) : null}
                <div>Requirements: {detail.opportunity.requirements_text || "—"}</div>
                <div>Summary: {detail.opportunity.conversation_summary || "—"}</div>
                {isSalesExec && !["sold", "converted_sold", "lost", "cancelled", "sale_pending_verification", "sale_rejected"].includes(detail.opportunity.status) ? (
                  <div className="pt-2">
                    <button
                      type="button"
                      onClick={() => openSaleModal(detail.opportunity)}
                      className="px-3 py-1.5 bg-emerald-700 hover:bg-emerald-800 text-white rounded-lg font-semibold text-xs"
                    >
                      Submit Sale
                    </button>
                  </div>
                ) : null}
              </div>
            </div>

            {!["sold", "converted_sold", "lost", "cancelled"].includes(detail.opportunity.status) && isSalesExec ? (
              <div className="grid sm:grid-cols-2 gap-3 border border-slate-200 rounded-xl p-3 bg-slate-50/50 text-xs">
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    setActionBusy(true);
                    try {
                      await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/contact`, {
                        method: "POST",
                        body: JSON.stringify({ contact_method: contactMethod, contact_outcome: contactOutcome, notes: contactNotes }),
                      });
                      setContactNotes("");
                      setBanner("Customer contact logged.");
                      await openDetail(detail.opportunity.lead_id);
                      load();
                    } catch (err: unknown) {
                      setError(err instanceof Error ? err.message : "Failed to log contact");
                    } finally {
                      setActionBusy(false);
                    }
                  }}
                  className="space-y-2"
                >
                  <div className="font-semibold text-slate-800">Log Customer Contact</div>
                  <div className="flex gap-1.5">
                    <select aria-label="Contact method" value={contactMethod} onChange={(e) => setContactMethod(e.target.value)} className="px-2 py-1 border rounded bg-white flex-1">
                      <option value="phone_call">Phone Call</option>
                      <option value="whatsapp">WhatsApp</option>
                      <option value="showroom_walkin">Showroom Walk-in</option>
                      <option value="other">Other</option>
                    </select>
                    <select aria-label="Contact outcome" value={contactOutcome} onChange={(e) => setContactOutcome(e.target.value)} className="px-2 py-1 border rounded bg-white flex-1">
                      <option value="customer_contacted">Customer Contacted</option>
                      <option value="contact_attempted">Contact Attempted</option>
                      <option value="no_answer">No Answer</option>
                      <option value="callback_requested">Callback Requested</option>
                      <option value="customer_unavailable">Unavailable</option>
                      <option value="invalid_number">Invalid Number</option>
                      <option value="not_interested">Not Interested</option>
                    </select>
                  </div>
                  <input value={contactNotes} onChange={(e) => setContactNotes(e.target.value)} placeholder="Contact notes…" className="w-full px-2 py-1 border rounded bg-white" />
                  <button type="submit" disabled={actionBusy} className="px-3 py-1 bg-zinc-900 text-white rounded font-medium">Log Contact</button>
                </form>

                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!fuDueAt || !fuPurpose.trim()) return;
                    setActionBusy(true);
                    try {
                      await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/followups`, {
                        method: "POST",
                        body: JSON.stringify({ due_at: fuDueAt, followup_type: fuType, purpose: fuPurpose.trim() }),
                      });
                      setFuPurpose("");
                      setFuDueAt("");
                      setBanner("Follow-up scheduled.");
                      await openDetail(detail.opportunity.lead_id);
                      load();
                    } catch (err: unknown) {
                      setError(err instanceof Error ? err.message : "Failed to schedule follow-up");
                    } finally {
                      setActionBusy(false);
                    }
                  }}
                  className="space-y-2"
                >
                  <div className="font-semibold text-slate-800">Schedule Follow-up</div>
                  <div className="flex gap-1.5">
                    <input type="datetime-local" aria-label="Follow-up due" value={fuDueAt} onChange={(e) => setFuDueAt(e.target.value)} required className="px-2 py-1 border rounded bg-white flex-1" />
                    <select aria-label="Follow-up type" value={fuType} onChange={(e) => setFuType(e.target.value)} className="px-2 py-1 border rounded bg-white">
                      <option value="call">Call</option>
                      <option value="whatsapp_followup">WhatsApp</option>
                      <option value="visit_checkin">Visit Check-in</option>
                      <option value="document_check">Docs</option>
                    </select>
                  </div>
                  <input value={fuPurpose} onChange={(e) => setFuPurpose(e.target.value)} placeholder="Follow-up purpose…" required className="w-full px-2 py-1 border rounded bg-white" />
                  <button type="submit" disabled={actionBusy} className="px-3 py-1 bg-zinc-900 text-white rounded font-medium">Schedule Follow-up</button>
                </form>

                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!apptAt) return;
                    setActionBusy(true);
                    try {
                      await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/appointments`, {
                        method: "POST",
                        body: JSON.stringify({ appointment_type: apptType, scheduled_at: apptAt, notes: apptNotes }),
                      });
                      setApptAt("");
                      setApptNotes("");
                      setBanner("Appointment scheduled.");
                      await openDetail(detail.opportunity.lead_id);
                      load();
                    } catch (err: unknown) {
                      setError(err instanceof Error ? err.message : "Failed to schedule appointment");
                    } finally {
                      setActionBusy(false);
                    }
                  }}
                  className="space-y-2"
                >
                  <div className="font-semibold text-slate-800">Schedule Visit / Test Drive</div>
                  <div className="flex gap-1.5">
                    <select aria-label="Appointment type" value={apptType} onChange={(e) => setApptType(e.target.value)} className="px-2 py-1 border rounded bg-white flex-1">
                      <option value="showroom_visit">Showroom Visit</option>
                      <option value="test_drive">Test Drive</option>
                    </select>
                    <input type="datetime-local" aria-label="Appointment time" value={apptAt} onChange={(e) => setApptAt(e.target.value)} required className="px-2 py-1 border rounded bg-white flex-1" />
                  </div>
                  <input value={apptNotes} onChange={(e) => setApptNotes(e.target.value)} placeholder="Appointment notes…" className="w-full px-2 py-1 border rounded bg-white" />
                  <button type="submit" disabled={actionBusy} className="px-3 py-1 bg-zinc-900 text-white rounded font-medium">Schedule Appointment</button>
                </form>

                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!negNote.trim()) return;
                    setActionBusy(true);
                    try {
                      await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/notes`, {
                        method: "POST",
                        body: JSON.stringify({ activity_type: negType, summary: negNote.trim() }),
                      });
                      setNegNote("");
                      setBanner("Note recorded.");
                      await openDetail(detail.opportunity.lead_id);
                    } catch (err: unknown) {
                      setError(err instanceof Error ? err.message : "Failed to record note");
                    } finally {
                      setActionBusy(false);
                    }
                  }}
                  className="space-y-2"
                >
                  <div className="font-semibold text-slate-800">Negotiation / Sales Note</div>
                  <select aria-label="Note type" value={negType} onChange={(e) => setNegType(e.target.value)} className="w-full px-2 py-1 border rounded bg-white">
                    <option value="negotiation">Negotiation Note</option>
                    <option value="note">General Sales Note</option>
                    <option value="closure_request">Closure Recommendation</option>
                  </select>
                  <input value={negNote} onChange={(e) => setNegNote(e.target.value)} placeholder="Price expectations, finance, concerns…" required className="w-full px-2 py-1 border rounded bg-white" />
                  <button type="submit" disabled={actionBusy} className="px-3 py-1 bg-zinc-900 text-white rounded font-medium">Save Note</button>
                </form>

                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!closureReason.trim()) return;
                    setActionBusy(true);
                    try {
                      await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/closure-request`, {
                        method: "POST",
                        body: JSON.stringify({ requested_outcome: closureOutcome, reason: closureReason.trim() }),
                      });
                      setClosureReason("");
                      setBanner("Closure request submitted for Branch Manager approval.");
                      await openDetail(detail.opportunity.lead_id);
                    } catch (err: unknown) {
                      setError(err instanceof Error ? err.message : "Failed to submit closure request");
                    } finally {
                      setActionBusy(false);
                    }
                  }}
                  className="space-y-2"
                >
                  <div className="font-semibold text-slate-800">Request Closure</div>
                  <select aria-label="Closure outcome" value={closureOutcome} onChange={(e) => setClosureOutcome(e.target.value)} className="w-full px-2 py-1 border rounded bg-white">
                    <option value="lost">Lost</option>
                    <option value="cancelled">Cancelled</option>
                  </select>
                  <input value={closureReason} onChange={(e) => setClosureReason(e.target.value)} placeholder="Mandatory closure reason…" required className="w-full px-2 py-1 border rounded bg-white" />
                  <button type="submit" disabled={actionBusy} className="px-3 py-1 border border-red-300 text-red-700 rounded font-medium">Request Closure</button>
                </form>

                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (!waAssistReason.trim()) return;
                    setActionBusy(true);
                    try {
                      await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/whatsapp-assistance`, {
                        method: "POST",
                        body: JSON.stringify({ reason: waAssistReason.trim(), requested_action: "Follow up on WhatsApp" }),
                      });
                      setWaAssistReason("");
                      setBanner("WhatsApp assistance request sent to Marketing Manager.");
                    } catch (err: unknown) {
                      setError(err instanceof Error ? err.message : "Failed to request WhatsApp assistance");
                    } finally {
                      setActionBusy(false);
                    }
                  }}
                  className="space-y-2"
                >
                  <div className="font-semibold text-slate-800">Request WhatsApp Assistance</div>
                  <input value={waAssistReason} onChange={(e) => setWaAssistReason(e.target.value)} placeholder="Ask Marketing Manager for WhatsApp help…" required className="w-full px-2 py-1 border rounded bg-white" />
                  <button type="submit" disabled={actionBusy} className="px-3 py-1 border border-slate-300 rounded font-medium">Request WA Help</button>
                </form>
              </div>
            ) : null}

            {["lost", "cancelled"].includes(detail.opportunity.status) && (isBranchMgr || me.user.is_admin) ? (
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!reopenReason.trim()) return;
                  setActionBusy(true);
                  try {
                    await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/reopen`, {
                      method: "POST",
                      body: JSON.stringify({ reason: reopenReason.trim() }),
                    });
                    setReopenReason("");
                    setBanner("Opportunity reopened.");
                    await openDetail(detail.opportunity.lead_id);
                    load();
                  } catch (err: unknown) {
                    setError(err instanceof Error ? err.message : "Failed to reopen opportunity");
                  } finally {
                    setActionBusy(false);
                  }
                }}
                className="flex gap-2 items-center p-3 bg-amber-50 border border-amber-200 rounded-xl text-xs"
              >
                <input value={reopenReason} onChange={(e) => setReopenReason(e.target.value)} placeholder="Mandatory reason to reopen…" required className="flex-1 px-2.5 py-1.5 border rounded bg-white" />
                <button type="submit" disabled={actionBusy} className="px-3 py-1.5 bg-zinc-900 text-white rounded font-medium">Reopen Opportunity</button>
              </form>
            ) : null}

            {detail.activities && detail.activities.length > 0 ? (
              <div>
                <div className="text-xs font-semibold text-slate-700 mb-1">Sales Activity Timeline</div>
                <div className="space-y-1.5 text-xs max-h-48 overflow-y-auto">
                  {detail.activities.map((a) => (
                    <div key={a.activity_id} className="p-2 border border-slate-100 rounded-lg flex justify-between gap-2">
                      <div>
                        <span className="font-medium uppercase text-[10px] px-1.5 py-0.5 rounded bg-slate-100 mr-1.5">{a.actor_source}</span>
                        <span>{a.summary}</span>
                      </div>
                      <span className="text-slate-400 whitespace-nowrap">{a.actor_name} · {a.created_at.slice(0, 16).replace("T", " ")}</span>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            {detail.followups && detail.followups.length > 0 ? (
              <div>
                <div className="text-xs font-semibold text-slate-700 mb-1">Follow-up History</div>
                <div className="space-y-1 text-xs">
                  {detail.followups.map((f) => (
                    <div key={f.followup_id} className="p-2 border border-slate-100 rounded-lg flex justify-between">
                      <span>{f.purpose} ({f.followup_type})</span>
                      <span className="text-slate-500">{f.due_at.slice(0, 16).replace("T", " ")} · {f.status}</span>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            {detail.appointments && detail.appointments.length > 0 ? (
              <div>
                <div className="text-xs font-semibold text-slate-700 mb-1">Appointments</div>
                <div className="space-y-1 text-xs">
                  {detail.appointments.map((ap) => (
                    <div key={ap.appointment_id} className="p-2 border border-slate-100 rounded-lg flex justify-between">
                      <span>{ap.appointment_type.replace("_", " ")} {ap.outcome_notes ? `— ${ap.outcome_notes}` : ""}</span>
                      <span className="text-slate-500">{ap.scheduled_at.slice(0, 16).replace("T", " ")} · {ap.status}</span>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            {detail.conversion ? (
              <div className="p-3 bg-emerald-50 border border-emerald-200 rounded-lg text-xs">
                <span className="font-semibold">Conversion:</span> {detail.conversion.sale_id} · Status: {detail.conversion.status} · Value: ₹{Math.round((detail.conversion.final_sale_value_paise || 0) / 100).toLocaleString()}
              </div>
            ) : null}

            <div>
              <div className="text-xs font-semibold text-slate-700 mb-1">Assignment & Reassignment History</div>
              {detail.assignment_history.length === 0 ? (
                <div className="text-xs text-slate-400">No assignment history.</div>
              ) : (
                <div className="space-y-1.5 text-xs">
                  {detail.assignment_history.map((h) => (
                    <div key={h.assignment_id} className="p-2 border border-slate-100 rounded-lg">
                      <span className="font-medium">{h.from_exec_name ? `${h.from_exec_name} → ${h.to_exec_name}` : `Assigned → ${h.to_exec_name}`}</span>
                      <span className="text-slate-500"> · By {h.assigned_by_name} ({h.assigned_by_role}) · {h.created_at.slice(0, 16).replace("T", " ")}</span>
                      {h.reason ? <div className="text-slate-600">Reason: {h.reason}</div> : null}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {detail.handoffs && detail.handoffs.length > 0 ? (
              <div>
                <div className="text-xs font-semibold text-slate-700 mb-1">Human Assistance Requests</div>
                <div className="space-y-1.5 text-xs">
                  {detail.handoffs.map((hf) => (
                    <div key={hf.handoff_id} className="p-2 border border-amber-200 bg-amber-50/40 rounded-lg">
                      <div className="font-medium">{hf.reason} ({hf.routing_status})</div>
                      <div className="text-slate-600">{hf.summary}</div>
                    </div>
                  ))}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {reassignTarget ? (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <form onSubmit={submitReassign} className="bg-white rounded-2xl border border-slate-200 max-w-md w-full p-5 space-y-3">
            <div className="text-sm font-bold text-slate-900">
              Reassign {reassignTarget.vehicle_title || reassignTarget.vehicle_id} ({reassignTarget.branch_name})
            </div>
            <select
              aria-label="New sales executive"
              value={targetExec}
              onChange={(e) => setTargetExec(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
            >
              <option value="">— Select Eligible Executive —</option>
              {branchExecs.map((ex) => (
                <option key={ex.username} value={ex.username}>
                  {ex.name} ({ex.phone || ex.username})
                </option>
              ))}
            </select>
            <input
              type="text"
              value={reassignReason}
              onChange={(e) => setReassignReason(e.target.value)}
              placeholder="Reason for reassignment (required)…"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setReassignTarget(null)}
                className="px-3 py-1.5 border border-slate-300 rounded-lg text-xs"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={reassigning || !targetExec}
                className="px-4 py-1.5 bg-zinc-900 text-white rounded-lg text-xs font-semibold disabled:opacity-50"
              >
                {reassigning ? "Reassigning…" : "Confirm Reassign"}
              </button>
            </div>
          </form>
        </div>
      ) : null}

      {saleModalOpen && detail ? (
        <div className="fixed inset-0 z-[60] bg-black/50 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!saleVehicleId || !saleDate) return;
              setSaleBusy(true);
              try {
                const amtPaise = saleAmountInr.trim() ? Math.round(Number(saleAmountInr.trim()) * 100) : null;
                await apiFetch(`/opportunities/${encodeURIComponent(detail.opportunity.lead_id)}/sales/submit`, {
                  method: "POST",
                  body: JSON.stringify({
                    vehicle_id: saleVehicleId,
                    sale_date: saleDate,
                    actual_sale_amount_paise: amtPaise,
                    external_reference: saleRef.trim(),
                    notes: saleNotes.trim(),
                    replacement_reason: saleReplReason.trim(),
                  }),
                });
                setSaleModalOpen(false);
                setBanner("Sale submitted! Vehicle is now marked sold and awaiting Branch Manager verification.");
                await openDetail(detail.opportunity.lead_id);
                load();
              } catch (err: unknown) {
                setError(err instanceof Error ? err.message : "Failed to submit sale");
              } finally {
                setSaleBusy(false);
              }
            }}
            className="bg-white rounded-2xl border border-slate-200 max-w-lg w-full p-5 space-y-3 text-xs"
          >
            <div className="flex items-center justify-between border-b pb-2">
              <div className="text-sm font-bold text-slate-900">Submit Canonical Sale</div>
              <button type="button" onClick={() => setSaleModalOpen(false)} className="px-2 py-1 border rounded">Close</button>
            </div>
            <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-900">
              Submitting this sale immediately marks the selected vehicle as <strong>sold</strong> across the CRM and AI inventory, and sends it to your Branch Manager for verification.
            </div>
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Sold Vehicle (Branch-Scoped) *</label>
              <input
                value={vehicleSearchQ}
                onChange={(e) => setVehicleSearchQ(e.target.value)}
                placeholder="Filter branch vehicles…"
                className="w-full px-2.5 py-1.5 border rounded mb-1.5"
              />
              <select
                aria-label="Sold vehicle"
                value={saleVehicleId}
                onChange={(e) => setSaleVehicleId(e.target.value)}
                required
                className="w-full px-2.5 py-1.5 border rounded bg-white"
              >
                {detail.opportunity.vehicle_id ? (
                  <option value={detail.opportunity.vehicle_id}>
                    {detail.opportunity.vehicle_title || detail.opportunity.vehicle_id} ({detail.opportunity.vehicle_id}) — Current
                  </option>
                ) : null}
                {eligibleVehicles
                  .filter((v) => v.vehicle_id !== detail.opportunity.vehicle_id)
                  .filter((v) => !vehicleSearchQ.trim() || `${v.vehicle_id} ${v.title}`.toLowerCase().includes(vehicleSearchQ.trim().toLowerCase()))
                  .map((v) => (
                    <option key={v.vehicle_id} value={v.vehicle_id}>
                      {v.title} ({v.vehicle_id}) — ₹{Math.round(v.price / 100000 * 100) / 100}L
                    </option>
                  ))}
              </select>
            </div>
            {saleVehicleId && saleVehicleId !== detail.opportunity.vehicle_id ? (
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Replacement Vehicle Reason</label>
                <input
                  value={saleReplReason}
                  onChange={(e) => setSaleReplReason(e.target.value)}
                  placeholder="Why did customer buy a different vehicle?"
                  className="w-full px-2.5 py-1.5 border rounded"
                />
              </div>
            ) : null}
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Sale Date *</label>
                <input
                  type="date"
                  aria-label="Sale date"
                  value={saleDate}
                  onChange={(e) => setSaleDate(e.target.value)}
                  required
                  className="w-full px-2.5 py-1.5 border rounded"
                />
              </div>
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Sale Amount (₹ Optional)</label>
                <input
                  type="number"
                  min={1}
                  aria-label="Sale amount"
                  value={saleAmountInr}
                  onChange={(e) => setSaleAmountInr(e.target.value)}
                  placeholder="Leave blank if confidential"
                  className="w-full px-2.5 py-1.5 border rounded"
                />
              </div>
            </div>
            <div>
              <label className="block font-semibold text-slate-700 mb-1">External Reference / Invoice (Optional)</label>
              <input
                value={saleRef}
                onChange={(e) => setSaleRef(e.target.value)}
                placeholder="Invoice or receipt number"
                className="w-full px-2.5 py-1.5 border rounded"
              />
            </div>
            <div>
              <label className="block font-semibold text-slate-700 mb-1">Notes (Optional)</label>
              <textarea
                rows={2}
                value={saleNotes}
                onChange={(e) => setSaleNotes(e.target.value)}
                placeholder="Additional sale notes…"
                className="w-full px-2.5 py-1.5 border rounded"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setSaleModalOpen(false)} className="px-3 py-1.5 border rounded-lg">Cancel</button>
              <button type="submit" disabled={saleBusy} className="px-4 py-1.5 bg-emerald-700 text-white rounded-lg font-semibold disabled:opacity-50">
                {saleBusy ? "Submitting…" : "Confirm Submit Sale"}
              </button>
            </div>
          </form>
        </div>
      ) : null}
    </div>
  );
}

export default function OpportunitiesPage() {
  return (
    <Shell title="Canonical Sales Opportunities">
      {(me) => <OpportunitiesInner me={me} />}
    </Shell>
  );
}
