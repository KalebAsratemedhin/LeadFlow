// Types mirror backend/src/schemas.py. Every call goes to /api/* on this
// origin; src/app/api/[...path]/route.ts forwards it to the FastAPI backend.

export type InquiryType = "employer" | "candidate" | "spam";
export type Urgency = "high" | "medium" | "low";
export type InquiryStatus = "received" | "classified" | "review" | "routed" | "failed";
export type DraftStatus = "pending" | "sent" | "rejected" | "send_failed";

export interface Classification {
  type: InquiryType;
  confidence: number;
  reasoning: string;
  name: string | null;
  company: string | null;
  role: string | null;
  urgency: Urgency;
  urgency_reason: string;
  email: string | null;
  phone: string | null;
  location: string | null;
  summary: string;
  draft_reply: string | null;
}

export interface Draft {
  id: number;
  inquiry_id: number;
  channel: "email" | "whatsapp" | "manual";
  to_address: string | null;
  subject: string | null;
  body: string;
  status: DraftStatus;
  reviewed_by: string | null;
  reviewed_at: string | null;
  sent_at: string | null;
  error: string | null;
  created_at: string;
}

export interface Inquiry {
  id: number;
  source: "webform" | "email" | "whatsapp";
  status: InquiryStatus;
  last_error: string | null;
  contact_name: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  contact_company: string | null;
  subject: string | null;
  body: string;
  inquiry_type: InquiryType | null;
  urgency: Urgency | null;
  confidence: number | null;
  needs_review: boolean | null;
  classification: Classification | null;
  hubspot_contact_id: string | null;
  hubspot_company_id: string | null;
  hubspot_deal_id: string | null;
  n8n_execution_id: string | null;
  routed_at: string | null;
  received_at: string;
  draft: Draft | null;
}

export interface FailedRun {
  id: number;
  origin: "n8n" | "service";
  inquiry_id: number | null;
  workflow_name: string | null;
  execution_id: string | null;
  execution_url: string | null;
  step: string | null;
  error_message: string;
  resolved: boolean;
  created_at: string;
}

export interface Stats {
  drafts_waiting: number;
  to_review: number;
  failed_inquiries: number;
  open_failures: number;
  today_total: number;
  today_employer: number;
  today_candidate: number;
  today_spam: number;
  today_urgent: number;
}

export interface User {
  id: number;
  email: string;
  name: string;
}

export interface Meta {
  hubspot_portal_id: string;
  n8n_base_url: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

function errorMessage(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown })?.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "message" in detail) return String(detail.message);
  if (Array.isArray(detail)) return detail.map((d) => d?.msg ?? String(d)).join("; ");
  return fallback;
}

export async function api<T>(
  path: string,
  { method = "GET", json }: { method?: string; json?: unknown } = {},
): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method,
    headers: json === undefined ? undefined : { "Content-Type": "application/json" },
    body: json === undefined ? undefined : JSON.stringify(json),
    credentials: "same-origin",
    cache: "no-store",
  });
  if (res.status === 401 && !path.startsWith("/auth/")) {
    // Session expired mid-use: a full page load resets all client state (no router outside components).
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.href = "/login";
    throw new ApiError(401, "Signed out");
  }
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new ApiError(res.status, errorMessage(body, res.statusText || `HTTP ${res.status}`));
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}
