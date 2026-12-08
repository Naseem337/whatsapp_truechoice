"use client";

import { FormEvent, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport } from "@/lib/api";

interface StockRes {
  cars: { id: string; title: string; price: number; km: number; fuel: string; location: string; status: string }[];
  yard_rows: { car: { car_id: string; branch: string; year: number; make: string; model: string; price: number; status: string }; waiting_count: number }[];
  can_manage_stock: boolean;
  all_rooms: string[];
  rooms: string[];
  total: number;
}

export default function StockPage() {
  const [showroom, setShowroom] = useState("");
  const [q, setQ] = useState("");
  const [data, setData] = useState<StockRes | null>(null);
  const [make, setMake] = useState("");
  const [model, setModel] = useState("");
  const [year, setYear] = useState("2022");
  const [price, setPrice] = useState("");
  const [branch, setBranch] = useState("");
  const [msg, setMsg] = useState("");

  function load() {
    apiFetch<StockRes>(`/stock?showroom=${encodeURIComponent(showroom)}&q=${encodeURIComponent(q)}`)
      .then(setData)
      .catch(() => {});
  }

  useEffect(() => {
    load();
  }, [showroom, q]);

  async function addCar(e: FormEvent) {
    e.preventDefault();
    try {
      await apiFetch("/stock/add", {
        method: "POST",
        body: JSON.stringify({ branch, make, model, year: Number(year), price: Number(price) }),
      });
      setMake(""); setModel(""); setPrice("");
      setMsg("Yard car added.");
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  const expQs = `showroom=${encodeURIComponent(showroom)}&q=${encodeURIComponent(q)}`;

  return (
    <Shell
      title={`Stock (${data?.total ?? 0})`}
      actions={
        <>
          <button onClick={() => downloadExport(`/stock/export?format=csv&${expQs}`, "stock.csv")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">CSV</button>
          <button onClick={() => downloadExport(`/stock/export?format=xlsx&${expQs}`, "stock.xlsx")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">Excel</button>
        </>
      }
    >
      {() => (
        <div className="space-y-4">
          {msg ? <div className="p-2.5 text-sm bg-slate-100 rounded-lg">{msg}</div> : null}
          <div className="flex gap-2 bg-white p-3 rounded-xl border border-slate-200 flex-wrap">
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search cars…" className="px-3 py-1.5 border rounded-lg text-sm flex-1" />
            <select value={showroom} onChange={(e) => setShowroom(e.target.value)} className="px-3 py-1.5 border rounded-lg text-sm">
              <option value="">All showrooms</option>
              {(data?.rooms || []).map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>

          {data?.can_manage_stock ? (
            <form onSubmit={addCar} className="bg-white p-3 rounded-xl border border-slate-200 flex gap-2 flex-wrap">
              <select value={branch} onChange={(e) => setBranch(e.target.value)} required className="px-2 py-1.5 border rounded text-sm">
                <option value="">Branch…</option>
                {data.all_rooms.map((b) => <option key={b} value={b}>{b}</option>)}
              </select>
              <input value={make} onChange={(e) => setMake(e.target.value)} placeholder="Make" required className="px-2 py-1.5 border rounded text-sm" />
              <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="Model" required className="px-2 py-1.5 border rounded text-sm" />
              <input value={year} onChange={(e) => setYear(e.target.value)} type="number" placeholder="Year" required className="px-2 py-1.5 border rounded text-sm w-24" />
              <input value={price} onChange={(e) => setPrice(e.target.value)} type="number" placeholder="Price ₹" required className="px-2 py-1.5 border rounded text-sm w-32" />
              <button type="submit" className="px-3 py-1.5 bg-zinc-900 text-white rounded text-sm">Add yard car</button>
            </form>
          ) : null}

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr><th className="p-3">Car</th><th className="p-3">Price</th><th className="p-3">Fuel</th><th className="p-3">Showroom</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.cars || []).map((c) => (
                  <tr key={c.id}>
                    <td className="p-3 font-medium">{c.title} <span className="text-xs text-slate-400">({c.id})</span></td>
                    <td className="p-3">₹{c.price.toLocaleString()}</td>
                    <td className="p-3">{c.fuel}</td>
                    <td className="p-3">{c.location || "—"}</td>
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
