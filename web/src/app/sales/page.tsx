"use client";

import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, MeResponse } from "@/lib/api";

interface SaleRow {
  sale_id: string;
  lead_id: string;
  branch_id: string;
  branch_name: string;
  customer_name: string;
  customer_phone: string;
  vehicle_id: string;
  original_vehicle_id: string;
  vehicle_title: string;
  sale_date: string;
  actual_sale_amount_paise: number | null;
  amount_known: boolean;
  external_reference: string;
  notes: string;
  status: string;
  current_version: number;
  verified_version: number | null;
  verified_by_name: string;
  verified_at: string | null;
  rejection_reason: string;
  rejected_at: string | null;
  selling_exec_name: string;
  original_mm_name: string;
  original_mm_phone: string;
  external_sync_status: string;
  can_verify?: boolean;
  can_resubmit?: boolean;
}

interface SaleDetail extends SaleRow {
  versions: {
    version_id: string;
    version_number: number;
    vehicle_id: string;
    sale_date: string;
    actual_sale_amount_paise: number | null;
    external_reference: string;
    notes: string;
    status: string;
    rejection_reason: string;
    created_at: string;
  }[];
  vehicle_changes: {
    change_id: string;
    previous_vehicle_id: string;
    new_vehicle_id: string;
    reason: string;
    created_at: string;
  }[];
  claim?: {
    claim_id: string;
    vehicle_id: string;
    claim_status: string;
    claimed_at: string;
  } | null;
}

interface SalesListPayload {
  items: SaleRow[];
  total: number;
  page: number;
  total_pages: number;
  counts: {
    total: number;
    pending_verification: number;
    rejected: number;
    verified: number;
    verified_amount_known: number;
    verified_amount_missing: number;
    verified_total_amount_paise: number;
  };
}

function formatInr(paise: number | null | undefined): string {
  if (paise === null || paise === undefined) return "Amount not disclosed";
  return `₹${Math.round(paise / 100).toLocaleString()}`;
}

function statusBadge(status: string): string {
  if (status === "verified") return "bg-emerald-100 text-emerald-800 border-emerald-200";
  if (status === "rejected") return "bg-red-100 text-red-800 border-red-200";
  return "bg-amber-100 text-amber-800 border-amber-200";
}

