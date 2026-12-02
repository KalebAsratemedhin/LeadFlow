// Forwards /api/* to the FastAPI backend, so the browser only ever talks to this origin
// (no CORS, and the backend's HttpOnly session cookie is set on the dashboard's domain).
// BACKEND_URL is read per request, so the same build works in any environment.
import type { NextRequest } from "next/server";

const FORWARD_REQUEST = ["accept", "authorization", "content-type", "cookie", "origin", "referer", "x-forwarded-for"];

async function forward(req: NextRequest, ctx: RouteContext<"/api/[...path]">): Promise<Response> {
  const backend = process.env.BACKEND_URL ?? "http://localhost:8000";
  const { path } = await ctx.params;
  const url = new URL(`/api/${path.map(encodeURIComponent).join("/")}`, backend);
  url.search = req.nextUrl.search;

  const headers = new Headers();
  for (const name of FORWARD_REQUEST) {
    const value = req.headers.get(name);
    if (value) headers.set(name, value);
  }

  let res: Response;
  try {
    res = await fetch(url, {
      method: req.method,
      headers,
      body: req.method === "GET" || req.method === "HEAD" ? undefined : await req.arrayBuffer(),
      redirect: "manual",
      cache: "no-store",
    });
  } catch {
    return Response.json({ detail: "The LeadFlow backend is not reachable" }, { status: 502 });
  }

  const out = new Headers({ "cache-control": "no-store" });
  const type = res.headers.get("content-type");
  if (type) out.set("content-type", type);
  for (const cookie of res.headers.getSetCookie()) out.append("set-cookie", cookie);
  const body = res.status === 204 || res.status === 304 ? null : await res.arrayBuffer();
  return new Response(body, { status: res.status, headers: out });
}

export { forward as DELETE, forward as GET, forward as PATCH, forward as POST, forward as PUT };
