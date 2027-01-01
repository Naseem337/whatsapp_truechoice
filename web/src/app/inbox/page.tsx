"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import AccessDenied from "@/components/AccessDenied";
import AssignHotLeadModal from "@/components/AssignHotLeadModal";
import AuthMedia, { MediaInfo } from "@/components/AuthMedia";
import Shell from "@/components/Shell";
import TemplateModal from "@/components/TemplateModal";
import { apiFetch, readEventStream } from "@/lib/api";

interface WhatsAppAccountItem {
  number_id: string;
  display_phone: string;
  label: string;
  status: string;
  assigned_username?: string;
  assigned_name?: string;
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
  seq: number;
  id: string;
  direction: string;
  text: string;
  ts: string;
  time_ist: string;
  date_label: string;
  origin_label?: string;
  status?: string;
  error?: string | null;
  can_retry: boolean;
  template_name?: string | null;
  media: MediaInfo | null;
}

interface ConvHeader {
  key: string;
  name: string;
  phone: string;
  phone_display: string;
  ai_state: string;
  bot_paused: boolean;
  paused_reason?: string | null;
  auto_resume_at?: string | null;
  handoff_summary?: string | null;
  window: { open: boolean; closes_at: string | null; reason: string; remaining_minutes?: number };
  opted_out: boolean;
  temp: string | null;
  stage: string;
  lead_url: string | null;
}

interface MessagesRes {
  conversation: ConvHeader;
  messages: MsgItem[];
  has_more: boolean;
  oldest_seq: number | null;
  newest_seq: number | null;
}

interface Note {
  id: string;
  text: string;
  author: string;
  created_at: string;
  updated_at: string | null;
  can_edit: boolean;
  can_delete: boolean;
}

interface ProfileRes {
  profile: Record<string, unknown> & { requirements?: string[] };
  notes: Note[];
}

const PROFILE_FIELDS: [string, string][] = [
  ["language", "Language"],
  ["lead_rating", "Lead"],
  ["lead_stage", "Stage"],
  ["preferred_models", "Wants"],
  ["budget", "Budget"],
  ["showroom", "Showroom"],
  ["follow_up_at", "Follow-up"],
  ["first_conversation_at", "First chat"],
  ["last_interaction_at", "Last activity"],
];