function SalesInner({ me }: { me: MeResponse }) {
  const role = me.user.role;
  const isBM = role === "branch_manager" || role === "sales_manager";
  const isExec = role === "sales_executive" || role === "salesman";
  const isAdmin = me.user.is_admin;

  const [data, setData] = useState<SalesListPayload | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [banner, setBanner] = useState("");
  const [err, setErr] = useState("");

  const [detail, setDetail] = useState<SaleDetail | null>(null);
  const [rejectTarget, setRejectTarget] = useState<SaleRow | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [resubmitTarget, setResubmitTarget] = useState<SaleRow | null>(null);
  const [resubmitDate, setResubmitDate] = useState("");
  const [resubmitAmtInr, setResubmitAmtInr] = useState("");
  const [resubmitRef, setResubmitRef] = useState("");
  const [resubmitNotes, setResubmitNotes] = useState("");
  const [busy, setBusy] = useState(false);

  async function load(p = page) {
    setErr("");
    const params = new URLSearchParams();
    params.set("page", String(p));
    params.set("page_size", "20");
    if (statusFilter) params.set("status", statusFilter);
    if (q.trim()) params.set("q", q.trim());
    try {
      const res = await apiFetch<SalesListPayload>(`/sales?${params.toString()}`);
      setData(res);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to load sales");
    }
  }

  useEffect(() => {
    load(1);
    setPage(1);
  }, [statusFilter]);

  async function openDetail(saleId: string) {
    try {
      const res = await apiFetch<{ sale: SaleDetail }>(`/sales/${encodeURIComponent(saleId)}`);
      setDetail(res.sale);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to load sale detail");
    }
  }

  async function verifySale(saleId: string) {
    setBusy(true);
    setErr("");
    try {
      await apiFetch(`/sales/${encodeURIComponent(saleId)}/verify`, {
        method: "POST",
        body: JSON.stringify({ note: "" }),
      });
      setBanner(`Sale ${saleId} verified.`);
      if (detail?.sale_id === saleId) await openDetail(saleId);
      await load(page);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Verification failed");
    } finally {
      setBusy(false);
    }
  }

  async function submitReject(e: React.FormEvent) {
    e.preventDefault();
    if (!rejectTarget || !rejectReason.trim()) return;
    setBusy(true);
    setErr("");
    try {
      await apiFetch(`/sales/${encodeURIComponent(rejectTarget.sale_id)}/reject`, {
        method: "POST",
        body: JSON.stringify({ reason: rejectReason.trim() }),
      });
      setBanner(`Sale ${rejectTarget.sale_id} rejected. Vehicle remains marked sold until corrected.`);
      const sid = rejectTarget.sale_id;
      setRejectTarget(null);
      setRejectReason("");
      if (detail?.sale_id === sid) await openDetail(sid);
      await load(page);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Rejection failed");
    } finally {
      setBusy(false);
    }
  }

  function openResubmit(s: SaleRow) {
    setResubmitTarget(s);
    setResubmitDate(s.sale_date || new Date().toISOString().slice(0, 10));
    setResubmitAmtInr(s.actual_sale_amount_paise ? String(Math.round(s.actual_sale_amount_paise / 100)) : "");
    setResubmitRef(s.external_reference || "");
    setResubmitNotes(s.notes || "");
  }

  async function submitResubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!resubmitTarget) return;
    setBusy(true);
    setErr("");
    try {
      const amtPaise = resubmitAmtInr.trim() ? Math.round(Number(resubmitAmtInr.trim()) * 100) : null;
      await apiFetch(`/sales/${encodeURIComponent(resubmitTarget.sale_id)}/resubmit`, {
        method: "POST",
        body: JSON.stringify({
          sale_date: resubmitDate,
          actual_sale_amount_paise: amtPaise,
          external_reference: resubmitRef.trim(),
          notes: resubmitNotes.trim(),
        }),
      });
      const sid = resubmitTarget.sale_id;
      setBanner(`Sale ${sid} resubmitted for Branch Manager verification.`);
      setResubmitTarget(null);
      if (detail?.sale_id === sid) await openDetail(sid);
      await load(page);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Resubmission failed");
    } finally {
      setBusy(false);
    }
  }

  const counts = data?.counts;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-bold text-slate-900">
            {isBM ? "Branch Sale Verification Queue" : isExec ? "My Submitted & Verified Sales" : isAdmin ? "Sales Oversight (Read-Only)" : "Forwarded Lead Conversions"}
          </h1>
          <p className="text-xs text-slate-500">
            {isBM
              ? "Only you (responsible Branch Manager) can verify or reject submitted sales in your branch."
              : isAdmin
              ? "Tenant-wide read-only monitoring. Verification authority belongs exclusively to the responsible Branch Manager."
              : "Track canonical sale submissions, verification state, and attribution."}
          </p>
        </div>
      </div>

      {banner ? <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-800">{banner}</div> : null}
      {err ? <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{err}</div> : null}

      {counts ? (
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
          <div className="p-3 bg-white border rounded-xl">
            <div className="text-slate-500">Pending Verification</div>
            <div className="text-xl font-bold text-amber-700">{counts.pending_verification}</div>
          </div>
          <div className="p-3 bg-white border rounded-xl">
            <div className="text-slate-500">Rejected (Needs Correction)</div>
            <div className="text-xl font-bold text-red-700">{counts.rejected}</div>
          </div>
          <div className="p-3 bg-white border rounded-xl">
            <div className="text-slate-500">Verified Sales</div>
            <div className="text-xl font-bold text-emerald-700">{counts.verified}</div>
          </div>
          <div className="p-3 bg-white border rounded-xl">
            <div className="text-slate-500">Verified Amount Known</div>
            <div className="text-xl font-bold text-slate-900">
              {counts.verified_amount_known} <span className="text-xs font-normal text-slate-500">({formatInr(counts.verified_total_amount_paise)})</span>
            </div>
          </div>
          <div className="p-3 bg-white border rounded-xl">
            <div className="text-slate-500">Amount Not Disclosed</div>
            <div className="text-xl font-bold text-slate-600">{counts.verified_amount_missing}</div>
          </div>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <select
          aria-label="Filter sale status"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-2.5 py-1.5 border rounded-lg bg-white"
        >
          <option value="">All Statuses</option>
          <option value="pending_verification">Pending Verification</option>
          <option value="rejected">Rejected</option>
          <option value="verified">Verified</option>
        </select>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && load(1)}
          placeholder="Search customer, vehicle, sale ID…"
          className="px-2.5 py-1.5 border rounded-lg bg-white min-w-[220px]"
        />
        <button type="button" onClick={() => load(1)} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-medium">
          Search
        </button>
      </div>

      <div className="space-y-2">
        {(data?.items || []).map((s) => (
          <div key={s.sale_id} className="p-4 bg-white border border-slate-200 rounded-xl flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-sm text-slate-900">{s.customer_name || s.customer_phone}</span>
                <span className={`px-2 py-0.5 rounded-full border text-[11px] font-semibold ${statusBadge(s.status)}`}>
                  {s.status.replace("_", " ")} (v{s.current_version})
                </span>
                {s.original_vehicle_id && s.original_vehicle_id !== s.vehicle_id ? (
                  <span className="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200 text-[11px]">
                    Replaced {s.original_vehicle_id} → {s.vehicle_id}
                  </span>
                ) : null}
              </div>
              <div className="text-slate-700">
                <span className="font-semibold">{s.vehicle_title || s.vehicle_id}</span> ({s.vehicle_id}) · Sale Date: {s.sale_date} · {formatInr(s.actual_sale_amount_paise)}
              </div>
              <div className="text-slate-500">
                Branch: {s.branch_name || s.branch_id} · Exec: {s.selling_exec_name || "—"} · Forwarded by MM: {s.original_mm_name || "—"}
              </div>
              {s.status === "rejected" && s.rejection_reason ? (
                <div className="text-red-700 font-medium">Rejection reason: {s.rejection_reason}</div>
              ) : null}
              {s.status === "verified" ? (
                <div className="text-emerald-700">Verified by {s.verified_by_name} (v{s.verified_version}) · Immutable</div>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => openDetail(s.sale_id)} className="px-3 py-1.5 border rounded-lg hover:bg-slate-50 font-medium">
                Details
              </button>
              {isBM && s.can_verify ? (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => verifySale(s.sale_id)}
                    className="px-3 py-1.5 bg-emerald-700 text-white rounded-lg font-semibold hover:bg-emerald-800 disabled:opacity-50"
                  >
                    Verify Sale
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      setRejectTarget(s);
                      setRejectReason("");
                    }}
                    className="px-3 py-1.5 border border-red-300 text-red-700 rounded-lg font-semibold hover:bg-red-50 disabled:opacity-50"
                  >
                    Reject
                  </button>
                </>
              ) : null}
              {isExec && s.status === "rejected" ? (
                <button
                  type="button"
                  onClick={() => openResubmit(s)}
                  className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-semibold"
                >
                  Correct & Resubmit
                </button>
              ) : null}
            </div>
          </div>
        ))}
        {data && data.items.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500 bg-white border rounded-xl">No sale records found.</div>
        ) : null}
      </div>

      {data && data.total_pages > 1 ? (
        <div className="flex items-center justify-between text-xs pt-2">
          <button disabled={page <= 1} onClick={() => { setPage(page - 1); load(page - 1); }} className="px-3 py-1 border rounded disabled:opacity-40">Prev</button>
          <span>Page {page} of {data.total_pages}</span>
          <button disabled={page >= data.total_pages} onClick={() => { setPage(page + 1); load(page + 1); }} className="px-3 py-1 border rounded disabled:opacity-40">Next</button>
        </div>
      ) : null}

      {detail ? (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <div className="bg-white rounded-2xl border max-w-2xl w-full max-h-[90vh] overflow-y-auto p-5 space-y-4 text-xs">
            <div className="flex items-start justify-between border-b pb-2">
              <div>
                <div className="text-base font-bold">{detail.sale_id} — {detail.customer_name || detail.customer_phone}</div>
                <div className="text-slate-500">{detail.vehicle_title || detail.vehicle_id} · Status: {detail.status} · Version {detail.current_version}</div>
              </div>
              <button type="button" onClick={() => setDetail(null)} className="px-2.5 py-1 border rounded-lg">Close</button>
            </div>
            <div className="grid sm:grid-cols-2 gap-3 bg-slate-50 p-3 rounded-xl">
              <div>
                <div className="font-semibold text-slate-700 mb-1">Sale Information</div>
                <div>Vehicle: {detail.vehicle_id} (Original: {detail.original_vehicle_id || detail.vehicle_id})</div>
                <div>Sale Date: {detail.sale_date}</div>
                <div>Amount: {formatInr(detail.actual_sale_amount_paise)}</div>
                <div>External Ref: {detail.external_reference || "—"}</div>
                <div>Sync Status: {detail.external_sync_status}</div>
              </div>
              <div>
                <div className="font-semibold text-slate-700 mb-1">Attribution & Claim</div>
                <div>Original MM: {detail.original_mm_name || "—"} ({detail.original_mm_phone || "—"})</div>
                <div>Selling Exec: {detail.selling_exec_name || "—"}</div>
                <div>Branch: {detail.branch_name || detail.branch_id}</div>
                <div>Inventory Claim: {detail.claim ? `${detail.claim.claim_id} (${detail.claim.claim_status})` : "—"}</div>
              </div>
            </div>
            <div>
              <div className="font-semibold text-slate-700 mb-1">Submission Version History ({detail.versions.length})</div>
              <div className="space-y-1.5">
                {detail.versions.map((v) => (
                  <div key={v.version_id} className="p-2 border rounded-lg flex justify-between">
                    <div>
                      <span className="font-semibold">v{v.version_number}</span> · {v.status} · Date {v.sale_date} · {formatInr(v.actual_sale_amount_paise)}
                      {v.rejection_reason ? <div className="text-red-700">Rejected: {v.rejection_reason}</div> : null}
                    </div>
                    <span className="text-slate-400">{v.created_at.slice(0, 16).replace("T", " ")}</span>
                  </div>
                ))}
              </div>
            </div>
            {detail.vehicle_changes.length > 0 ? (
              <div>
                <div className="font-semibold text-slate-700 mb-1">Vehicle Replacement History</div>
                {detail.vehicle_changes.map((vc) => (
                  <div key={vc.change_id} className="p-2 border rounded-lg">
                    {vc.previous_vehicle_id} → <strong>{vc.new_vehicle_id}</strong> ({vc.reason})
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      {rejectTarget ? (
        <div className="fixed inset-0 z-[60] bg-black/50 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <form onSubmit={submitReject} className="bg-white rounded-2xl border max-w-md w-full p-5 space-y-3 text-xs">
            <div className="text-sm font-bold text-slate-900">Reject Sale {rejectTarget.sale_id}</div>
            <p className="text-slate-600">Provide a mandatory rejection reason. The vehicle will remain marked sold while the executive corrects and resubmits.</p>
            <textarea
              required
              rows={3}
              aria-label="Rejection reason"
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              placeholder="Mandatory rejection reason…"
              className="w-full px-2.5 py-1.5 border rounded-lg"
            />
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setRejectTarget(null)} className="px-3 py-1.5 border rounded-lg">Cancel</button>
              <button type="submit" disabled={busy} className="px-4 py-1.5 bg-red-700 text-white rounded-lg font-semibold">Confirm Reject</button>
            </div>
          </form>
        </div>
      ) : null}

      {resubmitTarget ? (
        <div className="fixed inset-0 z-[60] bg-black/50 flex items-center justify-center p-4" role="dialog" aria-modal="true">
          <form onSubmit={submitResubmit} className="bg-white rounded-2xl border max-w-md w-full p-5 space-y-3 text-xs">
            <div className="text-sm font-bold text-slate-900">Correct & Resubmit {resubmitTarget.sale_id}</div>
            <div className="text-slate-500">Vehicle locked: {resubmitTarget.vehicle_id} (v{resubmitTarget.current_version} → v{resubmitTarget.current_version + 1})</div>
            <div>
              <label className="block font-semibold mb-1">Sale Date *</label>
              <input type="date" required value={resubmitDate} onChange={(e) => setResubmitDate(e.target.value)} className="w-full px-2.5 py-1.5 border rounded" />
            </div>
            <div>
              <label className="block font-semibold mb-1">Sale Amount (₹ Optional)</label>
              <input type="number" min={1} value={resubmitAmtInr} onChange={(e) => setResubmitAmtInr(e.target.value)} className="w-full px-2.5 py-1.5 border rounded" />
            </div>
            <div>
              <label className="block font-semibold mb-1">External Reference</label>
              <input value={resubmitRef} onChange={(e) => setResubmitRef(e.target.value)} className="w-full px-2.5 py-1.5 border rounded" />
            </div>
            <div>
              <label className="block font-semibold mb-1">Correction Notes</label>
              <textarea rows={2} value={resubmitNotes} onChange={(e) => setResubmitNotes(e.target.value)} className="w-full px-2.5 py-1.5 border rounded" />
            </div>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setResubmitTarget(null)} className="px-3 py-1.5 border rounded-lg">Cancel</button>
              <button type="submit" disabled={busy} className="px-4 py-1.5 bg-zinc-900 text-white rounded-lg font-semibold">Resubmit Sale</button>
            </div>
          </form>
        </div>
      ) : null}
    </div>
  );
}

export default function SalesPage() {
  return (
    <Shell title="Sales & Verification">
      {(me) => <SalesInner me={me} />}
    </Shell>
  );
}
