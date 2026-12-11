"use client";

import Link from "next/link";

interface AccessDeniedProps {
  title?: string;
  message?: string;
}

export default function AccessDenied({
  title = "Access Denied",
  message = "You do not have permission to view this page with your current role.",
}: AccessDeniedProps) {
  return (
    <div className="max-w-lg mx-auto mt-10 bg-white border border-slate-200 rounded-2xl p-6 shadow-sm text-center space-y-4">
      <div className="inline-flex items-center justify-center w-12 h-12 rounded-full bg-red-50 text-red-600 font-bold text-lg">
        403
      </div>
      <div className="space-y-1.5">
        <h2 className="text-lg font-semibold text-slate-900">{title}</h2>
        <p className="text-sm text-slate-600">{message}</p>
      </div>
      <div>
        <Link
          href="/"
          className="inline-flex items-center px-4 py-2 rounded-lg bg-zinc-900 text-white text-sm font-medium hover:bg-zinc-800 transition"
        >
          Return to Dashboard
        </Link>
      </div>
    </div>
  );
}
