"use client";

import { FormEvent, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface YardCar {
  car_id: string;
  branch: string;
  make: string;
  model: string;
  year: number;
  price: number;
  status: string;
}

interface LeadDetailRes {
  card: {
    key: string;
    name: string;
    phone_shown: string;
    temp: string;
    stage: string;
    reason: string;
    interest: string;
    showroom: string | null;
    assigned_to: string | null;
    assigned_name: string;
    call_attempts: number;
    retry_max_attempts: number;
    paused: boolean;
  };
  activity: { id: string; kind: string; by: string; text: string; created_at: string }[];
  yard_choices: YardCar[];
  assignees: { username: string; name: string; role: string }[];
  can_undo_sale: boolean;
}

export default function LeadDetailPage() {
  // Static build: the lead is picked by ?key= (no per-lead page address).
  const [key, setKey] = useState("");
  useEffect(() => {
    setKey(new URLSearchParams(window.location.search).get("key") || "");
  }, []);
  const [data, setData] = useState<LeadDetailRes | null>(null);
  const [msg, setMsg] = useState("");
  const [callOutcome, setCallOutcome] = useState("");
  const [stage, setStage] = useState("");
  const [comment, setComment] = useState("");
  const [carId, setCarId] = useState("");
  const [soldPrice, setSoldPrice] = useState("");
  const [otherReg, setOtherReg] = useState("");
  const [otherModel, setOtherModel] = useState("");
  const [undoReason, setUndoReason] = useState("");

  function load() {
    apiFetch<LeadDetailRes>(`/lead/${key}`).then((d) => {
      setData(d);
      setStage(d.card.stage);
    }).catch(() => {});
  }

  useEffect(() => {
    if (key) load();
  }, [key]);

  async function saveUpdate(e: FormEvent) {
    e.preventDefault();
    try {
      await apiFetch(`/lead/${key}/update`, {
        method: "POST",
        body: JSON.stringify({ stage, comment, call_outcome: callOutcome || null }),
      });
      setMsg("Saved.");
      setComment("");
      setCallOutcome("");
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Error");
    }
  }

  async function markSold(e: FormEvent) {
    e.preventDefault();
    try {
      const res = await apiFetch<{ message: string }>(`/lead/${key}/sell`, {
        method: "POST",
        body: JSON.stringify({
          car_id: carId,
          sold_price: Number(soldPrice),
          other_model: otherModel,
          other_reg: otherReg,
        }),
      });
      setMsg(res.message);
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Sale failed");
    }
  }

  async function undoSale(e: FormEvent) {
    e.preventDefault();
    try {
      await apiFetch(`/lead/${key}/undo-sale`, {
        method: "POST",
        body: JSON.stringify({ reason: undoReason }),
      });
      setMsg("Sale undone.");
      setUndoReason("");
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  /** Logs the call (counts attempts, schedules the "tried calling" message) and opens the phone dialer. */
  async function startCall() {
    try {
      const res = await apiFetch<{ tel: string }>(`/lead/${key}/call`, { method: "POST" });
      load();
      window.location.href = res.tel;
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  async function toggleBot() {
    if (!data) return;
    try {
      await apiFetch(`/lead/${key}/ai`, { method: "POST", body: JSON.stringify({ paused: !data.card.paused }) });
      setMsg(data.card.paused ? "The bot answers this customer again." : "Bot paused: staff handle this chat.");
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  return (
    <Shell title={data ? data.card.name : "Lead"}>
      {(me) => !data ? <div className="text-sm text-slate-500">Loading…</div> : (
        <div className="grid md:grid-cols-2 gap-6">
          <div className="space-y-4">
            {msg ? <div className="p-2.5 text-sm bg-slate-100 border border-slate-200 rounded-lg">{msg}</div> : null}
            <section className="bg-white border border-slate-200 rounded-xl p-4 space-y-2 text-sm">
              <div className="font-semibold text-base">{data.card.name} · {data.card.phone_shown}</div>
              <div>Stage: <b>{me.stage_labels[data.card.stage] || data.card.stage}</b> · Temp: <b>{data.card.temp}</b></div>
              <div>Looking for: {data.card.interest || data.card.reason || "—"}</div>
              {data.card.call_attempts ? <div>Call attempts: {data.card.call_attempts} of {data.card.retry_max_attempts}</div> : null}
              <div className="flex gap-2 pt-1 flex-wrap">
                <button onClick={startCall} className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold">📞 Call</button>
                <button onClick={toggleBot} className="px-3 py-1.5 rounded-lg border text-xs">
                  {data.card.paused ? "Resume bot" : "Pause bot"}
                </button>
              </div>
            </section>

            <section className="bg-white border border-slate-200 rounded-xl p-4">
              <h2 className="font-semibold text-sm mb-3">Activity History</h2>
              <div className="space-y-2 text-xs">
                {data.activity.map((a) => (
                  <div key={a.id} className="border-b border-slate-100 pb-2">
                    <div className="text-slate-800">{a.text}</div>
                    <div className="text-slate-400">{a.by} · {a.created_at.slice(0, 16).replace("T", " ")}</div>
                  </div>
                ))}
              </div>
            </section>
          </div>

          <div className="space-y-4">
            <form onSubmit={saveUpdate} className="bg-white border border-slate-200 rounded-xl p-4 space-y-3">
              <h2 className="font-semibold text-sm">After the call</h2>
              <select value={callOutcome} onChange={(e) => setCallOutcome(e.target.value)} className="w-full px-3 py-2 border rounded-lg text-sm">
                <option value="">Call outcome (optional)</option>
                <option value="connected">Connected</option>
                <option value="no_answer">No answer</option>
                <option value="busy">Busy</option>
                <option value="switched_off">Switched off</option>
              </select>
              <select value={stage} onChange={(e) => setStage(e.target.value)} className="w-full px-3 py-2 border rounded-lg text-sm">
                {me.stages.map((s) => <option key={s} value={s}>{me.stage_labels[s] || s}</option>)}
              </select>
              <textarea value={comment} onChange={(e) => setComment(e.target.value)} rows={2} placeholder="Notes…" className="w-full px-3 py-2 border rounded-lg text-sm" />
              <button type="submit" className="px-4 py-2 bg-zinc-900 text-white rounded-lg text-sm">Save</button>
            </form>

            {data.card.stage !== "sold" ? (
              <form onSubmit={markSold} className="bg-white border border-slate-200 rounded-xl p-4 space-y-3">
                <h2 className="font-semibold text-sm">Mark Sold</h2>
                <select value={carId} onChange={(e) => setCarId(e.target.value)} required className="w-full px-3 py-2 border rounded-lg text-sm">
                  <option value="">Select yard car…</option>
                  {data.yard_choices.map((yc) => (
                    <option key={yc.car_id} value={yc.car_id}>{yc.branch} · {yc.year} {yc.make} {yc.model} ({yc.car_id}, {yc.status})</option>
                  ))}
                  <option value="__other__">Other car (not in yard)</option>
                </select>
                {carId === "__other__" ? (
                  <div className="grid grid-cols-2 gap-2">
                    <input value={otherModel} onChange={(e) => setOtherModel(e.target.value)} placeholder="Model" className="px-3 py-2 border rounded-lg text-sm" />
                    <input value={otherReg} onChange={(e) => setOtherReg(e.target.value)} placeholder="Registration no.*" required className="px-3 py-2 border rounded-lg text-sm" />
                  </div>
                ) : null}
                <input type="number" value={soldPrice} onChange={(e) => setSoldPrice(e.target.value)} required placeholder="Final sale price (₹)" className="w-full px-3 py-2 border rounded-lg text-sm" />
                <button type="submit" className="px-4 py-2 bg-zinc-900 text-white rounded-lg text-sm">Confirm Sold</button>
              </form>
            ) : data.can_undo_sale ? (
              <form onSubmit={undoSale} className="bg-white border border-slate-200 rounded-xl p-4 space-y-3">
                <h2 className="font-semibold text-sm">Undo Sale</h2>
                <input value={undoReason} onChange={(e) => setUndoReason(e.target.value)} required placeholder="Reason…" className="w-full px-3 py-2 border rounded-lg text-sm" />
                <button type="submit" className="px-4 py-2 border border-slate-300 rounded-lg text-sm">Undo sale</button>
              </form>
            ) : null}
          </div>
        </div>
      )}
    </Shell>
  );
}
