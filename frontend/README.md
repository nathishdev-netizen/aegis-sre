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

### Connectors

Connect a project's telemetry from **Manage → Connectors → Add connector**, without editing `.env` or restarting. Each connector is its own Aegis project with its own credentials, so several projects can be connected side by side.

- **Opik**: enter the workspace and API key, and a project, or leave the project blank to read every project in the workspace. Leave the URL blank for Opik Cloud, or enter a self-hosted URL such as `http://localhost:5173/api`, which needs no key. Each finished trace becomes one run, one line per step, with model, tokens, cost and errors. Each kind of run is its own service. With every project, a service is named `<project>.<run type>`, for example `paideia-chatbot.chatbot`, so **Discover services** lists every service of every project from the last week. Use *Rename services* to give trace names readable service names, for example `LangGraph=chatbot`. Trace inputs and outputs are never copied, because they hold what end users typed.
- **SigNoz**: enter the URL and API key.
- **MCP**: any MCP server that returns logs. Pick a preset or enter the command and the tool that returns log records. The secret goes into the environment variable you name, for that connector only, and other settings go in *Environment*.
  - **Opik (MCP server)** preset: enter the workspace and API key, and a project or blank for every project. Aegis runs `uvx opik-mcp` and reads the same projects, runs, steps and services as the **opik** type, through Comet's own server. The server reports times to the second, so step times are less precise than the **opik** type's.
  - **SigNoz (MCP server)** preset: needs the `signoz-mcp-server` program on the server's PATH.

The review shows every parameter, and for an MCP connector, the exact command it will run. The secret is never part of the review. It stays in memory until you decide, and approving saves it to `~/.aegis/providers.json`, which only your user can read. Rejecting, expiring or restarting discards it. The chat can't add connectors.

After approval, use **Check**, **Discover services** and **Watch** on the connector.

### Repositories

Add code from **Sources → Repositories → Add repository**, without editing `.env` or restarting:

- **local**: the full path of a folder on the server. Aegis reads it where it is.
- **git**: a URL (https, ssh or file) and an optional branch. Aegis clones it into `~/.aegis/repos/<name>`, so your own copies are never touched, and **Update** pulls new commits into that clone. A private repository takes an access token. Like a connector's key, it never appears in the review, is passed to git only through its environment, and is stored owner-only.

Repositories are **read-only by default**: Analyze, Generate brief and Draft a fix only read. **Apply patch** is refused unless the repository was added with *Allow Apply patch to write*. For a local folder, the review says whether it has uncommitted changes. **Remove** deletes only Aegis's own clone, never a folder you added. Repositories set in `AEGIS_AGENT_REPOS` still work and are managed there.

### White-label branding

Each deployment's look comes from [`public/brand.json`](public/brand.json). Atandra is the default brand:

```json
{ "name": "Atandra", "tagline": "From alert to answer.", "preset": "atandra" }
```

`preset` is one of the vibrant two-colour themes: `electric` (blue into cyan), `sunrise` (rose into amber), `lagoon` (teal into green) or `berry` (pink into purple). It can also be one of the calm ones: `graphite` (black and grey), `harbor` (white with azure) or `pine` (mint-white with teal), or the `atandra` brand kit described below. `accent` is optional and replaces the theme's colour, and `accent2` adds a second colour that blends with it. Every accent shade and its dark-mode version is derived from it, with text kept readable. `logo` is optional and replaces the mark in the sidebar. Add `logoDark` for a version drawn for dark themes, and set `wordmark` to `true` when the logo spells the name, so the sidebar doesn't repeat it. `favicon` replaces the browser tab icon. The product name appears wherever the assistant is named.

#### Atandra

`atandra` is a full brand kit built from the Atandra brand package in `ds/atandra-brand`. It sets the Dusk palette (aubergine ink on lilac paper, inverted in dark mode) and the kit's status colours. Its second colour is the kit's Mauve, or Lilac grey in dark mode, so the gradients, waves, rings and glows run aubergine into mauve. Headings use Instrument Serif, text uses IBM Plex Sans, and logs and IDs use IBM Plex Mono. The sidebar shows the Atandra wordmark, the tab uses its favicon, and the assistant's tile is the A with its bindu. Light moves around the A, but the letters never move. While Atandra works, the bindu breathes. A second colour picked in **Appearance** replaces the mauve, to try a stronger partner hue.

The kit also uses the rest of the brand language, always drawn from the workspace's own data:

- **Seismograph:** on the home page, the waves become the seismograph: fine traces with one that moves. The moving trace stays calm until Atandra has noticed something, then carries a spike, and runs faster while Atandra works. It sits above the question, not behind text.
- **Handoff:** the report is called the Handoff, the brand's name for the one-page output. Asking for "the handoff" builds it.
- **Starting up:** the animated wordmark shows while Atandra starts, and the bindu replaces loading spinners.

Every theme shows answers in the brand's SRE drawing style:

- **Stage rail:** each answer shows which of Detect, Impact, Triage and Handoff it covers, worked out from the cards it holds. Select a stage to jump to it.
- **Runs:** each run is drawn as a constellation of its steps. The first skipped or failed step is marked with a point inside a fine ring.
- **Incidents:** each incident's timeline runs along one line, and changes such as deploys and flag flips are marked with dashes.

The kit's sample visuals in `ds/atandra-brand/assets/sre-visuals` are drawing references only. Their numbers are illustrative and never appear in the product.

`texture` (`waves` or `seismograph`), `reportName`, `splash` and `splashDark` can also be set in any `brand.json`.

The Atandra defaults are already in [`public/brand.json`](public/brand.json). To change to another identity, replace that file with its deployment configuration. Fonts are bundled in `src/brands/atandra/`, logos are served from `public/brands/atandra/`, and the type, shape and motion rules are in [`src/brands/atandra/atandra.css`](src/brands/atandra/atandra.css). Two dark-mode status colours are lifted slightly from the kit's values so small status text stays readable.

To show a client the options, open **Appearance** (the palette button in the top bar). Switch themes, try an accent colour, rename the product, and then **Copy brand.json** to hand over. Choices made there are kept in that browser only. **Reset to the client default** returns to the deployment's file.

### Voice and theme

Use the microphone button in the message bar to ask by voice. Aegis sends the question when you stop talking and reads the reply aloud. Use the speaker toggle in the conversation header to read every reply aloud, or the speaker on a single reply. Voice input uses the browser's Web Speech API: it works in Chrome, Edge and Safari, and the button is hidden where it is unavailable. Chrome and Edge send dictated audio to their speech service, so don't dictate anything you wouldn't send there. Spoken replies use the system voices and stay on the device. The moon and sun button in the top bar switches between light and dark themes. The workspace follows the system theme until you choose one.

## Build

```sh
npm run build --prefix frontend
npm run preview --prefix frontend
```

The build goes to `frontend/dist`. The local preview serves it on port 4173 with the same gateway proxy. For separate hosting, the HTTPS proxy needs SPA fallback and must authenticate the user before forwarding `/api` with the server-held operator token. Preserve streaming for `/api/v1/events` and CopilotKit runs. This release uses the single-operator backend.
