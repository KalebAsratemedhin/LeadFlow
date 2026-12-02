"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";

import { api } from "@/lib/api";
import { initials } from "@/lib/format";

import { useDashboard } from "./dashboard";
import { Logo } from "./logo";
import { cx } from "./ui";

function Icon({ d, className = "size-[18px]" }: { d: string; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className={className} aria-hidden>
      <path d={d} strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

const ICONS = {
  inbox: "M3 13h5l1.5 3h5L16 13h5M5 5h14l2 8v6H3v-6l2-8Z",
  list: "M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01",
  alert: "M12 9v4m0 4h.01M10.3 3.9 2.4 17.6A2 2 0 0 0 4.1 20.6h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z",
  logout: "M15 17l5-5-5-5M20 12H9M12 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7",
  draft:
    "M16.9 4.5l1.7-1.7a1.9 1.9 0 1 1 2.6 2.7L10.6 16.1a4.5 4.5 0 0 1-1.9 1.1L6 18l.8-2.7a4.5 4.5 0 0 1 1.1-1.9l9-8.9Zm0 0 2.6 2.6M18 14v4.8a2.3 2.3 0 0 1-2.3 2.2H5.3A2.3 2.3 0 0 1 3 18.8V8.3A2.3 2.3 0 0 1 5.3 6H10",
  question:
    "M9.9 7.5c1.2-1 3-1 4.2 0 1.2 1 1.2 2.7 0 3.7-.2.2-.4.3-.7.4-.7.4-1.4 1-1.4 1.8v.8M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-9 5.3h.01",
  check: "M9 12.75 11.25 15 15 9.75M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z",
};

export function Sidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const { stats, user, live } = useDashboard();
  const [signingOut, setSigningOut] = useState(false);
  const inbox = stats ? stats.drafts_waiting + stats.to_review + stats.failed_inquiries : null;

  const nav = [
    {
      href: "/",
      label: "Inbox",
      icon: ICONS.inbox,
      count: inbox,
      urgent: false,
    },
    {
      href: "/inquiries",
      label: "All inquiries",
      icon: ICONS.list,
      count: null,
      urgent: false,
    },
    {
      href: "/failures",
      label: "Failure log",
      icon: ICONS.alert,
      count: stats?.open_failures ?? null,
      urgent: true,
    },
  ];

  async function signOut() {
    setSigningOut(true);
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    router.replace("/login");
  }

  return (
    <aside className="flex w-60 shrink-0 flex-col bg-zinc-950 text-zinc-300">
      <div className="px-5 py-5">
        <Logo subtitle="Admin dashboard" />
      </div>

      <nav className="flex flex-1 flex-col gap-0.5 px-3">
        {nav.map((item) => {
          const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cx(
                "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                active ? "bg-zinc-800 text-white" : "hover:bg-zinc-900 hover:text-white",
              )}
            >
              <Icon d={item.icon} />
              <span className="flex-1">{item.label}</span>
              {!!item.count && (
                <span
                  className={cx(
                    "rounded-full px-2 py-0.5 text-xs font-semibold tabular-nums",
                    item.urgent ? "bg-red-500/20 text-red-300" : "bg-indigo-500/25 text-indigo-200",
                  )}
                >
                  {item.count}
                </span>
              )}
            </Link>
          );
        })}
      </nav>

      <p
        className="mx-6 flex items-center gap-2 text-xs text-zinc-500"
        title={live ? "New inquiries and changes appear as they happen" : "Reconnecting; refreshing every 30 seconds"}
      >
        <span className={cx("size-2 rounded-full", live ? "bg-emerald-400" : "bg-zinc-600")} />
        {live ? "Live" : "Connecting…"}
      </p>

      <div className="m-3 flex items-center gap-3 rounded-lg bg-zinc-900 p-3">
        <div className="grid size-8 shrink-0 place-items-center rounded-full bg-zinc-700 text-xs font-semibold text-white">
          {user ? initials(user.name) : ""}
        </div>
        <div className="min-w-0 flex-1 leading-tight">
          <p className="truncate text-sm font-medium text-white">{user?.name ?? " "}</p>
          <p className="truncate text-xs text-zinc-500">{user?.email ?? " "}</p>
        </div>
        <button
          onClick={signOut}
          disabled={signingOut}
          title="Sign out"
          className="rounded-md p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-white"
        >
          <Icon d={ICONS.logout} />
        </button>
      </div>
    </aside>
  );
}

type Accent = "amber" | "red";
const ACCENTS: Record<Accent, { chip: string; value: string; ring: string }> = {
  amber: {
    chip: "bg-amber-100 text-amber-700",
    value: "text-zinc-900",
    ring: "hover:ring-amber-300",
  },
  red: {
    chip: "bg-red-100 text-red-700",
    value: "text-red-600",
    ring: "hover:ring-red-300",
  },
};

