"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import AssignHotLeadModal from "@/components/AssignHotLeadModal";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface SummaryResponse {
  assigned_account: {
    number_id: string;
    display_phone: string;
    label: string;
    status: string;
  } | null;
  account_unassigned: boolean;
  counts: {
    hot_qualifications: number;
    warm_qualifications: number;
    cold_qualifications: number;
    pending_review: number;
    human_attention: number;
    total_qualifications: number;
    forwarded_opportunities: number;
    active_forwarded_opportunities: number;
    converted_opportunities: number;
    lost_or_cancelled_opportunities: number;
    unread_notifications: number;
  };
}

interface QualificationItem {
  qualification_id: string;
  conversation_id: string;
  number_id: string;
  phone: string;
  customer_name: string;
  whatsapp_account_label: string;
  whatsapp_display_phone: string;
  temperature: string;
  reason: string;
  source: string;
  supporting_event_id: string;
  supporting_message_text: string | null;
  interested_vehicle_id: string;
  recommended_vehicle_ids: string[];
  vehicle_interests: string[];
  budget_max: number | null;
  fuel: string | null;
  model: string | null;
  make: string | null;
  notes: string | null;
  callback_requested: boolean;
  visit_requested: boolean;
  test_drive_requested: boolean;
  finance_requested: boolean;
  review_state: string;
  ai_state: string;
  bot_paused: boolean;
  human_attention_required: boolean;
  qualified_at: string;
  updated_at: string;
  last_interaction: string;
  forwarded_count: number;
  related_opportunities: {
    lead_id: string;
    vehicle_id: string;
    vehicle_title: string;
    status: string;
    current_exec_name: string;
    branch_name: string;
  }[];
}

interface QualificationDetailPayload {
  qualification: QualificationItem;
  messages: { id: string; direction: string; text: string; ts: string; source: string }[];
  requirements: { id: string; make: string | null; model: string | null; budget_max: number | null; fuel: string | null; status: string; notes: string | null; created_at: string }[];
  enquiries: { id: string; name: string | null; interest: string; budget: number | null; notes: string | null; created_at: string }[];
}

interface NotificationItem {
  notification_id: string;
  title: string;
  body: string;
  kind: string;
  entity_id: string;
  is_read: number;
  created_at: string;
}

function formatBudget(amount: number | null): string {
  if (!amount) return "Not provided";
  if (amount >= 100000) return `₹${(amount / 100000).toFixed(2)} L`;
  return `₹${amount.toLocaleString("en-IN")}`;
}

