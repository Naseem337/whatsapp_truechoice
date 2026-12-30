"use client";

import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface SalesNumbers {
  default: string;
  showrooms: Record<string, string>;
  showroom_names: string[];
  demo_number: string;
}

export default function SettingsPage() {
  const [data, setData] = useState<SalesNumbers | null>(null);
  const [defaultNumber, setDefaultNumber] = useState("");
  const [showrooms, setShowrooms] = useState<Record<string, string>>({});
  const [statusMsg, setStatusMsg] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    apiFetch<SalesNumbers>("/settings/sales-numbers")
      .then((d) => {
        setData(d);
        setDefaultNumber(d.default || "");
        setShowrooms(d.showrooms || {});
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load settings"));
  }, []);

  async function save() {
    setSaving(true);
    setStatusMsg("");
    setError("");
    try {
      const saved = await apiFetch<{ default: string; showrooms: Record<string, string> }>("/settings/sales-numbers", {
        method: "PUT",
        body: JSON.stringify({ default: defaultNumber, showrooms }),
      });
      setDefaultNumber(saved.default || "");
      setShowrooms(saved.showrooms || {});
      setData((d) => (d ? { ...d, default: saved.default, showrooms: saved.showrooms } : d));
      setStatusMsg("Saved. The bot uses these numbers from its next reply.");
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to save");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Shell title="Settings">
      {() => (
      <div className="max-w-2xl space-y-4">
        {statusMsg ? <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg text-sm">{statusMsg}</div> : null}
        {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-lg text-sm">{error}</div> : null}

        <div className="bg-white border border-slate-200 rounded-xl p-4 space-y-4">
          <div>
            <h2 className="font-semibold text-slate-900">Sales team numbers</h2>
            <p className="text-sm text-slate-500">
              The number the WhatsApp bot shares when a customer asks for one or says yes to getting it.
            </p>
            {data && !data.default ? (
              <p className="mt-2 text-sm text-amber-700">
                No number saved yet: the bot is sharing the demo number {data.demo_number}.
              </p>
            ) : null}
          </div>

          <label className="block">
            <span className="text-sm font-medium text-slate-700">Default number (all showrooms)</span>
            <input
              value={defaultNumber}
              onChange={(e) => setDefaultNumber(e.target.value)}
              placeholder={data?.demo_number || "+91 98470 12345"}
              inputMode="tel"
              className="mt-1 w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
            />
          </label>

          {data && data.showroom_names.length > 0 ? (
            <div className="space-y-2">
              <span className="text-sm font-medium text-slate-700">Per showroom (optional, overrides the default)</span>
              {data.showroom_names.map((name) => (
                <label key={name} className="flex items-center gap-3">
                  <span className="w-40 text-sm text-slate-600">{name}</span>
                  <input
                    value={showrooms[name] || ""}
                    onChange={(e) => setShowrooms((s) => ({ ...s, [name]: e.target.value }))}
                    placeholder="Use the default"
                    inputMode="tel"
                    className="flex-1 px-3 py-2 border border-slate-300 rounded-lg text-sm"
                  />
                </label>
              ))}
            </div>
          ) : null}

          <button
            onClick={save}
            disabled={saving || !data}
            className="px-4 py-2 bg-zinc-900 text-white rounded-lg text-sm disabled:opacity-50"
          >
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
      )}
    </Shell>
  );
}
