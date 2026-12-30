// Empty = same address as the page (the bot server serves this site). Set NEXT_PUBLIC_API_URL only for `npm run dev`.
export const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");

/** Address of one lead's page; extra is e.g. "stage=sold". */
export function leadHref(key: string, extra = ""): string {
  return `/lead/?key=${encodeURIComponent(key)}${extra ? `&${extra}` : ""}`;
}
export const CLIENT_ID = process.env.NEXT_PUBLIC_CLIENT_ID || "truechoice";

const TOKEN_KEY = "tc_api_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (typeof window === "undefined") return;
  if (token) {
    window.localStorage.setItem(TOKEN_KEY, token);
  } else {
    window.localStorage.removeItem(TOKEN_KEY);
  }
}

export interface StaffUser {
  username: string;
  name: string;
  role: string;
  display_role: string;
  is_admin: boolean;
  showroom: string | null;
  department: string;
  sections: string[];
  capabilities: string[];
  assigned_branches: string[];
}

export interface MeResponse {
  user: StaffUser;
  shop: string;
  counts: Record<string, number>;
  unread_chats: number;
  branches: string[];
  stages: string[];
  stage_labels: Record<string, string>;
  temperatures: string[];
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch<T = unknown>(
  path: string,
  init: RequestInit = {}
): Promise<T> {
  const token = getToken();
  const headers = new Headers(init.headers || {});
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(`${API_BASE}/api/v1/${CLIENT_ID}${path}`, {
    ...init,
    headers,
  });
  if (res.status === 401) {
    setToken(null);
    if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
      window.location.href = "/login";
    }
    throw new ApiError(401, "Authentication required.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, data?.detail || data?.error || `Request failed (${res.status})`);
  }
  return data as T;
}

export async function downloadExport(dashboardSubPath: string /* path under /api/v1/<client> */, filename: string): Promise<void> {
  const token = getToken();
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(`${API_BASE}/api/v1/${CLIENT_ID}${dashboardSubPath}`, { headers });
  if (!res.ok) throw new ApiError(res.status, `Export failed (${res.status})`);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function hasSection(user: StaffUser | null | undefined, section: string): boolean {
  if (!user) return false;
  if (user.is_admin) return true;
  return user.sections.includes("*") || user.sections.includes(section);
}

export function hasCapability(user: StaffUser | null | undefined, cap: string): boolean {
  if (!user) return false;
  return user.capabilities.includes("*") || user.capabilities.includes(cap);
}
