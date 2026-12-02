"use client";

import Link from "next/link";
import { useState } from "react";

import { api, type FailedRun } from "@/lib/api";
import { dateTime, timeAgo } from "@/lib/format";

import { useApiData, useDashboard } from "./dashboard";
import { PageHeader } from "./shell";
import { Badge, Button, cx, Empty, Field, Panel, Segmented, Spinner } from "./ui";

export function FailureLog() {
  const { refresh, notify } = useDashboard();
  const [showResolved, setShowResolved] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const {
    data: runs,
    loading,
    error,
  } = useApiData<FailedRun[]>(`/failed-runs?unresolved_only=${!showResolved}&limit=200`);
  const run = runs?.find((r) => r.id === selected) ?? runs?.[0];

  async function resolve(r: FailedRun) {
    setBusy(true);
    try {
      await api(`/failed-runs/${r.id}/resolve`, { method: "POST" });
      notify("Marked as resolved");
    } catch (err) {
      notify((err as Error).message, "danger");
    } finally {
      setBusy(false);
      refresh();
    }
  }

  return (
    <>
      <PageHeader title="Failure log" subtitle="Failed n8n runs and service errors" />
      <div className="flex min-h-0 flex-1">
        <div className="flex w-[380px] shrink-0 flex-col border-r border-zinc-200 bg-white">
          <div className="flex items-center gap-1 border-b border-zinc-200 p-3">
            <Segmented
              options={[
                { value: false, label: "Open" },
                { value: true, label: "All" },
              ]}
              value={showResolved}
              onChange={setShowResolved}
            />
            <span className="ml-auto text-xs text-zinc-400 tabular-nums">
              {loading ? <Spinner className="size-3.5" /> : (runs?.length ?? 0)}
            </span>
          </div>
          <ul className="min-h-0 flex-1 divide-y divide-zinc-100 overflow-y-auto">
            {error && <li className="p-4 text-sm text-red-600">{error}</li>}
            {runs?.length === 0 && (
              <li className="h-full">
                <Empty title="No failures" hint="Failed n8n runs and service errors show up here." />
              </li>
            )}
            {runs?.map((r) => (
              <li key={r.id}>
                <button
                  onClick={() => setSelected(r.id)}
                  className={cx(
                    "relative w-full px-4 py-3 text-left",
                    r.id === run?.id ? "bg-indigo-50/70" : "hover:bg-zinc-50",
                  )}
                >
                  {r.id === run?.id && <span className="absolute inset-y-0 left-0 w-0.5 bg-indigo-600" />}
                  <div className="flex items-baseline gap-2">
                    <p className="truncate text-sm font-medium text-zinc-900">
                      {r.workflow_name ?? "LeadFlow backend"}
                    </p>
                    <span className="ml-auto shrink-0 text-xs text-zinc-400">{timeAgo(r.created_at)}</span>
                  </div>
                  <p className="truncate text-xs text-zinc-500">{r.step ?? "unknown step"}</p>
                  <p className="mt-1 line-clamp-2 text-xs text-red-700">{r.error_message}</p>
                  <div className="mt-2 flex gap-1">
                    <Badge>{r.origin}</Badge>
                    {r.resolved && <Badge tone="success">Resolved</Badge>}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </div>

        <div className="min-w-0 flex-1 overflow-y-auto">
          {run ? (
            <div className="mx-auto grid max-w-[1400px] gap-5 p-6 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
              <Panel title="Error">
                <pre className="whitespace-pre-wrap break-words rounded-lg bg-red-50 p-3 font-mono text-[13px] leading-relaxed text-red-800 ring-1 ring-inset ring-red-100">
                  {run.error_message}
                </pre>
              </Panel>
              <Panel title="Details">
                <dl>
                  <Field label="Where">{run.origin === "n8n" ? "n8n workflow" : "LeadFlow backend"}</Field>
                  <Field label="Workflow">{run.workflow_name ?? "–"}</Field>
                  <Field label="Step">{run.step ?? "–"}</Field>
                  <Field label="When">{dateTime(run.created_at)}</Field>
                  <Field label="Inquiry">
                    {run.inquiry_id ? (
                      <Link href={`/inquiries?inquiry=${run.inquiry_id}`} className="text-indigo-600 hover:underline">
                        #{run.inquiry_id}
                      </Link>
                    ) : (
                      "–"
                    )}
                  </Field>
                  <Field label="Execution">
                    {run.execution_url ? (
                      <a
                        href={run.execution_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-indigo-600 hover:underline"
                      >
                        Open in n8n ↗
                      </a>
                    ) : (
                      (run.execution_id ?? "–")
                    )}
                  </Field>
                </dl>
                {!run.resolved && (
                  <Button variant="primary" className="mt-4" loading={busy} onClick={() => resolve(run)}>
                    Mark resolved
                  </Button>
                )}
              </Panel>
            </div>
          ) : (
            !loading && <Empty title="Nothing selected" />
          )}
        </div>
      </div>
    </>
  );
}
