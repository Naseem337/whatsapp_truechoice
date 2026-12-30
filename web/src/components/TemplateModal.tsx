"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api";

interface Template {
  name: string;
  language: string;
  category: string;
  header_type: string;
  header_text: string;
  body_text: string;
  footer_text: string;
  param_count: number;
}

/**
 * Pick an approved WhatsApp template and fill its {{1}}, {{2}}… values. This is the only way to write
 * to a customer whose last message is more than 24 hours old (Meta's rule).
 */
export default function TemplateModal({
  convKey,
  onClose,
  onSent,
}: {
  convKey: string;
  onClose: () => void;
  onSent: () => void;
}) {
  const [templates, setTemplates] = useState<Template[]>([]);
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [choice, setChoice] = useState("");
  const [params, setParams] = useState<string[]>([]);
  const [carId, setCarId] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  function load(refresh = false) {
    setLoading(true);
    apiFetch<{ templates: Template[]; available: boolean; reason: string }>(
      `/inbox/templates${refresh ? "?refresh=1" : ""}`,
    )
      .then((d) => {
        setTemplates(d.templates || []);
        setReason(d.available ? "" : d.reason);
      })
      .catch((e: unknown) => setReason(e instanceof Error ? e.message : "Could not load templates"))
      .finally(() => setLoading(false));
  }

  useEffect(() => load(), []);

  const selected = useMemo(
    () => templates.find((t) => `${t.name}|${t.language}` === choice) || null,
    [templates, choice],
  );

  useEffect(() => {
    setParams(Array.from({ length: selected?.param_count || 0 }, () => ""));
    setCarId("");
    setError("");
  }, [selected]);

  const preview = useMemo(() => {
    if (!selected) return "";
    return selected.body_text.replace(/\{\{(\d+)\}\}/g, (_, n) => params[Number(n) - 1] || `{{${n}}}`);
  }, [selected, params]);

  async function send(e: FormEvent) {
    e.preventDefault();
    if (!selected) return;
    setSending(true);
    setError("");
    try {
      await apiFetch(`/inbox/${convKey}/templates`, {
        method: "POST",
        body: JSON.stringify({
          template_name: selected.name,
          language: selected.language,
          body_params: params,
          car_id: selected.header_type === "IMAGE" ? carId.trim() || undefined : undefined,
          client_msg_id: `tpl-${Date.now()}`,
        }),
      });
      onSent();
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Could not send the template");
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" onClick={onClose}>
      <form
        onSubmit={send}
        onClick={(e) => e.stopPropagation()}
        className="bg-white rounded-xl w-full max-w-lg max-h-[90vh] overflow-y-auto p-5 space-y-3"
      >
        <div className="flex items-center justify-between">
          <h2 className="font-semibold text-slate-900">Send a WhatsApp template</h2>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-700">✕</button>
        </div>
        {loading ? <div className="text-sm text-slate-500">Loading approved templates…</div> : null}
        {reason ? <div className="text-sm text-red-600">{reason}</div> : null}
        {!loading && !reason && !templates.length ? (
          <div className="text-sm text-slate-500">No approved templates in the WhatsApp Business Account yet.</div>
        ) : null}
        {templates.length ? (
          <select
            value={choice}
            onChange={(e) => setChoice(e.target.value)}
            className="w-full px-3 py-2 border rounded-lg text-sm"
          >
            <option value="">Choose a template…</option>
            {templates.map((t) => (
              <option key={`${t.name}|${t.language}`} value={`${t.name}|${t.language}`}>
                {t.name} ({t.language}) · {t.category.toLowerCase()}
              </option>
            ))}
          </select>
        ) : null}
        {selected ? (
          <>
            {selected.header_type === "IMAGE" ? (
              <label className="block text-sm">
                <span className="text-slate-600">Stock car ID for the photo header</span>
                <input
                  value={carId}
                  onChange={(e) => setCarId(e.target.value)}
                  placeholder="e.g. TC-A72F0B"
                  required
                  className="mt-1 w-full px-3 py-2 border rounded-lg text-sm"
                />
              </label>
            ) : null}
            {params.map((v, i) => (
              <label key={i} className="block text-sm">
                <span className="text-slate-600">Value {`{{${i + 1}}}`}</span>
                <input
                  value={v}
                  onChange={(e) => setParams(params.map((p, j) => (j === i ? e.target.value : p)))}
                  required
                  className="mt-1 w-full px-3 py-2 border rounded-lg text-sm"
                />
              </label>
            ))}
            <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 text-sm whitespace-pre-wrap">
              {selected.header_text ? <div className="font-semibold mb-1">{selected.header_text}</div> : null}
              {preview}
              {selected.footer_text ? <div className="text-xs text-slate-500 mt-1">{selected.footer_text}</div> : null}
            </div>
          </>
        ) : null}
        {error ? <div className="text-sm text-red-600">{error}</div> : null}
        <div className="flex justify-between items-center pt-1">
          <button type="button" onClick={() => load(true)} className="text-xs text-slate-500 hover:underline">
            Refresh list from Meta
          </button>
          <button
            type="submit"
            disabled={!selected || sending}
            className="px-4 py-2 rounded-lg bg-zinc-900 text-white text-sm font-semibold disabled:opacity-40"
          >
            {sending ? "Sending…" : "Send template"}
          </button>
        </div>
      </form>
    </div>
  );
}
