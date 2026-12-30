import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { createServer } from "node:http";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import type { ServerResponse } from "node:http";
import type { TLSSocket } from "node:tls";
import { HttpAgent } from "@ag-ui/client";

process.env.COPILOTKIT_TELEMETRY_DISABLED ??= "true";
// The product was called Aegis: an AEGIS_* setting fills in its ATANDRA_* twin
// only when the twin is unset, so existing .env files keep working.
for (const [key, value] of Object.entries(process.env)) {
  if (key.startsWith("AEGIS_")) process.env[`ATANDRA_${key.slice(6)}`] ??= value;
}
const { CopilotRuntime, InMemoryAgentRunner } = await import("@copilotkit/runtime/v2");
const { createCopilotNodeListener } = await import("@copilotkit/runtime/v2/node");

const operatorToken = process.env.ATANDRA_OPERATOR_TOKEN ?? "";
const gatewayToken = process.env.ATANDRA_GATEWAY_TOKEN ?? "";
if (operatorToken.length < 32 || gatewayToken.length < 32 || operatorToken === gatewayToken) {
  throw new Error("Configure two distinct Atandra tokens of at least 32 characters");
}

const port = Number(process.env.ATANDRA_GATEWAY_PORT ?? 8200);
const backendPort = Number(process.env.ATANDRA_AGENT_PORT ?? 8601);
for (const value of [port, backendPort]) {
  if (!Number.isInteger(value) || value < 1 || value > 65535) {
    throw new Error("Atandra ports must be integers from 1 to 65535");
  }
}
const host = process.env.ATANDRA_GATEWAY_HOST ?? "127.0.0.1";
const backendUrl = new URL(process.env.ATANDRA_AGENT_URL ?? `http://127.0.0.1:${backendPort}`);
if (!["http:", "https:"].includes(backendUrl.protocol) || backendUrl.username || backendUrl.password ||
    backendUrl.pathname !== "/" || backendUrl.search || backendUrl.hash) {
  throw new Error("ATANDRA_AGENT_URL must be an HTTP(S) origin without credentials or a path");
}
const backend = backendUrl.origin;
const basePath = "/api/copilotkit";
const authEnabled = process.env.ATANDRA_AUTH_ENABLED === "true";
const expected = Buffer.from(`Bearer ${operatorToken}`);
type User = { id: string; email: string; name: string; role: "admin" | "member"; active: boolean; must_change_password: boolean; projects: string[] };
type Session = { user: User; expires: number };
const sessions = new Map<string, Session>();
const loginAttempts = new Map<string, { count: number; reset: number }>();
const SESSION_COOKIE = "atandra_session";

function sessionFor(cookie: string | null | undefined): { key: string; value: Session } | undefined {
  const key = cookie?.split(";").map((part) => part.trim()).find((part) => part.startsWith(`${SESSION_COOKIE}=`))?.slice(SESSION_COOKIE.length + 1);
  if (!key) return undefined;
  const value = sessions.get(key);
  if (!value || value.expires < Date.now()) { sessions.delete(key); return undefined; }
  return { key, value };
}

function signedIdentity(user: User): string {
  // Signed per request with the time, so the service can refuse a replayed header.
  const encoded = Buffer.from(JSON.stringify({ id: user.id, iat: Math.floor(Date.now() / 1000) })).toString("base64url");
  return `${encoded}.${createHmac("sha256", gatewayToken).update(encoded).digest("hex")}`;
}

function sessionCookie(value: string, secure: boolean, clear = false): string {
  return `${SESSION_COOKIE}=${clear ? "" : value}; Path=/; HttpOnly; SameSite=Strict${secure ? "; Secure" : ""}${clear ? "; Max-Age=0" : "; Max-Age=43200"}`;
}

