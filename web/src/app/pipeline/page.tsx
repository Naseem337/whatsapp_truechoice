"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, leadHref } from "@/lib/api";

interface PipeCard {
  key: string;
  name: string;
  temp: string;
  stage: string;
  interest: string;
  reason: string;
  assigned_name: string;
  forwarded_by_name?: string;
  showroom: string | null;
  days_in_stage: number;
  stale: boolean;
}

interface PipeRes {
  columns: { key: string; label: string }[];
  cols: Record<string, PipeCard[]>;
  rooms: string[];
}

export default function PipelinePage() {
  const router = useRouter();
  const [showroom, setShowroom] = useState("");
  const [data, setData] = useState<PipeRes | null>(null);
  const [msg, setMsg] = useState("");

  function load(room = showroom) {
    apiFetch<PipeRes>(`/pipeline?showroom=${encodeURIComponent(room)}`).then(setData).catch(() => {});
  }

  useEffect(() => {
    load(showroom);
  }, [showroom]);

  async function moveCard(key: string, stage: string) {
    if (!stage) return;
    if (stage === "sold") {
      router.push(leadHref(key, "stage=sold"));
      return;
    }
    let reason = "";
    if (stage === "lost") {
      reason = window.prompt("Why was this lead lost?") || "";
      if (!reason.trim()) return;
    }
    try {
      await apiFetch(`/lead/${key}/stage`, {
        method: "POST",
        body: JSON.stringify({ stage, reason }),
      });
      setMsg("Stage updated.");
      load();
    } catch (e: unknown) {
      setMsg(e instanceof Error ? e.message : "Could not move lead");
    }
  }

  async function carFound(key: string, stage: string) {
    try {
      await apiFetch(`/lead/${key}/car-found`, {
        method: "POST",
        body: JSON.stringify({ stage }),
      });
      setMsg("Requirement closed and lead moved.");
      load();
    } catch (e: unknown) {
      setMsg(e instanceof Error ? e.message : "Failed");
    }
  }

  return (
    <Shell
      title="Pipeline"
      actions={
        <>
          <button onClick={() => downloadExport(`/pipeline/export?format=csv&showroom=${encodeURIComponent(showroom)}`, "pipeline.csv")} className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 bg-white">CSV</button>
          <button onClick={() => downloadExport(`/pipeline/export?format=xlsx&showroom=${encodeURIComponent(showroom)}`, "pipeline.xlsx")} className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 bg-white">Excel</button>
          <Link href="/leads" className="px-3 py-1.5 text-xs rounded-lg border border-slate-300 bg-white">List</Link>
        </>
      }
    >
      {(me) => (
        <div className="space-y-4">
          {msg ? <div className="p-2.5 text-sm bg-slate-100 border border-slate-200 rounded-lg">{msg}</div> : null}
          {(me.user.is_admin || me.user.role === "sales_manager") ? (
            <select value={showroom} onChange={(e) => setShowroom(e.target.value)} className="px-3 py-1.5 border border-slate-300 rounded-lg text-sm bg-white">
              <option value="">All branches</option>
              {(data?.rooms || []).map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          ) : null}
          <div className="flex gap-3 overflow-x-auto pb-4">
            {(data?.columns || []).map((col) => (
              <section
                key={col.key}
                onDragOver={(e) => e.preventDefault()}
                onDrop={(e) => {
                  const key = e.dataTransfer.getData("text/plain");
                  if (key) moveCard(key, col.key);
                }}
                className="w-64 shrink-0 bg-slate-100 rounded-xl border border-slate-200 flex flex-col"
              >
                <div className="p-3 border-b border-slate-200 flex justify-between items-center bg-white rounded-t-xl">
                  <h2 className="text-sm font-semibold">{col.label}</h2>
                  <span className="text-xs px-2 py-0.5 bg-slate-100 rounded-full">{(data?.cols?.[col.key] || []).length}</span>
                </div>
                <div className="p-2.5 space-y-2.5">
                  {(data?.cols?.[col.key] || []).map((c) => {
                    const lockedStock = c.stage === "waiting_for_stock";
                    return (
                      <article
                        key={c.key}
                        draggable={!lockedStock}
                        onDragStart={(e) => e.dataTransfer.setData("text/plain", c.key)}
                        className={`p-3 rounded-lg border text-sm space-y-1.5 ${c.stale ? "bg-red-50 border-red-300" : "bg-white border-slate-200"}`}
                      >
                        <div className="flex justify-between items-center gap-1">
                          <Link href={leadHref(c.key)} className="font-semibold hover:underline">{c.name}</Link>
                          <span className="text-xs px-1.5 py-0.5 rounded bg-slate-100">{c.temp}</span>
                        </div>
                        {(c.stage === "waiting_for_stock" || c.stage === "nurture") ? (
                          <div className="text-xs px-2 py-0.5 rounded bg-blue-50 text-blue-700 inline-block">
                            {c.stage === "waiting_for_stock" ? "Waiting for Stock" : "Nurture"}
                          </div>
                        ) : null}
                        <div className="text-xs text-slate-700">{c.interest || c.reason || "New enquiry"}</div>
                        <div className="text-xs text-slate-500 flex justify-between">
                          <span>
                            {me.user.role === "sales_executive" || me.user.role === "salesman"
                              ? `Assigned by ${c.forwarded_by_name || "Marketing Manager"}`
                              : c.assigned_name || "Unassigned"}
                            {c.showroom ? ` · ${c.showroom}` : ""}
                          </span>
                          <span>{c.days_in_stage}d{c.stale ? " (stale)" : ""}</span>
                        </div>
                        {lockedStock ? (
                          <button
                            onClick={() => carFound(c.key, "test_drive")}
                            className="w-full mt-1 py-1 text-xs rounded bg-zinc-900 text-white"
                          >
                            Car found → continue
                          </button>
                        ) : (
                          <select
                            defaultValue=""
                            onChange={(e) => { moveCard(c.key, e.target.value); e.target.value = ""; }}
                            className="w-full mt-1 px-2 py-1 text-xs border border-slate-300 rounded bg-white"
                          >
                            <option value="">Move to…</option>
                            {(data?.columns || []).filter((x) => x.key !== col.key).map((x) => (
                              <option key={x.key} value={x.key}>{x.label}</option>
                            ))}
                          </select>
                        )}
                      </article>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>
        </div>
      )}
    </Shell>
  );
}
