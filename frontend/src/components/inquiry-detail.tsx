"use client";

import { useState } from "react";

import { api, type Draft, type Inquiry, type InquiryType } from "@/lib/api";
import { dateTime, displayName, inquiryState, SOURCE_LABEL } from "@/lib/format";

import { useApiData, useDashboard } from "./dashboard";
import { Badge, Button, cx, Empty, Field, Panel, Spinner, TypeBadge, UrgencyBadge } from "./ui";

const ROUTE_WORKFLOW_ID = "routeInquiry0001"; // fixed id from n8n/build_workflows.py

export function InquiryDetail({ id }: { id: number }) {
  const { data: inquiry, error } = useApiData<Inquiry>(`/inquiries/${id}`);

  if (error && !inquiry) return <Empty title="Could not load this inquiry" hint={error} />;
  if (!inquiry || inquiry.id !== id)
    return (
      <div className="grid h-full place-items-center text-zinc-400">
        <Spinner />
      </div>
    );

  const state = inquiryState(inquiry);
  const c = inquiry.classification;
  return (
    <div className="mx-auto max-w-[1400px] p-6">
      {/* Who and what */}
      <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-xl font-semibold text-zinc-900">{displayName(inquiry)}</h2>
            <Badge tone={state.tone}>{state.label}</Badge>
          </div>
          <p className="mt-1 text-sm text-zinc-500">
            {[inquiry.contact_company, c?.role, c?.location].filter(Boolean).join(" · ") || "No company given"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <TypeBadge type={inquiry.inquiry_type} />
          <UrgencyBadge urgency={inquiry.urgency} />
          <Badge>{SOURCE_LABEL[inquiry.source]}</Badge>
          <span className="text-xs text-zinc-400">
            #{inquiry.id} · {dateTime(inquiry.received_at)}
          </span>
        </div>
      </div>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        {/* Left: what came in, and what the AI made of it */}
        <div className="space-y-5">
          <Panel title="Message">
            {inquiry.subject && <p className="mb-2 text-sm font-medium text-zinc-900">{inquiry.subject}</p>}
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-zinc-700">{inquiry.body || "(empty)"}</p>
            <dl className="mt-4 border-t border-zinc-100 pt-3">
              <Field label="Email">{inquiry.contact_email ?? "–"}</Field>
              <Field label="Phone">{inquiry.contact_phone ?? "–"}</Field>
            </dl>
          </Panel>

          {c ? (
            <Panel title="AI analysis" aside={<Confidence value={inquiry.confidence ?? c.confidence} />}>
              <p className="text-sm leading-relaxed text-zinc-800">{c.summary}</p>
              <dl className="mt-3 border-t border-zinc-100 pt-3">
                <Field label="Why this type">{c.reasoning}</Field>
                <Field label="Role">{c.role ?? "–"}</Field>
                <Field label="Urgency">{c.urgency_reason}</Field>
                {c.location && <Field label="Location">{c.location}</Field>}
              </dl>
            </Panel>
          ) : (
            inquiry.status === "failed" && (
              <Panel title="AI analysis">
                <p className="text-sm text-red-700">{inquiry.last_error ?? "Classification failed."}</p>
              </Panel>
            )
          )}
        </div>

        {/* Right: what to do about it */}
        <div className="space-y-5">
          <ActionPanel inquiry={inquiry} />
          <CrmPanel inquiry={inquiry} />
        </div>
      </div>
    </div>
  );
}

function Confidence({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  return (
    <div className="flex items-center gap-2 text-xs text-zinc-500" title="Model confidence in the type">
      <div className="h-1.5 w-20 overflow-hidden rounded-full bg-zinc-100">
        <div
          className={cx(
            "h-full rounded-full",
            pct >= 80 ? "bg-emerald-500" : pct >= 60 ? "bg-amber-500" : "bg-red-500",
          )}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="tabular-nums">{pct}%</span>
    </div>
  );
}

function ActionPanel({ inquiry }: { inquiry: Inquiry }) {
  if (inquiry.status === "review") return <TypePicker inquiry={inquiry} />;
  if (inquiry.status === "failed") return <RetryPanel inquiry={inquiry} />;
  if (inquiry.draft) return <DraftEditor key={`${inquiry.draft.id}-${inquiry.draft.status}`} draft={inquiry.draft} />;
  return (
    <Panel title="Reply">
      <p className="text-sm text-zinc-500">
        {inquiry.inquiry_type === "spam" ? "Spam: no reply is drafted." : "No draft reply for this inquiry."}
      </p>
    </Panel>
  );
}

/** Runs an action, then refreshes the dashboard and shows the outcome. */
function useAction() {
  const { refresh, notify } = useDashboard();
  const [busy, setBusy] = useState<string | null>(null);
  async function run(name: string, fn: () => Promise<unknown>, success: string) {
    setBusy(name);
    try {
      await fn();
      notify(success);
    } catch (err) {
      notify((err as Error).message, "danger");
    } finally {
      setBusy(null);
      refresh();
    }
  }
  return { busy, run };
}

function DraftEditor({ draft }: { draft: Draft }) {
  const [subject, setSubject] = useState(draft.subject ?? "");
  const [body, setBody] = useState(draft.body);
  const { busy, run } = useAction();
  const open = draft.status === "pending" || draft.status === "send_failed";
  const dirty = body !== draft.body || subject !== (draft.subject ?? "");
  const canSend = open && draft.channel !== "manual" && !!draft.to_address;

  const save = () =>
    api(`/drafts/${draft.id}`, {
      method: "PATCH",
      json: { subject: subject || null, body },
    });

  const statusLine: Record<Draft["status"], string> = {
    pending: "Waiting for approval",
    send_failed: "Last send failed",
    sent: `Sent ${draft.sent_at ? dateTime(draft.sent_at) : ""} by ${draft.reviewed_by ?? "?"}`,
    rejected: `Rejected by ${draft.reviewed_by ?? "?"}`,
  };

  return (
    <Panel
      title="Draft reply"
      aside={
        <span className="text-xs text-zinc-500">
          {draft.channel === "manual"
            ? "No automatic channel"
            : `via ${draft.channel === "email" ? "Gmail" : "WhatsApp"}`}
          {draft.to_address && (
            <>
              {" "}
              to <span className="font-medium text-zinc-700">{draft.to_address}</span>
            </>
          )}
        </span>
      }
    >
      {draft.error && open && (
        <p className="mb-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 ring-1 ring-red-200">{draft.error}</p>
      )}
      {draft.channel === "email" && (
        <input
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          disabled={!open}
          aria-label="Subject"
          className="mb-2 w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm font-medium text-zinc-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none disabled:bg-zinc-50 disabled:text-zinc-500"
        />
      )}
      <textarea
        value={body}
        onChange={(e) => setBody(e.target.value)}
        disabled={!open}
        aria-label="Reply"
        rows={12}
        className="w-full resize-y rounded-lg border border-zinc-300 px-3 py-2 text-sm leading-relaxed text-zinc-900 focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none disabled:bg-zinc-50 disabled:text-zinc-600"
      />
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="mr-auto text-xs text-zinc-500">
          {statusLine[draft.status]}
          {dirty && open && " · unsaved changes"}
        </span>
        {open && (
          <>
            <Button
              variant="danger"
              loading={busy === "reject"}
              disabled={!!busy}
              onClick={() =>
                run("reject", () => api(`/drafts/${draft.id}/reject`, { method: "POST" }), "Draft rejected")
              }
            >
              Reject
            </Button>
            <Button
              loading={busy === "save"}
              disabled={!!busy || !dirty}
              onClick={() => run("save", save, "Draft saved")}
            >
              Save
            </Button>
            {canSend && (
              <Button
                variant="primary"
                loading={busy === "send"}
                disabled={!!busy || !body.trim()}
                onClick={() =>
                  run(
                    "send",
                    async () => {
                      if (dirty) await save();
                      await api(`/drafts/${draft.id}/approve`, {
                        method: "POST",
                      });
                    },
                    `Reply sent to ${draft.to_address}`,
                  )
                }
              >
                Approve &amp; send
              </Button>
            )}
          </>
        )}
      </div>
      {open && draft.channel === "manual" && (
        <p className="mt-3 text-xs text-zinc-500">
          No email or WhatsApp number to reply to. Contact the sender yourself, then reject this draft.
        </p>
      )}
    </Panel>
  );
}

const TYPE_CHOICES: { type: InquiryType; label: string; hint: string }[] = [
  {
    type: "employer",
    label: "Employer",
    hint: "Hiring. Creates contact, company and deal in HubSpot",
  },
  {
    type: "candidate",
    label: "Candidate",
    hint: "Looking for work. Creates the contact in HubSpot",
  },
  { type: "spam", label: "Spam", hint: "Ignore. Nothing goes to HubSpot" },
];

function TypePicker({ inquiry }: { inquiry: Inquiry }) {
  const { busy, run } = useAction();
  const guess = inquiry.inquiry_type;
  return (
    <Panel title="Confirm the type">
      <p className="mb-3 text-sm text-zinc-600">
        The AI wasn&apos;t sure
        {guess ? (
          <>
            {" "}
            (best guess: <span className="font-medium text-zinc-900">{guess}</span>)
          </>
        ) : null}
        . Nothing goes to HubSpot until you choose.
      </p>
      <div className="grid gap-2 2xl:grid-cols-3">
        {TYPE_CHOICES.map((choice) => (
          <button
            key={choice.type}
            disabled={!!busy}
            onClick={() =>
              run(
                choice.type,
                () =>
                  api(`/inquiries/${inquiry.id}/resolve-review`, {
                    method: "POST",
                    json: { type: choice.type },
                  }),
                `Marked as ${choice.type}`,
              )
            }
            className={cx(
              "rounded-xl p-3 text-left ring-1 transition-colors disabled:opacity-60",
              choice.type === guess
                ? "bg-indigo-50 ring-indigo-300 hover:bg-indigo-100"
                : "ring-zinc-200 hover:bg-zinc-50",
            )}
          >
            <span className="flex items-center gap-2 text-sm font-semibold text-zinc-900">
              {choice.label}
              {busy === choice.type && <Spinner className="size-3.5" />}
            </span>
            <span className="mt-1 block text-xs leading-snug text-zinc-500">{choice.hint}</span>
          </button>
        ))}
      </div>
    </Panel>
  );
}

function RetryPanel({ inquiry }: { inquiry: Inquiry }) {
  const { busy, run } = useAction();
  return (
    <Panel title="Classification failed">
      <p className="mb-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 ring-1 ring-red-200">
        {inquiry.last_error ?? "Unknown error"}
      </p>
      <Button
        variant="primary"
        loading={busy === "retry"}
        onClick={() =>
          run("retry", () => api(`/inquiries/${inquiry.id}/retry`, { method: "POST" }), "Inquiry processed")
        }
      >
        Retry classification
      </Button>
    </Panel>
  );
}

function CrmPanel({ inquiry }: { inquiry: Inquiry }) {
  const { meta } = useDashboard();
  const portal = meta?.hubspot_portal_id;
  const record = (objectType: string, id: string | null) =>
    id && portal ? `https://app.hubspot.com/contacts/${portal}/record/${objectType}/${id}` : null;
  const links = [
    {
      label: "Contact",
      id: inquiry.hubspot_contact_id,
      href: record("0-1", inquiry.hubspot_contact_id),
    },
    {
      label: "Company",
      id: inquiry.hubspot_company_id,
      href: record("0-2", inquiry.hubspot_company_id),
    },
    {
      label: "Deal",
      id: inquiry.hubspot_deal_id,
      href: record("0-3", inquiry.hubspot_deal_id),
    },
  ];
  const execution =
    inquiry.n8n_execution_id && meta
      ? `${meta.n8n_base_url}/workflow/${ROUTE_WORKFLOW_ID}/executions/${inquiry.n8n_execution_id}`
      : null;

  return (
    <Panel
      title="HubSpot & automation"
      aside={
        inquiry.routed_at ? (
          <span className="text-xs text-emerald-700">Synced {dateTime(inquiry.routed_at)}</span>
        ) : (
          <span className="text-xs text-zinc-400">Not synced</span>
        )
      }
    >
      <div className="grid grid-cols-3 gap-2">
        {links.map((l) => (
          <div key={l.label} className="rounded-lg bg-zinc-50 px-3 py-2 ring-1 ring-zinc-100">
            <p className="text-[11px] font-medium uppercase tracking-wide text-zinc-500">{l.label}</p>
            {l.href ? (
              <a
                href={l.href}
                target="_blank"
                rel="noreferrer"
                className="text-sm font-medium text-indigo-600 hover:underline"
              >
                Open ↗
              </a>
            ) : (
              <p className="text-sm text-zinc-400">{l.id ?? "–"}</p>
            )}
          </div>
        ))}
      </div>
      {execution && (
        <a
          href={execution}
          target="_blank"
          rel="noreferrer"
          className="mt-3 inline-block text-sm text-indigo-600 hover:underline"
        >
          Open the n8n run ↗
        </a>
      )}
    </Panel>
  );
}