async function backendRequest(path: string, method: string, body?: unknown, user?: User): Promise<Response> {
  const headers: Record<string, string> = { Authorization: `Bearer ${user ? operatorToken : gatewayToken}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (user) headers["X-Atandra-Identity"] = signedIdentity(user);
  return fetch(new URL(path, backend), { method, headers, body: body === undefined ? undefined : JSON.stringify(body), redirect: "error", signal: AbortSignal.timeout(15_000) });
}

const runtime = new CopilotRuntime({
  identifyUser: (request: Request) => {
    const session = sessionFor(request.headers.get("cookie"));
    return session ? { id: session.value.user.id, name: session.value.user.name }
      : authEnabled ? { id: "unauthenticated", name: "Unauthenticated" } : { id: "local-operator", name: "Local operator" };
  },
  agents: async ({ request }) => {
    const session = sessionFor(request.headers.get("cookie"));
    const user = session?.value.user;
    return { atandra: new HttpAgent({
      url: `${backend}/internal/ag-ui/atandra`,
      headers: { Authorization: `Bearer ${gatewayToken}`, ...(user ? { "X-Atandra-Identity": signedIdentity(user) } : {}) },
    }) };
  },
  runner: new InMemoryAgentRunner(),
});
const copilot = createCopilotNodeListener({ runtime, basePath });

function sendJson(response: ServerResponse, status: number, body: unknown) {
  response.writeHead(status, {
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
  });
  response.end(JSON.stringify(body));
}

const server = createServer(async (request, response) => {
  let path: string;
  try {
    path = new URL(request.url ?? "/", "http://127.0.0.1").pathname;
  } catch {
    sendJson(response, 400, { detail: "Invalid request path" });
    return;
  }
  if (request.method === "GET" && path === "/healthz") {
    sendJson(response, 200, { ok: true });
    return;
  }
  try {
    const secure = (request.socket as TLSSocket).encrypted || request.headers["x-forwarded-proto"] === "https";
    if (authEnabled && request.method !== "GET") {
      const origin = request.headers.origin;
      const scheme = secure ? "https" : "http";
      if (origin && origin !== `${scheme}://${request.headers.host}`) { sendJson(response, 403, { detail: "Origin check failed" }); return; }
    }
    if (path === "/api/auth/status" && request.method === "GET") {
      sendJson(response, 200, { enabled: authEnabled });
      return;
    }
    if (authEnabled && path === "/api/auth/login" && request.method === "POST") {
      const chunks: Buffer[] = [];
      let length = 0;
      for await (const chunk of request) { length += chunk.length; if (length > 16_384) { sendJson(response, 413, { detail: "Request is too large" }); return; } chunks.push(chunk); }
      let credentials: { email?: string; password?: string };
      try { credentials = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { sendJson(response, 400, { detail: "Invalid request" }); return; }
      const address = String(request.headers["x-real-ip"] ?? request.socket.remoteAddress ?? "unknown").slice(0, 100);
      const emailKey = String(credentials.email ?? "").trim().toLowerCase().slice(0, 254);
      const remote = `${address}:${emailKey}`;
      if (loginAttempts.size > 5000) for (const [key, value] of loginAttempts) if (value.reset <= Date.now()) loginAttempts.delete(key);
      const attempt = loginAttempts.get(remote);
      if (attempt && attempt.reset > Date.now() && attempt.count >= 10) { sendJson(response, 429, { detail: "Too many sign-in attempts. Try again later." }); return; }
      const result = await backendRequest("/internal/auth/login", "POST", credentials);
      const payload = await result.json().catch(() => ({}));
      if (!result.ok) {
        if (result.status === 401) loginAttempts.set(remote, { count: (attempt?.reset || 0) > Date.now() ? (attempt?.count ?? 0) + 1 : 1, reset: attempt?.reset && attempt.reset > Date.now() ? attempt.reset : Date.now() + 15 * 60 * 1000 });
        sendJson(response, result.status, payload); return;
      }
      loginAttempts.delete(remote);
      const key = randomBytes(32).toString("base64url");
      sessions.set(key, { user: payload as User, expires: Date.now() + 12 * 60 * 60 * 1000 });
      response.setHeader("Set-Cookie", sessionCookie(key, Boolean(secure)));
      sendJson(response, 200, payload);
      return;
    }
    if (authEnabled && path === "/api/auth/logout" && request.method === "POST") {
      const session = sessionFor(request.headers.cookie);
      if (session) sessions.delete(session.key);
      response.setHeader("Set-Cookie", sessionCookie("", Boolean(secure), true));
      sendJson(response, 200, { ok: true });
      return;
    }
    if (authEnabled && path === "/api/auth/me" && request.method === "GET") {
      const session = sessionFor(request.headers.cookie);
      if (!session) { sendJson(response, 401, { detail: "Authentication required" }); return; }
      const result = await backendRequest("/internal/auth/session", "GET", undefined, session.value.user);
      if (!result.ok) { sessions.delete(session.key); response.setHeader("Set-Cookie", sessionCookie("", Boolean(secure), true)); sendJson(response, result.status, await result.json().catch(() => ({}))); return; }
      const user = await result.json() as User;
      session.value.user = user;
      sendJson(response, 200, user);
      return;
    }
    const session = authEnabled ? sessionFor(request.headers.cookie) : undefined;
    const publicAuthRoute = authEnabled && path === "/api/auth/password" && request.method === "POST";
    if (authEnabled && !session && !publicAuthRoute) { sendJson(response, 401, { detail: "Authentication required" }); return; }
    if (authEnabled && session?.value.user.must_change_password && path !== "/api/auth/password" && path !== "/api/auth/logout") {
      sendJson(response, 403, { detail: "Change your temporary password to continue" }); return;
    }
    if (!authEnabled) {
      const provided = Buffer.from(request.headers.authorization ?? "");
      if (provided.length !== expected.length || !timingSafeEqual(provided, expected)) {
        sendJson(response, 401, { detail: "Authentication required" }); return;
      }
    }
    if (authEnabled && path.startsWith("/api/auth/")) {
      if (!session) { sendJson(response, 401, { detail: "Authentication required" }); return; }
      const rest = path.slice("/api/auth".length);
      const allowed = (request.method === "GET" && ["/users", "/projects", "/teams"].includes(rest)) ||
        (request.method === "POST" && ["/users", "/teams", "/password"].includes(rest)) ||
        (request.method === "PATCH" && (/^\/users\/[0-9a-f]{32}$/.test(rest) || /^\/teams\/[0-9a-f]{32}$/.test(rest))) ||
        (request.method === "DELETE" && /^\/teams\/[0-9a-f]{32}$/.test(rest));
      if (!allowed) { sendJson(response, 404, { detail: "Unknown endpoint" }); return; }
      const target = rest === "/password" ? "/internal/auth/password" : `/internal/auth${rest}`;
      let body: unknown;
      if (request.method !== "GET" && request.method !== "DELETE") {
        const chunks: Buffer[] = []; let length = 0;
        for await (const chunk of request) { length += chunk.length; if (length > 32_768) { sendJson(response, 413, { detail: "Request is too large" }); return; } chunks.push(chunk); }
        try { body = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { sendJson(response, 400, { detail: "Invalid request" }); return; }
      }
      const result = await backendRequest(target, request.method ?? "GET", body, session.value.user);
      const responseBody = await result.json().catch(() => ({}));
      sendJson(response, result.status, responseBody);
      return;
    }

    if (path === basePath || path.startsWith(`${basePath}/`)) {
      // The listener uses its own service credential to reach Python.
      delete request.headers.authorization;
      await copilot(request, response);
      return;
    }

    const read = request.method === "GET" && (
      ["/api/v1/agent/state", "/api/v1/health", "/api/v1/events", "/api/v1/audit/download",
        "/api/v1/approvals"].includes(path) ||
      /^\/api\/v1\/approvals\/[0-9a-f]{32}$/.test(path) || path === "/api/v1/incident-assignment"
    );
    const write = (request.method === "POST" && (
      /^\/api\/v1\/(actions|queries)\/[a-z_]+$/.test(path) ||
      /^\/api\/v1\/approvals\/[0-9a-f]{32}\/decision$/.test(path)
    )) || (request.method === "PUT" && path === "/api/v1/incident-assignment");
    if (!read && !write) {
      sendJson(response, 404, { detail: "Unknown endpoint" });
      return;
    }

    const chunks: Buffer[] = [];
    let length = 0;
    if (write) {
      for await (const chunk of request) {
        length += chunk.length;
        if (length > 131072) {
          response.setHeader("Connection", "close");
          sendJson(response, 413, { detail: "Request is too large" });
          return;
        }
        chunks.push(chunk);
      }
    }
    const abort = new AbortController();
    response.once("close", () => abort.abort());
    const target = new URL(path, backend);
    target.search = new URL(request.url ?? "/", backend).search;
    const proxyHeaders: Record<string, string> = { Authorization: expected.toString(), "Content-Type": "application/json" };
    if (session) proxyHeaders["X-Atandra-Identity"] = signedIdentity(session.value.user);
    const upstream = await fetch(target, {
      method: request.method,
      headers: proxyHeaders,
      body: write ? Buffer.concat(chunks) : undefined,
      signal: path === "/api/v1/events"
        ? abort.signal
        : AbortSignal.any([abort.signal, AbortSignal.timeout(180_000)]),
      redirect: "error",
    });
    for (const name of ["content-type", "content-disposition", "x-accel-buffering"]) {
      const value = upstream.headers.get(name);
      if (value) response.setHeader(name, value);
    }
    response.setHeader("Cache-Control", "no-store");
    response.writeHead(upstream.status);
    if (upstream.body) {
      await pipeline(Readable.fromWeb(upstream.body), response);
    } else {
      response.end();
    }
  } catch (error) {
    if (response.destroyed) return;
    console.error("Atandra gateway request failed", error instanceof Error ? error.name : "");
    if (response.headersSent) {
      response.destroy();
    } else {
      sendJson(response, 502, { detail: "Atandra backend unavailable" });
    }
  }
});

server.listen(port, host, () => {
  console.log(`Atandra CopilotKit Runtime at http://${host}:${port}${basePath}`);
});
