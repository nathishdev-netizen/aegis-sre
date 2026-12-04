# Aegis React workspace

The React dashboard connects to the local CopilotKit Runtime gateway and Python Aegis service. Use it to watch sources, inspect runs and incidents, investigate in chat, and review changes. All operator decisions use the backend approval API.

## Run locally

Requires Node 24+ and Python 3.10+. Follow the [backend startup guide](../docs/backend-agent-integration-plan.md#run-the-local-backend) to configure the two local tokens, start Python on port 8601, and start the gateway on port 8200. For a first session, configure Shipyard:

```dotenv
AEGIS_AGENT_SOURCES='{"shipyard":"examples/shipyard.log"}'
```

From the repository root:

```sh
npm ci --prefix frontend
npm run dev --prefix frontend
```

Open http://127.0.0.1:5173. The local Vite server reads `AEGIS_OPERATOR_TOKEN` from the repository’s `.env` and authenticates same-origin requests to the gateway. The browser connects automatically. Keep the token as `AEGIS_OPERATOR_TOKEN` so it stays server-side. Restart Vite and the backend services after changing the tokens. Set `AEGIS_GATEWAY_PORT` in `.env` if you run the gateway on a different port.

Configure model providers and model names in the Python backend environment. `LOG_AGENT_MODEL` selects the chat and run summary model. The live headline uses the same model by default and accepts `LOG_AGENT_HEADLINE_MODEL` as an override. `AEGIS_PROFILE` and `AEGIS_MODEL_<TASK>` select models for governed reasoning tasks such as incident investigations. See [`.env.example`](../.env.example) for the server variables.

Try **Sources → Watch file → Review action → Approve**. Open Runs or Incidents once data arrives. Click the floating Aegis icon to open the message bar. Focus **Message Aegis** to see suggestions. The latest reply appears above the bar. Use the expand icon for the full thread, or the down arrow to hide the bar. Try `incidents` or enter `watch shipyard` to request a source change for review. You can find the same request under Reviews. Model-backed investigation and fix drafting use the existing Aegis model configuration. The sample source, telemetry, run evidence and approval flow work without a model key.

## Build

```sh
npm run build --prefix frontend
npm run preview --prefix frontend
```

The build goes to `frontend/dist`. The local preview serves it on port 4173 with the same gateway proxy. For separate hosting, the HTTPS proxy needs SPA fallback and must authenticate the user before forwarding `/api` with the server-held operator token. Preserve streaming for `/api/v1/events` and CopilotKit runs. This release uses the single-operator backend.
