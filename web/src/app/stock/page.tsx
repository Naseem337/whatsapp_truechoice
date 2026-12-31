"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch, downloadExport, MeResponse } from "@/lib/api";

interface StockRes {
  cars: { id: string; title: string; price: number; km: number; fuel: string; location: string; status: string; reg_no?: string }[];
  yard_rows: {
    car: { car_id: string; branch: string; year: number; make: string; model: string; variant?: string; price: number; status: string; reg_no?: string; km_driven?: number; fuel?: string };
    waiting_count: number;
  }[];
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
    reg_no?: string;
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
              <th className="p-3">Number</th>
              <th className="p-3">Specs</th>
              <th className="p-3">Price</th>
              <th className="p-3">Branch</th>
              <th className="p-3">Status</th>
              <th className="p-3">Active Opps</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {!data ? (
              <tr><td colSpan={7} className="p-6 text-center text-slate-500">Loading inventory…</td></tr>
            ) : data.items.length === 0 ? (
              <tr><td colSpan={7} className="p-6 text-center text-slate-500">No branch vehicles match these filters.</td></tr>
            ) : (
              data.items.map((c) => (
                <tr key={c.vehicle_id}>
                  <td className="p-3">
                    <div className="font-medium text-slate-900">{c.title} {c.variant}</div>
                    <div className="text-xs text-slate-500">{c.vehicle_id}{c.registration ? ` · ${c.registration}` : ""}</div>
                  </td>
                  <td className="p-3 font-mono text-xs whitespace-nowrap">{c.reg_no || "—"}</td>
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

const EMPTY_YARD = {
  reg_no: "", branch: "", make: "", model: "", variant: "", year: "2022", price: "",
  km_driven: "", fuel: "petrol", transmission: "", body_type: "", owners: "1", color: "",
};

export default function StockPage() {
  const [showroom, setShowroom] = useState("");
  const [q, setQ] = useState("");
  const [data, setData] = useState<StockRes | null>(null);
  const [form, setForm] = useState({ ...EMPTY_YARD });
  const [msg, setMsg] = useState("");
  const [edits, setEdits] = useState<Record<string, { price: string; status: string }>>({});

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
      const res = await apiFetch<{ matched: number; car: { car_id: string } }>("/stock/add", {
        method: "POST",
        body: JSON.stringify({
          ...form,
          year: Number(form.year),
          price: Number(form.price),
          km_driven: Number(form.km_driven || 0),
          owners: Number(form.owners || 1),
        }),
      });
      setForm({ ...EMPTY_YARD, branch: form.branch });
      setMsg(`Yard car ${res.car.car_id} added.${res.matched ? ` ${res.matched} waiting customer(s) will be told.` : ""}`);
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  async function saveYard(carId: string, current: { price: number; status: string }) {
    const ed = edits[carId] || { price: String(current.price), status: current.status };
    try {
      const res = await apiFetch<{ status: string; matched: number }>(`/stock/${carId}/update`, {
        method: "POST",
        body: JSON.stringify({ price: Number(ed.price) || null, status: ed.status }),
      });
      setMsg(`Saved ${carId}: ${res.status}.`);
      setEdits((cur) => {
        const next = { ...cur };
        delete next[carId];
        return next;
      });
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  async function removeYard(carId: string) {
    if (!window.confirm(`Remove ${carId} from the yard list?`)) return;
    try {
      await apiFetch(`/stock/${carId}/delete`, { method: "POST" });
      setMsg(`Removed ${carId} from the yard list.`);
      load();
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
    }
  }

  const set = (k: keyof typeof EMPTY_YARD) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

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
              <form onSubmit={addCar} className="bg-white p-3 rounded-xl border border-slate-200 space-y-2">
                <div className="text-sm font-semibold text-slate-800">Add a car that reached the yard (not in the app yet)</div>
                <div className="flex gap-2 flex-wrap">
                  <input value={form.reg_no} onChange={set("reg_no")} placeholder="Number plate (KL 14 A 3211)" required className="px-2 py-1.5 border rounded text-sm w-48" />
                  <select value={form.branch} onChange={set("branch")} required className="px-2 py-1.5 border rounded text-sm">
                    <option value="">Branch…</option>
                    {data.all_rooms.map((b) => <option key={b} value={b}>{b}</option>)}
                  </select>
                  <input value={form.make} onChange={set("make")} placeholder="Make" required className="px-2 py-1.5 border rounded text-sm w-28" />
                  <input value={form.model} onChange={set("model")} placeholder="Model" required className="px-2 py-1.5 border rounded text-sm w-28" />
                  <input value={form.variant} onChange={set("variant")} placeholder="Variant" className="px-2 py-1.5 border rounded text-sm w-24" />
                  <input value={form.year} onChange={set("year")} type="number" placeholder="Year" required className="px-2 py-1.5 border rounded text-sm w-20" />
                  <input value={form.price} onChange={set("price")} type="number" placeholder="Price ₹" required className="px-2 py-1.5 border rounded text-sm w-28" />
                  <input value={form.km_driven} onChange={set("km_driven")} type="number" placeholder="KM" className="px-2 py-1.5 border rounded text-sm w-24" />
                  <select value={form.fuel} onChange={set("fuel")} className="px-2 py-1.5 border rounded text-sm">
                    {["petrol", "diesel", "cng", "electric", "hybrid"].map((f) => <option key={f} value={f}>{f}</option>)}
                  </select>
                  <select value={form.transmission} onChange={set("transmission")} className="px-2 py-1.5 border rounded text-sm">
                    <option value="">Gearbox…</option>
                    <option value="manual">manual</option>
                    <option value="automatic">automatic</option>
                  </select>
                  <select value={form.body_type} onChange={set("body_type")} className="px-2 py-1.5 border rounded text-sm">
                    <option value="">Body…</option>
                    {["hatchback", "sedan", "suv", "muv", "pickup"].map((b) => <option key={b} value={b}>{b}</option>)}
                  </select>
                  <input value={form.owners} onChange={set("owners")} type="number" min={1} placeholder="Owner #" className="px-2 py-1.5 border rounded text-sm w-20" />
                  <input value={form.color} onChange={set("color")} placeholder="Colour" className="px-2 py-1.5 border rounded text-sm w-24" />
                  <button type="submit" className="px-3 py-1.5 bg-zinc-900 text-white rounded text-sm">Add yard car</button>
                </div>
                <p className="text-[11px] text-slate-400">The plate is shown to staff only. When the same plate appears in the app, the yard entry is removed automatically.</p>
              </form>
            ) : null}

            {(data?.yard_rows || []).length ? (
              <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
                <div className="px-3 pt-3 text-sm font-semibold text-slate-800">Yard cars</div>
                <table className="w-full text-sm text-left">
                  <thead className="text-xs text-slate-600 uppercase border-b">
                    <tr><th className="p-3">Car</th><th className="p-3">Plate</th><th className="p-3">Branch</th><th className="p-3">Waiting</th><th className="p-3">Price ₹</th><th className="p-3">Status</th><th className="p-3"></th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {(data?.yard_rows || []).map(({ car, waiting_count }) => {
                      const ed = edits[car.car_id] || { price: String(car.price), status: car.status };
                      const dirty = ed.price !== String(car.price) || ed.status !== car.status;
                      return (
                        <tr key={car.car_id}>
                          <td className="p-3 font-medium">{car.year} {car.make} {car.model} {car.variant || ""} <span className="text-xs text-slate-400">({car.car_id})</span></td>
                          <td className="p-3 text-xs">{car.reg_no || "—"}</td>
                          <td className="p-3">{car.branch}</td>
                          <td className="p-3">{waiting_count || "—"}</td>
                          <td className="p-3">
                            {data?.can_manage_stock ? (
                              <input value={ed.price} type="number" onChange={(e) => setEdits({ ...edits, [car.car_id]: { ...ed, price: e.target.value } })} className="px-2 py-1 border rounded text-sm w-28" />
                            ) : `₹${car.price.toLocaleString()}`}
                          </td>
                          <td className="p-3">
                            {data?.can_manage_stock ? (
                              <select value={ed.status} onChange={(e) => setEdits({ ...edits, [car.car_id]: { ...ed, status: e.target.value } })} className="px-2 py-1 border rounded text-sm">
                                {["available", "reserved", "sold"].map((st) => <option key={st} value={st}>{st}</option>)}
                              </select>
                            ) : car.status}
                          </td>
                          <td className="p-3 whitespace-nowrap">
                            {data?.can_manage_stock ? (
                              <>
                                <button disabled={!dirty} onClick={() => saveYard(car.car_id, car)} className="px-2.5 py-1 rounded bg-zinc-900 text-white text-xs disabled:opacity-30">Save</button>
                                <button onClick={() => removeYard(car.car_id)} className="ml-2 text-xs text-red-600 hover:underline">Remove</button>
                              </>
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : null}

            <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                  <tr><th className="p-3">Car</th><th className="p-3">Number</th><th className="p-3">Price</th><th className="p-3">Fuel</th><th className="p-3">Showroom</th></tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(data?.cars || []).map((c) => (
                    <tr key={c.id}>
                      <td className="p-3 font-medium">{c.title} <span className="text-xs text-slate-400">({c.id})</span></td>
                      <td className="p-3 font-mono text-xs whitespace-nowrap">{c.reg_no || "—"}</td>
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
