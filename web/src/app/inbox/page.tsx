"use client";

import { FormEvent, useEffect, useState } from "react";
import AccessDenied from "@/components/AccessDenied";
import AssignHotLeadModal from "@/components/AssignHotLeadModal";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface WhatsAppAccountItem {
  number_id: string;
  display_phone: string;
  label: string;
  status: string;
  assigned_username?: string;
  assigned_name?: string;
  total_conversations?: number;
  unread_conversations?: number;
}

interface ConvItem {
  key: string;
  name: string;
  phone: string;
  phone_display: string;
  preview: string;
  unread_count: number;
  bot_paused: boolean;
  number_label?: string;
}

interface MsgItem {
  id: string;
  direction: string;
  text: string;
  ts: string;
  status?: string;
}

export default function InboxPage() {
  const [accounts, setAccounts] = useState<WhatsAppAccountItem[]>([]);
  const [selectedNumberId, setSelectedNumberId] = useState<string>("");
  const [isAdminView, setIsAdminView] = useState(false);
  const [unassigned, setUnassigned] = useState(false);

  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [list, setList] = useState<ConvItem[]>([]);
  const [selectedKey, setSelectedKey] = useState<string>("");
  const [messages, setMessages] = useState<MsgItem[]>([]);
  const [replyText, setReplyText] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  // Assign Hot Lead modal state
  const [assignOpen, setAssignOpen] = useState(false);
  const [assignResult, setAssignResult] = useState("");

  useEffect(() => {
    apiFetch<{ accounts: WhatsAppAccountItem[]; is_admin: boolean; account_unassigned?: boolean }>("/whatsapp/accounts")
      .then((d) => {
        setIsAdminView(Boolean(d.is_admin));
        setAccounts(d.accounts || []);
        setUnassigned(Boolean(d.account_unassigned));
        if ((d.accounts || []).length > 0 && !selectedNumberId) {
          setSelectedNumberId(d.accounts[0].number_id);
        }
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Failed to load WhatsApp accounts"));
  }, []);

  function loadList() {
    if (unassigned) {
      setList([]);
      return;
    }
    const qs = new URLSearchParams({ filter, search });
    if (selectedNumberId) qs.set("number_id", selectedNumberId);
    apiFetch<{ conversations: ConvItem[]; account_unassigned?: boolean }>(`/inbox/conversations?${qs.toString()}`)
      .then((d) => {
        setList(d.conversations || []);
        if (d.account_unassigned) setUnassigned(true);
        setError("");
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Access denied"));
  }

  useEffect(() => {
    loadList();
  }, [filter, search, selectedNumberId, unassigned]);

  useEffect(() => {
    if (!selectedKey) return;
    apiFetch<{ messages: MsgItem[] }>(`/inbox/${selectedKey}/messages`)
      .then((d) => setMessages(d.messages || []))
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Failed to load messages"));
  }, [selectedKey]);

  async function sendReply(e: FormEvent) {
    e.preventDefault();
    if (!selectedKey || !replyText.trim()) return;
    try {
      await apiFetch(`/inbox/${selectedKey}/reply`, {
        method: "POST",
        body: JSON.stringify({ text: replyText, number_id: selectedNumberId || undefined }),
      });
      setReplyText("");
      setMsg("Sent.");
      setError("");
      const d = await apiFetch<{ messages: MsgItem[] }>(`/inbox/${selectedKey}/messages`);
      setMessages(d.messages || []);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to send");
    }
  }

  const selectedConv = list.find((c) => c.key === selectedKey);

  return (
    <Shell title="WhatsApp Inbox">
      {(me) =>
        !["admin", "boss", "marketing_manager"].includes(me.user.role) ? (
          <AccessDenied
            title="WhatsApp Inbox Restricted"
            message="WhatsApp Inbox access is restricted to Admin and Marketing Manager."
          />
        ) : (
        <div className="space-y-3">
          {unassigned ? (
            <div className="bg-amber-50 border border-amber-200 text-amber-900 rounded-xl p-4 text-sm">
              No WhatsApp account has been assigned to your Marketing Manager profile yet. Please contact Admin.
            </div>
          ) : (
            <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap items-center justify-between gap-2">
              {isAdminView ? (
                <div className="flex items-center gap-2 text-sm">
                  <span className="font-semibold text-slate-700">WhatsApp Account:</span>
                  <select
                    value={selectedNumberId}
                    onChange={(e) => {
                      setSelectedNumberId(e.target.value);
                      setSelectedKey("");
                      setMessages([]);
                    }}
                    className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
                  >
                    {accounts.map((a) => (
                      <option key={a.number_id} value={a.number_id}>
                        {a.label || a.display_phone || a.number_id}
                        {a.assigned_name ? ` — ${a.assigned_name}` : " (Unassigned)"}
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <div className="text-sm text-slate-700">
                  Assigned Inbox:{" "}
                  <span className="font-semibold">
                    {accounts[0]?.label || accounts[0]?.display_phone || selectedNumberId || "Assigned Number"}
                  </span>
                </div>
              )}
              {error ? <span className="text-xs text-red-600">{error}</span> : null}
            </div>
          )}

          <div className="grid md:grid-cols-3 gap-4 h-[70vh]">
            <div className="bg-white border border-slate-200 rounded-xl flex flex-col overflow-hidden">
              <div className="p-3 border-b border-slate-200 space-y-2">
                <input
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search authorized chats…"
                  className="w-full px-3 py-1.5 border rounded-lg text-sm"
                />
                <div className="flex gap-1 flex-wrap">
                  {["all", "unread", "ai_active", "ai_paused"].map((f) => (
                    <button
                      key={f}
                      onClick={() => setFilter(f)}
                      className={`px-2 py-1 rounded text-xs ${filter === f ? "bg-zinc-900 text-white" : "bg-slate-100"}`}
                    >
                      {f}
                    </button>
                  ))}
                </div>
              </div>
              <div className="overflow-y-auto divide-y divide-slate-100 flex-1">
                {list.map((c) => (
                  <button
                    key={c.key}
                    onClick={() => setSelectedKey(c.key)}
                    className={`w-full text-left p-3 hover:bg-slate-50 ${selectedKey === c.key ? "bg-slate-100" : ""}`}
                  >
                    <div className="flex justify-between text-sm font-semibold">
                      <span>{c.name}</span>
                      {c.unread_count ? (
                        <span className="px-1.5 py-0.5 bg-zinc-900 text-white rounded-full text-xs">{c.unread_count}</span>
                      ) : null}
                    </div>
                    <div className="text-xs text-slate-500 truncate">{c.preview || c.phone_display}</div>
                  </button>
                ))}
                {!list.length ? <div className="p-4 text-xs text-slate-400">No conversations in this inbox.</div> : null}
              </div>
            </div>

            <div className="md:col-span-2 bg-white border border-slate-200 rounded-xl flex flex-col overflow-hidden">
              {selectedKey ? (
                <>
                  <div className="px-4 py-2.5 border-b border-slate-200 flex items-center justify-between gap-2">
                    <div className="text-sm font-semibold text-slate-900">
                      {selectedConv?.name} <span className="text-xs font-normal text-slate-500">{selectedConv?.phone_display}</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setAssignResult("");
                        setAssignOpen(true);
                      }}
                      className="px-3 py-1.5 rounded-lg bg-red-600 text-white text-xs font-semibold hover:bg-red-700"
                    >
                      Assign Hot Lead
                    </button>
                  </div>
                  {assignResult ? (
                    <div className="mx-4 mt-2 p-2.5 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg text-xs">
                      {assignResult}
                    </div>
                  ) : null}
                  <div className="flex-1 overflow-y-auto p-4 space-y-2">
                    {messages.map((m) => (
                      <div
                        key={m.id}
                        className={`max-w-[75%] rounded-lg px-3 py-2 text-sm ${
                          m.direction === "out" ? "ml-auto bg-zinc-900 text-white" : "bg-slate-100 text-slate-900"
                        }`}
                      >
                        <div>{m.text}</div>
                        <div className="text-[10px] opacity-60 mt-1">
                          {new Date(m.ts).toLocaleTimeString()} {m.status ? `· ${m.status}` : ""}
                        </div>
                      </div>
                    ))}
                  </div>
                  <form onSubmit={sendReply} className="p-3 border-t border-slate-200 flex gap-2">
                    <input
                      value={replyText}
                      onChange={(e) => setReplyText(e.target.value)}
                      placeholder="Reply via WhatsApp…"
                      className="flex-1 px-3 py-2 border rounded-lg text-sm"
                    />
                    <button type="submit" className="px-4 py-2 rounded-lg bg-zinc-900 text-white text-sm font-semibold">
                      Send
                    </button>
                  </form>
                  {msg ? <div className="px-3 pb-2 text-xs text-emerald-700">{msg}</div> : null}
                </>
              ) : (
                <div className="flex-1 flex items-center justify-center text-sm text-slate-400">
                  Select a conversation
                </div>
              )}
            </div>
          </div>

          {assignOpen && selectedConv ? (
            <AssignHotLeadModal
              open={assignOpen}
              onClose={() => setAssignOpen(false)}
              onAssigned={(opp) => {
                setAssignResult(`Assigned Hot Lead ${opp.lead_id} (${opp.vehicle_title} · ${opp.branch_name}).`);
              }}
              phone={selectedConv.phone}
              customerName={selectedConv.name}
              sourceNumberId={selectedNumberId}
              conversationKey={selectedConv.key}
              forwardingMmName={me.user.name}
            />
          ) : null}
        </div>
        )
      }
    </Shell>
  );
}
