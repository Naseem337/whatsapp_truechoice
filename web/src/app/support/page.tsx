"use client";

import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, MeResponse } from "@/lib/api";

interface SupportRow {
  request_id: string;
  lead_id: string;
  customer_name: string;
  vehicle_title: string;
  category: string;
  subject: string;
  question: string;
  priority: string;
  status: string;
  current_exec_name: string;
  creator_name: string;
  original_mm_name: string;
  created_at: string;
}

interface SupportDetail {
  request: SupportRow;
  responses: {
    response_id: string;
    actor_name: string;
    actor_role: string;
    message: string;
    response_type: string;
    resulting_status: string;
    created_at: string;
  }[];
  opportunity: {
    lead_id: string;
    customer_name: string;
    vehicle_title: string;
    status: string;
  };
}

interface PendingApptReview {
  appointment_id: string;
  lead_id: string;
  customer_name: string;
  vehicle_title: string;
  appointment_type: string;
  scheduled_at: string;
  previous_exec_name: string;
  current_exec_name: string;
  current_exec_employee_id: string;
}

interface ClosureRow {
  closure_id: string;
  lead_id: string;
  customer_name: string;
  vehicle_title: string;
  requested_outcome: string;
  reason: string;
  status: string;
  decision_reason: string;
  requested_by_name: string;
  current_exec_name: string;
  pending_followups_count: number;
  scheduled_appointments_count: number;
  created_at: string;
}