function AiLeadsBody({ role, displayName }: { role: string; displayName: string }) {
  const [summary, setSummary] = useState<SummaryResponse | null>(null);
  const [items, setItems] = useState<QualificationItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [banner, setBanner] = useState("");

  // Filters
  const [tempFilter, setTempFilter] = useState("");
  const [reviewFilter, setReviewFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [assignedFilter, setAssignedFilter] = useState("");
  const [attentionFilter, setAttentionFilter] = useState("");
  const [search, setSearch] = useState("");

  // Detail & Override & Assignment & Notifications
  const [detail, setDetail] = useState<QualificationDetailPayload | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [overrideTemp, setOverrideTemp] = useState("hot");
  const [overrideReason, setOverrideReason] = useState("");
  const [overrideSaving, setOverrideSaving] = useState(false);
  const [assignTarget, setAssignTarget] = useState<QualificationItem | null>(null);
  const [notifs, setNotifs] = useState<NotificationItem[]>([]);
  const [showNotifs, setShowNotifs] = useState(false);

  const reqSeq = useRef(0);

  const loadSummaryAndNotifs = useCallback(async () => {
    try {
      const [s, n] = await Promise.all([
        apiFetch<SummaryResponse>("/qualifications/summary"),
        apiFetch<{ notifications: NotificationItem[] }>("/notifications"),
      ]);
      setSummary(s);
      setNotifs(n.notifications || []);
    } catch {
      // handled on queue load if unauthorized
    }
  }, []);

  const loadQueue = useCallback(async () => {
    const seq = ++reqSeq.current;
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (tempFilter) params.set("temperature", tempFilter);
      if (reviewFilter) params.set("review_state", reviewFilter);
      if (sourceFilter) params.set("source", sourceFilter);
      if (assignedFilter) params.set("assigned_state", assignedFilter);
      if (attentionFilter) params.set("human_attention", attentionFilter);
      if (search.trim()) params.set("search", search.trim());
      params.set("page", String(page));
      params.set("page_size", "20");
      const data = await apiFetch<{
        qualifications: QualificationItem[];
        total: number;
        page: number;
        total_pages: number;
      }>(`/qualifications?${params.toString()}`);
      if (seq !== reqSeq.current) return;
      setItems(data.qualifications || []);
      setTotal(data.total || 0);
      setTotalPages(data.total_pages || 1);
      setError("");
    } catch (e: unknown) {
      if (seq !== reqSeq.current) return;
      setError(e instanceof Error ? e.message : "Failed to load AI lead queue.");
    } finally {
      if (seq === reqSeq.current) setLoading(false);
    }
  }, [tempFilter, reviewFilter, sourceFilter, assignedFilter, attentionFilter, search, page]);

  useEffect(() => {
    loadSummaryAndNotifs();
  }, [loadSummaryAndNotifs]);

  useEffect(() => {
    loadQueue();
  }, [loadQueue]);

  async function openDetail(qualId: string) {
    setDetailLoading(true);
    try {
      const d = await apiFetch<QualificationDetailPayload>(`/qualifications/${encodeURIComponent(qualId)}`);
      setDetail(d);
      setOverrideTemp(d.qualification.temperature);
      setOverrideReason("");
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to load qualification detail.");
    } finally {
      setDetailLoading(false);
    }
  }

  async function handleReviewState(qualId: string, reviewState: string) {
    try {
      await apiFetch(`/qualifications/${encodeURIComponent(qualId)}/review`, {
        method: "POST",
        body: JSON.stringify({ review_state: reviewState }),
      });
      await Promise.all([loadQueue(), loadSummaryAndNotifs()]);
      if (detail?.qualification.qualification_id === qualId) {
        await openDetail(qualId);
      }
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to update review state.");
    }
  }

  async function handleOverrideSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!detail) return;
    if (!overrideReason.trim()) {
      setError("Please enter a reason for manual temperature override.");
      return;
    }
    setOverrideSaving(true);
    try {
      await apiFetch("/qualifications/override", {
        method: "POST",
        body: JSON.stringify({
          number_id: detail.qualification.number_id,
          phone: detail.qualification.phone,
          temperature: overrideTemp,
          reason: overrideReason.trim(),
        }),
      });
      setOverrideReason("");
      await Promise.all([
        loadQueue(),
        loadSummaryAndNotifs(),
        openDetail(detail.qualification.qualification_id),
      ]);
      setBanner("Qualification temperature updated manually.");
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to override qualification.");
    } finally {
      setOverrideSaving(false);
    }
  }

  async function markNotifRead(id: string) {
    await apiFetch(`/notifications/${encodeURIComponent(id)}/read`, { method: "POST" }).catch(() => {});
    loadSummaryAndNotifs();
  }

  if (role !== "admin" && role !== "boss" && role !== "marketing_manager") {
    return (
      <div className="p-6 bg-red-50 border border-red-200 rounded-xl text-sm text-red-700">
        Access restricted: Only Marketing Managers and Admin can access the AI Lead Queue.
      </div>
    );
  }

  const c = summary?.counts;
  const summaryCards = [
    {
      label: "Hot Qualifications",
      value: c?.hot_qualifications ?? 0,
      onClick: () => {
        setTempFilter("hot");
        setReviewFilter("");
        setAttentionFilter("");
        setPage(1);
      },
      tone: "text-red-700",
    },
    {
      label: "Warm Qualifications",
      value: c?.warm_qualifications ?? 0,
      onClick: () => {
        setTempFilter("warm");
        setReviewFilter("");
        setAttentionFilter("");
        setPage(1);
      },
      tone: "text-amber-700",
    },
    {
      label: "Cold Qualifications",
      value: c?.cold_qualifications ?? 0,
      onClick: () => {
        setTempFilter("cold");
        setReviewFilter("");
        setAttentionFilter("");
        setPage(1);
      },
      tone: "text-slate-700",
    },
    {
      label: "Pending Review",
      value: c?.pending_review ?? 0,
      onClick: () => {
        setTempFilter("");
        setReviewFilter("new");
        setAttentionFilter("");
        setPage(1);
      },
      tone: "text-blue-700",
    },
    {
      label: "Human Attention",
      value: c?.human_attention ?? 0,
      onClick: () => {
        setTempFilter("");
        setReviewFilter("");
        setAttentionFilter("yes");
        setPage(1);
      },
      tone: "text-rose-700",
    },
    {
      label: "Forwarded Opportunities",
      value: c?.forwarded_opportunities ?? 0,
      href: "/opportunities",
      tone: "text-emerald-700",
    },
    {
      label: "Active Forwarded",
      value: c?.active_forwarded_opportunities ?? 0,
      href: "/opportunities?status=assigned",
      tone: "text-emerald-700",
    },
    {
      label: "Converted",
      value: c?.converted_opportunities ?? 0,
      href: "/opportunities?status=converted_sold",
      tone: "text-indigo-700",
    },
    {
      label: "Lost / Cancelled",
      value: c?.lost_or_cancelled_opportunities ?? 0,
      href: "/opportunities?status=lost",
      tone: "text-slate-600",
    },
  ];

  return (
    <div className="space-y-4">
      {/* WhatsApp Account Overview + Notifications Toggle */}
      <div className="bg-white border border-slate-200 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Authorized WhatsApp Account
          </div>
          {summary?.account_unassigned ? (
            <div className="text-sm text-amber-700 font-medium mt-0.5">
              No WhatsApp account is currently assigned to you. Contact Admin to assign a number.
            </div>
          ) : summary?.assigned_account ? (
            <div className="text-sm text-slate-900 font-semibold mt-0.5">
              {summary.assigned_account.label} · {summary.assigned_account.display_phone}{" "}
              <span className="ml-2 px-2 py-0.5 text-xs rounded bg-emerald-50 text-emerald-700">
                Assigned · {summary.assigned_account.status}
              </span>
            </div>
          ) : (
            <div className="text-sm text-slate-700 mt-0.5">
              Admin Tenant View (All authorized WhatsApp accounts)
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setShowNotifs((v) => !v)}
            className="px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-medium hover:bg-slate-50"
          >
            Notifications ({c?.unread_notifications ?? 0} unread)
          </button>
          <Link
            href="/opportunities"
            className="px-3 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-medium"
          >
            My Forwarded Leads
          </Link>
        </div>
      </div>

      {showNotifs ? (
        <div className="bg-white border border-slate-200 rounded-xl p-4 space-y-2">
          <div className="text-xs font-bold uppercase text-slate-500">Notifications</div>
          {notifs.length === 0 ? (
            <div className="text-xs text-slate-400">No notifications yet.</div>
          ) : (
            notifs.slice(0, 10).map((n) => (
              <div
                key={n.notification_id}
                className={`p-2.5 rounded-lg border text-xs flex items-center justify-between gap-2 ${
                  n.is_read ? "bg-slate-50 border-slate-100 text-slate-500" : "bg-blue-50/50 border-blue-200 text-slate-800"
                }`}
              >
                <div>
                  <div className="font-semibold">{n.title}</div>
                  <div>{n.body}</div>
                </div>
                {!n.is_read ? (
                  <button
                    type="button"
                    onClick={() => markNotifRead(n.notification_id)}
                    className="px-2 py-1 bg-white border border-slate-300 rounded text-[11px]"
                  >
                    Mark read
                  </button>
                ) : null}
              </div>
            ))
          )}
        </div>
      ) : null}

      {banner ? (
        <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl text-xs flex items-center justify-between">
          <span>{banner}</span>
          <button type="button" onClick={() => setBanner("")} className="underline">Dismiss</button>
        </div>
      ) : null}
      {error ? (
        <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-xs">{error}</div>
      ) : null}

      {/* Summary Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
        {summaryCards.map((card) =>
          card.href ? (
            <Link
              key={card.label}
              href={card.href}
              className="bg-white border border-slate-200 rounded-xl p-3 hover:border-slate-300 transition"
            >
              <div className="text-[11px] text-slate-500">{card.label}</div>
              <div className={`text-xl font-bold mt-0.5 ${card.tone}`}>{card.value}</div>
            </Link>
          ) : (
            <button
              key={card.label}
              type="button"
              onClick={card.onClick}
              className="bg-white border border-slate-200 rounded-xl p-3 text-left hover:border-slate-300 transition"
            >
              <div className="text-[11px] text-slate-500">{card.label}</div>
              <div className={`text-xl font-bold mt-0.5 ${card.tone}`}>{card.value}</div>
            </button>
          )
        )}
      </div>

      {/* Filters & Search */}
      <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap items-center gap-2">
        <input
          type="text"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
          placeholder="Search customer, phone, reason, model…"
          className="flex-1 min-w-[200px] px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
        />
        <select
          aria-label="Temperature filter"
          value={tempFilter}
          onChange={(e) => {
            setTempFilter(e.target.value);
            setPage(1);
          }}
          className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs"
        >
          <option value="">All Temperatures</option>
          <option value="hot">Hot</option>
          <option value="warm">Warm</option>
          <option value="cold">Cold</option>
        </select>
        <select
          aria-label="Review state filter"
          value={reviewFilter}
          onChange={(e) => {
            setReviewFilter(e.target.value);
            setPage(1);
          }}
          className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs"
        >
          <option value="">All Review States</option>
          <option value="new">Pending Review</option>
          <option value="reviewed">Reviewed</option>
          <option value="forwarded">Forwarded</option>
          <option value="human_attention">Human Attention</option>
        </select>
        <select
          aria-label="Source filter"
          value={sourceFilter}
          onChange={(e) => {
            setSourceFilter(e.target.value);
            setPage(1);
          }}
          className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs"
        >
          <option value="">All Sources</option>
          <option value="auto">AI Auto</option>
          <option value="manual">Manual Override</option>
        </select>
        <select
          aria-label="Assignment filter"
          value={assignedFilter}
          onChange={(e) => {
            setAssignedFilter(e.target.value);
            setPage(1);
          }}
          className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs"
        >
          <option value="">All Assignment States</option>
          <option value="unassigned">Not Forwarded Yet</option>
          <option value="assigned">Forwarded</option>
        </select>
        {(tempFilter || reviewFilter || sourceFilter || assignedFilter || attentionFilter || search) ? (
          <button
            type="button"
            onClick={() => {
              setTempFilter("");
              setReviewFilter("");
              setSourceFilter("");
              setAssignedFilter("");
              setAttentionFilter("");
              setSearch("");
              setPage(1);
            }}
            className="px-2.5 py-1.5 text-xs text-slate-600 underline"
          >
            Reset
          </button>
        ) : null}
      </div>

      {/* Queue List */}
      <div className="space-y-2.5">
        {loading ? (
          <div className="bg-white border border-slate-200 rounded-xl p-6 text-center text-sm text-slate-400">
            Loading AI qualification queue…
          </div>
        ) : items.length === 0 ? (
          <div className="bg-white border border-slate-200 rounded-xl p-6 text-center text-sm text-slate-400">
            No AI-qualified leads match your current filters.
          </div>
        ) : (
          items.map((q) => (
            <div key={q.qualification_id} className="bg-white border border-slate-200 rounded-xl p-4 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-slate-900">{q.customer_name || q.phone}</span>
                  <span className="text-xs text-slate-500">{q.phone}</span>
                  <span
                    className={`px-2 py-0.5 rounded text-xs font-semibold uppercase ${
                      q.temperature === "hot"
                        ? "bg-red-50 text-red-700"
                        : q.temperature === "warm"
                        ? "bg-amber-50 text-amber-700"
                        : "bg-slate-100 text-slate-700"
                    }`}
                  >
                    {q.temperature}
                  </span>
                  <span className="px-2 py-0.5 rounded text-[11px] bg-slate-100 text-slate-600">
                    {q.source === "manual" ? "Manual" : "AI Auto"}
                  </span>
                  <span className="px-2 py-0.5 rounded text-[11px] bg-blue-50 text-blue-700">
                    {q.review_state}
                  </span>
                  <span className="px-2 py-0.5 rounded text-[11px] bg-emerald-50 text-emerald-700">
                    {q.ai_state}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => openDetail(q.qualification_id)}
                    className="px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-medium hover:bg-slate-50"
                  >
                    Review Details
                  </button>
                  <button
                    type="button"
                    onClick={() => setAssignTarget(q)}
                    className="px-3 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-semibold hover:bg-zinc-800"
                  >
                    Assign Hot Lead
                  </button>
                </div>
              </div>

              <div className="text-xs text-slate-700">
                <span className="font-semibold">Reason:</span> {q.reason || "Not provided"}
                {q.supporting_message_text ? (
                  <span className="text-slate-500"> · Evidence: “{q.supporting_message_text.slice(0, 90)}”</span>
                ) : null}
              </div>

              <div className="grid sm:grid-cols-2 md:grid-cols-4 gap-2 text-xs text-slate-600 pt-1 border-t border-slate-100">
                <div>
                  <span className="font-semibold">Budget:</span> {formatBudget(q.budget_max)}
                </div>
                <div>
                  <span className="font-semibold">Fuel / Model:</span>{" "}
                  {q.fuel || "Not provided"} · {q.model || q.make || "Not provided"}
                </div>
                <div>
                  <span className="font-semibold">AI Recommended:</span>{" "}
                  {q.recommended_vehicle_ids.length ? q.recommended_vehicle_ids.join(", ") : "None"}
                </div>
                <div>
                  <span className="font-semibold">Forwarded Opps:</span>{" "}
                  {q.related_opportunities.length > 0
                    ? q.related_opportunities.map((o) => `${o.vehicle_title || o.vehicle_id} (${o.status})`).join(", ")
                    : "None"}
                </div>
              </div>
            </div>
          ))
        )}
      </div>

      {/* Pagination */}
      {totalPages > 1 ? (
        <div className="flex items-center justify-between text-xs text-slate-600 pt-2">
          <span>
            Showing page {page} of {totalPages} ({total} total)
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="px-3 py-1 border border-slate-300 rounded-lg disabled:opacity-40"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              className="px-3 py-1 border border-slate-300 rounded-lg disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      ) : null}

      {/* Qualification Detail Drawer / Modal */}
      {detail || detailLoading ? (
        <div className="fixed inset-0 z-40 bg-black/40 flex justify-end" role="dialog" aria-modal="true">
          <div className="bg-white w-full max-w-2xl h-full overflow-y-auto p-5 space-y-4 border-l border-slate-200">
            {detailLoading && !detail ? (
              <div className="text-sm text-slate-500">Loading qualification details…</div>
            ) : detail ? (
              <>
                <div className="flex items-start justify-between border-b border-slate-100 pb-3">
                  <div>
                    <h2 className="text-base font-bold text-slate-900">
                      {detail.qualification.customer_name || detail.qualification.phone}
                    </h2>
                    <div className="text-xs text-slate-500">
                      {detail.qualification.phone} · {detail.qualification.whatsapp_account_label} · AI State:{" "}
                      {detail.qualification.ai_state}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setDetail(null)}
                    className="px-2.5 py-1 border border-slate-300 rounded-lg text-xs"
                  >
                    Close
                  </button>
                </div>

                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => setAssignTarget(detail.qualification)}
                    className="px-3 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-semibold"
                  >
                    Assign Hot Lead
                  </button>
                  <button
                    type="button"
                    onClick={() => handleReviewState(detail.qualification.qualification_id, "reviewed")}
                    className="px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-medium"
                  >
                    Mark Reviewed
                  </button>
                  <button
                    type="button"
                    onClick={() => handleReviewState(detail.qualification.qualification_id, "human_attention")}
                    className="px-3 py-1.5 rounded-lg border border-rose-300 text-rose-700 text-xs font-medium"
                  >
                    Flag Human Attention
                  </button>
                  <Link
                    href="/inbox"
                    className="px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-medium"
                  >
                    Open WhatsApp Inbox
                  </Link>
                </div>

                {/* Manual Override Form */}
                <form onSubmit={handleOverrideSubmit} className="p-3 bg-slate-50 border border-slate-200 rounded-xl space-y-2">
                  <div className="text-xs font-bold text-slate-800">Manual Temperature Override</div>
                  <div className="flex flex-wrap gap-2">
                    <select
                      aria-label="Override temperature"
                      value={overrideTemp}
                      onChange={(e) => setOverrideTemp(e.target.value)}
                      className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white"
                    >
                      <option value="hot">Hot</option>
                      <option value="warm">Warm</option>
                      <option value="cold">Cold</option>
                    </select>
                    <input
                      type="text"
                      value={overrideReason}
                      onChange={(e) => setOverrideReason(e.target.value)}
                      placeholder="Reason for manual override (required)…"
                      className="flex-1 min-w-[180px] px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white"
                    />
                    <button
                      type="submit"
                      disabled={overrideSaving}
                      className="px-3 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-semibold"
                    >
                      {overrideSaving ? "Saving…" : "Save Override"}
                    </button>
                  </div>
                </form>

                {/* Requirements & AI Recommendations */}
                <div className="grid sm:grid-cols-2 gap-3 text-xs">
                  <div className="p-3 border border-slate-200 rounded-xl space-y-1">
                    <div className="font-bold text-slate-800">Requirements &amp; Enquiries</div>
                    {detail.requirements.length === 0 && detail.enquiries.length === 0 ? (
                      <div className="text-slate-400">No structured requirements stored yet.</div>
                    ) : (
                      <>
                        {detail.requirements.map((rq) => (
                          <div key={rq.id} className="text-slate-700">
                            Req: {rq.make || ""} {rq.model || ""} · {formatBudget(rq.budget_max)} · {rq.fuel || "any"}
                          </div>
                        ))}
                        {detail.enquiries.map((eq) => (
                          <div key={eq.id} className="text-slate-700">
                            Enquiry: {eq.interest} {eq.budget ? `(${formatBudget(eq.budget)})` : ""}
                          </div>
                        ))}
                      </>
                    )}
                  </div>

                  <div className="p-3 border border-slate-200 rounded-xl space-y-1">
                    <div className="font-bold text-slate-800">AI Recommendations (Not Confirmed)</div>
                    <div className="text-slate-700">
                      {detail.qualification.recommended_vehicle_ids.length
                        ? detail.qualification.recommended_vehicle_ids.join(", ")
                        : "None"}
                    </div>
                    <div className="font-bold text-slate-800 pt-2">Related Opportunities</div>
                    {detail.qualification.related_opportunities.length === 0 ? (
                      <div className="text-slate-400">No opportunity created yet.</div>
                    ) : (
                      detail.qualification.related_opportunities.map((o) => (
                        <div key={o.lead_id} className="text-slate-700">
                          {o.vehicle_title || o.vehicle_id} · {o.branch_name} · {o.current_exec_name} ({o.status})
                        </div>
                      ))
                    )}
                  </div>
                </div>

                {/* Authorized Conversation History */}
                <div className="border border-slate-200 rounded-xl p-3 space-y-2">
                  <div className="text-xs font-bold text-slate-800">Authorized Conversation History</div>
                  {detail.messages.length === 0 ? (
                    <div className="text-xs text-slate-400">No messages in your authorized period.</div>
                  ) : (
                    <div className="space-y-1.5 max-h-60 overflow-y-auto">
                      {detail.messages.map((m) => (
                        <div
                          key={m.id}
                          className={`p-2 rounded-lg text-xs ${
                            m.direction === "in" ? "bg-slate-100 text-slate-800" : "bg-emerald-50 text-emerald-900"
                          }`}
                        >
                          <span className="font-semibold uppercase mr-1.5">
                            {m.direction === "in" ? "Customer" : m.source}:
                          </span>
                          {m.text}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* Shared Hot Lead Assignment Modal */}
      {assignTarget ? (
        <AssignHotLeadModal
          open={Boolean(assignTarget)}
          onClose={() => setAssignTarget(null)}
          onAssigned={(opp) => {
            setBanner(`Assigned ${opp.vehicle_title} (${opp.branch_name}) — Opportunity ${opp.lead_id}`);
            loadQueue();
            loadSummaryAndNotifs();
          }}
          phone={assignTarget.phone}
          customerName={assignTarget.customer_name}
          sourceNumberId={assignTarget.number_id}
          qualificationSource={assignTarget.source === "manual" ? "Manual Override" : "AI Auto"}
          forwardingMmName={displayName}
          defaultRequirements={[assignTarget.make, assignTarget.model, assignTarget.fuel, formatBudget(assignTarget.budget_max)].filter(Boolean).join(" · ")}
          defaultSummary={assignTarget.reason}
        />
      ) : null}
    </div>
  );
}

export default function AiLeadsPage() {
  return (
    <Shell title="AI Lead Queue">
      {(me) => <AiLeadsBody role={me.user.role} displayName={me.user.name} />}
    </Shell>
  );
}
