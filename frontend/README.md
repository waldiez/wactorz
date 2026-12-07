# Wactorz Frontend

Vite + TypeScript single-page application that visualises a running Wactorz agent system.
Renders a live dashboard as HTML/CSS card components driven by real-time server-push.

## Stack

| Layer     | Library                                   | Purpose                                         |
| --------- | ----------------------------------------- | ----------------------------------------------- |
| Transport | WebSocket (native)                        | One `/ws` connection: live server events + chat |
| IDs       | vendored HLC-WID (`src/vendor/hlcWid.ts`) | Time-ordered collision-resistant IDs            |
| Build     | Vite 8 + TypeScript 6                     | Strict mode, ES2022 target                      |

## Directory layout

```text
frontend/
├── src/
│   ├── main.ts            # Entry point: builds the app and starts it
│   ├── app.ts             # createApp — wires transports → store + UI
│   ├── events.ts          # Typed app event bus over document CustomEvents (emit/listen + AppEventMap)
│   ├── router.ts          # The open view in the address hash (#/feed, #/chat/weather); Back between views
│   ├── ids.ts             # uid() for element and message ids
│   ├── safeStorage.ts     # localStorage wrapper with fallback-safe reads
│   ├── types/             # Shared types: agent.ts, feed.ts, ws.ts, global.d.ts (Window augmentation)
│   ├── time.ts            # toMs() epoch→ms helper
│   ├── config/            # App-level config: fetches /api/config, seeds safeStorage
│   │   └── serverConfig.ts
│   ├── ext/               # Extensions — self-contained feature modules (mirrors backend wactorz/ext/)
│   │   ├── panels/        # Packages' tabs: loads each one's script when it opens (PanelHost)
│   │   └── tts/           # TTS extension: TTSManager, types, register()
│   │       ├── index.ts
│   │       ├── TTSManager.ts
│   │       └── types.ts
│   ├── agents/            # Agent-state store + logic: AgentStore, mapping, naming, deletionGuard
│   ├── chat/              # The chat's state, no DOM: ChatLog, the one writer of its messages
│   ├── io/                # IO/transport: WSClient (the /ws connection), ServerEventRouter
│   │                      #   (topic→typed-event decoder), IOManager,
│   │                      #   AmbientManager, logger; api.ts, the one caller of
│   │                      #   fetch, and the *Api readers built on it
│   ├── ui/                # HTML/CSS card components (no framework); ui/chat/, overview/, feed/,
│   │                      #   models/, inbox/ are its views and ui/shell/ what surrounds them;
│   │                      #   dom.ts builds elements and their ARIA, testIds.ts lists the test ids
│   ├── styles/            # Global CSS (base, cards, chat, dashboard, …); app.css is the entry
│   ├── vendor/            # Third-party code kept in the tree (hlcWid)
│   └── __tests__/         # Vitest unit tests (happy-dom)
│       └── ext/tts/       # Mirror of ext/ structure for extension tests
├── public/                # Static assets (icons, sw.js, webmanifest)
├── index.html
├── vite.config.ts         # Dev proxy → :8888 (REST + WS); build → ../static/app
├── vitest.config.ts       # Coverage floors (gated in CI)
└── tsconfig.json          # Strict, noUncheckedIndexedAccess, exactOptionalPropertyTypes
```

## Quick start

```bash
# From repo root — install + start Vite dev server
make install-frontend
make dev-ui          # needs mosquitto already running (make dev)

# Or directly
cd frontend
bun install
bun run dev          # http://localhost:3000
```

## Available scripts

| Script                 | What it does                                                          |
| ---------------------- | --------------------------------------------------------------------- |
| `bun run dev`          | Vite dev server on :3000, proxying `/api`, `/ws` to :8888             |
| `bun run build`        | TypeScript check + Vite bundle → `../static/app`                      |
| `bun run preview`      | Serve the production bundle locally                                   |
| `bun run typecheck`    | `tsc --noEmit` only                                                   |
| `bun run lint`         | typecheck + Prettier check + ESLint + markdownlint (what CI runs)     |
| `bun run fmt`          | Prettier write over `src/**/*.{ts,tsx,css,json}`                      |
| `bun run markdownlint` | markdownlint-cli2 `--fix` over `*.md` (`:check` variant is in `lint`) |
| `bun run test`         | Vitest unit tests (happy-dom)                                         |
| `bun run coverage`     | Vitest with coverage; **fails below the gated thresholds**            |
| `bun run docs`         | TypeDoc → `../site/api/js`                                            |

## Testing

