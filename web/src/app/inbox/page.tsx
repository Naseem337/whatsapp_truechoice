"use client";

import { FormEvent, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface ConvItem {
  key: string;
  name: string;
  phone_display: string;
  preview: string;
  unread_count: number;
  paused: boolean;
}

interface MsgItem {
  id: string;
  direction: string;
  text: string;
  ts: string;
}

export default function InboxPage() {
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [list, setList] = useState<ConvItem[]>([]);
  const [selectedKey, setSelectedKey] = useState<string>("");
  const [messages, setMessages] = useState<MsgItem[]>([]);
  const [replyText, setReplyText] = useState("");
  const [msg, setMsg] = useState("");

  function loadList() {
    apiFetch<{ items: ConvItem[] }>(`/inbox/conversations?filter=${filter}&search=${encodeURIComponent(search)}`)
      .then((d) => setList(d.items || []))
      .catch(() => {});
  }

  useEffect(() => {
    loadList();
  }, [filter, search]);

  useEffect(() => {
    if (!selectedKey) return;
    apiFetch<{ messages: MsgItem[] }>(`/inbox/${selectedKey}/messages`)
      .then((d) => setMessages(d.messages || []))
      .catch(() => {});
  }, [selectedKey]);

  async function sendReply(e: FormEvent) {
    e.preventDefault();
    if (!selectedKey || !replyText.trim()) return;
    try {
      await apiFetch(`/inbox/${selectedKey}/reply`, {
        method: "POST",
        body: JSON.stringify({ text: replyText }),
      });
      setReplyText("");
      setMsg("Sent.");
      const d = await apiFetch<{ messages: MsgItem[] }>(`/inbox/${selectedKey}/messages`);
      setMessages(d.messages || []);
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed to send");
    }
  }

  return (
    <Shell title="WhatsApp Inbox">
      {() => (
        <div className="grid md:grid-cols-3 gap-4 h-[75vh]">
          <div className="bg-white border border-slate-200 rounded-xl flex flex-col overflow-hidden">
            <div className="p-3 border-b border-slate-200 space-y-2">
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search chats…" className="w-full px-3 py-1.5 border rounded-lg text-sm" />
              <div className="flex gap-1 flex-wrap">
                {["all", "unread", "ai_active", "ai_paused"].map((f) => (
                  <button key={f} onClick={() => setFilter(f)} className={`px-2 py-1 rounded text-xs ${filter === f ? "bg-zinc-900 text-white" : "bg-slate-100"}`}>{f}</button>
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
                    {c.unread_count ? <span className="px-1.5 py-0.5 bg-zinc-900 text-white rounded-full text-xs">{c.unread_count}</span> : null}
                  </div>
                  <div className="text-xs text-slate-500 truncate">{c.preview || c.phone_display}</div>
                </button>
              ))}
              {list.length === 0 ? <div className="p-6 text-center text-xs text-slate-500">No conversations.</div> : null}
            </div>
          </div>

          <div className="md:col-span-2 bg-white border border-slate-200 rounded-xl flex flex-col overflow-hidden">
            {msg ? <div className="p-2 text-xs bg-slate-50 border-b">{msg}</div> : null}
            <div className="flex-1 p-4 overflow-y-auto space-y-2">
              {!selectedKey ? <div className="text-sm text-slate-400">Select a conversation.</div> : messages.map((m) => (
                <div key={m.id} className={`max-w-md p-2.5 rounded-lg text-sm ${m.direction === "out" ? "ml-auto bg-zinc-900 text-white" : "bg-slate-100 text-slate-900"}`}>
                  <div>{m.text}</div>
                  <div className="text-[10px] opacity-70 mt-1">{m.ts.slice(0, 16).replace("T", " ")}</div>
                </div>
              ))}
            </div>
            {selectedKey ? (
              <form onSubmit={sendReply} className="p-3 border-t border-slate-200 flex gap-2">
                <input value={replyText} onChange={(e) => setReplyText(e.target.value)} placeholder="Type a WhatsApp reply…" className="flex-1 px-3 py-2 border rounded-lg text-sm" />
                <button type="submit" className="px-4 py-2 bg-zinc-900 text-white rounded-lg text-sm">Send</button>
              </form>
            ) : null}
          </div>
        </div>
      )}
    </Shell>
  );
}
