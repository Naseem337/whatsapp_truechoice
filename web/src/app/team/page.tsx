"use client";

import { FormEvent, Fragment, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface TeamUser {
  username: string;
  name: string;
  role: string;
  role_label: string;
  showroom: string | null;
  active: boolean;
  phone: string | null;
  department: string;
  reports_to: string | null;
  assigned_branches: string[];
  allowed_sections: string[];
  capabilities: string[];
}

interface TeamRes {
  rows: { user: TeamUser; called_today: number; last_at: string | null }[];
  branches: string[];
  removed_roles?: string[];
}

interface OptionsRes {
  sections: [string, string][];
  capabilities: [string, string][];
  roles: [string, string, string][];
  branches: string[];
  staff: { username: string; name: string }[];
}

type Access = {
  role_label: string;
  department: string;
  reports_to: string;
  showroom: string;
  phone: string;
  assigned_branches: string[];
  allowed_sections: string[];
  capabilities: string[];
};

function toggle(list: string[], v: string): string[] {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

export default function TeamPage() {
  const [data, setData] = useState<TeamRes | null>(null);
  const [opts, setOpts] = useState<OptionsRes | null>(null);
  const [add, setAdd] = useState({ username: "", name: "", pin: "", role: "sales_executive", showroom: "", phone: "" });
  const [msg, setMsg] = useState("");
  const [open, setOpen] = useState<string | null>(null); // username whose access editor is open
  const [access, setAccess] = useState<Access | null>(null);
  const [roleEdit, setRoleEdit] = useState<Record<string, { role: string; showroom: string }>>({});

  function load() {
    apiFetch<TeamRes>("/team").then(setData).catch((e: unknown) => setMsg(e instanceof Error ? e.message : "Failed"));
  }

  useEffect(() => {
    load();
    apiFetch<OptionsRes>("/team/options").then(setOpts).catch(() => {});
  }, []);

  async function call(path: string, body: unknown, ok: string) {
    try {
      await apiFetch(path, { method: "POST", body: JSON.stringify(body ?? {}) });
      setMsg(ok);
      load();
      return true;
    } catch (err: unknown) {
      setMsg(err instanceof Error ? err.message : "Failed");
      return false;
    }
  }

  async function addStaff(e: FormEvent) {
    e.preventDefault();
    if (await call("/team/add", add, `${add.name} added.`)) {
      setAdd({ ...add, username: "", name: "", pin: "", phone: "" });
    }
  }

  function openAccess(u: TeamUser) {
    if (open === u.username) {
      setOpen(null);
      return;
    }
    setOpen(u.username);
    setAccess({
      role_label: u.role_label || "",
      department: u.department || "",
      reports_to: u.reports_to || "",
      showroom: u.showroom || "",
      phone: u.phone || "",
      assigned_branches: [...(u.assigned_branches || [])],
      allowed_sections: [...(u.allowed_sections || [])],
      capabilities: [...(u.capabilities || [])],
    });
  }

  function resetPin(u: TeamUser) {
    const pin = window.prompt(`New PIN for ${u.name} (at least 4 characters):`);
    if (pin) call(`/team/${u.username}/pin`, { pin }, `PIN changed for ${u.name}.`);
  }

  const roleLabel = (key: string) => opts?.roles.find((r) => r[0] === key)?.[1] || key;
  const roles = (opts?.roles || []).filter((r) => r[0] !== "boss" && r[0] !== "admin");
  const branches = opts?.branches || data?.branches || [];

  return (
    <Shell title="Team">
      {() => (
        <div className="space-y-4">
          {msg ? <div className="p-2.5 text-sm bg-slate-100 rounded-lg">{msg}</div> : null}
          <form onSubmit={addStaff} className="bg-white p-4 rounded-xl border border-slate-200 flex gap-2 flex-wrap">
            <input value={add.username} onChange={(e) => setAdd({ ...add, username: e.target.value })} placeholder="Username" required className="px-2 py-1.5 border rounded text-sm" />
            <input value={add.name} onChange={(e) => setAdd({ ...add, name: e.target.value })} placeholder="Full name" required className="px-2 py-1.5 border rounded text-sm" />
            <input value={add.pin} onChange={(e) => setAdd({ ...add, pin: e.target.value })} placeholder="PIN (4+ characters)" required className="px-2 py-1.5 border rounded text-sm w-36" />
            <input value={add.phone} onChange={(e) => setAdd({ ...add, phone: e.target.value })} placeholder="Phone (optional)" className="px-2 py-1.5 border rounded text-sm w-36" />
            <select value={add.role} onChange={(e) => setAdd({ ...add, role: e.target.value })} className="px-2 py-1.5 border rounded text-sm">
              {roles.map((r) => <option key={r[0]} value={r[0]}>{r[1]}</option>)}
            </select>
            <select value={add.showroom} onChange={(e) => setAdd({ ...add, showroom: e.target.value })} className="px-2 py-1.5 border rounded text-sm">
              <option value="">All branches</option>
              {branches.map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
            <button type="submit" className="px-3 py-1.5 bg-zinc-900 text-white rounded text-sm">Add member</button>
          </form>

          <div className="bg-white border border-slate-200 rounded-xl overflow-x-auto">
            <table className="w-full text-sm text-left">
              <thead className="bg-slate-50 border-b text-xs text-slate-600 uppercase">
                <tr><th className="p-3">Staff</th><th className="p-3">Role &amp; branch</th><th className="p-3">Calls today</th><th className="p-3">Status</th><th className="p-3">Actions</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.rows || []).map(({ user: u, called_today }) => {
                  const re = roleEdit[u.username] || { role: u.role, showroom: u.showroom || "" };
                  const roleDirty = re.role !== u.role || re.showroom !== (u.showroom || "");
                  return (
                    <Fragment key={u.username}>
                      <tr className={u.active ? "" : "opacity-60"}>
                        <td className="p-3 font-medium">
                          {u.name} <span className="text-xs text-slate-400">@{u.username}</span>
                          {u.role_label ? <div className="text-xs text-slate-500">{u.role_label}</div> : null}
                        </td>
                        <td className="p-3">
                          <div className="flex gap-1 flex-wrap items-center">
                            <select value={re.role} onChange={(e) => setRoleEdit({ ...roleEdit, [u.username]: { ...re, role: e.target.value } })} className="px-2 py-1 border rounded text-xs">
                              {!roles.some((r) => r[0] === u.role) ? <option value={u.role}>{roleLabel(u.role)}</option> : null}
                              {roles.map((r) => <option key={r[0]} value={r[0]}>{r[1]}</option>)}
                            </select>
                            <select value={re.showroom} onChange={(e) => setRoleEdit({ ...roleEdit, [u.username]: { ...re, showroom: e.target.value } })} className="px-2 py-1 border rounded text-xs">
                              <option value="">All branches</option>
                              {branches.map((b) => <option key={b} value={b}>{b}</option>)}
                            </select>
                            {roleDirty ? (
                              <button onClick={() => call(`/team/${u.username}/role`, re, `Role updated for ${u.name}.`)} className="px-2 py-1 text-xs rounded bg-zinc-900 text-white">
                                Save
                              </button>
                            ) : null}
                          </div>
                        </td>
                        <td className="p-3">{called_today || "—"}</td>
                        <td className="p-3">
                          {u.active ? "Active" : (data?.removed_roles ?? []).includes(u.role) ? (
                            <span className="px-2 py-0.5 rounded text-xs bg-amber-100 text-amber-800">Deactivated – role removed</span>
                          ) : "Inactive"}
                        </td>
                        <td className="p-3 whitespace-nowrap space-x-1.5">
                          <button onClick={() => openAccess(u)} className="px-2 py-1 text-xs border rounded">{open === u.username ? "Close" : "Access"}</button>
                          <button onClick={() => resetPin(u)} className="px-2 py-1 text-xs border rounded">Change PIN</button>
                          <button onClick={() => call(`/team/${u.username}/active`, { active: !u.active }, `${u.name} ${u.active ? "deactivated" : "reactivated"}.`)} className="px-2 py-1 text-xs border rounded">
                            {u.active ? "Deactivate" : "Reactivate"}
                          </button>
                          <button onClick={() => call(`/team/${u.username}/unlock`, {}, `${u.name} unlocked.`)} className="px-2 py-1 text-xs border rounded">Unlock</button>
                        </td>
                      </tr>
                      {open === u.username && access ? (
                        <tr className="bg-slate-50">
                          <td colSpan={5} className="p-4">
                            <form
                              onSubmit={async (e) => {
                                e.preventDefault();
                                if (await call(`/team/${u.username}/access`, access, `Access saved for ${u.name}.`)) setOpen(null);
                              }}
                              className="space-y-3 text-sm"
                            >
                              <div className="flex gap-2 flex-wrap">
                                <input value={access.role_label} onChange={(e) => setAccess({ ...access, role_label: e.target.value })} placeholder="Job title shown" className="px-2 py-1.5 border rounded" />
                                <input value={access.department} onChange={(e) => setAccess({ ...access, department: e.target.value })} placeholder="Department" className="px-2 py-1.5 border rounded" />
                                <input value={access.phone} onChange={(e) => setAccess({ ...access, phone: e.target.value })} placeholder="Phone" className="px-2 py-1.5 border rounded w-36" />
                                <select value={access.reports_to} onChange={(e) => setAccess({ ...access, reports_to: e.target.value })} className="px-2 py-1.5 border rounded">
                                  <option value="">Reports to…</option>
                                  {(opts?.staff || []).filter((s) => s.username !== u.username).map((s) => <option key={s.username} value={s.username}>{s.name}</option>)}
                                </select>
                                <select value={access.showroom} onChange={(e) => setAccess({ ...access, showroom: e.target.value })} className="px-2 py-1.5 border rounded">
                                  <option value="">Home branch: all</option>
                                  {branches.map((b) => <option key={b} value={b}>{b}</option>)}
                                </select>
                              </div>
                              <fieldset>
                                <legend className="text-xs font-semibold text-slate-600 mb-1">Extra branches they can see</legend>
                                <div className="flex gap-3 flex-wrap">
                                  {branches.map((b) => (
                                    <label key={b} className="flex items-center gap-1 text-xs">
                                      <input type="checkbox" checked={access.assigned_branches.includes(b)} onChange={() => setAccess({ ...access, assigned_branches: toggle(access.assigned_branches, b) })} />
                                      {b}
                                    </label>
                                  ))}
                                </div>
                              </fieldset>
                              <fieldset>
                                <legend className="text-xs font-semibold text-slate-600 mb-1">Sections</legend>
                                <div className="flex gap-3 flex-wrap">
                                  {(opts?.sections || []).map(([k, label]) => (
                                    <label key={k} className="flex items-center gap-1 text-xs">
                                      <input type="checkbox" checked={access.allowed_sections.includes(k)} onChange={() => setAccess({ ...access, allowed_sections: toggle(access.allowed_sections, k) })} />
                                      {label}
                                    </label>
                                  ))}
                                </div>
                              </fieldset>
                              <fieldset>
                                <legend className="text-xs font-semibold text-slate-600 mb-1">Permissions</legend>
                                <div className="flex gap-3 flex-wrap">
                                  {(opts?.capabilities || []).map(([k, label]) => (
                                    <label key={k} className="flex items-center gap-1 text-xs">
                                      <input type="checkbox" checked={access.capabilities.includes(k)} onChange={() => setAccess({ ...access, capabilities: toggle(access.capabilities, k) })} />
                                      {label}
                                    </label>
                                  ))}
                                </div>
                              </fieldset>
                              <button type="submit" className="px-3 py-1.5 bg-zinc-900 text-white rounded text-xs">Save access</button>
                            </form>
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Shell>
  );
}
