# End-to-end journeys

What a person does with Wactorz, done in order against a real install, and read
strictly: a real broker, the application as a process, a node deployed to another
machine over SSH, and a browser.

```bash
make e2e-setup   # once: Playwright, the browser it drives, and the frontend's packages (axe)
make e2e         # needs Docker
```

It starts everything it uses, on ports and in a directory of its own, and reads
nothing of your `.env` or your state, so it runs beside an instance you already
have running.

## What it runs against

| Part | What it is |
| --- | --- |
| Broker | The development stack's mosquitto, taken as it is from `compose.dev.yaml` (`stack/compose.yaml`), with the certificate, node accounts and access list Wactorz generates for it. |
| Application | `python -m wactorz` from this checkout, with an API key, TLS to the broker, an account per node and one deploy target. |
| Node | A container with Python and an SSH server (`stack/node/`). The application deploys the node to it with `/deploy`, from the chat, as it would to a Raspberry Pi. |
| Model | The scripted provider (`LLM_PROVIDER=fake`). `model.py` holds every question a journey asks and its answer. |
| Browser | Chromium through Playwright, headless: one tab, signed in, kept open for the whole run. |

## The two rules

**A journey says what an agent answers, word for word.**
`dashboard.expect("main", "…")` waits for the next message in the thread on
screen, and fails as soon as it is from someone else or says something else,
quoting it. `expect_like` takes a pattern, for a message with a part that
differs between runs; it is not a way to stop reading.

**After every journey, nothing may have happened that nobody asked for.** The
guard (`harness/guard.py`) fails the journey on:

- an agent message, in any agent's thread, that no journey claimed;
- an agent answering with the scripted model's "no script" sentence;
- a line at ERROR or above, or a traceback, in the backend's console;
- an error on the page's console, or an exception nothing caught;
- an error toast.

A journey that provokes one of these on purpose says which, with
`unexpected.allow(pattern)`, beside the reason.

## Accessibility

A journey checks the page with [axe](https://github.com/dequelabs/axe-core) where
it shows something new: every view, a conversation, the feed with entries in it,
the history panel, the question before a delete, a question on a notice and in
the thread. `dashboard.assert_accessible(where)` fails on a serious or critical
finding, saying what axe measured (for contrast, the ratio and both colours).
It also measures every control on screen against WCAG 2.2's target size
(`harness/targets.py`): at least 24 by 24 CSS pixels, or room around it.

The frontend's unit tests apply the same rule to every view under happy-dom,
which judges structure but not colour; the browser here judges both.

A finding that has to stay for now goes in `harness/axe-accepted.json`, read by
both: the rule, part of the element's selector as axe prints it, and the reason.
Fix rather than list where it is in reach.

## The journeys

| | |
| --- | --- |
| 01 | A browser with no session is asked for the key; a wrong key and a request without one are refused; signed in, every view draws. |
| 02 | Main answers what it was asked, the answer is paid for, and the conversation survives a reload. |
| 03 | Asked for an agent, main starts one; it has a card and answers for itself. |
| 04 | The catalogue lists what it has and starts the recipe asked for. |
| 05 | `/deploy` from the chat puts a node on the machine: a wheel of this checkout, TLS, an account of its own. |
| 06 | An agent is started on the node, moved home and out again with its memory, and another asks the model through the server. |
| 07 | An agent is stopped and started from its card; deleting asks first, and cancel keeps it. |
| 08 | The broker goes away and comes back: the page says so, and so does an agent that cannot be reached. |
| 09 | The server restarts: its agents, the node's agents, the conversations and the open tab all carry on. |
| 10 | Agents are deleted one by one, then everything is wiped: what is left is what a fresh install runs, and the node, still deployed and running nothing. |
| 11 | Main's model checks the node's disk by a named operation and is refused a command of its own; `/nodes run` runs one; an agent needing a package nobody allowed waits for the operator's answer on a notice, and the installer's thread opens while it asks. |
| 12 | Code the model writes runs on main until a node is set for it; then the agents that can move there do, the chat says which stayed and why, and new ones start there. |
| 13 | The address names the open view: a refresh returns to it, Back steps through the views visited, a link opens the conversation it names, and an address with no view opens the last one. |
| 14 | A question an agent on the node asked while the page was away is there when it opens, as a notice and in the thread; answering it reaches the agent and closes both. |
| 15 | An agent on the node is copied to main: each is called by its address and answers in its own thread; a message to the bare name is answered with both addresses as buttons, and the one pressed gets it; the bare name's address opens neither and links both. |
| 16 | Two versions of a model are stored and one made active from the command line; the Models view marks it, and a version tried and promoted from the page, each with a reason, is seen in a second browser and in the history. |
| 17 | A question from an agent on the node is answered from a phone: the Inbox's tab counts it, its card says why it is asked, the answer goes with a note, and it moves to Answered. |
| 18 | A package beside Wactorz adds a tab: listed, it opens with what the package serves, keeps its own place in the address, and is ended when another view opens; left out of `WACTORZ_EXTENSIONS`, it has no tab. |
| 19 | The Wiring view draws two agents joined by a topic and warns of a topic nobody reads; a box dragged stays put across a reload until the layout is reset, as a graph and as a list. |
| 20 | A question book forged in an agent's name reaches neither the server's ledger nor the page: one under main's own id shows main's real questions, and one for an agent no node speaks for is not shown at all. |
| 21 | A withdrawal forged for main leaves its card on the page and in what a page opening now is sent, and main puts its manifest back on the broker. |

## Order

The journeys run in file order and each starts from what the last one left, as
an afternoon with the product does. The run stops at the first failure: after
it, the install is not in the state the next journey starts from.

## When one fails

The run's directory under `e2e/out/` is kept, and the path is printed:

- `logs/backend.log`, `logs/broker.log`, `logs/node.log`, `logs/node-machine.log`
- `traces/dashboard.zip`: `python -m playwright show-trace <file>` replays the
  page at every step.

A run that passes removes its directory. `make e2e-clean` removes what failed
runs kept.

## Adding a journey

1. Add what the model is asked, and its answer, to `model.py`.
2. Write `journeys/test_NN_<what>.py` using the `dashboard`, `app` and `run`
   fixtures. Act through the page; use `app.rest` to read what the page cannot
   show.
3. Claim every agent message the journey causes.
