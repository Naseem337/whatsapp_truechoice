"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { API_BASE, apiFetch, CLIENT_ID, getToken, hasSection, MeResponse, setToken } from "@/lib/api";

interface SearchHit {
  id: string;
  title: string;
  subtitle?: string;
  url: string;
}

interface GlobalSearchResult {
  query: string;
  groups: Record<string, SearchHit[]>;
  total: number;
}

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
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [searchOpen, setSearchOpen] = useState<boolean>(false);
  const [searchLoading, setSearchLoading] = useState<boolean>(false);
  const [searchError, setSearchError] = useState<string>("");
  const [searchResults, setSearchResults] = useState<GlobalSearchResult | null>(null);
  const [unreadNotifs, setUnreadNotifs] = useState<number>(0);
  const [liveConnected, setLiveConnected] = useState<boolean>(false);
  const liveRef = useRef(false);
  useEffect(() => {
    // Installable as a phone app ("Add to Home screen").
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  }, []);
  useEffect(() => {
    liveRef.current = liveConnected;
  }, [liveConnected]);
  const searchSeqRef = useRef<number>(0);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const lastEventIdRef = useRef<string>("");
  const streamAbortRef = useRef<AbortController | null>(null);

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

  useEffect(() => {
    if (!me) return;
    let active = true;
    let reconnectTimer: number | null = null;
    let attempt = 0;

    const loadNotifs = () => {
      apiFetch<{ unread_count: number }>("/notifications/summary")
        .then((res) => {
          if (active) setUnreadNotifs(res.unread_count || 0);
        })
        .catch(() => {});
    };

    const connectStream = async () => {
      const tok = getToken();
      if (!active || !tok) return;
      const ctrl = new AbortController();
      streamAbortRef.current = ctrl;
      try {
        const hdrs: Record<string, string> = { Authorization: `Bearer ${tok}` };
        if (lastEventIdRef.current) hdrs["Last-Event-ID"] = lastEventIdRef.current;
        const resp = await fetch(`${API_BASE}/api/v1/${CLIENT_ID}/notifications/stream`, {
          headers: hdrs,
          credentials: "include",
          signal: ctrl.signal,
        });
        if (resp.status === 401) {
          setToken(null);
          if (active) router.push("/login");
          return;
        }
        if (!resp.ok || !resp.body) {
          throw new Error(`SSE status ${resp.status}`);
        }
        if (active) {
          setLiveConnected(true);
          attempt = 0;
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buf = "";
        while (active) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += decoder.decode(value, { stream: true });
          const frames = buf.split("\n\n");
          buf = frames.pop() || "";
          for (const frame of frames) {
            const idLine = frame.split("\n").find((l) => l.startsWith("id:"));
            if (idLine) {
              const evId = idLine.slice(3).trim();
              if (evId && evId === lastEventIdRef.current) continue;
              if (evId) lastEventIdRef.current = evId;
            }
            const dataLine = frame.split("\n").find((l) => l.startsWith("data:"));
            if (dataLine) {
              try {
                const payload = JSON.parse(dataLine.slice(5).trim());
                if (typeof payload.unread_count === "number" && active) {
                  setUnreadNotifs(payload.unread_count);
                }
              } catch {
                // ignore malformed frame
              }
            }
          }
        }
      } catch {
        if (active) setLiveConnected(false);
      }
      if (active) {
        const delayMs = Math.min(30000, 1000 * Math.pow(2, attempt));
        attempt += 1;
        reconnectTimer = window.setTimeout(connectStream, delayMs);
      }
    };

    loadNotifs();
    connectStream();
    // Only poll while the live stream is down (it pushes the unread count itself).
    const fallbackTimer = window.setInterval(() => {
      if (!liveRef.current && !document.hidden) loadNotifs();
    }, 30000);
    return () => {
      active = false;
      setLiveConnected(false);
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      window.clearInterval(fallbackTimer);
      streamAbortRef.current?.abort();
      streamAbortRef.current = null;
    };
  }, [me, pathname, router]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchInputRef.current?.focus();
        setSearchOpen(true);
      } else if (e.key === "Escape") {
        setSearchOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    const trimmed = searchQuery.trim();
    if (!trimmed) {
      searchSeqRef.current += 1;
      setSearchResults(null);
      setSearchLoading(false);
      setSearchError("");
      return;
    }
    const seq = ++searchSeqRef.current;
    setSearchLoading(true);
    setSearchError("");
    const timer = window.setTimeout(() => {
      apiFetch<GlobalSearchResult>(`/search?q=${encodeURIComponent(trimmed)}&limit_per_group=5`)
        .then((res) => {
          if (seq !== searchSeqRef.current) return;
          setSearchResults(res);
          setSearchLoading(false);
        })
        .catch((e) => {
          if (seq !== searchSeqRef.current) return;
          setSearchError(e?.message || "Search failed");
          setSearchLoading(false);
        });
    }, 220);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  async function logout() {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    await apiFetch("/auth/logout", { method: "POST" }).catch(() => {});
    setToken(null);
    setSearchQuery("");
    setSearchResults(null);
    setSearchOpen(false);
    setUnreadNotifs(0);
    setLiveConnected(false);
    lastEventIdRef.current = "";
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
  const isBranchMgr = u.role === "branch_manager" || u.role === "sales_manager";
  const isSalesExec = u.role === "sales_executive" || u.role === "salesman";
  const canReports = u.is_admin || isBranchMgr;
  const nav: { href: string; label: string; show: boolean; badge?: number }[] = isSalesExec
    ? [
        { href: "/", label: "My Dashboard", show: true },
        { href: "/opportunities", label: "My Assigned Leads", show: true },
        { href: "/followups", label: "My Follow-ups", show: true },
        { href: "/appointments", label: "My Appointments", show: true },
        { href: "/sales", label: "My Sales", show: true },
        { href: "/my-performance", label: "My Performance", show: true },
        { href: "/support", label: "Sales Support", show: true },
        { href: "/notifications", label: "Notifications", show: true },
      ]
    : isBranchMgr
    ? [
        { href: "/", label: "Branch Overview", show: true },
        { href: "/opportunities", label: "Branch Leads", show: true },
        { href: "/executives", label: "Sales Executives", show: true },
        { href: "/followups", label: "Follow-ups", show: true },
        { href: "/appointments", label: "Appointments", show: true },
        { href: "/sales", label: "Sale Verification", show: true },
        { href: "/employees", label: "Branch Performance", show: true },
        { href: "/alerts", label: "Operational Alerts", show: true },
        { href: "/support", label: "Support & Reviews", show: true },
        { href: "/stock", label: "Branch Inventory", show: true },
        { href: "/notifications", label: "Notifications", show: true },
        { href: "/reports", label: "Branch Reports", show: true },
      ]
    : [
        { href: "/", label: u.is_admin ? "Overview" : "My day", show: hasSection(u, "overview") },
        { href: "/ai-leads", label: "AI Leads", show: isMktOrBoss },
        { href: "/inbox", label: "Inbox", show: isMktOrBoss, badge: me.unread_chats },
        { href: "/whatsapp-assistance", label: "WA Assistance", show: isMktOrBoss },
        { href: "/leads", label: "Leads", show: hasSection(u, "leads") || hasSection(u, "calls"), badge: me.counts?.hot || 0 },
        { href: "/opportunities", label: u.role === "marketing_manager" ? "My Forwarded Leads" : "Assigned Leads", show: true },
        { href: "/sales", label: u.role === "marketing_manager" ? "Forwarded Sales" : "Sales Oversight", show: true },
        { href: "/my-performance", label: "My Performance", show: u.role === "marketing_manager" },
        { href: "/branches", label: "Branch Performance", show: u.is_admin },
        { href: "/employees", label: "Employee Performance", show: u.is_admin },
        { href: "/ai-analytics", label: "AI & WA Analytics", show: isMktOrBoss },
        { href: "/alerts", label: "Operational Alerts", show: isMktOrBoss },
        { href: "/audit-logs", label: "Audit Logs", show: u.is_admin },
        { href: "/support", label: "Support & Reviews", show: u.is_admin },
        { href: "/pipeline", label: "Pipeline", show: hasSection(u, "leads") },
        { href: "/stock", label: "Stock", show: hasSection(u, "stock") },
        { href: "/waiting-stock", label: "Waiting Stock", show: isMktOrBoss },
        { href: "/auto-match-log", label: "Auto-Match Log", show: isMktOrBoss },
        { href: "/notifications", label: "Notifications", show: true },
        { href: "/reports", label: "Reports", show: canReports },
        { href: "/new-lead", label: "New lead", show: hasSection(u, "new_lead") },
        { href: "/whatsapp-accounts", label: "WhatsApp Accounts", show: u.is_admin },
        { href: "/team", label: "Team", show: u.is_admin && hasSection(u, "team") },
        { href: "/settings", label: "Settings", show: u.is_admin },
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
        <header className="bg-white border-b border-slate-200 px-4 md:px-6 py-3 flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
          <div className="flex items-center gap-2 flex-wrap w-full md:w-auto justify-end">
            <div className="relative flex-1 md:flex-initial md:w-72">
              <input
                ref={searchInputRef}
                type="search"
                aria-label="Global search"
                value={searchQuery}
                onFocus={() => setSearchOpen(true)}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  setSearchOpen(true);
                }}
                placeholder="Search leads, cars, phone… (Ctrl+K)"
                className="w-full rounded-lg border border-slate-300 bg-slate-50 px-3 py-1.5 text-sm text-slate-900 focus:bg-white focus:border-zinc-900 focus:outline-none"
              />
              {searchOpen && searchQuery.trim() ? (
                <div
                  role="region"
                  aria-label="Global search results"
                  className="absolute right-0 left-0 md:left-auto md:w-96 mt-1.5 max-h-96 overflow-y-auto rounded-xl border border-slate-200 bg-white shadow-xl z-50 p-2 text-sm"
                >
                  <div className="flex items-center justify-between px-2 py-1 text-xs text-slate-500 border-b border-slate-100 mb-1">
                    <span>{searchLoading ? "Searching…" : `${searchResults?.total ?? 0} result(s)`}</span>
                    <button
                      type="button"
                      onClick={() => setSearchOpen(false)}
                      className="text-slate-400 hover:text-slate-700"
                    >
                      Close
                    </button>
                  </div>
                  {searchError ? (
                    <div className="p-2 text-xs text-red-600">{searchError}</div>
                  ) : !searchLoading && searchResults && searchResults.total === 0 ? (
                    <div className="p-3 text-xs text-slate-500">No matching authorized records found.</div>
                  ) : searchResults ? (
                    <div className="space-y-2">
                      {Object.entries(searchResults.groups).map(([group, hits]) =>
                        hits.length > 0 ? (
                          <div key={group}>
                            <div className="px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                              {group.replace(/_/g, " ")}
                            </div>
                            {hits.map((hit) => (
                              <Link
                                key={`${group}-${hit.id}`}
                                href={hit.url}
                                onClick={() => setSearchOpen(false)}
                                className="block px-2 py-1.5 rounded-lg hover:bg-slate-100"
                              >
                                <div className="font-medium text-slate-900 truncate">{hit.title}</div>
                                {hit.subtitle ? (
                                  <div className="text-xs text-slate-500 truncate">{hit.subtitle}</div>
                                ) : null}
                              </Link>
                            ))}
                          </div>
                        ) : null
                      )}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
            <Link
              href="/notifications"
              aria-label="Notification alerts"
              title={liveConnected ? "Live notifications connected" : "Notifications"}
              className="relative inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              <span className={`w-1.5 h-1.5 rounded-full ${liveConnected ? "bg-emerald-500" : "bg-slate-300"}`} />
              <span>Alerts</span>
              {unreadNotifs > 0 ? (
                <span className="px-1.5 py-0.5 rounded-full bg-red-600 text-white text-[11px] leading-none">
                  {unreadNotifs}
                </span>
              ) : (
                <span className="px-1.5 py-0.5 rounded-full bg-slate-100 text-slate-600 text-[11px] leading-none">
                  0
                </span>
              )}
            </Link>
            <button
              type="button"
              onClick={logout}
              className="md:hidden px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs text-slate-700 hover:bg-slate-100"
            >
              Sign out
            </button>
            {actions ? <div className="flex items-center gap-2 flex-wrap">{actions}</div> : null}
          </div>
        </header>
        <main className="p-4 md:p-6 flex-1 min-w-0">{children(me)}</main>
      </div>
    </div>
  );
}
