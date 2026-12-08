"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { apiFetch, hasSection, MeResponse, setToken } from "@/lib/api";

interface ShellProps {
  title: string;
  actions?: React.ReactNode;
  children: (me: MeResponse) => React.ReactNode;
}

export default function Shell({ title, actions, children }: ShellProps) {
  const pathname = usePathname();
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [err, setErr] = useState<string>("");

  useEffect(() => {
    let active = true;
    apiFetch<MeResponse>("/auth/me")
      .then((data) => {
        if (active) setMe(data);
      })
      .catch((e) => {
        if (active) setErr(e?.message || "Failed to load session");
      });
    return () => {
      active = false;
    };
  }, [pathname]);

  async function logout() {
    await apiFetch("/auth/logout", { method: "POST" }).catch(() => {});
    setToken(null);
    router.push("/login");
  }

  if (err) {
    return (
      <div className="p-8 text-sm text-red-600">
        {err} — <Link href="/login" className="underline">Sign in</Link>
      </div>
    );
  }
  if (!me) {
    return <div className="p-8 text-sm text-slate-500">Loading…</div>;
  }

  const u = me.user;
  const isMktOrBoss = ["admin", "boss", "marketing_manager"].includes(u.role);
  const canReports = ["admin", "boss", "sales_manager", "marketing_manager"].includes(u.role);
  const nav: { href: string; label: string; show: boolean; badge?: number }[] = [
    { href: "/", label: u.is_admin ? "Overview" : "My day", show: hasSection(u, "overview") },
    { href: "/inbox", label: "Inbox", show: hasSection(u, "inbox") || hasSection(u, "whatsapp"), badge: me.unread_chats },
    { href: "/leads", label: "Leads", show: hasSection(u, "leads") || hasSection(u, "calls"), badge: me.counts?.hot || 0 },
    { href: "/pipeline", label: "Pipeline", show: hasSection(u, "leads") },
    { href: "/stock", label: "Stock", show: hasSection(u, "stock") },
    { href: "/waiting-stock", label: "Waiting Stock", show: isMktOrBoss },
    { href: "/auto-match-log", label: "Auto-Match Log", show: isMktOrBoss },
    { href: "/reports", label: "Reports", show: canReports },
    { href: "/new-lead", label: "New lead", show: hasSection(u, "new_lead") },
    { href: "/team", label: "Team", show: u.is_admin && hasSection(u, "team") },
  ];

  return (
    <div className="min-h-screen flex flex-col md:flex-row">
      <aside className="w-full md:w-60 bg-white border-b md:border-b-0 md:border-r border-slate-200 flex flex-col justify-between p-4">
        <div>
          <Link href="/" className="flex items-center gap-2 font-bold text-slate-900 mb-6">
            <span className="w-7 h-7 rounded-md bg-zinc-900 text-white flex items-center justify-center text-sm">
              {me.shop.slice(0, 1)}
            </span>
            <span>{me.shop}</span>
          </Link>
          <nav className="flex md:flex-col gap-1 overflow-x-auto">
            {nav
              .filter((n) => n.show)
              .map((item) => {
                const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={`flex items-center justify-between px-3 py-2 rounded-lg text-sm whitespace-nowrap transition ${
                      active ? "bg-zinc-900 text-white font-medium" : "text-slate-700 hover:bg-slate-100"
                    }`}
                  >
                    <span>{item.label}</span>
                    {item.badge ? (
                      <span className={`ml-2 px-1.5 py-0.5 text-xs rounded-full ${active ? "bg-white/20 text-white" : "bg-slate-200 text-slate-800"}`}>
                        {item.badge}
                      </span>
                    ) : null}
                  </Link>
                );
              })}
          </nav>
        </div>
        <div className="hidden md:flex items-center justify-between pt-4 border-t border-slate-200 text-xs">
          <div>
            <div className="font-semibold text-slate-900">{u.name}</div>
            <div className="text-slate-500">
              {u.display_role}
              {u.showroom && !u.is_admin ? ` · ${u.showroom}` : ""}
            </div>
          </div>
          <button
            onClick={logout}
            className="px-2 py-1 rounded border border-slate-300 text-slate-700 hover:bg-slate-100"
          >
            Sign out
          </button>
        </div>
      </aside>
      <div className="flex-1 flex flex-col min-w-0">
        <header className="bg-white border-b border-slate-200 px-6 py-4 flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
          {actions ? <div className="flex items-center gap-2 flex-wrap">{actions}</div> : null}
        </header>
        <main className="p-4 md:p-6 flex-1 min-w-0">{children(me)}</main>
      </div>
    </div>
  );
}
