"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface OpAlert {
  alert_id: string;
  category: string;
  severity: string;
  title: string;
  summary: string;
  deep_link: string;
  status: string;
  first_detected_at: string;
  last_detected_at: string;
  occurrence_count: number;
}

interface SystemHealth {
  status: string;
  backend: string;
  repository_type: string;
  schema_version: number;
  webhook_queue?: { pending: number; processing: number; processed: number; dead_letter: number };
  last_backup?: { backup_file?: string; created_at?: string; encrypted?: boolean } | null;
}

export default function AlertsPage() {
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState("");
  const [items, setItems] = useState<OpAlert[]>([]);
  const [sysHealth, setSysHealth] = useState<SystemHealth | null>(null);
  const [banner, setBanner] = useState("");
  const [err, setErr] = useState("");

  async function load() {
    setErr("");
    try {
      const p = new URLSearchParams({ page_size: "50" });
      if (category) p.set("category", category);
      if (status) p.set("status", status);
      const res = await apiFetch<{ items: OpAlert[] }>(`/operational-alerts?${p.toString()}`);
      setItems(res.items || []);
      apiFetch<SystemHealth>("/admin/system-health").then(setSysHealth).catch(() => setSysHealth(null));
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to load operational alerts");
    }
  }

  useEffect(() => {
    load();
  }, [category, status]);

  async function ack(id: string) {
    setErr("");
    try {
      await apiFetch(`/operational-alerts/${encodeURIComponent(id)}/acknowledge`, { method: "POST" });
      setBanner(`Alert ${id} acknowledged. Underlying issue remains tracked until resolved.`);
      load();
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to acknowledge alert");
    }
  }

  return (
    <Shell title="Operational Alerts">
      {() => (
        <div className="space-y-4 text-xs">
          {sysHealth && (
            <div className="bg-slate-50 border rounded-xl p-3 flex flex-wrap items-center gap-4">
              <div><span className="text-slate-500">System:</span> <span className="font-semibold uppercase">{sysHealth.status}</span> ({sysHealth.backend} / v{sysHealth.schema_version})</div>
              {sysHealth.webhook_queue && (
                <div><span className="text-slate-500">Webhook Queue:</span> {sysHealth.webhook_queue.pending} pending · {sysHealth.webhook_queue.dead_letter} dead-letter</div>
              )}
              <div>
                <span className="text-slate-500">Backup:</span>{" "}
                {sysHealth.last_backup ? `${sysHealth.last_backup.backup_file} (${sysHealth.last_backup.encrypted ? "encrypted" : "plain"})` : "No backup manifest"}
              </div>
            </div>
          )}
          <div className="bg-white border rounded-xl p-3 flex flex-wrap items-center gap-2">
            <select aria-label="Alert category" value={category} onChange={(e) => setCategory(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
              <option value="">All Categories</option>
              <option value="overdue_verification">Overdue Sale Verification</option>
              <option value="unresolved_support">Unresolved Sales Support</option>
              <option value="inventory_conflict">Inventory Conflict</option>
              <option value="ai_failure">AI Failure</option>
            </select>
            <select aria-label="Alert status" value={status} onChange={(e) => setStatus(e.target.value)} className="px-2.5 py-1.5 border rounded-lg bg-white">
              <option value="">All Statuses</option>
              <option value="active">Active</option>
              <option value="acknowledged">Acknowledged</option>
              <option value="resolved">Resolved</option>
            </select>
          </div>

          {banner ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-xl">{banner}</div> : null}
          {err ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl">{err}</div> : null}

          <div className="space-y-2">
            {items.map((a) => (
              <div key={a.alert_id} className="p-4 bg-white border rounded-xl flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className={`px-2 py-0.5 rounded-full font-semibold ${a.severity === "critical" ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-800"}`}>{a.category}</span>
                    <span className="font-bold text-sm text-slate-900">{a.title}</span>
                    <span className="px-2 py-0.5 rounded bg-slate-100">{a.status} (x{a.occurrence_count})</span>
                  </div>
                  <div className="text-slate-700">{a.summary}</div>
                  <div className="text-slate-400">First: {a.first_detected_at.slice(0, 16)} · Last: {a.last_detected_at.slice(0, 16)}</div>
                </div>
                <div className="flex items-center gap-2">
                  {a.deep_link ? <Link href={a.deep_link} className="px-3 py-1.5 border rounded-lg font-medium hover:bg-slate-50">Inspect</Link> : null}
                  {a.status === "active" ? (
                    <button type="button" onClick={() => ack(a.alert_id)} className="px-3 py-1.5 bg-zinc-900 text-white rounded-lg font-medium">Acknowledge</button>
                  ) : null}
                </div>
              </div>
            ))}
            {items.length === 0 ? <div className="p-8 text-center text-slate-500 bg-white border rounded-xl">No operational alerts found.</div> : null}
          </div>
        </div>
      )}
    </Shell>
  );
}
