/**
 * Proxy do servidor para as rotas da API que exigem a chave de ingestão.
 *
 * A chave (INGEST_API_KEY) fica só no servidor do dashboard: o navegador chama
 * /api/backend/connections/... e nunca vê a chave. Ingest e webhooks continuam
 * fora daqui e exigem a chave direto no backend.
 */
import type { NextRequest } from "next/server";

const BACKEND_URL = (
  process.env.BACKEND_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000"
).replace(/\/+$/, "");

// Só o que a tela usa
const ALLOWED_ROOTS = new Set(["connectors", "connections"]);

type Context = { params: Promise<{ path: string[] }> };

function error(status: number, detail: string) {
  return Response.json({ detail }, { status });
}

// Sem login ainda: pelo menos outro site não pode usar o navegador de quem está logado na rede
function isCrossSite(request: NextRequest): boolean {
  const site = request.headers.get("sec-fetch-site");
  if (site && site !== "same-origin" && site !== "none") return true;
  const origin = request.headers.get("origin");
  if (!origin) return false;
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host");
  try {
    return new URL(origin).host !== host;
  } catch {
    return true;
  }
}

async function forward(request: NextRequest, { params }: Context): Promise<Response> {
  const { path } = await params;
  if (!ALLOWED_ROOTS.has(path[0]) || path.some((segment) => segment === "." || segment === "..")) {
    return error(404, "Not found");
  }
  if (isCrossSite(request)) {
    return error(403, "Cross-site requests are not allowed.");
  }
  const apiKey = process.env.INGEST_API_KEY;
  if (!apiKey) {
    return error(500, "INGEST_API_KEY is not set on the dashboard server.");
  }

  const url = new URL(`/api/${path.map(encodeURIComponent).join("/")}`, BACKEND_URL);
  url.search = request.nextUrl.search;
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  const headers = new Headers({ Accept: "application/json", "X-API-Key": apiKey });
  if (hasBody) headers.set("Content-Type", "application/json");

  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: request.method,
      headers,
      body: hasBody ? await request.text() : undefined,
      cache: "no-store",
    });
  } catch {
    return error(502, "The QA Metrics API is not reachable.");
  }

  const body = upstream.status === 204 ? null : await upstream.arrayBuffer();
  return new Response(body, {
    status: upstream.status,
    headers: { "Content-Type": upstream.headers.get("content-type") ?? "application/json" },
  });
}

export { forward as GET, forward as POST, forward as PATCH, forward as DELETE };
