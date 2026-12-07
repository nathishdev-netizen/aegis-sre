# Aegis React workspace

The React dashboard connects to the local CopilotKit Runtime gateway and Python Aegis service. Use it to watch sources, inspect runs and incidents, investigate in chat, and review changes. All operator decisions use the backend approval API.

## Run locally

Requires Node 24+ and Python 3.10+. Follow the [local and server deployment guide](../docs/local-and-server-deployment.md#local-setup) to configure the two local tokens, start Python on port 8601, and start the gateway on port 8200. For a first session, configure Shipyard:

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

The workspace opens on **Ask Aegis**, a single question bar. Type or say a question, such as "did any order complete without reserving stock?", and the page builds the answer as a case file: a finding, the runs behind it drawn as step strips, a comparison with a healthy run, the cited log lines, and numbered next steps. Each answer opens with the steps Aegis took to reach it. The page also lists what Aegis has noticed without being asked, and new problems in the live stream raise an "Aegis noticed" card wherever you are. Follow-up suggestions appear under each answer, and the arrows above it page back through earlier questions. With no source attached, ask to watch one, or enter `watch shipyard`. Approve the request in the review dialog or under Reviews.

Every dashboard view still works by hand. On Runs, Incidents and their detail pages, **Ask Aegis** answers beside the view, about the run or incident you have open. **Add to report** works from both the case file and the dashboard, and **Report** collects everything added for export as PDF or Markdown. An action proposed in an answer opens the same review dialog as the dashboard control. The planner answers common questions from the logs without a model key. Model-backed explanation, investigation and fix drafting use the existing Aegis model configuration. See [the case file architecture](../docs/case-file-architecture.md) for how the pieces connect.

### White-label branding

Each deployment's look comes from [`public/brand.json`](public/brand.json):

```json
{ "name": "Aegis", "tagline": "Reliability agent", "preset": "graphite", "accent": "#2f5bd3", "logo": "https://…/logo.svg" }
```

`preset` is one of the vibrant two-colour themes: `electric` (blue into cyan), `sunrise` (rose into amber), `lagoon` (teal into green) or `berry` (pink into purple). It can also be one of the calm ones: `graphite` (black and grey), `harbor` (white with azure) or `pine` (mint-white with teal). `accent` is optional and replaces the theme's colour, and `accent2` adds a second colour that blends with it. Every accent shade and its dark-mode version is derived from it, with text kept readable. `logo` is optional and replaces the mark in the sidebar. The product name appears wherever the assistant is named.

To show a client the options, open **Appearance** (the palette button in the top bar). Switch themes, try an accent colour, rename the product, and then **Copy brand.json** to hand over. Choices made there are kept in that browser only. **Reset to the client default** returns to the deployment's file.

### Voice and theme

Use the microphone button in the message bar to ask by voice. Aegis sends the question when you stop talking and reads the reply aloud. Use the speaker toggle in the conversation header to read every reply aloud, or the speaker on a single reply. Voice input uses the browser's Web Speech API: it works in Chrome, Edge and Safari, and the button is hidden where it is unavailable. Chrome and Edge send dictated audio to their speech service, so don't dictate anything you wouldn't send there. Spoken replies use the system voices and stay on the device. The moon and sun button in the top bar switches between light and dark themes. The workspace follows the system theme until you choose one.

## Build

```sh
npm run build --prefix frontend
npm run preview --prefix frontend
```

The build goes to `frontend/dist`. The local preview serves it on port 4173 with the same gateway proxy. For separate hosting, the HTTPS proxy needs SPA fallback and must authenticate the user before forwarding `/api` with the server-held operator token. Preserve streaming for `/api/v1/events` and CopilotKit runs. This release uses the single-operator backend.
