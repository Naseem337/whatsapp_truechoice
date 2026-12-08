"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import Shell from "@/components/Shell";
import { apiFetch } from "@/lib/api";

interface OverviewPayload {
  overview: {
    leads_today: number;
    hot: number;
    warm: number;
    cold: number;
    followups: number;
    overdue: number;
    sold_month: number;
    sla_count: number;
    forwarded: number;
  };
}

function OverviewBody() {
  const [data, setData] = useState<OverviewPayload | null>(null);
  useEffect(() => {
    apiFetch<OverviewPayload>("/overview").then(setData).catch(() => {});
  }, []);

  if (!data) return <div className="text-sm text-slate-500">Loading metrics…</div>;
  const o = data.overview;
  const cards = [
    { label: "Leads today", value: o.leads_today, href: "/leads?tab=hot" },
    { label: "Hot leads", value: o.hot, href: "/leads?tab=hot" },
    { label: "Follow-ups", value: o.followups, href: "/leads?tab=followups" },
    { label: "Overdue", value: o.overdue, href: "/leads?tab=followups" },
    { label: "Forwarded", value: o.forwarded, href: "/leads?tab=forwarded" },
    { label: "Sold this month", value: o.sold_month, href: "/leads?tab=closed" },
  ];
  return (
    <div className="grid grid-cols-2 md:grid-cols-3 gap-4">
      {cards.map((c) => (
        <Link key={c.label} href={c.href} className="bg-white border border-slate-200 rounded-xl p-4 hover:border-slate-300">
          <div className="text-xs text-slate-500">{c.label}</div>
          <div className="text-2xl font-bold text-slate-900 mt-1">{c.value}</div>
        </Link>
      ))}
    </div>
  );
}

export default function HomePage() {
  return <Shell title="Overview">{() => <OverviewBody />}</Shell>;
}
