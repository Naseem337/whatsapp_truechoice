"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface FollowupRow {
  followup_id: string;
  lead_id: string;
  customer_name: string;
  phone: string;
  vehicle_title: string;
  priority: string;
  followup_type: string;
  purpose: string;
  notes: string;
  due_at: string;
  due_ist_date: string;
  status: string;
  is_overdue: boolean;
  needs_bm_review?: number;
}

interface FollowupsRes {
  followups: FollowupRow[];
  counts: {
    due_today: number;
    overdue: number;
    upcoming: number;
    completed: number;
    cancelled: number;
  };
  total: number;
  page: number;
  total_pages: number;
}

export default function FollowupsPage() {
  const [bucket, setBucket] = useState("");
  const [search, setSearch] = useState("");
  const [priority, setPriority] = useState("");
  const [followupType, setFollowupType] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<FollowupsRes | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [banner, setBanner] = useState("");

  const [reschedTarget, setReschedTarget] = useState<FollowupRow | null>(null);
  const [newDueAt, setNewDueAt] = useState("");
  const [reschedReason, setReschedReason] = useState("");

  const [cancelTarget, setCancelTarget] = useState<FollowupRow | null>(null);
  const [cancelReason, setCancelReason] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    const qs = new URLSearchParams({
      bucket,
      search,
      priority,
      followup_type: followupType,
      date_from: dateFrom,
      date_to: dateTo,
      page: String(page),
      page_size: "25",
    });
    apiFetch<FollowupsRes>(`/followups?${qs}`)
      .then((res) => {
        setData(res);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load follow-ups"))
      .finally(() => setLoading(false));
  }, [bucket, search, priority, followupType, dateFrom, dateTo, page]);

  useEffect(() => {
    load();
  }, [load]);

  async function completeFu(id: string) {
    try {
      await apiFetch(`/followups/${encodeURIComponent(id)}/complete`, {
        method: "POST",
        body: JSON.stringify({ outcome_notes: "Completed via dashboard" }),
      });
      setBanner("Follow-up marked completed.");
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to complete follow-up");
    }
  }

  async function submitReschedule(e: React.FormEvent) {
    e.preventDefault();
    if (!reschedTarget || !newDueAt) return;
    try {
      await apiFetch(`/followups/${encodeURIComponent(reschedTarget.followup_id)}/reschedule`, {
        method: "POST",
        body: JSON.stringify({ new_due_at: newDueAt, reason: reschedReason }),
      });
      setBanner("Follow-up rescheduled.");
      setReschedTarget(null);
      setNewDueAt("");
      setReschedReason("");
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to reschedule");
    }
  }

  async function submitCancel(e: React.FormEvent) {
    e.preventDefault();
    if (!cancelTarget || !cancelReason.trim()) return;
    try {
      await apiFetch(`/followups/${encodeURIComponent(cancelTarget.followup_id)}/cancel`, {
        method: "POST",
        body: JSON.stringify({ reason: cancelReason.trim() }),
      });
      setBanner("Follow-up cancelled.");
      setCancelTarget(null);
      setCancelReason("");
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to cancel");
    }
  }

  const c = data?.counts;

  return (
    <Shell title="Follow-ups">
      {() => (
        <div className="space-y-4">
          {banner ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl text-sm">{banner}</div> : null}
          {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div> : null}

          <div className="grid grid-cols-2 md:grid-cols-5 gap-2">
            {[
              { key: "", label: "All", val: data?.total ?? 0 },
              { key: "due_today", label: "Due Today", val: c?.due_today ?? 0 },
              { key: "overdue", label: "Overdue", val: c?.overdue ?? 0 },
              { key: "upcoming", label: "Upcoming", val: c?.upcoming ?? 0 },
              { key: "completed", label: "Completed", val: c?.completed ?? 0 },
            ].map((b) => (
              <button
                key={b.label}
                type="button"
                onClick={() => { setBucket(b.key); setPage(1); }}
                className={`p-3 rounded-xl border text-left transition ${
                  bucket === b.key ? "bg-zinc-900 text-white border-zinc-900" : "bg-white border-slate-200 hover:border-slate-300"
                }`}
              >
                <div className={`text-xs ${bucket === b.key ? "text-slate-300" : "text-slate-500"}`}>{b.label}</div>
                <div className="text-xl font-bold mt-0.5">{b.val}</div>
              </button>
            ))}
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap gap-2">
            <input
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              placeholder="Search customer, vehicle, purpose…"
              className="px-3 py-1.5 border rounded-lg text-sm flex-1 min-w-[180px]"
            />
            <select aria-label="Priority" value={priority} onChange={(e) => { setPriority(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All Priorities</option>
              <option value="hot">Hot</option>
              <option value="warm">Warm</option>
              <option value="cold">Cold</option>
            </select>
            <select aria-label="Type" value={followupType} onChange={(e) => { setFollowupType(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All Types</option>
              <option value="call">Call</option>
              <option value="whatsapp_followup">WhatsApp Follow-up</option>
              <option value="visit_checkin">Visit Check-in</option>
              <option value="document_check">Document Check</option>
            </select>
            <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => { setDateFrom(e.target.value); setPage(1); }} className="px-2 py-1.5 border rounded-lg text-sm" />
            <input type="date" aria-label="To date" value={dateTo} onChange={(e) => { setDateTo(e.target.value); setPage(1); }} className="px-2 py-1.5 border rounded-lg text-sm" />
          </div>

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr>
                  <th className="p-3">Customer / Vehicle</th>
                  <th className="p-3">Purpose</th>
                  <th className="p-3">Due</th>
                  <th className="p-3">Status</th>
                  <th className="p-3">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading && !data ? (
                  <tr><td colSpan={5} className="p-6 text-center text-slate-500">Loading follow-ups…</td></tr>
                ) : !data || data.followups.length === 0 ? (
                  <tr><td colSpan={5} className="p-6 text-center text-slate-500">No follow-ups match these filters.</td></tr>
                ) : (
                  data.followups.map((f) => (
                    <tr key={f.followup_id}>
                      <td className="p-3">
                        <Link href={`/opportunities?lead_id=${encodeURIComponent(f.lead_id)}`} className="font-semibold text-slate-900 underline">
                          {f.customer_name || f.phone}
                        </Link>
                        <div className="text-xs text-slate-500">{f.vehicle_title}</div>
                      </td>
                      <td className="p-3">
                        <div className="font-medium">{f.purpose}</div>
                        <div className="text-xs text-slate-500">{f.followup_type}</div>
                      </td>
                      <td className="p-3 text-xs">
                        <div>{f.due_ist_date}</div>
                        <div className="text-slate-400">{f.due_at.slice(11, 16)} UTC</div>
                      </td>
                      <td className="p-3">
                        <span className={`px-2 py-0.5 rounded-full text-xs uppercase font-medium ${
                          f.is_overdue ? "bg-red-50 text-red-700"
                          : f.status === "completed" ? "bg-emerald-50 text-emerald-700"
                          : f.status === "cancelled" ? "bg-slate-100 text-slate-600"
                          : "bg-amber-50 text-amber-700"
                        }`}>
                          {f.is_overdue ? "Overdue" : f.status}
                        </span>
                        {f.needs_bm_review ? <div className="text-[10px] text-amber-700 mt-0.5">BM Review Pending</div> : null}
                      </td>
                      <td className="p-3 space-x-1.5 whitespace-nowrap">
                        {f.status === "pending" ? (
                          <>
                            <button type="button" onClick={() => completeFu(f.followup_id)} className="px-2 py-1 text-xs bg-zinc-900 text-white rounded">Complete</button>
                            <button type="button" onClick={() => { setReschedTarget(f); setNewDueAt(f.due_at.slice(0, 16)); }} className="px-2 py-1 text-xs border rounded">Reschedule</button>
                            <button type="button" onClick={() => setCancelTarget(f)} className="px-2 py-1 text-xs border rounded text-red-700">Cancel</button>
                          </>
                        ) : null}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          {data && data.total_pages > 1 ? (
            <div className="flex justify-between text-xs text-slate-600">
              <span>Page {data.page} of {data.total_pages} ({data.total})</span>
              <div className="space-x-2">
                <button disabled={data.page <= 1} onClick={() => setPage((p) => p - 1)} className="px-2.5 py-1 border rounded disabled:opacity-40">Prev</button>
                <button disabled={data.page >= data.total_pages} onClick={() => setPage((p) => p + 1)} className="px-2.5 py-1 border rounded disabled:opacity-40">Next</button>
              </div>
            </div>
          ) : null}

          {reschedTarget ? (
            <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
              <form onSubmit={submitReschedule} className="bg-white rounded-2xl p-5 max-w-md w-full space-y-3">
                <div className="text-sm font-bold">Reschedule Follow-up</div>
                <input type="datetime-local" aria-label="New due date and time" value={newDueAt} onChange={(e) => setNewDueAt(e.target.value)} required className="w-full px-3 py-2 border rounded-lg text-sm" />
                <input type="text" value={reschedReason} onChange={(e) => setReschedReason(e.target.value)} placeholder="Reason (optional)" className="w-full px-3 py-2 border rounded-lg text-sm" />
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setReschedTarget(null)} className="px-3 py-1.5 text-xs border rounded-lg">Close</button>
                  <button type="submit" className="px-3 py-1.5 text-xs bg-zinc-900 text-white rounded-lg">Save Reschedule</button>
                </div>
              </form>
            </div>
          ) : null}

          {cancelTarget ? (
            <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
              <form onSubmit={submitCancel} className="bg-white rounded-2xl p-5 max-w-md w-full space-y-3">
                <div className="text-sm font-bold">Cancel Follow-up</div>
                <input type="text" value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} placeholder="Cancellation reason (required)…" required className="w-full px-3 py-2 border rounded-lg text-sm" />
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setCancelTarget(null)} className="px-3 py-1.5 text-xs border rounded-lg">Close</button>
                  <button type="submit" className="px-3 py-1.5 text-xs bg-red-600 text-white rounded-lg">Confirm Cancel</button>
                </div>
              </form>
            </div>
          ) : null}
        </div>
      )}
    </Shell>
  );
}
