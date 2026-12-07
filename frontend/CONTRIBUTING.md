# Contributing to the Wactorz frontend

<!-- markdownlint-disable MD036 -->

## Before you start

- [ ] `bun run typecheck` passes on `dev`
- [ ] `bun run fmt` has been run (Prettier, no manual style arguments)
- [ ] You understand the [event bus](README.md#event-bus): the bus across component trees, a host callback inside one

## PR checklist

> **Branch target:** all branches start from `dev` and all PRs target `dev`.
> Never base on or open a PR against `main` — `main` is for releases only.

### Every PR

- [ ] `bun run lint` — typecheck + Prettier + ESLint + markdownlint all clean (what CI runs)
- [ ] `bun run test` — all unit tests pass
- [ ] New/changed exported functions and public methods have a JSDoc (see [Style guide](#style-guide))
- [ ] `bun run coverage` — meets the gated thresholds (raise them as you add tests, never lower)
- [ ] `make build-frontend`, from the repository root — bundle succeeds, no new chunk-size warnings. Without
      `make`, `bun run build` here does the same when Wactorz is installed editable, as `make install-dev`
      installs it
- [ ] `bun run docs` — TypeDoc builds with no warnings
- [ ] Tested in browser against a live backend (or at minimum the MQTT mock stack)

### New extension

Extensions live in `src/ext/<name>/` and mirror `wactorz/ext/<name>/` on the backend.
TTS (`src/ext/tts/`) is the reference implementation. When adding one:

- [ ] Create `src/ext/<name>/index.ts` — barrel exporting types + a `register(config)` function
- [ ] `register(config)` is called once from `app.ts` during startup; it self-wires hooks,
      probes the backend endpoint, and registers event listeners — no other file imports
      the extension directly
- [ ] Extension talks to other modules **only** via the typed event bus (`AppEventMap` in
      `src/events.ts`) — never imports from other extensions or `ui/` directly
- [ ] Config fields (e.g. `available`, `url`) are registered from the barrel via
      `registerConfigEntry()` from `config/serverConfig.ts` and read from `safeStorage`
- [ ] Custom icons registered via `registerIcon()` from `ui/shell/icons.ts`
      before emitting `af-register-view` for the extension's view — core never imports your icons
- [ ] Unit test in `src/__tests__/ext/<name>/` mirroring the extension layout
- [ ] Extension docs in `backend` and `frontend` READMEs

### New UI component

- [ ] File lives in `src/ui/`
- [ ] Component is a plain class — no framework, no global state
- [ ] Wires events via the typed `emit` / `listen` helpers in `src/events.ts`
- [ ] Cleaned up in a `destroy()` method (remove event listeners)
- [ ] Instantiated in `createApp` in `app.ts`
- [ ] Unit test added in `src/__tests__/` (coverage is gated in CI)
- [ ] What a person acts on or reads has a role and a name (see [Finding elements](#finding-elements))
- [ ] A new view needs nothing for its address: `src/router.ts` gives every view `#/<key>`, an
      extension's included. A view with levels of its own (`#/models/hvac/versions/7`) reads them
      from `Route.path` in `ui/shell/viewRoutes.ts`, and reports where it is with `af-view-changed`
- [ ] `bun run docs` — TypeDoc still builds

### New agent interaction (command / event)

- [ ] New `CustomEvent` name follows the `af-*` prefix convention
- [ ] Event name + payload added to `AppEventMap` in `src/events.ts` (the single
      source of truth for `emit`/`listen` typing); domain payloads (MQTT/WS shapes)
      stay in `src/types/`
- [ ] Sender dispatches the event; receiver only listens — no circular calls
- [ ] Backend counterpart event/command documented in the PR description

### Touching `app.ts` (the composition root)

`app.ts` is wiring only — `createApp` builds the services, derives URLs, and registers
handlers in its `wire*` functions. `src/__tests__/app.test.ts` builds an app of its own for each
test, over fakes, so keep it thin:

- [ ] Handlers stay thin delegators — store call + `pushFeed`/`toast`, nothing more
- [ ] Any decision/transform goes in a tested module (`agents/mapping`,
      `agents/deletionGuard`, `ui/haFeed`, `config/serverConfig`), not inline
- [ ] New transport/app-event handlers go in the right `wire*` function; `start` is what connects
- [ ] `app.test.ts` drives the new handler (fake the transport, invoke the
      registered callback) so coverage stays green

### Touching the feed / CardDashboard

- [ ] Feed items pass through the `SYSTEM_AGENT_NAMES` filter (infrastructure agents are excluded)
- [ ] `canDirectMessage()` used for chat/action button visibility — do not inline the logic
- [ ] `nameFromWid()` used when displaying agent names from raw WID strings
- [ ] `hideHeartbeats` toggle still works correctly

### Touching AgentStore

- [ ] It is a model: no DOM and no `ui/` import (lint enforces the import). Views read it and `subscribe`
- [ ] Records are replaced, never changed in place, so a view holding the old one can tell what changed
- [ ] A name is not an identity: two agents may share one, so look an agent up by id, and by name only
      where several answers are handled (`byName` returns a list)
- [ ] Each change is told once per batch: a new kind of change goes in `AgentChanges`

## Style guide

**TypeScript**

- Strict mode is on — no `any`, no `!` non-null assertions without a comment
- Prefer `const` and immutable patterns
- Inline comments explain *why*, not *what* — only when it would surprise a reader
- Every exported function/const, public class method, and member of an exported
  interface carries a short JSDoc (one or two lines, written for a stranger —
  what it does now, not how it changed, dates, or who touched it).
  `bun run docs` surfaces anything missing.

**DOM**

- Build elements in code with the helpers in `src/ui/dom.ts` (`el`, `button`, `iconButton`, `option`,
  `externalLink`, `named`) — they set text as text, give every button `type="button"`, and keep
  links and form controls consistent. Reach for `document.createElement` only for what they do not
  cover (a tag computed at runtime, `<template>`, `<style>`)
- No `innerHTML` with user-controlled strings (XSS); icon markup from the icon registry is the exception
- Use CSS classes for state (`.active`, `.hidden`) rather than inline styles where possible
- Give assistive technology what it reads with the helpers in `src/ui/dom.ts` rather than
  `setAttribute` by hand: `labelled`, `dialog`, `live`, `list` / `listItem`, `clickable`,
  `expanded`, `pressed`, `focusables`

### Finding elements

Tests find an element the way a person using a screen reader does: by its role and the name
read out for it — `getByRole("button", { name: "Stop weather" })` in the end-to-end harness,
`byRole(root, "button", "Stop weather")` from `src/__tests__/queries.ts` in a unit test. So a
locator that works is also a check that the element is accessible.

Where an element has no such name (a card's state line, a message's sender, the parts of a
toast), mark it with `testId(node, "…")` from `src/ui/dom.ts`. The ids are listed in
`src/ui/testIds.ts`, and `testids.test.ts` checks that list against what
`e2e/harness/browser.py` looks for, in both directions. Never find an element by class: classes
belong to the styles and move with them.

### Accessibility checks

`axe.test.ts` runs [axe](https://github.com/dequelabs/axe-core) on every view of the dashboard
as the page builds it, and the end-to-end suite runs it again in a real browser, where colour
contrast is judged too; the journeys also walk each view with Tab and fail where focus does not
show. A serious or critical finding fails either. One that has to stay for now goes in
`e2e/harness/axe-accepted.json` with its reason.

**Colours** are the tokens in `src/styles/base.css`, named for their jobs, and nothing else:

- A stylesheet names a token, `var(--af-text-muted)`; a module names one with `token("danger")`
  from `src/ui/colour.ts`, and fades one with `faded(colour, 0.3)` (a `color-mix()`, never an
  appended hex alpha). A colour handed in from outside, such as an extension's series, may stay
  a plain value.
- An SVG takes its colour through `element.style` (`path.style.stroke`), not an attribute: an
  attribute cannot read a token.
- `--af-text-dim` is the dimmest text that keeps 4.5:1, so nothing dimmer is used for words.
  White text (`--af-text-on-accent`) sits only on an `-emphasis` fill; a `-solid` fill is for
  strips, bars and dots, and carries no text.
- Pick a token by its job, not by how close its value is: text names a text token (never a
  `-line` or a fill), a control's moving part `--af-control`, the waiting dots `--af-waiting-dot`, and a
  hovered or pressed state a different token from its rest.
- `colourTokens.test.ts` refuses a colour written anywhere else (the avatars' own art in
  `src/ui/avatars/` aside), a token used and not defined, text in a token not made for text, a
  hovered, pressed or focused rule that repeats its resting colour, and any text token under
  4.5:1 on any surface, worked out from the token block itself.

**Talking to the server**

- Every request goes through `src/io/api.ts`: `requestJson` or `requestBytes`, with the address
  from `apiUrl()`. Lint refuses `fetch` anywhere else. They never reject: they answer with an
  `Answer`, the body or why not, so a failure is handled where the call is, in the server's words
- The default timeout suits a read or a small change. A route that is slow when healthy passes its
  own, generous one; `io/resetApi.ts` and `io/uploadsApi.ts` are the examples
- A timed-out change may still have happened: check `timedOut` and do not tell the user it failed
- Readers live in `src/io/`, not `src/ui/`: a view is handed data, it does not go and get it
- `io/`, `config/` and `events.ts` import no view, and core imports no extension; lint enforces both.
  Transport emits an event or takes a callback, and an extension registers what it offers

**Events**

- Inside a component tree a parent hands its child a host interface: that is allowed, and preferred
- The bus is what is required across trees, from transport to UI, and to and from extensions
- Models (`AgentStore`, `ChatLog`) never touch the DOM; a view reads one and subscribes
- Every subscription has an owner that ends it: `Listeners` for a component's, or what `listen()` and
  `WSClient.on()` return. Nothing listens at import: a module offers a method that starts it

## Running the full dev stack

```bash
# Terminal 1 — infrastructure (mosquitto + mock agents)
make dev

# Terminal 2 — Python backend
make run

# Terminal 3 — Vite HMR
cd frontend && bun run dev
```

The browser opens at `http://localhost:3000`.