export default function InboxPage() {
  const [accounts, setAccounts] = useState<WhatsAppAccountItem[]>([]);
  const [selectedNumberId, setSelectedNumberId] = useState("");
  const [isAdminView, setIsAdminView] = useState(false);
  const [unassigned, setUnassigned] = useState(false);

  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [list, setList] = useState<ConvItem[]>([]);
  const [selectedKey, setSelectedKey] = useState("");
  const [header, setHeader] = useState<ConvHeader | null>(null);
  const [messages, setMessages] = useState<MsgItem[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [replyText, setReplyText] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState(false);

  const [templateOpen, setTemplateOpen] = useState(false);
  const [assignOpen, setAssignOpen] = useState(false);
  const [assignResult, setAssignResult] = useState("");
  const [panelOpen, setPanelOpen] = useState(true);
  const [profile, setProfile] = useState<ProfileRes | null>(null);
  const [noteText, setNoteText] = useState("");
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);

  const [attachFile, setAttachFile] = useState<File | null>(null);
  const [caption, setCaption] = useState("");
  const [recording, setRecording] = useState(false);
  const [recSeconds, setRecSeconds] = useState(0);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const recChunks = useRef<Blob[]>([]);
  const recTimer = useRef<number | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Latest values for the live-update handler (it is created once).
  const selectedRef = useRef<{ key: string; phone: string; newest: number | null }>({ key: "", phone: "", newest: null });

  useEffect(() => {
    apiFetch<{ accounts: WhatsAppAccountItem[]; is_admin: boolean; account_unassigned?: boolean }>("/whatsapp/accounts")
      .then((d) => {
        setIsAdminView(Boolean(d.is_admin));
        setAccounts(d.accounts || []);
        setUnassigned(Boolean(d.account_unassigned));
        // Admin starts on "All numbers" (a retired number first hid every new chat, 2027-01-01); others on theirs.
        if (!d.is_admin && (d.accounts || []).length > 0) setSelectedNumberId((cur) => cur || d.accounts[0].number_id);
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Failed to load WhatsApp accounts"));
  }, []);

  const loadList = useCallback(() => {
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
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Access denied"));
  }, [filter, search, selectedNumberId, unassigned]);

  useEffect(() => {
    loadList();
  }, [loadList]);

  const loadProfile = useCallback((key: string) => {
    apiFetch<ProfileRes>(`/inbox/${key}/profile`).then(setProfile).catch(() => setProfile(null));
  }, []);

  const openConversation = useCallback(
    async (key: string) => {
      setSelectedKey(key);
      setHeader(null);
      setMessages([]);
      setProfile(null);
      setAssignResult("");
      setError("");
      try {
        const d = await apiFetch<MessagesRes>(`/inbox/${key}/messages?limit=50`);
        setHeader(d.conversation);
        setMessages(d.messages || []);
        setHasMore(d.has_more);
        selectedRef.current = { key, phone: d.conversation.phone, newest: d.newest_seq };
        apiFetch(`/inbox/${key}/read`, { method: "POST" }).catch(() => {});
        loadProfile(key);
        setList((cur) => cur.map((c) => (c.key === key ? { ...c, unread_count: 0 } : c)));
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : "Failed to load messages");
      }
    },
    [loadProfile],
  );

  /** New messages and status changes for the open chat, without reloading everything. */
  const refreshOpen = useCallback(async () => {
    const { key } = selectedRef.current;
    if (!key) return;
    try {
      const d = await apiFetch<MessagesRes>(`/inbox/${key}/messages?limit=50`);
      if (selectedRef.current.key !== key) return;
      setHeader(d.conversation);
      setMessages((cur) => {
        const older = cur.filter((m) => d.messages.length === 0 || m.seq < d.messages[0].seq);
        return [...older, ...d.messages];
      });
      selectedRef.current.newest = d.newest_seq;
    } catch {
      // keep what is shown
    }
  }, []);

  async function loadOlder() {
    if (!selectedKey || !messages.length) return;
    const d = await apiFetch<MessagesRes>(`/inbox/${selectedKey}/messages?limit=50&before_seq=${messages[0].seq}`);
    setMessages((cur) => [...d.messages, ...cur]);
    setHasMore(d.has_more);
  }

  // Live updates: one stream for the inbox; refresh the list and the open chat when something changes.
  const loadListRef = useRef(loadList);
  loadListRef.current = loadList;
  useEffect(() => {
    const ctrl = new AbortController();
    let attempt = 0;
    let timer: number | null = null;
    let poll: number | null = null;
    let lastId = "";
    let pending: number | null = null;

    const onChange = (phone: unknown) => {
      if (pending) return; // batch bursts of events
      pending = window.setTimeout(() => {
        pending = null;
        loadListRef.current();
        if (phone && phone === selectedRef.current.phone) refreshOpen();
      }, 400);
    };

    const connect = async () => {
      try {
        await readEventStream(
          `/inbox/events${lastId ? `?last_event_id=${lastId}` : ""}`,
          (_ev, data, id) => {
            if (id) lastId = id;
            onChange(data.phone);
          },
          ctrl.signal,
          () => {
            attempt = 0;
            setLive(true);
            if (poll) window.clearInterval(poll);
            poll = null;
          },
        );
      } catch {
        // falls through to reconnect
      }
      if (ctrl.signal.aborted) return;
      setLive(false);
      if (!poll) {
        poll = window.setInterval(() => {
          if (document.hidden) return;
          loadListRef.current();
          refreshOpen();
        }, 15000);
      }
      timer = window.setTimeout(connect, Math.min(30000, 1000 * 2 ** attempt++));
    };
    connect();
    return () => {
      ctrl.abort();
      if (timer) window.clearTimeout(timer);
      if (poll) window.clearInterval(poll);
      if (pending) window.clearTimeout(pending);
    };
  }, [refreshOpen]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, selectedKey]);

  async function run(action: () => Promise<unknown>, after?: () => void) {
    setBusy(true);
    setError("");
    try {
      await action();
      after?.();
      await refreshOpen();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function sendReply(e: FormEvent) {
    e.preventDefault();
    if (!selectedKey) return;
    if (attachFile) {
      const form = new FormData();
      form.append("file", attachFile);
      form.append("caption", caption || replyText);
      run(() => apiFetch(`/inbox/${selectedKey}/attachments`, { method: "POST", body: form }), () => {
        setAttachFile(null);
        setCaption("");
        setReplyText("");
      });
      return;
    }
    if (!replyText.trim()) return;
    run(
      () =>
        apiFetch(`/inbox/${selectedKey}/reply`, {
          method: "POST",
          body: JSON.stringify({ text: replyText, number_id: selectedNumberId || undefined, client_msg_id: `m-${Date.now()}` }),
        }),
      () => setReplyText(""),
    );
  }

  async function startRecording() {
    if (!navigator.mediaDevices || typeof MediaRecorder === "undefined") {
      setError("Voice recording is not supported in this browser.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = MediaRecorder.isTypeSupported("audio/ogg;codecs=opus")
        ? "audio/ogg;codecs=opus"
        : MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
          ? "audio/webm;codecs=opus"
          : "";
      const rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      recChunks.current = [];
      rec.ondataavailable = (ev) => ev.data.size && recChunks.current.push(ev.data);
      rec.start();
      recorderRef.current = rec;
      setRecording(true);
      setRecSeconds(0);
      const started = Date.now();
      recTimer.current = window.setInterval(() => {
        const s = Math.floor((Date.now() - started) / 1000);
        setRecSeconds(s);
        if (s >= 60) stopRecording(true);
      }, 500);
    } catch {
      setError("Microphone permission was denied.");
    }
  }

  function stopRecording(send: boolean) {
    const rec = recorderRef.current;
    if (!rec) return;
    if (recTimer.current) window.clearInterval(recTimer.current);
    rec.onstop = () => {
      rec.stream.getTracks().forEach((t) => t.stop());
      recorderRef.current = null;
      setRecording(false);
      if (!send || !recChunks.current.length || !selectedKey) return;
      const type = rec.mimeType || "audio/ogg";
      const ext = type.includes("webm") ? "webm" : "ogg";
      const form = new FormData();
      form.append("file", new File(recChunks.current, `voice.${ext}`, { type }));
      form.append("voice", "1");
      run(() => apiFetch(`/inbox/${selectedKey}/attachments`, { method: "POST", body: form }));
    };
    rec.stop();
  }

  function setAi(paused: boolean) {
    run(() => apiFetch(`/inbox/${selectedKey}/ai`, { method: "POST", body: JSON.stringify({ paused }) }), loadList);
  }

  function saveNote(e: FormEvent) {
    e.preventDefault();
    if (!noteText.trim()) return;
    run(() => apiFetch(`/inbox/${selectedKey}/notes`, { method: "POST", body: JSON.stringify({ text: noteText }) }), () => {
      setNoteText("");
      loadProfile(selectedKey);
    });
  }

  function saveEdit(e: FormEvent) {
    e.preventDefault();
    if (!editing) return;
    run(
      () => apiFetch(`/inbox/${selectedKey}/notes/${editing.id}`, { method: "PATCH", body: JSON.stringify({ text: editing.text }) }),
      () => {
        setEditing(null);
        loadProfile(selectedKey);
      },
    );
  }

  function deleteNote(id: string) {
    if (!window.confirm("Delete this note?")) return;
    run(() => apiFetch(`/inbox/${selectedKey}/notes/${id}`, { method: "DELETE" }), () => loadProfile(selectedKey));
  }

  const selectedConv = list.find((c) => c.key === selectedKey);
  const windowOpen = header?.window.open ?? true;
  const canType = windowOpen && !header?.opted_out;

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
                        selectedRef.current = { key: "", phone: "", newest: null };
                        setMessages([]);
                        setHeader(null);
                      }}
                      className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm"
                    >
                      <option value="">All numbers</option>
                      {accounts.map((a) => (
                        <option key={a.number_id} value={a.number_id}>
                          {a.label || a.display_phone || a.number_id}
                          {a.status === "retired" ? " (old number)" : a.assigned_name ? ` — ${a.assigned_name}` : " (Unassigned)"}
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
                <div className="flex items-center gap-3">
                  {error ? <span className="text-xs text-red-600">{error}</span> : null}
                  <span className={`text-xs ${live ? "text-emerald-600" : "text-slate-400"}`}>
                    ● {live ? "Live" : "Syncing every 15 s"}
                  </span>
                </div>
              </div>
            )}

            <div className={`grid gap-4 h-[75vh] ${panelOpen && selectedKey ? "md:grid-cols-4" : "md:grid-cols-3"}`}>
              {/* Conversation list */}
              <div className="bg-white border border-slate-200 rounded-xl flex flex-col overflow-hidden">
                <div className="p-3 border-b border-slate-200 space-y-2">
                  <input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Search chats…"
                    className="w-full px-3 py-1.5 border rounded-lg text-sm"
                  />
                  <div className="flex gap-1 flex-wrap">
                    {[
                      ["all", "All"],
                      ["unread", "Unread"],
                      ["ai_active", "Bot on"],
                      ["ai_paused", "Bot paused"],
                    ].map(([f, label]) => (
                      <button
                        key={f}
                        onClick={() => setFilter(f)}
                        className={`px-2 py-1 rounded text-xs ${filter === f ? "bg-zinc-900 text-white" : "bg-slate-100"}`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="overflow-y-auto divide-y divide-slate-100 flex-1">
                  {list.map((c) => (
                    <button
                      key={c.key}
                      onClick={() => openConversation(c.key)}
                      className={`w-full text-left p-3 hover:bg-slate-50 ${selectedKey === c.key ? "bg-slate-100" : ""}`}
                    >
                      <div className="flex justify-between gap-2 text-sm font-semibold">
                        <span className="truncate">{c.name}</span>
                        <span className="flex items-center gap-1 shrink-0">
                          {c.bot_paused ? <span className="text-[10px] text-amber-600 font-normal">paused</span> : null}
                          {c.unread_count ? (
                            <span className="px-1.5 py-0.5 bg-zinc-900 text-white rounded-full text-xs">{c.unread_count}</span>
                          ) : null}
                        </span>
                      </div>
                      <div className="text-xs text-slate-500 truncate">{c.preview || c.phone_display}</div>
                    </button>
                  ))}
                  {!list.length ? <div className="p-4 text-xs text-slate-400">No conversations in this inbox.</div> : null}
                </div>
              </div>

              {/* Chat */}
              <div className="md:col-span-2 bg-white border border-slate-200 rounded-xl flex flex-col overflow-hidden">
                {selectedKey && header ? (
                  <>
                    <div className="px-4 py-2.5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
                      <div className="text-sm">
                        <div className="font-semibold text-slate-900">
                          {header.name} <span className="text-xs font-normal text-slate-500">{header.phone_display}</span>
                        </div>
                        <div className="text-xs text-slate-500">
                          {header.bot_paused
                            ? `Bot paused${header.auto_resume_at ? ` · back on ${header.auto_resume_at}` : ""}`
                            : "Bot is answering"}
                          {header.temp ? ` · ${header.temp}` : ""}
                        </div>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {header.lead_url ? (
                          <Link href={header.lead_url} className="px-2.5 py-1.5 rounded-lg border text-xs hover:bg-slate-50">
                            Lead
                          </Link>
                        ) : null}
                        <a href={`tel:${header.phone}`} className="px-2.5 py-1.5 rounded-lg border text-xs hover:bg-slate-50">
                          📞 Call
                        </a>
                        <button
                          disabled={busy}
                          onClick={() => setAi(!header.bot_paused)}
                          className="px-2.5 py-1.5 rounded-lg border text-xs hover:bg-slate-50"
                        >
                          {header.bot_paused ? "Resume bot" : "Pause bot"}
                        </button>
                        <button
                          onClick={() => {
                            setAssignResult("");
                            setAssignOpen(true);
                          }}
                          className="px-2.5 py-1.5 rounded-lg bg-red-600 text-white text-xs font-semibold hover:bg-red-700"
                        >
                          Assign Hot Lead
                        </button>
                        <button
                          onClick={() => setPanelOpen(!panelOpen)}
                          className="px-2.5 py-1.5 rounded-lg border text-xs hover:bg-slate-50"
                        >
                          {panelOpen ? "Hide details" : "Details"}
                        </button>
                      </div>
                    </div>
                    {header.handoff_summary ? (
                      <div className="mx-4 mt-2 p-2.5 bg-amber-50 border border-amber-200 text-amber-900 rounded-lg text-xs">
                        <b>Handed to staff:</b> {header.handoff_summary}
                      </div>
                    ) : null}
                    {assignResult ? (
                      <div className="mx-4 mt-2 p-2.5 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg text-xs">
                        {assignResult}
                      </div>
                    ) : null}
                    <div className="flex-1 overflow-y-auto p-4 space-y-2">
                      {hasMore ? (
                        <button onClick={loadOlder} className="block mx-auto text-xs text-slate-500 hover:underline">
                          Load older messages
                        </button>
                      ) : null}
                      {messages.map((m, i) => (
                        <div key={m.id}>
                          {i === 0 || messages[i - 1].date_label !== m.date_label ? (
                            <div className="text-center text-[11px] text-slate-400 my-2">{m.date_label}</div>
                          ) : null}
                          <div
                            className={`max-w-[75%] rounded-lg px-3 py-2 text-sm ${
                              m.direction === "out" ? "ml-auto bg-zinc-900 text-white" : "bg-slate-100 text-slate-900"
                            }`}
                          >
                            {m.template_name ? <div className="text-[10px] opacity-60 mb-0.5">Template · {m.template_name}</div> : null}
                            {m.media ? <AuthMedia media={m.media} /> : null}
                            {!m.media || (m.text && !m.text.startsWith("[")) ? (
                              <div className="whitespace-pre-wrap break-words">{m.text}</div>
                            ) : null}
                            <div className="text-[10px] opacity-60 mt-1">
                              {m.time_ist}
                              {m.origin_label ? ` · ${m.origin_label}` : ""}
                              {m.status ? ` · ${m.status}` : ""}
                            </div>
                            {m.status === "failed" ? (
                              <div className="text-[11px] mt-1 text-red-300">
                                {m.error || "Not delivered"}
                                {m.can_retry ? (
                                  <button
                                    disabled={busy}
                                    onClick={() => run(() => apiFetch(`/inbox/${selectedKey}/retry/${m.id}`, { method: "POST" }))}
                                    className="ml-2 underline"
                                  >
                                    Retry
                                  </button>
                                ) : null}
                              </div>
                            ) : null}
                          </div>
                        </div>
                      ))}
                      <div ref={bottomRef} />
                    </div>

                    {!windowOpen && !header.opted_out ? (
                      <div className="mx-3 mb-2 p-2.5 bg-amber-50 border border-amber-200 text-amber-900 rounded-lg text-xs flex flex-wrap items-center justify-between gap-2">
                        <span>{header.window.reason}</span>
                        <button
                          onClick={() => setTemplateOpen(true)}
                          className="px-3 py-1.5 rounded-lg bg-zinc-900 text-white font-semibold"
                        >
                          Send template
                        </button>
                      </div>
                    ) : null}
                    {header.opted_out ? (
                      <div className="mx-3 mb-2 p-2.5 bg-red-50 border border-red-200 text-red-800 rounded-lg text-xs">
                        This customer opted out (STOP). Messages cannot be sent.
                      </div>
                    ) : null}

                    {attachFile ? (
                      <div className="mx-3 mb-1 flex items-center gap-2 text-xs text-slate-600">
                        📎 {attachFile.name}
                        <button onClick={() => setAttachFile(null)} className="text-red-600 hover:underline">
                          remove
                        </button>
                      </div>
                    ) : null}
                    <form onSubmit={sendReply} className="p-3 border-t border-slate-200 flex gap-2 items-center">
                      <input
                        ref={fileInput}
                        type="file"
                        hidden
                        accept="image/*,video/*,audio/*,application/pdf,.doc,.docx,.xls,.xlsx"
                        onChange={(e) => setAttachFile(e.target.files?.[0] || null)}
                      />
                      <button
                        type="button"
                        title="Attach a file"
                        disabled={!canType || recording}
                        onClick={() => fileInput.current?.click()}
                        className="px-2.5 py-2 rounded-lg border text-sm disabled:opacity-40"
                      >
                        📎
                      </button>
                      {recording ? (
                        <div className="flex-1 flex items-center gap-2 text-sm text-red-600">
                          ● Recording {Math.floor(recSeconds / 60)}:{String(recSeconds % 60).padStart(2, "0")}
                          <button type="button" onClick={() => stopRecording(false)} className="ml-auto text-xs text-slate-500 hover:underline">
                            Cancel
                          </button>
                          <button type="button" onClick={() => stopRecording(true)} className="px-3 py-1.5 rounded-lg bg-zinc-900 text-white text-xs font-semibold">
                            Send voice
                          </button>
                        </div>
                      ) : (
                        <>
                          <input
                            value={attachFile ? caption : replyText}
                            onChange={(e) => (attachFile ? setCaption(e.target.value) : setReplyText(e.target.value))}
                            disabled={!canType}
                            placeholder={canType ? (attachFile ? "Caption (optional)…" : "Reply via WhatsApp…") : "Use a template to write"}
                            className="flex-1 px-3 py-2 border rounded-lg text-sm disabled:bg-slate-50"
                          />
                          <button
                            type="button"
                            title="Record a voice note"
                            disabled={!canType}
                            onClick={startRecording}
                            className="px-2.5 py-2 rounded-lg border text-sm disabled:opacity-40"
                          >
                            🎤
                          </button>
                          <button
                            type="button"
                            title="Send an approved template"
                            disabled={header.opted_out}
                            onClick={() => setTemplateOpen(true)}
                            className="px-2.5 py-2 rounded-lg border text-xs disabled:opacity-40"
                          >
                            Template
                          </button>
                          <button
                            type="submit"
                            disabled={!canType || busy}
                            className="px-4 py-2 rounded-lg bg-zinc-900 text-white text-sm font-semibold disabled:opacity-40"
                          >
                            Send
                          </button>
                        </>
                      )}
                    </form>
                  </>
                ) : (
                  <div className="flex-1 flex items-center justify-center text-sm text-slate-400">
                    {selectedKey ? "Loading…" : "Select a conversation"}
                  </div>
                )}
              </div>

              {/* Customer details and notes */}
              {panelOpen && selectedKey ? (
                <div className="bg-white border border-slate-200 rounded-xl overflow-y-auto p-4 space-y-4 text-sm">
                  <div>
                    <h3 className="font-semibold text-slate-900 mb-2">Customer</h3>
                    {profile ? (
                      <dl className="space-y-1">
                        {PROFILE_FIELDS.map(([k, label]) =>
                          profile.profile[k] ? (
                            <div key={k} className="flex justify-between gap-2">
                              <dt className="text-slate-500">{label}</dt>
                              <dd className="text-right">{String(profile.profile[k])}</dd>
                            </div>
                          ) : null,
                        )}
                        <div className="flex justify-between gap-2">
                          <dt className="text-slate-500">Alerts consent</dt>
                          <dd>{profile.profile.consent ? "Yes" : "No"}</dd>
                        </div>
                        {(profile.profile.requirements || []).length ? (
                          <div className="pt-1">
                            <dt className="text-slate-500">Requirements</dt>
                            {(profile.profile.requirements || []).map((r) => (
                              <dd key={r} className="text-xs">• {r}</dd>
                            ))}
                          </div>
                        ) : null}
                        {profile.profile.ai_summary ? (
                          <div className="pt-1">
                            <dt className="text-slate-500">Bot summary</dt>
                            <dd className="text-xs">{String(profile.profile.ai_summary)}</dd>
                          </div>
                        ) : null}
                      </dl>
                    ) : (
                      <div className="text-xs text-slate-400">Loading…</div>
                    )}
                  </div>
                  <div>
                    <h3 className="font-semibold text-slate-900 mb-2">Internal notes</h3>
                    <p className="text-[11px] text-slate-400 mb-2">Staff only, never sent to the customer.</p>
                    <form onSubmit={saveNote} className="space-y-1.5 mb-3">
                      <textarea
                        value={noteText}
                        onChange={(e) => setNoteText(e.target.value)}
                        rows={2}
                        placeholder="Add a note…"
                        className="w-full px-2.5 py-1.5 border rounded-lg text-sm"
                      />
                      <button disabled={busy || !noteText.trim()} className="px-3 py-1 rounded-lg bg-zinc-900 text-white text-xs disabled:opacity-40">
                        Save note
                      </button>
                    </form>
                    <div className="space-y-2">
                      {(profile?.notes || []).map((n) =>
                        editing?.id === n.id ? (
                          <form key={n.id} onSubmit={saveEdit} className="space-y-1">
                            <textarea
                              value={editing.text}
                              onChange={(e) => setEditing({ id: n.id, text: e.target.value })}
                              rows={2}
                              className="w-full px-2.5 py-1.5 border rounded-lg text-sm"
                            />
                            <div className="flex gap-2 text-xs">
                              <button className="px-2 py-1 rounded bg-zinc-900 text-white">Save</button>
                              <button type="button" onClick={() => setEditing(null)} className="text-slate-500">Cancel</button>
                            </div>
                          </form>
                        ) : (
                          <div key={n.id} className="bg-amber-50 border border-amber-100 rounded-lg p-2">
                            <div className="whitespace-pre-wrap">{n.text}</div>
                            <div className="text-[10px] text-slate-500 mt-1 flex justify-between gap-2">
                              <span>
                                {n.author} · {n.created_at}
                                {n.updated_at ? " (edited)" : ""}
                              </span>
                              <span className="flex gap-2">
                                {n.can_edit ? (
                                  <button onClick={() => setEditing({ id: n.id, text: n.text })} className="hover:underline">edit</button>
                                ) : null}
                                {n.can_delete ? (
                                  <button onClick={() => deleteNote(n.id)} className="text-red-600 hover:underline">delete</button>
                                ) : null}
                              </span>
                            </div>
                          </div>
                        ),
                      )}
                      {profile && !profile.notes?.length ? <div className="text-xs text-slate-400">No notes yet.</div> : null}
                    </div>
                  </div>
                </div>
              ) : null}
            </div>

            {templateOpen && selectedKey ? (
              <TemplateModal convKey={selectedKey} onClose={() => setTemplateOpen(false)} onSent={refreshOpen} />
            ) : null}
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
