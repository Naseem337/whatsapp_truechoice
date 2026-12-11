"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface WaAssistRow {
  assistance_id: string;
  lead_id: string;
  customer_name: string;
  vehicle_title: string;
  source_number_id: string;
  reason: string;
  requested_action: string;
  status: string;
  resolution_notes: string;
  created_at: string;
}

export default function WhatsAppAssistancePage() {
  const [items, setItems] = useState<WaAssistRow[]>([]);
  const [error, setError] = useState("");
  const [banner, setBanner] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    apiFetch<{ assistance_requests: WaAssistRow[] }>("/whatsapp-assistance")
      .then((d) => {
        setItems(d.assistance_requests || []);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load assistance requests"))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function updateStatus(id: string, status: string) {
    try {
      await apiFetch(`/whatsapp-assistance/${encodeURIComponent(id)}/status`, {
        method: "POST",
        body: JSON.stringify({ status, resolution_notes: `Marked ${status}` }),
      });
      setBanner(`Assistance marked ${status}.`);
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Update failed");
    }
  }

  return (
    <Shell title="WhatsApp Assistance Requests">
      {() => (
        <div className="space-y-4">
          {banner ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl text-sm">{banner}</div> : null}
          {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div> : null}
          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr><th className="p-3">Customer / Vehicle</th><th className="p-3">Reason</th><th className="p-3">Status</th><th className="p-3">Actions</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading && !items.length ? (
                  <tr><td colSpan={4} className="p-6 text-center text-slate-500">Loading…</td></tr>
                ) : items.length === 0 ? (
                  <tr><td colSpan={4} className="p-6 text-center text-slate-500">No WhatsApp assistance requests.</td></tr>
                ) : (
                  items.map((a) => (
                    <tr key={a.assistance_id}>
                      <td className="p-3">
                        <div className="font-semibold">{a.customer_name} · {a.vehicle_title}</div>
                        <Link href="/inbox" className="text-xs underline text-slate-500">Open Authorized Inbox</Link>
                      </td>
                      <td className="p-3 text-xs">{a.reason} {a.requested_action ? `(${a.requested_action})` : ""}</td>
                      <td className="p-3 text-xs uppercase">{a.status}</td>
                      <td className="p-3 space-x-1.5">
                        {a.status === "requested" ? (
                          <button onClick={() => updateStatus(a.assistance_id, "acknowledged")} className="px-2 py-1 text-xs border rounded">Acknowledge</button>
                        ) : null}
                        {a.status !== "resolved" ? (
                          <button onClick={() => updateStatus(a.assistance_id, "resolved")} className="px-2 py-1 text-xs bg-zinc-900 text-white rounded">Resolve</button>
                        ) : null}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Shell>
  );
}
