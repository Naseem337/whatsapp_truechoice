"use client";

import { FormEvent, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface TeamRes {
  rows: { user: { username: string; name: string; display_role: string; showroom: string | null; active: boolean }; assigned: number }[];
  branches: string[];
  roles: { key: string; label: string }[];
}

export default function TeamPage() {
  const [data, setData] = useState<TeamRes | null>(null);
  const [username, setUsername] = useState("");
  const [name, setName] = useState("");
  const [pin, setPin] = useState("");
  const [role, setRole] = useState("sales_executive");
  const [showroom, setShowroom] = useState("");
  const [msg, setMsg] = useState("");

  function load() {
    apiFetch<TeamRes>("/team").then(setData).catch(() => {});
  }

  useEffect(() => {
    load();
  }, []);

  async function addStaff(e: FormEvent) {
    e.preventDefault();
    try {
      await apiFetch("/team/add", {
        method: "POST",
        body: JSON.stringify({ username, name, pin, role, showroom }),
      });
      setUsername(""); setName(""); setPin("");
      setMsg("Staff added.");
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  async function action(u: string, kind: "toggle" | "unlock") {
    await apiFetch(`/team/${u}/${kind}`, { method: "POST" });
    setMsg(`Updated ${u}.`);
    load();
  }

  return (
    <Shell title="Team">
      {() => (
        <div className="space-y-4">
          {msg ? <div className="p-2.5 text-sm bg-slate-100 rounded-lg">{msg}</div> : null}
          <form onSubmit={addStaff} className="bg-white p-4 rounded-xl border border-slate-200 flex gap-2 flex-wrap">
            <input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="Username" required className="px-2 py-1.5 border rounded text-sm" />
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Full name" required className="px-2 py-1.5 border rounded text-sm" />
            <input value={pin} onChange={(e) => setPin(e.target.value)} placeholder="PIN (4-6 digits)" required className="px-2 py-1.5 border rounded text-sm w-32" />
            <select value={role} onChange={(e) => setRole(e.target.value)} className="px-2 py-1.5 border rounded text-sm">
              {(data?.roles || []).filter((r) => r.key !== "boss").map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}
            </select>
            <select value={showroom} onChange={(e) => setShowroom(e.target.value)} className="px-2 py-1.5 border rounded text-sm">
              <option value="">All branches</option>
              {(data?.branches || []).map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <button type="submit" className="px-3 py-1.5 bg-zinc-900 text-white rounded text-sm">Add member</button>
          </form>

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr><th className="p-3">Staff</th><th className="p-3">Role</th><th className="p-3">Branch</th><th className="p-3">Status</th><th className="p-3">Actions</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.rows || []).map((t) => (
                  <tr key={t.user.username}>
                    <td className="p-3 font-medium">{t.user.name} <span className="text-xs text-slate-400">@{t.user.username}</span></td>
                    <td className="p-3">{t.user.display_role}</td>
                    <td className="p-3">{t.user.showroom || "All"}</td>
                    <td className="p-3">{t.user.active ? "Active" : "Inactive"}</td>
                    <td className="p-3 space-x-2">
                      <button onClick={() => action(t.user.username, "toggle")} className="px-2 py-1 text-xs border rounded">{t.user.active ? "Deactivate" : "Reactivate"}</button>
                      <button onClick={() => action(t.user.username, "unlock")} className="px-2 py-1 text-xs border rounded">Unlock account</button>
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
