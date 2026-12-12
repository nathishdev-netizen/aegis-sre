import { timingSafeEqual } from "node:crypto";
import { createServer } from "node:http";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import type { ServerResponse } from "node:http";
import { HttpAgent } from "@ag-ui/client";

process.env.COPILOTKIT_TELEMETRY_DISABLED ??= "true";
const { CopilotRuntime, InMemoryAgentRunner } = await import("@copilotkit/runtime/v2");
const { createCopilotNodeListener } = await import("@copilotkit/runtime/v2/node");

const operatorToken = process.env.AEGIS_OPERATOR_TOKEN ?? "";
const gatewayToken = process.env.AEGIS_GATEWAY_TOKEN ?? "";
if (operatorToken.length < 32 || gatewayToken.length < 32 || operatorToken === gatewayToken) {
  throw new Error("Configure two distinct Aegis tokens of at least 32 characters");
}

const port = Number(process.env.AEGIS_GATEWAY_PORT ?? 8200);
const backendPort = Number(process.env.AEGIS_AGENT_PORT ?? 8601);
for (const value of [port, backendPort]) {
  if (!Number.isInteger(value) || value < 1 || value > 65535) {
    throw new Error("Aegis ports must be integers from 1 to 65535");
  }
}
const host = process.env.AEGIS_GATEWAY_HOST ?? "127.0.0.1";
const backendUrl = new URL(process.env.AEGIS_AGENT_URL ?? `http://127.0.0.1:${backendPort}`);
if (!["http:", "https:"].includes(backendUrl.protocol) || backendUrl.username || backendUrl.password ||
    backendUrl.pathname !== "/" || backendUrl.search || backendUrl.hash) {
  throw new Error("AEGIS_AGENT_URL must be an HTTP(S) origin without credentials or a path");
}
const backend = backendUrl.origin;
const basePath = "/api/copilotkit";
const runtime = new CopilotRuntime({
  identifyUser: () => ({ id: "local-operator", name: "Local operator" }),
  agents: {
    aegis: new HttpAgent({
      url: `${backend}/internal/ag-ui/aegis`,
      headers: { Authorization: `Bearer ${gatewayToken}` },
    }),
  },
  runner: new InMemoryAgentRunner(),
});
const copilot = createCopilotNodeListener({ runtime, basePath });
const expected = Buffer.from(`Bearer ${operatorToken}`);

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
  const provided = Buffer.from(request.headers.authorization ?? "");
  if (provided.length !== expected.length || !timingSafeEqual(provided, expected)) {
    sendJson(response, 401, { detail: "Authentication required" });
    return;
  }

  try {
    if (path === basePath || path.startsWith(`${basePath}/`)) {
      // The listener uses its own service credential to reach Python.
      delete request.headers.authorization;
      await copilot(request, response);
      return;
    }

    const read = request.method === "GET" && (
      ["/api/v1/agent/state", "/api/v1/health", "/api/v1/events", "/api/v1/audit/download",
        "/api/v1/approvals"].includes(path) ||
      /^\/api\/v1\/approvals\/[0-9a-f]{32}$/.test(path)
    );
    const write = request.method === "POST" && (
      /^\/api\/v1\/(actions|queries)\/[a-z_]+$/.test(path) ||
      /^\/api\/v1\/approvals\/[0-9a-f]{32}\/decision$/.test(path)
    );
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
    const upstream = await fetch(target, {
      method: request.method,
      headers: { Authorization: expected.toString(), "Content-Type": "application/json" },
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
    console.error("Aegis gateway request failed", error instanceof Error ? error.name : "");
    if (response.headersSent) {
      response.destroy();
    } else {
      sendJson(response, 502, { detail: "Aegis backend unavailable" });
    }
  }
});

server.listen(port, host, () => {
  console.log(`Aegis CopilotKit Runtime at http://${host}:${port}${basePath}`);
});