function SupportInner({ me }: { me: MeResponse }) {
  const isMgrOrAdmin = me.user.is_admin || me.user.role === "branch_manager" || me.user.role === "sales_manager";
  const isExec = me.user.role === "sales_executive" || me.user.role === "salesman";

  const [tab, setTab] = useState<"support" | "appointments" | "closures">("support");
  const [requests, setRequests] = useState<SupportRow[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [statusF, setStatusF] = useState("");
  const [prioF, setPrioF] = useState("");
  const [catF, setCatF] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);

  const [apptReviews, setApptReviews] = useState<PendingApptReview[]>([]);
  const [closures, setClosures] = useState<ClosureRow[]>([]);
  const [detail, setDetail] = useState<SupportDetail | null>(null);
  const [replyText, setReplyText] = useState("");
  const [replyType, setReplyType] = useState("response");

  // Create support modal (for exec)
  const [showCreate, setShowCreate] = useState(false);
  const [myOpps, setMyOpps] = useState<{ lead_id: string; customer_name: string; vehicle_title: string }[]>([]);
  const [newLeadId, setNewLeadId] = useState("");
  const [newCat, setNewCat] = useState("price_negotiation");
  const [newPrio, setNewPrio] = useState("normal");
  const [newSubject, setNewSubject] = useState("");
  const [newDesc, setNewDesc] = useState("");

  const [banner, setBanner] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const loadSupport = useCallback(() => {
    setLoading(true);
    const qs = new URLSearchParams({
      status: statusF,
      priority: prioF,
      category: catF,
      search,
      page: String(page),
      page_size: "25",
    });
    apiFetch<{ requests: SupportRow[]; counts: Record<string, number>; total_pages: number }>(`/support?${qs}`)
      .then((d) => {
        setRequests(d.requests || []);
        setCounts(d.counts || {});
        setTotalPages(d.total_pages || 1);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load support requests"))
      .finally(() => setLoading(false));
  }, [statusF, prioF, catF, search, page]);

  const loadReviewsAndClosures = useCallback(() => {
    if (isMgrOrAdmin) {
      apiFetch<{ appointments: PendingApptReview[] }>("/appointments/pending-review")
        .then((d) => setApptReviews(d.appointments || []))
        .catch(() => {});
    }
    apiFetch<{ closures: ClosureRow[] }>("/closures")
      .then((d) => setClosures(d.closures || []))
      .catch(() => {});
  }, [isMgrOrAdmin]);

  useEffect(() => {
    loadSupport();
    loadReviewsAndClosures();
  }, [loadSupport, loadReviewsAndClosures]);

  async function openCreateModal() {
    setShowCreate(true);
    if (isExec) {
      apiFetch<{ opportunities: { lead_id: string; customer_name: string; vehicle_title: string }[] }>("/exec/opportunities?page_size=50")
        .then((d) => setMyOpps(d.opportunities || []))
        .catch(() => {});
    }
  }

  async function submitCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!newLeadId || !newSubject.trim() || !newDesc.trim()) return;
    try {
      await apiFetch(`/opportunities/${encodeURIComponent(newLeadId)}/support`, {
        method: "POST",
        body: JSON.stringify({
          category: newCat,
          priority: newPrio,
          subject: newSubject.trim(),
          description: newDesc.trim(),
        }),
      });
      setShowCreate(false);
      setNewSubject("");
      setNewDesc("");
      setBanner("Support request created.");
      loadSupport();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to create support request");
    }
  }

  async function openDetail(id: string) {
    try {
      const d = await apiFetch<SupportDetail>(`/support/${encodeURIComponent(id)}`);
      setDetail(d);
      setReplyText("");
      setReplyType(isExec ? "clarification_reply" : "response");
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to load request detail");
    }
  }

  async function submitReply(e: React.FormEvent) {
    e.preventDefault();
    if (!detail || !replyText.trim()) return;
    try {
      await apiFetch(`/support/${encodeURIComponent(detail.request.request_id)}/respond`, {
        method: "POST",
        body: JSON.stringify({ message: replyText.trim(), response_type: replyType }),
      });
      setBanner("Support response saved.");
      await openDetail(detail.request.request_id);
      loadSupport();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to respond");
    }
  }

  async function confirmAppt(ap: PendingApptReview) {
    try {
      await apiFetch(`/appointments/${encodeURIComponent(ap.appointment_id)}/confirm-responsibility`, {
        method: "POST",
        body: JSON.stringify({ expected_exec_employee_id: ap.current_exec_employee_id, notes: "Confirmed by Branch Manager" }),
      });
      setBanner(`Confirmed ${ap.current_exec_name} for appointment.`);
      loadReviewsAndClosures();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Confirmation failed");
    }
  }

  async function decideClosure(c: ClosureRow, decision: "approve" | "reject") {
    const reason = window.prompt(`Reason to ${decision} closure:`);
    if (!reason || !reason.trim()) return;
    try {
      await apiFetch(`/closures/${encodeURIComponent(c.closure_id)}/decide`, {
        method: "POST",
        body: JSON.stringify({ decision, reason: reason.trim() }),
      });
      setBanner(`Closure ${decision}d.`);
      loadReviewsAndClosures();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Decision failed");
    }
  }

  return (
    <div className="space-y-4">
      {banner ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl text-sm">{banner}</div> : null}
      {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div> : null}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex gap-2">
          <button onClick={() => setTab("support")} className={`px-3 py-1.5 rounded-lg text-sm font-medium ${tab === "support" ? "bg-zinc-900 text-white" : "bg-white border"}`}>
            Sales Support ({counts.open ?? 0} open)
          </button>
          {isMgrOrAdmin ? (
            <button onClick={() => setTab("appointments")} className={`px-3 py-1.5 rounded-lg text-sm font-medium ${tab === "appointments" ? "bg-zinc-900 text-white" : "bg-white border"}`}>
              Appointment Reviews ({apptReviews.length})
            </button>
          ) : null}
          <button onClick={() => setTab("closures")} className={`px-3 py-1.5 rounded-lg text-sm font-medium ${tab === "closures" ? "bg-zinc-900 text-white" : "bg-white border"}`}>
            Closure Requests ({closures.filter((x) => x.status === "pending").length})
          </button>
        </div>
        {isExec ? (
          <button onClick={openCreateModal} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg text-sm font-medium">
            + New Support Request
          </button>
        ) : null}
      </div>

      {tab === "support" ? (
        <div className="space-y-4">
          <div className="grid grid-cols-3 md:grid-cols-6 gap-2">
            {[
              ["Open", counts.open ?? 0],
              ["In Progress", counts.in_progress ?? 0],
              ["Clarification", counts.awaiting_clarification ?? 0],
              ["Escalated", counts.escalated ?? 0],
              ["Resolved", counts.resolved ?? 0],
              ["Urgent", counts.urgent ?? 0],
            ].map(([lbl, val]) => (
              <div key={String(lbl)} className="bg-white border border-slate-200 rounded-xl p-3">
                <div className="text-xs text-slate-500">{lbl}</div>
                <div className="text-xl font-bold">{val}</div>
              </div>
            ))}
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap gap-2">
            <input value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} placeholder="Search subject, customer, vehicle…" className="px-3 py-1.5 border rounded-lg text-sm flex-1 min-w-[180px]" />
            <select aria-label="Support status" value={statusF} onChange={(e) => { setStatusF(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All Statuses</option>
              <option value="open">Open</option>
              <option value="in_progress">In Progress</option>
              <option value="awaiting_clarification">Awaiting Clarification</option>
              <option value="escalated">Escalated</option>
              <option value="resolved">Resolved</option>
            </select>
            <select aria-label="Support priority" value={prioF} onChange={(e) => { setPrioF(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All Priorities</option>
              <option value="urgent">Urgent</option>
              <option value="high">High</option>
              <option value="normal">Normal</option>
              <option value="low">Low</option>
            </select>
            <select aria-label="Support category" value={catF} onChange={(e) => { setCatF(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All Categories</option>
              <option value="price_negotiation">Price Negotiation</option>
              <option value="finance">Finance</option>
              <option value="vehicle_info">Vehicle Info</option>
              <option value="exchange">Exchange</option>
              <option value="documentation">Documentation</option>
              <option value="customer_escalation">Customer Escalation</option>
            </select>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr>
                  <th className="p-3">Subject / Customer</th>
                  <th className="p-3">Category</th>
                  <th className="p-3">Priority</th>
                  <th className="p-3">Status</th>
                  <th className="p-3">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading && !requests.length ? (
                  <tr><td colSpan={5} className="p-6 text-center text-slate-500">Loading support requests…</td></tr>
                ) : requests.length === 0 ? (
                  <tr><td colSpan={5} className="p-6 text-center text-slate-500">No support requests found.</td></tr>
                ) : (
                  requests.map((r) => (
                    <tr key={r.request_id}>
                      <td className="p-3">
                        <div className="font-semibold">{r.subject}</div>
                        <div className="text-xs text-slate-500">{r.customer_name} · {r.vehicle_title} · Exec: {r.current_exec_name}</div>
                      </td>
                      <td className="p-3 text-xs uppercase">{r.category.replace("_", " ")}</td>
                      <td className="p-3 text-xs uppercase font-medium">{r.priority}</td>
                      <td className="p-3"><span className="px-2 py-0.5 rounded-full text-xs bg-slate-100 uppercase">{r.status}</span></td>
                      <td className="p-3"><button onClick={() => openDetail(r.request_id)} className="px-2.5 py-1 text-xs border rounded">Open</button></td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
          {totalPages > 1 ? (
            <div className="flex justify-between text-xs">
              <span>Page {page} of {totalPages}</span>
              <div className="space-x-2">
                <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="px-2 py-1 border rounded disabled:opacity-40">Prev</button>
                <button disabled={page >= totalPages} onClick={() => setPage((p) => p + 1)} className="px-2 py-1 border rounded disabled:opacity-40">Next</button>
              </div>
            </div>
          ) : null}
        </div>
      ) : tab === "appointments" ? (
        <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
              <tr><th className="p-3">Customer / Vehicle</th><th className="p-3">Schedule</th><th className="p-3">Previous → Current Exec</th><th className="p-3">Action</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {apptReviews.length === 0 ? (
                <tr><td colSpan={4} className="p-6 text-center text-slate-500">No appointments pending responsibility confirmation.</td></tr>
              ) : (
                apptReviews.map((ap) => (
                  <tr key={ap.appointment_id}>
                    <td className="p-3 font-medium">{ap.customer_name} · {ap.vehicle_title}</td>
                    <td className="p-3 text-xs">{ap.appointment_type.replace("_", " ")} · {ap.scheduled_at.slice(0, 16).replace("T", " ")}</td>
                    <td className="p-3 text-xs">{ap.previous_exec_name} → <span className="font-semibold">{ap.current_exec_name}</span></td>
                    <td className="p-3">
                      <button onClick={() => confirmAppt(ap)} className="px-2.5 py-1 text-xs bg-zinc-900 text-white rounded">Confirm Current Exec</button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
          <table className="w-full text-sm text-left">
            <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
              <tr><th className="p-3">Customer / Vehicle</th><th className="p-3">Requested</th><th className="p-3">Commitments</th><th className="p-3">Status</th><th className="p-3">Action</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {closures.length === 0 ? (
                <tr><td colSpan={5} className="p-6 text-center text-slate-500">No closure requests.</td></tr>
              ) : (
                closures.map((c) => (
                  <tr key={c.closure_id}>
                    <td className="p-3">
                      <div className="font-medium">{c.customer_name} · {c.vehicle_title}</div>
                      <div className="text-xs text-slate-500">By {c.requested_by_name}: {c.reason}</div>
                    </td>
                    <td className="p-3 text-xs uppercase font-semibold">{c.requested_outcome}</td>
                    <td className="p-3 text-xs">{c.pending_followups_count} follow-ups · {c.scheduled_appointments_count} appts</td>
                    <td className="p-3 text-xs uppercase">{c.status} {c.decision_reason ? `(${c.decision_reason})` : ""}</td>
                    <td className="p-3 space-x-1.5">
                      {isMgrOrAdmin && c.status === "pending" ? (
                        <>
                          <button onClick={() => decideClosure(c, "approve")} className="px-2 py-1 text-xs bg-zinc-900 text-white rounded">Approve</button>
                          <button onClick={() => decideClosure(c, "reject")} className="px-2 py-1 text-xs border rounded text-red-700">Reject</button>
                        </>
                      ) : null}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}

      {showCreate ? (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <form onSubmit={submitCreate} className="bg-white rounded-2xl p-5 max-w-md w-full space-y-3">
            <div className="text-sm font-bold">New Sales Support Request</div>
            <select aria-label="Select opportunity" value={newLeadId} onChange={(e) => setNewLeadId(e.target.value)} required className="w-full px-3 py-2 border rounded-lg text-sm">
              <option value="">— Select Assigned Opportunity —</option>
              {myOpps.map((o) => <option key={o.lead_id} value={o.lead_id}>{o.customer_name} · {o.vehicle_title}</option>)}
            </select>
            <div className="flex gap-2">
              <select aria-label="Category" value={newCat} onChange={(e) => setNewCat(e.target.value)} className="px-3 py-2 border rounded-lg text-sm flex-1">
                <option value="price_negotiation">Price Negotiation Assistance</option>
                <option value="finance">Finance Assistance</option>
                <option value="vehicle_info">Vehicle Information</option>
                <option value="exchange">Exchange Assistance</option>
                <option value="documentation">Documentation Assistance</option>
                <option value="customer_escalation">Customer Escalation</option>
              </select>
              <select aria-label="Priority" value={newPrio} onChange={(e) => setNewPrio(e.target.value)} className="px-3 py-2 border rounded-lg text-sm">
                <option value="normal">Normal</option>
                <option value="high">High</option>
                <option value="urgent">Urgent</option>
                <option value="low">Low</option>
              </select>
            </div>
            <input value={newSubject} onChange={(e) => setNewSubject(e.target.value)} placeholder="Subject…" required className="w-full px-3 py-2 border rounded-lg text-sm" />
            <textarea value={newDesc} onChange={(e) => setNewDesc(e.target.value)} placeholder="Describe assistance needed…" required rows={3} className="w-full px-3 py-2 border rounded-lg text-sm" />
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setShowCreate(false)} className="px-3 py-1.5 text-xs border rounded-lg">Cancel</button>
              <button type="submit" className="px-3 py-1.5 text-xs bg-zinc-900 text-white rounded-lg">Submit Request</button>
            </div>
          </form>
        </div>
      ) : null}

      {detail ? (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <div className="bg-white rounded-2xl max-w-xl w-full max-h-[90vh] overflow-y-auto p-5 space-y-4">
            <div className="flex justify-between items-start border-b pb-3">
              <div>
                <div className="font-bold text-sm">{detail.request.subject}</div>
                <div className="text-xs text-slate-500">{detail.opportunity.customer_name} · {detail.opportunity.vehicle_title} · Status: {detail.request.status}</div>
              </div>
              <button onClick={() => setDetail(null)} className="px-2.5 py-1 text-xs border rounded">Close</button>
            </div>
            <div className="text-sm bg-slate-50 p-3 rounded-lg">{detail.request.question}</div>
            <div className="space-y-2">
              <div className="text-xs font-semibold text-slate-700">Responses</div>
              {detail.responses.map((rp) => (
                <div key={rp.response_id} className="p-2.5 border rounded-lg text-xs">
                  <div className="font-semibold">{rp.actor_name} ({rp.actor_role}) · {rp.response_type} → {rp.resulting_status}</div>
                  <div className="text-slate-700 mt-0.5">{rp.message}</div>
                </div>
              ))}
            </div>
            {!["resolved", "cancelled"].includes(detail.request.status) ? (
              <form onSubmit={submitReply} className="space-y-2 border-t pt-3">
                {isMgrOrAdmin ? (
                  <select aria-label="Response action" value={replyType} onChange={(e) => setReplyType(e.target.value)} className="w-full px-3 py-1.5 border rounded-lg text-xs">
                    <option value="response">Management Response</option>
                    <option value="clarification_request">Request Clarification</option>
                    <option value="resolution">Resolve Request</option>
                    <option value="escalation">Escalate to Admin</option>
                  </select>
                ) : null}
                <textarea value={replyText} onChange={(e) => setReplyText(e.target.value)} placeholder="Write response…" required rows={2} className="w-full px-3 py-1.5 border rounded-lg text-xs" />
                <button type="submit" className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg text-xs font-medium">Send Response</button>
              </form>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default function SupportPage() {
  return (
    <Shell title="Sales Support & Approvals">
      {(me) => <SupportInner me={me} />}
    </Shell>
  );
}
