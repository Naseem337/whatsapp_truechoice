"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface AppointmentRow {
  appointment_id: string;
  lead_id: string;
  customer_name: string;
  phone: string;
  vehicle_id: string;
  vehicle_title: string;
  branch_name: string;
  appointment_type: string;
  scheduled_at: string;
  scheduled_ist_date: string;
  status: string;
  outcome_notes: string;
  notes: string;
  needs_bm_review?: number;
}

interface AppointmentsRes {
  appointments: AppointmentRow[];
  total: number;
  page: number;
  total_pages: number;
}

export default function AppointmentsPage() {
  const [bucket, setBucket] = useState("");
  const [apptType, setApptType] = useState("");
  const [status, setStatus] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<AppointmentsRes | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [banner, setBanner] = useState("");

  const [reschedAppt, setReschedAppt] = useState<AppointmentRow | null>(null);
  const [newSchedAt, setNewSchedAt] = useState("");
  const [actionNotes, setActionNotes] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    const qs = new URLSearchParams({
      bucket,
      appointment_type: apptType,
      status,
      date_from: dateFrom,
      date_to: dateTo,
      page: String(page),
      page_size: "25",
    });
    apiFetch<AppointmentsRes>(`/appointments?${qs}`)
      .then((res) => {
        setData(res);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load appointments"))
      .finally(() => setLoading(false));
  }, [bucket, apptType, status, dateFrom, dateTo, page]);

  useEffect(() => {
    load();
  }, [load]);

  async function runAction(id: string, action: "complete" | "no_show" | "cancel", notes: string = "") {
    if (action === "cancel" && !notes.trim()) {
      const r = window.prompt("Cancellation reason:");
      if (!r || !r.trim()) return;
      notes = r.trim();
    }
    try {
      await apiFetch(`/appointments/${encodeURIComponent(id)}/action`, {
        method: "POST",
        body: JSON.stringify({ action, outcome_notes: notes, reason: notes }),
      });
      setBanner(`Appointment updated (${action}).`);
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Action failed");
    }
  }

  async function submitReschedule(e: React.FormEvent) {
    e.preventDefault();
    if (!reschedAppt || !newSchedAt) return;
    try {
      await apiFetch(`/appointments/${encodeURIComponent(reschedAppt.appointment_id)}/action`, {
        method: "POST",
        body: JSON.stringify({ action: "reschedule", scheduled_at: newSchedAt, reason: actionNotes }),
      });
      setBanner("Appointment rescheduled.");
      setReschedAppt(null);
      setNewSchedAt("");
      setActionNotes("");
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Reschedule failed");
    }
  }

  return (
    <Shell title="Appointments">
      {() => (
        <div className="space-y-4">
          {banner ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl text-sm">{banner}</div> : null}
          {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div> : null}

          <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap gap-2">
            <select aria-label="Bucket" value={bucket} onChange={(e) => { setBucket(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All</option>
              <option value="today">Today</option>
              <option value="upcoming">Upcoming</option>
            </select>
            <select aria-label="Appointment type" value={apptType} onChange={(e) => { setApptType(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All Types</option>
              <option value="showroom_visit">Showroom Visit</option>
              <option value="test_drive">Test Drive</option>
            </select>
            <select aria-label="Appointment status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} className="px-2.5 py-1.5 border rounded-lg text-sm">
              <option value="">All Statuses</option>
              <option value="scheduled">Scheduled</option>
              <option value="completed">Completed</option>
              <option value="rescheduled">Rescheduled</option>
              <option value="cancelled">Cancelled</option>
              <option value="no_show">No-show</option>
            </select>
            <input type="date" aria-label="From date" value={dateFrom} onChange={(e) => { setDateFrom(e.target.value); setPage(1); }} className="px-2 py-1.5 border rounded-lg text-sm" />
            <input type="date" aria-label="To date" value={dateTo} onChange={(e) => { setDateTo(e.target.value); setPage(1); }} className="px-2 py-1.5 border rounded-lg text-sm" />
          </div>

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr>
                  <th className="p-3">Customer / Vehicle</th>
                  <th className="p-3">Type</th>
                  <th className="p-3">Scheduled</th>
                  <th className="p-3">Status</th>
                  <th className="p-3">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading && !data ? (
                  <tr><td colSpan={5} className="p-6 text-center text-slate-500">Loading appointments…</td></tr>
                ) : !data || data.appointments.length === 0 ? (
                  <tr><td colSpan={5} className="p-6 text-center text-slate-500">No appointments found.</td></tr>
                ) : (
                  data.appointments.map((a) => (
                    <tr key={a.appointment_id}>
                      <td className="p-3">
                        <Link href={`/opportunities?lead_id=${encodeURIComponent(a.lead_id)}`} className="font-semibold text-slate-900 underline">
                          {a.customer_name || a.phone}
                        </Link>
                        <div className="text-xs text-slate-500">{a.vehicle_title} · {a.branch_name}</div>
                      </td>
                      <td className="p-3 text-xs uppercase font-medium">{a.appointment_type.replace("_", " ")}</td>
                      <td className="p-3 text-xs">
                        <div>{a.scheduled_ist_date}</div>
                        <div className="text-slate-400">{a.scheduled_at.slice(11, 16)} UTC</div>
                      </td>
                      <td className="p-3">
                        <span className="px-2 py-0.5 rounded-full text-xs bg-slate-100 text-slate-700 uppercase">{a.status}</span>
                        {a.outcome_notes ? <div className="text-xs text-slate-500 mt-0.5">{a.outcome_notes}</div> : null}
                      </td>
                      <td className="p-3 space-x-1.5 whitespace-nowrap">
                        {a.status === "scheduled" ? (
                          <>
                            <button type="button" onClick={() => runAction(a.appointment_id, "complete", "Visit/drive completed")} className="px-2 py-1 text-xs bg-zinc-900 text-white rounded">Complete</button>
                            <button type="button" onClick={() => { setReschedAppt(a); setNewSchedAt(a.scheduled_at.slice(0, 16)); }} className="px-2 py-1 text-xs border rounded">Reschedule</button>
                            <button type="button" onClick={() => runAction(a.appointment_id, "no_show", "Customer did not arrive")} className="px-2 py-1 text-xs border rounded">No-show</button>
                            <button type="button" onClick={() => runAction(a.appointment_id, "cancel")} className="px-2 py-1 text-xs border rounded text-red-700">Cancel</button>
                          </>
                        ) : null}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          {reschedAppt ? (
            <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" role="dialog" aria-modal="true">
              <form onSubmit={submitReschedule} className="bg-white rounded-2xl p-5 max-w-md w-full space-y-3">
                <div className="text-sm font-bold">Reschedule Appointment</div>
                <input type="datetime-local" aria-label="New date and time" value={newSchedAt} onChange={(e) => setNewSchedAt(e.target.value)} required className="w-full px-3 py-2 border rounded-lg text-sm" />
                <input type="text" value={actionNotes} onChange={(e) => setActionNotes(e.target.value)} placeholder="Reason (optional)" className="w-full px-3 py-2 border rounded-lg text-sm" />
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setReschedAppt(null)} className="px-3 py-1.5 text-xs border rounded-lg">Close</button>
                  <button type="submit" className="px-3 py-1.5 text-xs bg-zinc-900 text-white rounded-lg">Save Reschedule</button>
                </div>
              </form>
            </div>
          ) : null}
        </div>
      )}
    </Shell>
  );
}
