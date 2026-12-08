# Kainos-Logos

The LLM is used only for protocol translation and text synthesis onto an
exact, precise core (Prolog + an extensive English core dictionary with
etymology). Modules are learned and exchanged. No all-knowing LLM, no
datacenters, no privacy concerns — the instance runs on your machine and
its data never leaves it.

See `plan/` for the plan, `action-steps/` for how to build it.

## Run it (turn-key)

```sh
docker compose up -d        # build once, then it's up
```

Open **http://localhost:8095** — the PWA and the JSON API on one port
(`/api/health`, `/api/projects`, `/api/protocol`, the events stream, the
HITL alert loop, the day planner), plus **chat**: the stand-alone
conversational surface at the bottom of the page (and `POST /api/chat`).
Chat answers come from the instance's own context — the codex render is
the system prompt — through whatever LLM the parameters below point at.
Named failures, never silent: unconfigured LLM is a 503, a dead LLM is
a 502.

### Connect an LLM

The compose file takes the same shape of parameters as Open WebUI or the
Pi Agent: an endpoint and a model. Put them in a `.env` file next to the
compose file (never committed):

```sh
OLLAMA_ENDPOINT="http://host.docker.internal:11434/v1"   # or any LAN IP
OLLAMA_MODEL="your-model:tag"
```

- `host.docker.internal` reaches an Ollama running natively on the Docker
  host and is immune to LAN IP / DHCP changes.
- Any OpenAI-compatible or native-Ollama server works; a local Ollama on
  the host is the zero-configuration default.

Optional: `AGENDA_KANBOARD` + `KANBOARD_API_TOKEN` mirror HITL cards to a
Kanboard board (blank = off). `KAINOS_PORT` changes the host port
(default 8095).

### Data

Instance data lives in `./data` (bind-mounted into the container): the
agenda store, the codex DBs, everything the instance learns. It is never
in the image and never in git — `docker compose down` keeps it; deleting
`./data` is the only way to erase the instance.

### Developer image

The pinned developer image (repo bind-mounted, full test suite) is the
root `Dockerfile`; the Kainos Table (D&D module as a product) is
`deploy/Dockerfile`. Both share the same pinned base digest — nothing
production or dev touches `:latest` (ADR-0010).

---

The **training / math workstream** (the RH attack, the prize-island
research, the tutor band specs, the official phase-6 run stores and e6
evidence) lives in the separate `mathematics` repo next to this one —
this repo carries the core reasoning software and its infrastructure
only. The e6 experiments and official-record tests resolve that record
via `KAINOS_TRAINING_HOME` (a bare clone regenerates the phase-6 chain
locally on a full bench run, deterministically).