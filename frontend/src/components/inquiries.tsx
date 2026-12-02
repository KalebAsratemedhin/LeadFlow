"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useDeferredValue, useState } from "react";

import type { Inquiry, InquiryType } from "@/lib/api";
import { displayName, initials, inquiryState, SOURCE_LABEL, timeAgo } from "@/lib/format";

import { useApiData } from "./dashboard";
import { InquiryDetail } from "./inquiry-detail";
import { PageHeader } from "./shell";
import { Badge, cx, Empty, Segmented, Spinner, TypeBadge } from "./ui";

const TYPE_FILTERS: { value: InquiryType | ""; label: string }[] = [
  { value: "", label: "All" },
  { value: "employer", label: "Employers" },
  { value: "candidate", label: "Candidates" },
  { value: "spam", label: "Spam" },
];

/** List on the left, the selected inquiry on the right. The selection lives in ?inquiry=<id>. */
export function InquiryWorkspace({ view }: { view: "action" | "all" }) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [type, setType] = useState<InquiryType | "">("");
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());

  const query = new URLSearchParams({ view, limit: "200" });
  if (type) query.set("type", type);
  if (q) query.set("q", q);
  const { data: items, loading, error } = useApiData<Inquiry[]>(`/inquiries?${query}`);

  const selectedParam = Number(params.get("inquiry")) || null;
  const selectedId = selectedParam ?? items?.[0]?.id ?? null;

  function select(id: number) {
    router.replace(`${pathname}?inquiry=${id}`, { scroll: false });
  }

  const inbox = view === "action";
  return (
    <>
      <PageHeader
        title={inbox ? "Inbox" : "All inquiries"}
        subtitle={
          inbox
            ? "Drafts to approve, types to confirm and messages that could not be classified"
            : "Every message from the web form, Gmail and WhatsApp"
        }
      />
      <div className="flex min-h-0 flex-1">
        <div className="flex w-[380px] shrink-0 flex-col border-r border-zinc-200 bg-white">
          <div className="space-y-2 border-b border-zinc-200 p-3">
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search name, email, company, message…"
              className="w-full rounded-lg border-0 bg-zinc-100/80 px-3 py-2 text-sm text-zinc-900 placeholder:text-zinc-500 focus:bg-white focus:ring-2 focus:ring-indigo-500 focus:outline-none"
            />
            <div className="flex items-center gap-1">
              <Segmented options={TYPE_FILTERS} value={type} onChange={setType} />
              <span className="ml-auto self-center text-xs text-zinc-400 tabular-nums">
                {loading ? <Spinner className="size-3.5" /> : `${items?.length ?? 0}`}
              </span>
            </div>
          </div>

          <ul className="min-h-0 flex-1 divide-y divide-zinc-100 overflow-y-auto">
            {error && <li className="p-4 text-sm text-red-600">{error}</li>}
            {items?.length === 0 && (
              <li className="h-full">
                <Empty
                  title={inbox ? "All caught up" : "No inquiries"}
                  hint={inbox ? "New drafts and anything the AI was unsure about will appear here." : undefined}
                />
              </li>
            )}
            {items?.map((i) => (
              <InquiryRow key={i.id} inquiry={i} selected={i.id === selectedId} onSelect={() => select(i.id)} />
            ))}
          </ul>
        </div>

        <div className="min-w-0 flex-1 overflow-y-auto">
          {selectedId ? (
            <InquiryDetail id={selectedId} />
          ) : (
            <Empty title="Nothing selected" hint="Pick an inquiry from the list." />
          )}
        </div>
      </div>
    </>
  );
}

function InquiryRow({ inquiry: i, selected, onSelect }: { inquiry: Inquiry; selected: boolean; onSelect: () => void }) {
  const state = inquiryState(i);
  const name = displayName(i);
  const preview = i.classification?.summary || i.body;
  return (
    <li>
      <button
        onClick={onSelect}
        className={cx(
          "relative flex w-full gap-3 px-4 py-3 text-left transition-colors",
          selected ? "bg-indigo-50/70" : "hover:bg-zinc-50",
        )}
      >
        {selected && <span className="absolute inset-y-0 left-0 w-0.5 bg-indigo-600" />}
        <div
          className={cx(
            "grid size-9 shrink-0 place-items-center rounded-full text-xs font-semibold",
            i.urgency === "high" && i.inquiry_type === "employer"
              ? "bg-red-100 text-red-700"
              : "bg-zinc-100 text-zinc-600",
          )}
        >
          {initials(name)}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <p className={cx("truncate text-sm", state.needsAction ? "font-semibold text-zinc-900" : "text-zinc-700")}>
              {name}
            </p>
            <span className="ml-auto shrink-0 text-xs text-zinc-400">{timeAgo(i.received_at)}</span>
          </div>
          {i.contact_company && <p className="truncate text-xs text-zinc-500">{i.contact_company}</p>}
          <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-zinc-500">{preview}</p>
          <div className="mt-2 flex flex-wrap items-center gap-1">
            <Badge tone={state.tone}>{state.label}</Badge>
            {state.label !== "Spam" && <TypeBadge type={i.inquiry_type} />}
            {i.urgency === "high" && i.inquiry_type === "employer" && <Badge tone="danger">Urgent</Badge>}
            <span className="ml-auto text-[11px] text-zinc-400">{SOURCE_LABEL[i.source]}</span>
          </div>
        </div>
      </button>
    </li>
  );
}
