import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv, type ProxyOptions } from "vite";
import react from "@vitejs/plugin-react";

const repoRoot = fileURLToPath(new URL("../", import.meta.url));

export default defineConfig(({ mode }) => {
  const { ATANDRA_OPERATOR_TOKEN, ATANDRA_GATEWAY_PORT = "8200", ATANDRA_FRONTEND_PORT = "5173" } = loadEnv(mode, repoRoot, ["ATANDRA_OPERATOR_TOKEN", "ATANDRA_GATEWAY_PORT", "ATANDRA_FRONTEND_PORT"]);
  const api: ProxyOptions = {
    target: `http://127.0.0.1:${ATANDRA_GATEWAY_PORT}`,
    // Only a local, same-origin request may borrow the operator credential.
    bypass({ headers, socket }) {
      const { host, origin, "sec-fetch-site": site } = headers;
      if (socket.remoteAddress !== "127.0.0.1" || !host || !/^(?:127\.0\.0\.1|localhost)(?::\d+)?$/.test(host) ||
        (origin && origin !== `http://${host}`) || (site && site !== "same-origin" && site !== "none")) return false;
    },
    configure(proxy) {
      proxy.on("proxyReq", (request) => {
        if (ATANDRA_OPERATOR_TOKEN) request.setHeader("Authorization", `Bearer ${ATANDRA_OPERATOR_TOKEN}`);
      });
    },
  };
  const local = { host: "127.0.0.1", strictPort: true, cors: false, proxy: { "^/api(?:/|$)": api } };
  return { plugins: [react()], server: { ...local, port: Number(ATANDRA_FRONTEND_PORT) }, preview: { ...local, port: 4173 } };
});
