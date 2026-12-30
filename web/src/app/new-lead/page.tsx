"use client";

import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, leadHref } from "@/lib/api";

export default function NewLeadPage() {
  const router = useRouter();
  const [phone, setPhone] = useState("");
  const [name, setName] = useState("");
  const [models, setModels] = useState("");
  const [budgetLakhs, setBudgetLakhs] = useState("");
  const [showroom, setShowroom] = useState("");
  const [consent, setConsent] = useState(false); // staff tick it only when the customer agreed
  const [err, setErr] = useState("");

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      const res = await apiFetch<{ lead_key: string }>("/leads", {
        method: "POST",
        body: JSON.stringify({ phone, name, models, budget_lakhs: budgetLakhs, showroom, consent }),
      });
      router.push(leadHref(res.lead_key));
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "Failed to create lead");
    }
  }

  return (
    <Shell title="New Lead">
      {(me) => (
        <form onSubmit={onSubmit} className="max-w-lg bg-white border border-slate-200 rounded-xl p-5 space-y-4">
          {err ? <div className="p-2.5 text-sm bg-red-50 text-red-700 rounded-lg">{err}</div> : null}
          <div>
            <label className="block text-xs font-medium mb-1">Phone*</label>
            <input value={phone} onChange={(e) => setPhone(e.target.value)} required placeholder="+9198xxxxxxxx" className="w-full px-3 py-2 border rounded-lg text-sm" />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Customer name</label>
            <input value={name} onChange={(e) => setName(e.target.value)} className="w-full px-3 py-2 border rounded-lg text-sm" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium mb-1">Car / Model</label>
              <input value={models} onChange={(e) => setModels(e.target.value)} placeholder="Creta, Nexon" className="w-full px-3 py-2 border rounded-lg text-sm" />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Budget (lakhs)</label>
              <input value={budgetLakhs} onChange={(e) => setBudgetLakhs(e.target.value)} type="number" step="0.5" placeholder="8" className="w-full px-3 py-2 border rounded-lg text-sm" />
            </div>
          </div>
          {me.user.is_admin ? (
            <div>
              <label className="block text-xs font-medium mb-1">Branch</label>
              <select value={showroom} onChange={(e) => setShowroom(e.target.value)} className="w-full px-3 py-2 border rounded-lg text-sm">
                <option value="">Select branch…</option>
                {me.branches.map((b) => <option key={b} value={b}>{b}</option>)}
              </select>
            </div>
          ) : (
            <div className="text-xs text-slate-500">Branch: <b>{me.user.showroom || "—"}</b> (your own)</div>
          )}
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            <span>Customer agreed in person to WhatsApp car alerts</span>
          </label>
          <button type="submit" className="px-4 py-2 bg-zinc-900 text-white rounded-lg text-sm">Save lead</button>
        </form>
      )}
    </Shell>
  );
}
