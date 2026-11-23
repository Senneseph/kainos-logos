# Deploying & developing Kainos Table

**Kainos Table** is the D&D module from this repo run as a product:
one container, one port, JSON API + installable PWA.

## 1. Running it (the 30-second path)

```bash
docker build -f deploy/Dockerfile -t kainos-table .
docker run --rm -p 8788:8788 \
  -v kainos-table-home:/root/.kainos-table \
  kainos-table
# open http://localhost:8788  →  the table (PWA; the browser offers "install")
```

That's the whole deployment. The image is self-contained:

| what | where | license |
|---|---|---|
| engine + module + API + PWA | `src/kainos/dnd/` | MIT (this repo) |
| 5e stat blocks / spells / items (6,546 items) | `data/dnd/open5e/` (hash-pinned) | OGL-1.0a (SRD 5.1 + supplements) |
| 5e rulebook prose (SRD 5.2.1, 1.6 MB verbatim) | `data/dnd/srd521/` (hash-pinned) | CC-BY-4.0 (Wizards of the Coast) |
| 3.5 rulebook prose (Revised SRD, 87 pinned files) | `data/dnd/srd35/` (hash-pinned) | OGL-1.0a (Wizards of the Coast) |

Required runtime software: **Docker only**. No GPU, no API key, no
database, no network. Python 3.12 is inside the image.

Campaigns **persist**: every world is one deterministic JSON file under
the table home (`KAINOS_TABLE_HOME`, default `~/.kainos-table`) and is
reloaded at boot with its RNG state intact — restart the container and
the party is still at the table (a closed table's file stays, marked
closed). Mount a volume (as above) so the worlds outlive the container.

Without Docker, from this repo:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e .
python -m kainos.dnd.serve --port 8788     # http://localhost:8788
```

### Optional narration (an LLM, local only)

The table **plays with no model at all** — scene/NPC/music/DM-voice
prose comes from deterministic templates when no model is up. To upgrade
the words (numbers and state are still the module's, always):

1. install [Ollama](https://ollama.com) on the machine (LAN) that will
   hear the table, and pull any small model: `ollama pull llama3.2:3b`
   (a 3–8B in Q4 fits a consumer laptop GPU or 16 GB RAM).
2. from the table's container, point at it:
   `docker run --rm -p 8788:8788 -e OLLAMA_HOST=http://<host>:11434 -e DND_LLM_MODEL=llama3.2:3b kainos-table`

`GET /health` reports `llm: {up, host, model}`; every prose field on the
wire carries `prose_source` (`deterministic-template` or `llm:<model>`) so
you always know which organ wrote the words. There is no cloud path and
no API key; the boundary module (`src/kainos/dnd/llm.py`) only ever
speaks to a local Ollama-compatible endpoint.

### PWA install

- Same-origin, so it installs over `http://localhost` / `https` behind
  any reverse proxy. On a phone over LAN you'll want HTTPS (e.g. Caddy or
  nginx in front) for the service worker to register — the app shell
  still loads fine without it.
- Browser: the address bar's "install" / "add to home screen".
- On a token-protected table (the public table case) the PWA prompts for
  the token once on the first 401 and remembers it; a wrong token just
  re-prompts, and health stays reachable for ops.
- What "offline" means here: the shell opens with no network; the *table*
  is the server, so every action needs it. The service worker deliberately
  never caches a roll — a cached die is a lie.

### The public play table (an honest option — D&D has no privacy redline)

Unlike the legal tooling in the wider project, the table holds **no
private data**: it serves pinned public OGC, and the only personal
strings on it are the character names the players themselves type.
(Still a good habit: don't seat a screen name you wouldn't want a
stranger to read.) So — and only — the *table* can live publicly; the
container is unchanged:

```bash
# on a small VPS (or anywhere the docker image can run)
docker volume create kainos-table-home
docker run -d --restart unless-stopped -p 8788:8788 \
  -v kainos-table-home:/root/.kainos-table \
  -e TABLE_TOKEN='(a long random string)' \
  -e KAINOS_TABLE_HOME=/root/.kainos-table \
  --name kainos-table kainos-table
```

* `TABLE_TOKEN` turns the table **private by default**: every endpoint
  (except `GET /health`, the ops probe) requires
  `Authorization: Bearer <token>`; the PWA asks once and remembers it.
  The 401 body tells the client exactly what is missing.
* Put Caddy/nginx in front for HTTPS (then the PWA's service worker
  registers from phones):
  `table.example.com { reverse_proxy 127.0.0.1:8788 }`
* The image's healthcheck hits `/health`, so orchestrators see it
  correctly on a private table.

## 2. Developing it (what a second person would need)

The codebase is deliberately boring on purpose: **stdlib-only runtime,
deterministic core, tests are the spec.** The full toolchain:

| tool | why |
|---|---|
| Python 3.12 | the engine, module, API (runtime deps: `jsonschema` + stdlib) |
| git | the pin/evidence discipline (every data file has a sha256) |
| Docker | the pinned dev image (`Dockerfile` at repo root, `python:3.12-slim` by digest) where the official evidence is run |
| ruff + mypy | enforced on anything you touch (`make lint`, `make typecheck`) |
| pytest | the gate (`make test`) plus the harness experiments in `src/kainos/harness/` |
| (optional) Ollama + a 3–8B model | to develop/preview the narration boundary |
| (optional) a browser devtools | for the PWA (`src/kainos/dnd/web/`) |

You do **not** need a chat LLM "like the one that built it" to use it,
deploy it, or extend the *deterministic* parts (new verticals, new
campaign rules, new data packs): the rules live in pinned data +
deterministic code, and every change is checked by the test/bench gates.
An AI coding agent helps the same way it does for any codebase, but the
design assumption is that the gates — not the agent — are the authority.

### Repo map (for a newcomer)

```
src/kainos/dnd/
  data.py      the pinned open5e pack (hash-verified, citation-bearing lookups)
  rules.py     the pinned SRD 5.2.1 (1,656 span-citable sections)
  editions.py  the 9-edition rule map (OD&D → 5e)
  engine.py    campaigns, combat, dice, scenes, music synthesis (deterministic)
  module.py    the platform surface: 16 declared capabilities, boards, gaps
  persist.py   campaign persistence (KAINOS_TABLE_HOME, deterministic world files)
  llm.py       the optional local-model narration boundary (no state, no rolls)
  serve.py     the HTTP API + PWA static host (pure routes; unit-tested)
  web/         the PWA (vanilla JS; renders JSON; knows no rules)
  bench_dnd.py experiment e7.dnd (17 checks; official evidence in results/)
data/dnd/           the two pinned corpora (open5e, srd521) + LICENSES
docs/dnd-api.md     the API contract (endpoints, shapes, curl walkthrough)
plan/03-adr.md      ADR-0020 through 0027 — read these first
```

### Rules for working on it (the lines the gates enforce)

1. The **module owns** all state and rules; the host and the LLM only
   trigger/narrate. The LLM may not roll a die, write an HP value, or
   touch a board.
2. Every gameplay fact **cites its pinned source** (OGC item id + document,
   or SRD span + sha256). No invented numbers, no unresolvable quotes.
3. A rule violation is a **named `CapabilityGap`**, never a crash, never a
   guess.
4. Campaigns are **content-addressed** (name+edition+seed → id) and
   isolated; the whole story is reproducible from the seed.
5. Data changes are **pins**: new file ⇒ manifest sha256 + LICENSE note +
   a bench check that it verifies. A broken pin fails install.
6. Evidence is **pinned in the image**: `results/e7.dnd.*` records the
   exact commit the 17/17 narrative was run at.
