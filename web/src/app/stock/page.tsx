"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, MeResponse } from "@/lib/api";

interface StockRes {
  cars: { id: string; title: string; price: number; km: number; fuel: string; location: string; status: string }[];
  yard_rows: { car: { car_id: string; branch: string; year: number; make: string; model: string; price: number; status: string }; waiting_count: number }[];
  can_manage_stock: boolean;
  all_rooms: string[];
  rooms: string[];
  total: number;
}

interface BranchInvRes {
  branch_id: string;
  branch_name: string;
  items: {
    vehicle_id: string;
    source: string;
    make: string;
    model: string;
    variant: string;
    title: string;
    registration: string;
    year: number;
    fuel: string;
    transmission: string;
    price: number;
    branch_name: string;
    status: string;
    related_opportunities_count: number;
  }[];
  total: number;
  available_total: number;
  reserved_total: number;
  sold_total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

function BranchInventoryBody() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<BranchInvRes | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    const qs = new URLSearchParams({ q, status, page: String(page), page_size: "25" });
    apiFetch<BranchInvRes>(`/branch/inventory?${qs}`)
      .then((res) => {
        setData(res);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load branch inventory"));
  }, [q, status, page]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="space-y-4">
      {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div> : null}
      {data ? (
        <div className="grid grid-cols-3 gap-3">
          <div className="bg-white border border-slate-200 rounded-xl p-3">
            <div className="text-xs text-slate-500">Available</div>
            <div className="text-xl font-bold text-emerald-700">{data.available_total}</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-3">
            <div className="text-xs text-slate-500">Reserved</div>
            <div className="text-xl font-bold text-amber-700">{data.reserved_total}</div>
          </div>
          <div className="bg-white border border-slate-200 rounded-xl p-3">
            <div className="text-xs text-slate-500">Sold</div>
            <div className="text-xl font-bold text-slate-700">{data.sold_total}</div>
          </div>
        </div>
      ) : null}

      <div className="flex gap-2 bg-white p-3 rounded-xl border border-slate-200 flex-wrap">
        <input
          value={q}
          onChange={(e) => { setQ(e.target.value); setPage(1); }}
          placeholder="Search make, model, variant, ID, reg…"
          className="px-3 py-1.5 border rounded-lg text-sm flex-1"
        />
        <select
          aria-label="Status filter"
          value={status}
          onChange={(e) => { setStatus(e.target.value); setPage(1); }}
          className="px-3 py-1.5 border rounded-lg text-sm"
        >
          <option value="">All Statuses</option>
          <option value="available">Available</option>
          <option value="reserved">Reserved</option>
          <option value="sold">Sold</option>
        </select>
      </div>

      <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
        <table className="w-full text-sm text-left">
          <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
            <tr>
              <th className="p-3">Vehicle</th>
              <th className="p-3">Specs</th>
              <th className="p-3">Price</th>
              <th className="p-3">Branch</th>
              <th className="p-3">Status</th>
              <th className="p-3">Active Opps</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {!data ? (
              <tr><td colSpan={6} className="p-6 text-center text-slate-500">Loading inventory…</td></tr>
            ) : data.items.length === 0 ? (
              <tr><td colSpan={6} className="p-6 text-center text-slate-500">No branch vehicles match these filters.</td></tr>
            ) : (
              data.items.map((c) => (
                <tr key={c.vehicle_id}>
                  <td className="p-3">
                    <div className="font-medium text-slate-900">{c.title} {c.variant}</div>
                    <div className="text-xs text-slate-500">{c.vehicle_id}{c.registration ? ` · ${c.registration}` : ""}</div>
                  </td>
                  <td className="p-3 text-xs text-slate-600">{c.year} · {c.fuel} {c.transmission ? `· ${c.transmission}` : ""}</td>
                  <td className="p-3 font-medium">₹{c.price.toLocaleString()}</td>
                  <td className="p-3">{c.branch_name}</td>
                  <td className="p-3">
                    <span className={`px-2 py-0.5 rounded-full text-xs uppercase font-medium ${
                      c.status === "available" ? "bg-emerald-50 text-emerald-700"
                      : c.status === "reserved" ? "bg-amber-50 text-amber-700"
                      : "bg-slate-100 text-slate-700"
                    }`}>
                      {c.status}
                    </span>
                  </td>
                  <td className="p-3 font-semibold">{c.related_opportunities_count}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {data && data.total_pages > 1 ? (
        <div className="flex items-center justify-between text-xs text-slate-600">
          <span>Page {data.page} of {data.total_pages} ({data.total} vehicles)</span>
          <div className="space-x-2">
            <button disabled={data.page <= 1} onClick={() => setPage((p) => p - 1)} className="px-2.5 py-1 border rounded disabled:opacity-40">Prev</button>
            <button disabled={data.page >= data.total_pages} onClick={() => setPage((p) => p + 1)} className="px-2.5 py-1 border rounded disabled:opacity-40">Next</button>
          </div>
        </div>
      ) : null}
    </div>
  );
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
      title="Inventory"
      actions={
        <>
          <button onClick={() => downloadExport(`/stock/export?format=csv&${expQs}`, "stock.csv")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">CSV</button>
          <button onClick={() => downloadExport(`/stock/export?format=xlsx&${expQs}`, "stock.xlsx")} className="px-3 py-1.5 text-xs rounded-lg border bg-white">Excel</button>
        </>
      }
    >
      {(me: MeResponse) =>
        me.user.role === "branch_manager" || me.user.role === "sales_manager" ? (
          <BranchInventoryBody />
        ) : (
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
        )
      }
    </Shell>
  );
}