/** A count that asks for action: calm when zero, coloured when something is waiting. */
function ActionCard({
  href,
  label,
  hint,
  value,
  icon,
  accent,
}: {
  href: string;
  label: string;
  hint: string;
  value: number | undefined;
  icon: string;
  accent: Accent;
}) {
  const waiting = !!value;
  const a = ACCENTS[accent];
  return (
    <Link
      href={href}
      className={cx(
        "group flex items-center gap-3 rounded-xl bg-white px-3.5 py-3 shadow-xs ring-1 ring-zinc-200 transition hover:shadow-sm",
        waiting ? a.ring : "hover:ring-zinc-300",
      )}
    >
      <div
        className={cx(
          "grid size-10 shrink-0 place-items-center rounded-lg",
          waiting ? a.chip : "bg-emerald-50 text-emerald-600",
        )}
      >
        <Icon d={waiting ? icon : ICONS.check} className="size-5" />
      </div>
      <div className="min-w-0">
        <div className="flex items-baseline gap-2">
          <p className={cx("text-2xl font-semibold leading-none tabular-nums", waiting ? a.value : "text-zinc-400")}>
            {value ?? "–"}
          </p>
          <p className="truncate text-sm font-medium text-zinc-800">{label}</p>
        </div>
        <p className="mt-1 truncate text-xs text-zinc-500">{waiting ? hint : "All clear"}</p>
      </div>
    </Link>
  );
}

/** Inquiries received in the last 24 hours, split by type. */
function ActivityCard() {
  const { stats } = useDashboard();
  const total = stats?.today_total ?? 0;
  const parts = [
    {
      label: "Employers",
      value: stats?.today_employer ?? 0,
      color: "bg-indigo-500",
    },
    {
      label: "Candidates",
      value: stats?.today_candidate ?? 0,
      color: "bg-emerald-500",
    },
    { label: "Spam", value: stats?.today_spam ?? 0, color: "bg-zinc-300" },
  ];
  const classified = parts.reduce((sum, p) => sum + p.value, 0);
  return (
    <div className="flex flex-col justify-center gap-2 rounded-xl bg-white px-3.5 py-3 shadow-xs ring-1 ring-zinc-200">
      <div className="flex items-baseline gap-2">
        <p className="text-2xl font-semibold leading-none text-zinc-900 tabular-nums">{stats ? total : "–"}</p>
        <p className="text-sm font-medium text-zinc-800">received in 24 h</p>
        {!!stats?.today_urgent && (
          <span className="ml-auto inline-flex items-center gap-1.5 rounded-full bg-red-50 px-2 py-0.5 text-xs font-medium text-red-700 ring-1 ring-inset ring-red-200">
            <span className="size-1.5 animate-pulse rounded-full bg-red-500" />
            {stats.today_urgent} urgent
          </span>
        )}
      </div>
      <div className="flex h-1.5 overflow-hidden rounded-full bg-zinc-100">
        {classified > 0 &&
          parts.map((p) => (
            <div key={p.label} className={p.color} style={{ width: `${(p.value / classified) * 100}%` }} />
          ))}
      </div>
      <div className="flex gap-4 text-xs text-zinc-500">
        {parts.map((p) => (
          <span key={p.label} className="inline-flex items-center gap-1.5">
            <span className={cx("size-2 rounded-full", p.color)} />
            {p.label}
            <span className="font-medium text-zinc-800 tabular-nums">{stats ? p.value : "–"}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

export function PageHeader({ title, subtitle, children }: { title: string; subtitle?: string; children?: ReactNode }) {
  const { stats } = useDashboard();
  return (
    <header className="border-b border-zinc-200 bg-white px-6 pt-4 pb-4">
      <div className="mb-3.5 flex items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900">{title}</h1>
          {subtitle && <p className="mt-0.5 text-sm text-zinc-500">{subtitle}</p>}
        </div>
        {children}
      </div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-[repeat(3,minmax(0,1fr))_minmax(0,1.5fr)]">
        <ActionCard
          href="/"
          label="Drafts waiting"
          hint="Replies ready to approve"
          value={stats?.drafts_waiting}
          icon={ICONS.draft}
          accent="amber"
        />
        <ActionCard
          href="/"
          label="Confirm type"
          hint="The AI wasn't sure"
          value={stats?.to_review}
          icon={ICONS.question}
          accent="amber"
        />
        <ActionCard
          href="/failures"
          label="Failed"
          hint={stats ? `${stats.failed_inquiries} inquiries · ${stats.open_failures} runs` : ""}
          value={stats ? stats.failed_inquiries + stats.open_failures : undefined}
          icon={ICONS.alert}
          accent="red"
        />
        <ActivityCard />
      </div>
    </header>
  );
}
