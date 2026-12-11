"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface NotificationRow {
  notification_id: string;
  kind: string;
  title: string;
  body: string;
  entity_type: string;
  entity_id: string;
  is_read: number;
  created_at: string;
}

interface NotificationsResponse {
  notifications: NotificationRow[];
  total: number;
  unread_count: number;
  page: number;
  total_pages: number;
}

export default function NotificationsPage() {
  const [items, setItems] = useState<NotificationRow[]>([]);
  const [total, setTotal] = useState(0);
  const [unreadCount, setUnreadCount] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [statusFilter, setStatusFilter] = useState<"all" | "unread" | "read">("all");
  const [kindFilter, setKindFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busyBulk, setBusyBulk] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    const params = new URLSearchParams({
      status: statusFilter,
      page: String(page),
      page_size: "25",
    });
    if (kindFilter.trim()) params.set("kind", kindFilter.trim());
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    apiFetch<NotificationsResponse>(`/notifications?${params.toString()}`)
      .then((d) => {
        setItems(d.notifications || []);
        setTotal(d.total ?? (d.notifications || []).length);
        setUnreadCount(d.unread_count ?? 0);
        setTotalPages(d.total_pages ?? 1);
        setError("");
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Failed to load notifications"))
      .finally(() => setLoading(false));
  }, [statusFilter, kindFilter, dateFrom, dateTo, page]);

  useEffect(() => {
    load();
  }, [load]);

  async function markRead(id: string) {
    try {
      await apiFetch(`/notifications/${encodeURIComponent(id)}/read`, { method: "POST" });
      setItems((prev) => prev.map((n) => (n.notification_id === id ? { ...n, is_read: 1 } : n)));
      setUnreadCount((c) => Math.max(0, c - 1));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to mark notification read");
    }
  }

  async function markAllRead() {
    setBusyBulk(true);
    try {
      await apiFetch("/notifications/read-all", { method: "POST" });
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Failed to mark all notifications read");
    } finally {
      setBusyBulk(false);
    }
  }

  function deepLinkFor(n: NotificationRow): { href: string; label: string } | null {
    if (n.entity_type === "sales_opportunity" && n.entity_id) {
      return { href: `/opportunities?lead_id=${encodeURIComponent(n.entity_id)}`, label: "Open Opportunity" };
    }
    if (n.entity_type === "sales_conversion" && n.entity_id) {
      return { href: `/sales?sale_id=${encodeURIComponent(n.entity_id)}`, label: "Open Sale" };
    }
    if (n.entity_type === "sales_support_request" && n.entity_id) {
      return { href: `/support?request_id=${encodeURIComponent(n.entity_id)}`, label: "Open Support" };
    }
    return null;
  }

  return (
    <Shell
      title="Notifications"
      actions={
        <div className="flex items-center gap-2">
          <span className="text-xs text-slate-500">{unreadCount} unread · {total} total</span>
          <button
            type="button"
            disabled={busyBulk || unreadCount === 0}
            onClick={markAllRead}
            className="px-3 py-1.5 text-xs font-medium rounded-lg bg-zinc-900 text-white disabled:opacity-40"
          >
            {busyBulk ? "Marking…" : "Mark all read"}
          </button>
        </div>
      }
    >
      {() => (
        <div className="space-y-4">
          <div className="bg-white border border-slate-200 rounded-xl p-3 flex flex-wrap items-end gap-3 text-xs">
            <div>
              <label className="block text-slate-500 mb-1">Status</label>
              <select
                aria-label="Notification status filter"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value as "all" | "unread" | "read");
                  setPage(1);
                }}
                className="border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white"
              >
                <option value="all">All</option>
                <option value="unread">Unread</option>
                <option value="read">Read</option>
              </select>
            </div>
            <div>
              <label className="block text-slate-500 mb-1">Category</label>
              <input
                type="text"
                aria-label="Notification category filter"
                placeholder="e.g. lead_assigned"
                value={kindFilter}
                onChange={(e) => {
                  setKindFilter(e.target.value);
                  setPage(1);
                }}
                className="border border-slate-300 rounded-lg px-2.5 py-1.5"
              />
            </div>
            <div>
              <label className="block text-slate-500 mb-1">From</label>
              <input
                type="date"
                aria-label="Notification from date"
                value={dateFrom}
                onChange={(e) => {
                  setDateFrom(e.target.value);
                  setPage(1);
                }}
                className="border border-slate-300 rounded-lg px-2.5 py-1.5"
              />
            </div>
            <div>
              <label className="block text-slate-500 mb-1">To</label>
              <input
                type="date"
                aria-label="Notification to date"
                value={dateTo}
                onChange={(e) => {
                  setDateTo(e.target.value);
                  setPage(1);
                }}
                className="border border-slate-300 rounded-lg px-2.5 py-1.5"
              />
            </div>
          </div>

          {error ? <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded-xl text-sm">{error}</div> : null}
          {loading ? (
            <div className="text-sm text-slate-500">Loading notifications…</div>
          ) : items.length === 0 ? (
            <div className="p-6 bg-white border border-slate-200 rounded-xl text-sm text-slate-500">No matching notifications.</div>
          ) : (
            <div className="bg-white border border-slate-200 rounded-xl divide-y divide-slate-100">
              {items.map((n) => {
                const link = deepLinkFor(n);
                return (
                  <div key={n.notification_id} className={`p-4 flex flex-wrap items-start justify-between gap-3 ${n.is_read ? "bg-white" : "bg-amber-50/40"}`}>
                    <div className="space-y-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        {!n.is_read ? <span className="px-1.5 py-0.5 text-[10px] font-semibold rounded bg-amber-100 text-amber-800">UNREAD</span> : null}
                        <span className="font-semibold text-sm text-slate-900">{n.title}</span>
                        {n.kind ? <span className="px-1.5 py-0.5 text-[10px] rounded bg-slate-100 text-slate-600">{n.kind}</span> : null}
                        <span className="text-xs text-slate-400">{n.created_at.slice(0, 16).replace("T", " ")}</span>
                      </div>
                      <div className="text-sm text-slate-700">{n.body}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      {link ? (
                        <Link
                          href={link.href}
                          className="px-2.5 py-1 text-xs rounded border border-slate-300 hover:bg-slate-100"
                        >
                          {link.label}
                        </Link>
                      ) : null}
                      {!n.is_read ? (
                        <button
                          onClick={() => markRead(n.notification_id)}
                          className="px-2.5 py-1 text-xs rounded bg-zinc-900 text-white"
                        >
                          Mark read
                        </button>
                      ) : (
                        <span className="text-xs text-slate-400">Read</span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {totalPages > 1 ? (
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span>Page {page} of {totalPages}</span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="px-3 py-1 rounded border border-slate-300 disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="px-3 py-1 rounded border border-slate-300 disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          ) : null}
        </div>
      )}
    </Shell>
  );
}
