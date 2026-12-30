"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, leadHref } from "@/lib/api";

interface LogRow {
  customer_name: string;
  phone_shown: string;
  lead_key: string;
  car_id: string;
  sent_at: string;
  status: string;
  delivered: boolean;
  read: boolean;
  replied: boolean;
  reopened_hot: boolean;
  opted_out: boolean;
  car_sold: boolean;
}

export default function AutoMatchLogPage() {
  const [date, setDate] = useState("");
  const [status, setStatus] = useState("");
  const [data, setData] = useState<{ rows: LogRow[]; total: number } | null>(null);

  useEffect(() => {
    const qs = new URLSearchParams({ date, status });
    apiFetch<{ rows: LogRow[]; total: number }>(`/auto-match-log?${qs}`).then(setData).catch(() => {});
  }, [date, status]);

  const expQs = `date=${encodeURIComponent(date)}&status=${encodeURIComponent(status)}`;

  return (
    <Shell
      title={`Auto-Match Log (${data?.total ?? 0})`}
      actions={
        <>
          <button onClick={() => downloadExport(`/auto-match-log/export?format=csv&${expQs}`, "auto-match-log.csv")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">CSV</button>
          <button onClick={() => downloadExport(`/auto-match-log/export?format=xlsx&${expQs}`, "auto-match-log.xlsx")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">Excel</button>
        </>
      }
    >
      {() => (
        <div className="space-y-4">
          <div className="flex gap-2 bg-white p-3 rounded-xl border border-slate-200 flex-wrap">
            <input type="date" value={date} onChange={(e) => setDate(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm" />
            <select value={status} onChange={(e) => setStatus(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm">
              <option value="">All statuses</option>
              <option value="sent">Sent</option>
              <option value="delivered">Delivered</option>
              <option value="read">Read</option>
              <option value="replied">Replied</option>
              <option value="hot">Reopened HOT</option>
              <option value="opted_out">Opted out</option>
            </select>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr><th className="p-3">Customer</th><th className="p-3">Car</th><th className="p-3">Sent</th><th className="p-3">Status</th><th className="p-3">Delivered / Read</th><th className="p-3">Replied</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.rows || []).map((r, idx) => (
                  <tr key={idx}>
                    <td className="p-3"><Link href={leadHref(r.lead_key)} className="font-medium hover:underline">{r.customer_name}</Link></td>
                    <td className="p-3">
                      {r.car_id} {r.car_sold ? <span className="ml-1 px-1.5 py-0.5 text-xs bg-amber-100 text-amber-800 rounded">Sold</span> : null}
                    </td>
                    <td className="p-3 text-xs">{r.sent_at.slice(0, 16).replace("T", " ")}</td>
                    <td className="p-3">{r.status}</td>
                    <td className="p-3">{r.delivered ? "Delivered" : "—"} / {r.read ? "Read" : "—"}</td>
                    <td className="p-3">{r.replied ? "Yes" : "No"}</td>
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
