# Local model bench — Qwen3.6-35B-A3B (MoE, MTP) on isomorph (Strix Halo)

Side-quest bench: is the new local MoE the fastest thing for this box, and
does it perform everything kainos-logos needs? Bench harness: `bench.py`
(speed at the real kainos request shape + a 14-case behavior-checked AST
quality set through the real `LLMKernel`).

## The contract under test (kainos)

`src/kainos/lang/llm.py` `OllamaBackend`: native `/api/chat`, `think: false`,
`format: "json"`, temperature 0, `num_predict: 2048`, driven by
`OLLAMA_ENDPOINT` / `OLLAMA_MODEL` from the project `.env`. Quality =
schema-valid AST (`jsonschema` + `from_ir`) **and** the realized regex
behaving correctly on positive/negative examples (fullmatch semantics).

## Runtime (what makes it fast on this box)

- Ollama 0.40.16, **Vulkan/RADV** path (beats ROCm/HIP measured on this SoC;
  the HIP path only sees the 512 MiB BIOS framebuffer here):
  `OLLAMA_VULKAN=1 OLLAMA_IGPU_ENABLE=1 HIP_VISIBLE_DEVICES=-1`.
- 128 GB GTT pool unlocked via boot params (`amdgpu.gttsize=126976
  ttm.pages_limit=32505856`, kernel 7.0). Verified via `vulkaninfo` heaps
  (~41 GiB local + ~125 GiB total), NOT `rocm-smi`.
- Tag `qwen3.6:35b-a3b-mtp-q8_0` has **MTP speculation baked in**
  (`draft_num_predict: 4`) — no flags needed. 38.7 GB, 100 % in the GTT
  pool, 262 K context.
- Service: systemd **user** unit `ollama.service` (the old system unit is
  broken: runs as `User=ollama`, crashes on `/usr/share/ollama` perms —
  needs a sudo fix to remove).
- `OLLAMA_KEEP_ALIVE=1h` (TTFT vs GTT-residency tradeoff; tune as needed).

## Results (2026-11-28, isomorph: Ryzen AI MAX+ 395, Radeon 8060S, 124 GiB)

kainos AST shape = 1 165-token system+user prompt, JSON decode.

| system | decode | wall/parse | quality (14-case behavior) | notes |
|---|---|---|---|---|
| **local `qwen3.6:35b-a3b-mtp-q8_0`** (Ollama Vulkan, think off) | **74.6 t/s** | **3.1 s** | **13/14** | json_ok 1.0; the 1 miss is dialect-internal (below) |
| local `qwen3.8:27b` (Ollama Vulkan, think off) | 37.1 t/s | 8.7 s | 12/14 | dense-27B control on this box; 312 tok/parse; error: `\w[A-Za-z]+` for "word characters..." |
| fleet `qwen3.8:27b` (vast, via MGMT, thinking ON) | 68 t/s (incl. reasoning) | 9.2 s | 11/14 | 603 tok/parse (≈380 reasoning); 2 true model errors |

So: the local MoE is **~3× faster wall-to-wall than the dense 27B fleet**,
**2× faster than the same-generation dense 27B on this same box** (37.1
t/s, 12/14), and **+2 quality points over the fleet** (fleet errors:
`^\d$` for "digits"; left an optional-hyphen case unresolved). Reference
from the Strix-Halo guide on identical hardware: Qwen3.6-35B-A3B Q8_0+MTP
56–67 t/s (May builds), Q4_0 81 t/s, Qwen3.8-27B Ollama route ~20 t/s — our
74.6 t/s sits at the fast end, consistent with kernel 7.0 + GTT unlock +
newer Ollama. Conclusion: the 3B-active MoE + MTP is the architecture for
this memory-bandwidth-bound box; a same-gen dense 27B buys nothing but
double the wall time.

## Findings (keep)

1. **Think route matters.** The OpenAI `/v1` route **ignores `think:false`**
   on this tag: small `max_tokens` → `content: ""` (all tokens land in the
   separate `reasoning` field). Modules on the OpenAI route: budget ≥ 1024,
   or use the native `/api/chat` with `think:false` (what kainos does).
2. **Model × prompt interaction (needs a kainos decision).** For
   off-vocabulary words, the model *deterministically* puts the unresolved
   entry in **both** `entities` (schema-rejected) and `unresolved`
   (correct) — reproduces on the prompt's own example, 10/10, at temp 0,
   independent of `presence_penalty` (artifact default 1.5 vs 0). Occasional
   flip to a valid doc (MTP draft non-determinism) or a wrong literal
   ("hyphen" → literal text). The temp-0 self-correction retry does not
   save it (same output repeats). Options: (a) one prompt line — "Do NOT
   put unresolved entries in the entities array"; (b) deterministic
   sanitizer in `LLMKernel` before validation: an "entity" with a
   `surface` key is a misplaced unresolved entry — move + dedupe.
3. **Shared, model-independent miss:** the emitter refuses a trailing
   `flag` relationship (case "the number 5, then a letter, ignoring case" —
   the model's AST is prompt-faithful; the dialect rejects flag placement).
   Affects every model equally; count it as dialect strictness, not
   model quality.
4. **Host jsonschema is 4.10.3** — `from_ir` breaks on the relative `$id`
   + `#/$defs` refs (doubled `kainos/ir/kainos/ir/1`). The repo pins
   4.26.0 (Docker, ADR-0010). Host-side benches: `~/venvs/kainos-bench`
   (jsonschema==4.26.0).

## Re-running

```bash
# speed, kainos shape (runs=3 warm)
~/venvs/kainos-bench/bin/python benchmarks/local_model/bench.py speed \
  --endpoint http://127.0.0.1:11434 --model qwen3.6:35b-a3b-mtp-q8_0

# quality, 14-case behavior set
~/venvs/kainos-bench/bin/python benchmarks/local_model/bench.py quality \
  --endpoint http://127.0.0.1:11434 --model qwen3.6:35b-a3b-mtp-q8_0

# same benches against the fleet Qwen3.8 via the MGMT broker
python3 benchmarks/local_model/bench.py speed   --mgmt --name vast-ai --model pi-qwen-vast:latest --max-tokens 4096
python3 benchmarks/local_model/bench.py quality --mgmt --name vast-ai --model pi-qwen-vast:latest --max-tokens 4096
```

## Pointing kainos at this box (owner decision)

`.env`: `OLLAMA_ENDPOINT="http://192.168.1.101:11434/v1"` (or
`http://127.0.0.1:11434/v1` locally), `OLLAMA_MODEL="qwen3.6:35b-a3b-mtp-q8_0"`.
Record the pinned snapshot per experiment config
(`OllamaBackend.server_info()` → digest `c61138a79add…`).

Also registered in MGMT as `local-qwen36` ($0/hr; nameless `acquire()`
currently hits it first — registration-order dependent, a priority field is
on the MGMT backlog).
