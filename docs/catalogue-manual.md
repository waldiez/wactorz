# Device Manuals agent

`manual-agent` — searches the web for a device's manual, downloads the PDF, extracts the
text, and answers questions about it using the agent's LLM.

**Dependencies** (installed on first spawn): `httpx`, `pdfplumber`, `duckduckgo_search`.

## Spawn

```text
@catalog spawn manual-agent
```

## Usage

```text
load the manual for a Bosch WAT28371 washing machine
how do I start an eco cycle?
what does error E18 mean?
```

Load a manual first, then ask questions about it. The agent remembers up to
10 models by default. Switch between them by name, even after a restart, without
searching or downloading again. The last saved model you used opens on restart.
Model suffixes matter, so EP2200/10 and EP2200/20 have separate entries.

Say `refresh the manual` for a new copy. The agent tries the working addresses
it remembers for that model before searching the web. Giving a URL tries that
address alone. A failed download leaves the existing copy usable. Use `clear`
to forget the current model's text and addresses. Other models stay available
by name, and the agent starts idle if you restart it just after clearing.

Each saved record can hold up to 1 MiB of UTF-8 JSON, including the source and
page count. If a manual is too large, the reply and the agent log say so. You
can ask about it in this session, and the previous save survives a restart.
The agent stores the text as UTF-8 in Base64 when that takes less space than
escaped JSON. Ten Greek manuals of 180,000 characters each fit this way. When
the cache reaches the model limit or the 7 MiB migration budget, it drops the
least recently used text first. It keeps up to five working addresses per model
for the ten most recent models.

An agent spawned from an earlier recipe needs the updated program to enable this.

## Structured operations

| Field | Meaning |
|-------|---------|
| `action` | `load_manual`, `ask`, `status`, `clear` |
| `device` | model name or query (for `load_manual`) |
| `question` | question about the loaded manual (for `ask`) |
| `url` | the manual's address, to skip the search (for `load_manual`) |
| `refresh` | set to `true` to download a new copy of the named or active model (`force` is an alias) |

```json
{"action": "load_manual", "device": "Bosch WAT28371", "refresh": true}
```

The load reply and `status` include `saved` when a manual is active.

The agent fetches only public web addresses — a search result, a link in a page,
or a `url` you give it — and checks every redirect the same way, so a manual on
your own network cannot be loaded by URL. It connects to the address it checked,
so a name cannot answer one way for the check and another for the download.
Behind a proxy (`HTTPS_PROXY`, `HTTP_PROXY` or `ALL_PROXY`, unless `NO_PROXY`
names the host) it asks the proxy for that same address, and checks the site's
certificate by its name inside the proxy's tunnel; a SOCKS proxy needs the
`socksio` package. A download stops at 50 MB.

Returns `success`, `device`, `url` (the PDF), `pages`, `chars`, a `preview`, and the LLM
`answer`.
