import type { Inquiry } from "./api";

/** The API sends UTC; a timestamp without an offset (SQLite in dev) is UTC too, not local time. */
export function parseDate(iso: string): Date {
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
}

export function timeAgo(iso: string): string {
  const seconds = Math.max(0, (Date.now() - parseDate(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return parseDate(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function dateTime(iso: string): string {
  return parseDate(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function displayName(i: Inquiry): string {
  return i.contact_name || i.contact_email || i.contact_phone || "Unknown sender";
}

export function initials(name: string): string {
  const parts = name.replace(/[@.].*$/, "").split(/[\s_-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "?") + (parts[1]?.[0] ?? "")).toUpperCase();
}

export const SOURCE_LABEL: Record<Inquiry["source"], string> = {
  webform: "Web form",
  email: "Email",
  whatsapp: "WhatsApp",
};

/** What a person needs to know about an inquiry at a glance. */
export type InquiryState = { label: string; tone: Tone; needsAction: boolean };
export type Tone = "neutral" | "accent" | "success" | "warning" | "danger";

export function inquiryState(i: Inquiry): InquiryState {
  if (i.status === "failed") return { label: "Classification failed", tone: "danger", needsAction: true };
  if (i.status === "review") return { label: "Confirm type", tone: "warning", needsAction: true };
  const d = i.draft;
  if (d?.status === "send_failed") return { label: "Send failed", tone: "danger", needsAction: true };
  if (d?.status === "pending") return { label: "Draft ready", tone: "accent", needsAction: true };
  if (d?.status === "sent") return { label: "Replied", tone: "success", needsAction: false };
  if (d?.status === "rejected") return { label: "Draft rejected", tone: "neutral", needsAction: false };
  if (i.inquiry_type === "spam") return { label: "Spam", tone: "neutral", needsAction: false };
  if (i.status === "routed") return { label: "In HubSpot", tone: "success", needsAction: false };
  return { label: "Processing", tone: "neutral", needsAction: false };
}
