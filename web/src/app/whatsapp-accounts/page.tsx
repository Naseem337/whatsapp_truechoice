"use client";

import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface AccountRow {
  number_id: string;
  phone_number_id: string;
  display_phone: string;
  label: string;
  status: string;
  assigned_username: string;
  assigned_name: string;
  assignment_started_at: string | null;
  total_conversations: number;
  unread_conversations: number;
  last_activity_at: string | null;
}

interface UnresolvedMsg {
  id: string;
  phone: string;
  text: string;
  ts: string;
  number_attribution_status: string;
}

export default function WhatsAppAccountsPage() {
  const [accounts, setAccounts] = useState<AccountRow[]>([]);
  const [unresolved, setUnresolved] = useState<UnresolvedMsg[]>([]);
  const [assignTarget, setAssignTarget] = useState<Record<string, string>>({});
  const [statusMsg, setStatusMsg] = useState("");
  const [error, setError] = useState("");

  function loadAll() {
    apiFetch<{ accounts: AccountRow[] }>("/whatsapp/accounts")
      .then((d) => setAccounts(d.accounts || []))
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load accounts"));
    apiFetch<{ messages: UnresolvedMsg[] }>("/whatsapp/unresolved")
      .then((d) => setUnresolved(d.messages || []))
      .catch(() => {});
  }

  useEffect(() => {
    loadAll();
  }, []);

  async function handleAssign(numberId: string) {
    const username = (assignTarget[numberId] || "").trim();
    if (!username) return;
    try {
      await apiFetch(`/whatsapp/accounts/${encodeURIComponent(numberId)}/assign`, {
        method: "POST",
        body: JSON.stringify({ username, reason: "Admin assignment" }),
      });
      setStatusMsg(`Assigned ${numberId} to ${username}.`);
      setError("");
      loadAll();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Assignment failed");
    }
  }

  async function handleUnassign(numberId: string) {
    try {
      await apiFetch(`/whatsapp/accounts/${encodeURIComponent(numberId)}/unassign`, {
        method: "POST",
        body: JSON.stringify({ reason: "Admin unassigned" }),
      });
      setStatusMsg(`Unassigned ${numberId}.`);
      setError("");
      loadAll();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Unassign failed");
    }
  }

  return (
    <Shell title="WhatsApp Account Management">
      {() => (
        <div className="space-y-6">
          {statusMsg ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg text-sm">{statusMsg}</div> : null}
          {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-lg text-sm">{error}</div> : null}

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs uppercase text-slate-500">
                <tr>
                  <th className="p-3">Account / Label</th>
                  <th className="p-3">Phone</th>
                  <th className="p-3">Status</th>
                  <th className="p-3">Assigned Marketing Manager</th>
                  <th className="p-3">Conversations (Unread)</th>
                  <th className="p-3">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {accounts.map((a) => (
                  <tr key={a.number_id}>
                    <td className="p-3 font-medium">
                      <div>{a.label || a.number_id}</div>
                      <div className="text-xs text-slate-400">{a.phone_number_id}</div>
                    </td>
                    <td className="p-3">{a.display_phone || "—"}</td>
                    <td className="p-3">{a.status}</td>
                    <td className="p-3">
                      {a.assigned_username ? (
                        <div>
                          <div className="font-medium">{a.assigned_name || a.assigned_username}</div>
                          <div className="text-xs text-slate-400">
                            Since {a.assignment_started_at ? new Date(a.assignment_started_at).toLocaleDateString() : "—"}
                          </div>
                        </div>
                      ) : (
                        <span className="text-slate-400">Unassigned</span>
                      )}
                    </td>
                    <td className="p-3">
                      {a.total_conversations} ({a.unread_conversations} unread)
                    </td>
                    <td className="p-3 flex items-center gap-2">
                      <input
                        placeholder="mm_username"
                        value={assignTarget[a.number_id] || ""}
                        onChange={(e) => setAssignTarget({ ...assignTarget, [a.number_id]: e.target.value })}
                        className="px-2 py-1 border rounded text-xs w-32"
                      />
                      <button
                        onClick={() => handleAssign(a.number_id)}
                        className="px-2.5 py-1 bg-zinc-900 text-white rounded text-xs"
                      >
                        Assign
                      </button>
                      {a.assigned_username ? (
                        <button
                          onClick={() => handleUnassign(a.number_id)}
                          className="px-2.5 py-1 bg-slate-100 text-slate-700 rounded text-xs"
                        >
                          Unassign
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="bg-white border border-slate-200 rounded-xl p-4">
            <h2 className="text-sm font-semibold text-slate-900 mb-2">
              Unresolved / Ambiguous Historical Messages ({unresolved.length})
            </h2>
            {unresolved.length === 0 ? (
              <p className="text-xs text-slate-400">No unresolved historical messages.</p>
            ) : (
              <div className="space-y-2 text-xs">
                {unresolved.map((m) => (
                  <div key={m.id} className="p-2 border rounded flex justify-between items-center">
                    <div>
                      <span className="font-semibold">{m.phone}</span> — {m.text}
                      <span className="ml-2 px-1.5 py-0.5 bg-amber-100 text-amber-800 rounded">
                        {m.number_attribution_status}
                      </span>
                    </div>
                    <span className="text-slate-400">{m.ts}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </Shell>
  );
}
