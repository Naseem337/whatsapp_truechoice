"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, leadHref } from "@/lib/api";

interface WaitingRow {
  id: string;
  customer_name: string;
  phone_shown: string;
  lead_key: string;
  model: string;
  year_range: string;
  budget_max: number | null;
  fuel: string;
  showroom: string;
  days_waiting: number;
  expires_at: string;
}

export default function WaitingStockPage() {
  const [model, setModel] = useState("");
  const [budget, setBudget] = useState("");
  const [showroom, setShowroom] = useState("");
  const [data, setData] = useState<{ rows: WaitingRow[]; rooms: string[]; total: number } | null>(null);
  const [msg, setMsg] = useState("");

  function load() {
    const qs = new URLSearchParams({ model, budget, showroom });
    apiFetch<{ rows: WaitingRow[]; rooms: string[]; total: number }>(`/waiting-stock?${qs}`)
      .then(setData)
      .catch(() => {});
  }

  useEffect(() => {
    load();
  }, [model, budget, showroom]);

  async function action(id: string, kind: "check" | "close") {
    try {
      await apiFetch(`/waiting-stock/${id}/${kind}`, { method: "POST" });
      setMsg(kind === "check" ? "Match check completed." : "Profile closed.");
      load();
    } catch (e: unknown) {
      setMsg(e instanceof Error ? e.message : "Failed");
    }
  }

  const expQs = `model=${encodeURIComponent(model)}&budget=${encodeURIComponent(budget)}&showroom=${encodeURIComponent(showroom)}`;

  return (
    <Shell
      title={`Waiting Stock (${data?.total ?? 0})`}
      actions={
        <>
          <button onClick={() => downloadExport(`/waiting-stock/export?format=csv&${expQs}`, "waiting-stock.csv")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">CSV</button>
          <button onClick={() => downloadExport(`/waiting-stock/export?format=xlsx&${expQs}`, "waiting-stock.xlsx")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">Excel</button>
        </>
      }
    >
      {() => (
        <div className="space-y-4">
          {msg ? <div className="p-2.5 text-sm bg-slate-100 rounded-lg">{msg}</div> : null}
          <div className="flex gap-2 bg-white p-3 rounded-xl border border-slate-200 flex-wrap">
            <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="Model…" className="px-3 py-1.5 border rounded-lg text-sm" />
            <input value={budget} onChange={(e) => setBudget(e.target.value)} type="number" placeholder="Max budget ₹" className="px-3 py-1.5 border rounded-lg text-sm" />
            <select value={showroom} onChange={(e) => setShowroom(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm">
              <option value="">All branches</option>
              {(data?.rooms || []).map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr><th className="p-3">Customer</th><th className="p-3">Model</th><th className="p-3">Budget</th><th className="p-3">Waiting</th><th className="p-3">Actions</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.rows || []).map((r) => (
                  <tr key={r.id}>
                    <td className="p-3">
                      <Link href={leadHref(r.lead_key)} className="font-medium hover:underline">{r.customer_name}</Link>
                      <div className="text-xs text-slate-500">{r.phone_shown}</div>
                    </td>
                    <td className="p-3">{r.model} ({r.year_range})</td>
                    <td className="p-3">{r.budget_max ? `₹${r.budget_max.toLocaleString()}` : "Any"}</td>
                    <td className="p-3">{r.days_waiting}d</td>
                    <td className="p-3 space-x-2">
                      <button onClick={() => action(r.id, "check")} className="px-2.5 py-1 text-xs bg-zinc-900 text-white rounded">Check matches now</button>
                      <button onClick={() => action(r.id, "close")} className="px-2.5 py-1 text-xs border rounded">Close</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Shell>
  );
}
