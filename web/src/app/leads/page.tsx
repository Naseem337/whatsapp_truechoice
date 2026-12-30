"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, leadHref } from "@/lib/api";

interface LeadCard {
  key: string;
  name: string;
  phone_shown: string;
  temp: string;
  reason: string;
  stage: string;
  interest: string;
  showroom: string | null;
  assigned_name: string;
  call_attempts: number;
  retry_max_attempts: number;
  retry_overdue: boolean;
  sla_breach: string;
}

interface LeadsRes {
  cards: LeadCard[];
  total: number;
  page: number;
  pages: number;
  counts: Record<string, number>;
  rooms: string[];
  assignees: { username: string; name: string; role: string; showroom: string | null }[];
}

const TABS = [
  { key: "hot", label: "Hot" },
  { key: "warm", label: "Warm" },
  { key: "cold", label: "Cold" },
  { key: "forwarded", label: "Forwarded" },
  { key: "followups", label: "Follow-ups" },
  { key: "closed", label: "Closed" },
];

export default function LeadsPage() {
  const [tab, setTab] = useState("hot");
  const [showroom, setShowroom] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<LeadsRes | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [bulk, setBulk] = useState({ temp: "", stage: "", assign_to: "" });
  const [msg, setMsg] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const qs = new URLSearchParams({ tab, showroom, q, page: String(page) });
    apiFetch<LeadsRes>(`/leads?${qs.toString()}`).then(setData).catch(() => {});
    setPicked([]);
  }, [tab, showroom, q, page, reload]);

  async function applyBulk() {
    try {
      const res = await apiFetch<{ updated: number; failed: number; errors: string[] }>("/leads/bulk", {
        method: "POST",
        body: JSON.stringify({ keys: picked, ...bulk }),
      });
      setMsg(`Updated ${res.updated} lead(s).${res.failed ? ` ${res.failed} skipped: ${res.errors.join("; ")}` : ""}`);
      setBulk({ temp: "", stage: "", assign_to: "" });
      setReload((n) => n + 1);
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  const keysOnPage = (data?.cards || []).map((c) => c.key);
  const allPicked = keysOnPage.length > 0 && keysOnPage.every((k) => picked.includes(k));

  const exportQs = `tab=${encodeURIComponent(tab)}&showroom=${encodeURIComponent(showroom)}&q=${encodeURIComponent(q)}`;

  return (
    <Shell
      title="Leads"
      actions={
        <>
          <button onClick={() => downloadExport(`/leads/export?format=csv&${exportQs}`, "leads.csv")} className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 bg-white">CSV</button>
          <button onClick={() => downloadExport(`/leads/export?format=xlsx&${exportQs}`, "leads.xlsx")} className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 bg-white">Excel</button>
          <Link href="/pipeline" className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 bg-white">Board</Link>
          <Link href="/new-lead" className="px-3 py-1.5 text-xs rounded-lg bg-zinc-900 text-white">+ Add lead</Link>
        </>
      }
    >
      {(me) => (
        <div className="space-y-4">
          <div className="flex gap-2 flex-wrap">
            {TABS.map((t) => (
              <button
                key={t.key}
                onClick={() => { setTab(t.key); setPage(1); }}
                className={`px-3 py-1.5 rounded-lg text-sm border ${tab === t.key ? "bg-zinc-900 text-white border-zinc-900" : "bg-white text-slate-700 border-slate-200"}`}
              >
                {t.label} ({data?.counts?.[t.key] ?? 0})
              </button>
            ))}
          </div>

          <div className="flex gap-2 flex-wrap bg-white p-3 rounded-xl border border-slate-200">
            <input
              value={q}
              onChange={(e) => { setQ(e.target.value); setPage(1); }}
              placeholder="Search name, car, phone…"
              className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm flex-1 min-w-48"
            />
            <select
              value={showroom}
              onChange={(e) => { setShowroom(e.target.value); setPage(1); }}
              className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
            >
              <option value="">All branches</option>
              {(data?.rooms || []).map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </select>
          </div>

          {msg ? <div className="p-2.5 text-sm bg-slate-100 rounded-lg">{msg}</div> : null}
          {picked.length ? (
            <div className="flex gap-2 flex-wrap items-center bg-zinc-900 text-white p-3 rounded-xl text-sm">
              <span className="font-semibold">{picked.length} selected</span>
              <select value={bulk.temp} onChange={(e) => setBulk({ ...bulk, temp: e.target.value })} className="px-2 py-1 rounded text-slate-900 text-xs">
                <option value="">Rating…</option>
                {["hot", "warm", "cold"].map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
              <select value={bulk.stage} onChange={(e) => setBulk({ ...bulk, stage: e.target.value })} className="px-2 py-1 rounded text-slate-900 text-xs">
                <option value="">Stage…</option>
                {me.stages.map((st) => <option key={st} value={st}>{me.stage_labels[st] || st}</option>)}
              </select>
              {(data?.assignees || []).length ? (
                <select value={bulk.assign_to} onChange={(e) => setBulk({ ...bulk, assign_to: e.target.value })} className="px-2 py-1 rounded text-slate-900 text-xs">
                  <option value="">Assign to…</option>
                  <option value="__unassign__">Nobody (unassign)</option>
                  {(data?.assignees || []).map((a) => <option key={a.username} value={a.username}>{a.name}{a.showroom ? ` · ${a.showroom}` : ""}</option>)}
                </select>
              ) : null}
              <button disabled={!bulk.temp && !bulk.stage && !bulk.assign_to} onClick={applyBulk} className="px-3 py-1 rounded bg-white text-zinc-900 text-xs font-semibold disabled:opacity-40">
                Apply
              </button>
              <button onClick={() => setPicked([])} className="ml-auto text-xs underline">Clear</button>
            </div>
          ) : null}

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b border-slate-200 text-xs text-slate-600 uppercase">
                <tr>
                  <th className="p-3 w-8">
                    <input type="checkbox" aria-label="Select all" checked={allPicked} onChange={() => setPicked(allPicked ? [] : keysOnPage)} />
                  </th>
                  <th className="p-3">Lead</th>
                  <th className="p-3">Status</th>
                  <th className="p-3">Looking for</th>
                  <th className="p-3">Stage</th>
                  <th className="p-3">Branch</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.cards || []).map((c) => (
                  <tr key={c.key} className={c.retry_overdue ? "bg-red-50" : "hover:bg-slate-50"}>
                    <td className="p-3">
                      <input
                        type="checkbox"
                        aria-label={`Select ${c.name}`}
                        checked={picked.includes(c.key)}
                        onChange={() => setPicked(picked.includes(c.key) ? picked.filter((k) => k !== c.key) : [...picked, c.key])}
                      />
                    </td>
                    <td className="p-3">
                      <Link href={leadHref(c.key)} className="font-semibold text-slate-900 hover:underline">{c.name}</Link>
                      <div className="text-xs text-slate-500">{c.phone_shown}</div>
                    </td>
                    <td className="p-3 space-x-1">
                      <span className="px-2 py-0.5 rounded text-xs bg-slate-100">{c.temp}</span>
                      {c.call_attempts ? (
                        <span className={`px-2 py-0.5 rounded text-xs ${c.retry_overdue ? "bg-red-100 text-red-700" : "bg-amber-50 text-amber-700"}`}>
                          Attempt {c.call_attempts} of {c.retry_max_attempts || 3}{c.retry_overdue ? " · Overdue" : ""}
                        </span>
                      ) : null}
                      {c.sla_breach ? <span className="px-2 py-0.5 rounded text-xs bg-red-100 text-red-700">{c.sla_breach}</span> : null}
                    </td>
                    <td className="p-3 text-slate-700">{c.interest || c.reason || "—"}</td>
                    <td className="p-3 text-slate-700">
                      {me.stage_labels[c.stage] || c.stage}
                      {c.assigned_name ? ` · → ${c.assigned_name}` : ""}
                    </td>
                    <td className="p-3 text-slate-600">{c.showroom || "—"}</td>
                  </tr>
                ))}
                {data && data.cards.length === 0 ? (
                  <tr><td colSpan={6} className="p-6 text-center text-slate-500">No leads found.</td></tr>
                ) : null}
              </tbody>
            </table>
          </div>

          {data && data.pages > 1 ? (
            <div className="flex items-center justify-end gap-2 text-sm">
              <button disabled={page <= 1} onClick={() => setPage((p) => p - 1)} className="px-3 py-1 border rounded disabled:opacity-40">Prev</button>
              <span className="text-slate-600">Page {data.page} / {data.pages}</span>
              <button disabled={page >= data.pages} onClick={() => setPage((p) => p + 1)} className="px-3 py-1 border rounded disabled:opacity-40">Next</button>
            </div>
          ) : null}
        </div>
      )}
    </Shell>
  );
}