Unit tests run on [Vitest](https://vitest.dev) in a `happy-dom` environment — no browser required:

```bash
bun run test         # run once
bun run test:watch   # watch mode
bun run coverage     # run with a coverage report
```

Coverage thresholds live in `vitest.config.ts` and **gate CI**: `bun run coverage`
fails if any metric drops below the floor. The floor is ratcheted up as coverage grows — raise it,
never lower it. New components and bug fixes should ship with a test in `src/__tests__/`.

## Event bus

Across component trees, components communicate through **DOM `CustomEvent`s**; inside one, a parent
hands its child a host interface. The state they share lives in models that hold no DOM —
`AgentStore` for the agents and nodes, `ChatLog` for the messages — and a view reads a model and is told of its
changes (`AgentStore.subscribe`); it never keeps a copy of its own.
Use the typed helpers in `src/events.ts`: `emit(type, detail)` to dispatch and `listen(type, handler)` to
subscribe. `AppEventMap` there is the single source of truth for every event name and its payload (the table
below mirrors it); add new events to that map so dispatch and handlers stay type-checked.

| Event                  | Direction                                                      | Payload                                                                |
| ---------------------- | -------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `af-agent-command`     | CardDashboard → app.ts (WSClient)                              | `{ command, agentId }`                                                 |
| `af-send-message`      | DashboardChat → app.ts (IOManager)                             | `{ id, content, target, name, answerer, attachments }` (ids)           |
| `af-feed-push`         | IOManager / app.ts / ui/chatIngress → CardDashboard            | `{ item: FeedItem }`                                                   |
| `af-chat-message`      | ui/chatIngress → DashboardChat                                 | `{ msg: ChatMessage }`                                                 |
| `af-stream-chunk`      | IOManager → DashboardChat                                      | `{ chunk, from, agentId, text, turnId }`                               |
| `af-stream-end`        | IOManager → DashboardChat                                      | `{ text, from, agentId, turnId }`                                      |
| `af-socket`            | io/connection → DashboardChat                                  | `{ open }`                                                             |
| `af-turn`              | DashboardChat → iobar                                          | `{ agent, queued }`                                                    |
| `af-turn-reached`      | WSClient → DashboardChat                                       | `{ id, agentId, name }` (the agent the person's message `id` reached)  |
| `af-turn-ended`        | WSClient → DashboardChat                                       | `{ turnId, agentId }` (the turn answering message `turnId` is over)    |
| `af-config-loaded`     | config/serverConfig → CardDashboard                            | _(none)_                                                               |
| `af-connection-status` | io/connection → CardDashboard                                  | `{ status: "live" \| "connecting" \| "disconnected" }`                 |
| `af-attachment-added`  | DropZone / chatIobar → DashboardChat                           | `{ attachment }`                                                       |
| `af-send-failed`       | IOManager → DashboardChat                                      | `{ id, content, target }`                                              |
| `af-reset-chat`        | WSClient → DashboardChat                                       | `{ agent: string \| null }`                                            |
| `af-agents-settled`    | WSClient → CardDashboard                                       | `{ reason: "reset" \| "deleted" }`                                     |
| `af-clear-feed`        | WSClient / app.ts → CardDashboard                              | _(none)_                                                               |
| `af-wipe-all`          | WSClient / app.ts → CardDashboard                              | `{ survivors }` (ids of the agents still running)                      |
| `af-answer-option`     | chatThread / questionToast → app.ts (WSClient), DashboardChat  | `{ id, agentId, option, index }`                                       |
| `af-pick-address`      | chatThread → DashboardChat                                     | `{ id, address }` (one of the addresses the reply `id` offered)        |
| `af-answered`          | app.ts → DashboardChat                                         | `{ id, option, closed? }`                                              |
| `af-model-pointer`     | app.ts (ServerEventRouter) → CardDashboard (Models view)       | `{ name, pointer }` (a stored model's pointer moved, from anywhere)    |
| `af-questions-listed`  | app.ts → DashboardChat, CardDashboard (Inbox)                  | `{ open, answered, listed? }` (`listed` absent when the read failed)   |
| `af-question-book`     | app.ts (ServerEventRouter) → CardDashboard (Inbox)             | `{ agentId, questions }` (an agent's book changed)                     |
| `af-app-log`           | WSClient → appLogFeed                                          | `{ entries }`                                                          |
| `af-route`             | router → CardDashboard                                         | `{ view, path }` (the address changed)                                 |
| `af-view-changed`      | CardDashboard / viewRoutes → router                            | `{ view, path }` (the dashboard moved)                                 |
| `af-register-view`     | an extension → CardDashboard                                   | `{ key, icon, label, build }` (a view of its own)                      |
| `af-register-settings` | an extension → CardDashboard (Settings)                        | a `SettingsSection` (`types/settings.ts`), at `#/settings/<key>`       |
| `af-mute-changed`      | soundMute → AmbientManager, TTS, CardDashboard (the speaker)   | `{ muted }`                                                            |
| `af-sound-changed`     | Settings → Sound → CardDashboard (the speaker)                 | _(none)_                                                               |
| `af-theme-changed`     | Settings → Theme → the theme follower (`ui/shell/theme`)       | _(none)_                                                               |
| `tts-voices-loaded`    | TTSManager → Settings → Sound                                  | `{ voices }`                                                           |
| `tts-audio-start`      | TTSManager → AmbientManager                                    | _(none)_                                                               |
| `tts-audio-end`        | TTSManager → AmbientManager                                    | _(none)_                                                               |
| `tts-stop`             | DashboardChat → TTSManager                                     | _(none)_ (the turn was stopped)                                        |
| `tts-notify`           | IOManager → TTSManager                                         | `{ text, from? }`                                                      |

## Server events consumed

Live activity arrives as `server_event` frames over `/ws` (the backend relays them from
MQTT server-side); `ServerEventRouter` decodes each by its topic key into a typed event:

```text
agents/{id}/heartbeat   agents/{id}/status    agents/{id}/spawn
agents/{id}/chat        agents/{id}/alert     agents/{id}/metrics
agents/{id}/logs        agents/{id}/completed
nodes/{node}/heartbeat  system/health         system/host    system/qa-flag
```

## Adding a new UI component

1. Create `src/ui/MyComponent.ts`
2. Instantiate in `createApp` in `app.ts`
3. Subscribe to relevant events via `listen(type, handler)` from `src/events.ts`
4. Fire events via `emit(type, detail)` rather than calling methods on other components directly
   (add the event to `AppEventMap` first)
5. Add a unit test in `src/__tests__/` (coverage is gated in CI)
6. Run `bun run lint && bun run test` — both must pass before opening a PR

## Adding an extension

Extensions live in `src/ext/<name>/` and mirror the backend's `wactorz/ext/<name>/`.
TTS (`src/ext/tts/`) is the reference implementation. An extension:

1. **Owns its folder** — `index.ts` is the barrel, exporting types + a `register(config)` function
2. **Self-bootstraps** — `register(config)` is called once from `app.ts`; it wires hooks,
   probes the backend, and registers event listeners
3. **Talks via the event bus** — never imports other extensions directly; emits/receives
   typed events on `AppEventMap` (`src/events.ts`)
4. **Reads config from safeStorage** — `/api/config` results are seeded by
   `config/serverConfig.ts`; register your extension's fields from the barrel via
   `registerConfigEntry()` at module load
5. **Registers custom icons** via `registerIcon(name, svgPaths)` from
   `ui/shell/icons.ts` before asking for its view with `af-register-view` — core never needs to
   know your icon names
6. **Adds its settings as a section of Settings**, if it has any — `af-register-settings` with a
   `SettingsSection` (`types/settings.ts`), built from the rows in `ui/settings/layout.ts` so it
   looks like the dashboard's own, and saying where its values are kept (`scope`). A package's
   tab does not do this itself: it declares its settings on the server, and `ext/panels` draws
   the section and keeps the values (`docs/extensions.md`)
7. **Tests mirror the layout** — `src/__tests__/ext/<name>/`

See [CONTRIBUTING.md](./CONTRIBUTING.md) for the full guide: style/JSDoc rules, the
PR checklist, and the branch target (`dev`).

## Proxy configuration

During development, Vite proxies:

| Path   | Target           | Protocol  |
| ------ | ---------------- | --------- |
| `/api` | `localhost:8888` | HTTP      |
| `/ws`  | `localhost:8888` | WebSocket |

Both proxy to the backend monitor server on `:8888` (see `vite.config.ts`).
Set `VITE_OPEN=true` to auto-open the browser on `bun run dev`.

## Deployment modes

The same bundle serves two targets, distinguished at runtime:

| Mode                  | How API/WS URLs resolve                                                                                         |
| --------------------- | --------------------------------------------------------------------------------------------------------------- |
| Standalone            | Paths are root-relative (`/api`, `/ws`)                                                                         |
| Home Assistant add-on | The Python add-on injects `window.__WACTORZ_INGRESS_PATH`; all API/WS URLs are rebased onto that ingress prefix |

`__WACTORZ_INGRESS_PATH` is typed in `src/types/global.d.ts` and read wherever a
same-origin URL is built (e.g. `app.ts`, `chatHistory.ts`, `popovers.ts`).
It defaults to `""`, so standalone builds need no configuration.

The dashboard does **not** talk to Home Assistant directly: the "Devices" nav button
links out to the HA UI (new tab) using the `ha.url` from `/api/config`. No HA token
ever reaches the browser. HA entity activity still reaches the feed via the
`ha-state-bridge-agent` over MQTT (`homeassistant/state_changes/#`).

The backend subscribes server-side to `agents/#`, `system/#`, `nodes/#`, and
`homeassistant/state_changes/#` and relays them to the browser as `server_event`
frames. `ServerEventRouter` routes most topics to typed events; feed-only agent
topics (e.g. `actuations`, `anomaly`) ride the `raw` catch-all and are mapped to
feed rows by the extensible `rawFeedItem` registry in `agents/mapping.ts` — add a
topic there without touching the router.

## Gated UI

Attachments (drag-drop + paste) are optional per deployment, so they are switched at
runtime, from the server, and **not** by a build-time flag. The server only
registers `/api/upload` when it has uploads on, so the browser asks rather than
assumes: the `uploads.enabled` field of `/api/config` is seeded into
`wactorz-uploads-enabled` and read by `uploadsEnabled()`.

A build genuinely cannot know the answer here — one bundle is served by
deployments that differ, and the committed `static/app` goes to all of them. Set
`WACTORZ_UPLOADS` on the backend; the UI follows it.
