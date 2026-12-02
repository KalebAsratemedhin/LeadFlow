"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { Logo, LogoMark } from "@/components/logo";
import { Button } from "@/components/ui";
import { api } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api("/auth/login", {
        method: "POST",
        json: { email: form.get("email"), password: form.get("password") },
      });
      router.replace("/");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="relative isolate hidden flex-col justify-between overflow-hidden bg-zinc-950 p-12 text-zinc-300 lg:flex">
        <div
          aria-hidden
          className="pointer-events-none absolute -bottom-40 -left-24 -z-10 size-[560px] rounded-full bg-indigo-600/25 blur-3xl"
        />
        <Logo />
        <div className="max-w-md">
          <p className="text-2xl font-semibold leading-snug text-white">
            Every inquiry from the web form, Gmail and WhatsApp, classified and ready for a reply.
          </p>
          <p className="mt-4 text-sm leading-relaxed text-zinc-400">
            Approve draft replies, confirm what the AI wasn&apos;t sure about, and keep an eye on failed runs.
          </p>
        </div>
        <p className="text-xs text-zinc-600">Admin dashboard</p>
      </div>

      <div className="flex items-center justify-center bg-zinc-50 p-6">
        <form onSubmit={submit} className="w-full max-w-sm space-y-5">
          <div>
            <LogoMark className="mb-6 size-10 lg:hidden" />
            <h1 className="text-2xl font-semibold text-zinc-900">Sign in to LeadFlow</h1>
            <p className="mt-1 text-sm text-zinc-500">Use your admin dashboard account.</p>
          </div>
          <label className="block">
            <span className="text-sm font-medium text-zinc-700">Email</span>
            <input
              name="email"
              type="email"
              required
              autoComplete="username"
              autoFocus
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
            />
          </label>
          <label className="block">
            <span className="text-sm font-medium text-zinc-700">Password</span>
            <input
              name="password"
              type="password"
              required
              autoComplete="current-password"
              className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 focus:outline-none"
            />
          </label>
          {error && <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 ring-1 ring-red-200">{error}</p>}
          <Button type="submit" variant="primary" loading={busy} className="w-full py-2">
            Sign in
          </Button>
        </form>
      </div>
    </div>
  );
}
