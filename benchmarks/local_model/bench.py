"""Local Qwen3.6-35B-A3B bench vs Qwen 3.8 (fleet + local) for kainos-logos.

Two questions, kainos's contract:
  1. SPEED — prefill + decode at the real shape: ~2K-token AST system prompt,
     2048-token JSON decode, temp 0, native /api/chat with think:false +
     format:json (exactly what kainos.lang.llm.OllamaBackend sends).
  2. QUALITY — does the model produce VALID dialect ASTs (schema + from_ir)
     for open-phrasing descriptions, and does the REALIZED regex behave
     correctly on positive/negative examples?

Usage:
  python3 bench.py speed --endpoint http://127.0.0.1:11434 --model qwen3.6:35b-a3b-mtp-q8_0
  python3 bench.py speed --mgmt --name vast-ai --model pi-qwen-vast:latest
  python3 bench.py quality --endpoint http://127.0.0.1:11434 --model <m>
  python3 bench.py quality --mgmt --name vast-ai --model pi-qwen-vast:latest

Stdlib + the kainos package (run from the repo root).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))

from kainos.lang.llm import LLMKernel, build_ast_prompt  # noqa: E402

# ──────────────────────────────────────────────────────────────────────────
# quality set: (description, positive examples, negative examples)
# negatives must NOT match the intended regex; positives must.
# ──────────────────────────────────────────────────────────────────────────
CASES: list[tuple[str, list[str], list[str]]] = [
    ("three digits, then the literal -",
     ["123-"], ["12-", "1234-", "x123-"]),
    ("word characters, then one or more letters",
     ["ab1cdef", "xYz"], ["ab cdef", "123"]),
    ("the start of the string, then digits, then the end",
     ["007"], ["x007", "007x"]),
    ("either a digit or a letter, followed by whitespace",
     ["a ", "5\t"], ["ab ", "a"]),
    ("a group of two letters, repeated at least three times",
     ["abcdXYab", "ababab"], ["abab"]),
    ("an optional hyphen between two word characters",
     ["a-b", "ab"], ["a--b", "-b"]),
    ("alphanumeric, then some whitespace padding",
     ["a1  ", "Z9\t"], ["a1x", "x a1"]),
    ("a run of any characters",
     ["anything at all", "a", " "], [""]),
    ("at most five digits, then the literal #tag",
     ["#tag", "12#tag", "12345#tag"], ["123456#tag"]),
    ("a string of word characters, then zero or more whitespace",
     ["hello", "world  "], ["hel-lo"]),
    ("the number 5, then a letter, ignoring case",
     ["5a", "5Z"], ["6a", "5"]),
    ("between one and three letters",
     ["a", "ab", "abc"], ["", "abcd"]),
    ("a group of a digit or a word, followed by either a letter or whitespace",
     ["5a", "x ", "7b"], ["555"]),
    ("the literal @, then alphanumeric",
     ["@abc1"], [" a@x", "@!"]),
]


# ──────────────────────────────────────────────────────────────────────────
# backends
# ──────────────────────────────────────────────────────────────────────────

class OllamaNative:
    """kainos's exact production shape: /api/chat, think:false, format:json.
    complete() matches the Backend protocol (-> str); raw_chat() carries the
    Ollama timing info for the speed bench."""

    def __init__(self, endpoint: str, model: str,
                 max_tokens: int = 2048, timeout: float = 600.0) -> None:
        self.base = endpoint.rstrip("/").removesuffix("/v1").rstrip("/")
        self.model = model
        self.max_tokens = max_tokens
        self.timeout = timeout

    def raw_chat(self, messages: list[dict]) -> tuple[str, dict]:
        body = json.dumps({
            "model": self.model, "messages": messages, "stream": False,
            "think": False, "format": "json",
            "options": {"temperature": 0.0, "num_predict": self.max_tokens},
        }).encode()
        req = urllib.request.Request(
            f"{self.base}/api/chat", data=body,
            headers={"Content-Type": "application/json"})
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            data = json.load(r)
        data["_wall"] = time.monotonic() - t0
        return data["message"]["content"], data

    def complete(self, messages: list[dict]) -> str:
        content, _ = self.raw_chat(messages)
        return content


class MgmtOpenAI:
    """Fleet comparison path: via the MGMT broker service (OpenAI shape)."""

    def __init__(self, url: str, name: str, model: str,
                 max_tokens: int = 2048) -> None:
        sys.path.insert(0, str(Path.home() / "Projects/mod-kl/MGMT"))
        from mgmt.client import MgmtClient
        self.client = MgmtClient(url)
        self.name = name
        self.model = model
        self.max_tokens = max_tokens

    def raw_chat(self, messages: list[dict]) -> tuple[str, dict]:
        t0 = time.monotonic()
        raw = self.client.chat_full(messages, name=self.name, model=self.model,
                                    max_tokens=self.max_tokens)
        raw["_wall"] = time.monotonic() - t0
        return raw["content"], raw

    def complete(self, messages: list[dict]) -> str:
        content, _ = self.raw_chat(messages)
        return content


def make_backend(args):
    if args.mgmt:
        assert args.name and args.model
        return MgmtOpenAI(args.mgmt_url, args.name, args.model,
                          args.max_tokens)
    assert args.endpoint and args.model
    return OllamaNative(args.endpoint, args.model, args.max_tokens)


# ──────────────────────────────────────────────────────────────────────────
# speed
# ──────────────────────────────────────────────────────────────────────────

def cmd_speed(args) -> None:
    b = make_backend(args)
    # build the REAL kainos prompt (system ~2K tokens + a description)
    messages = build_ast_prompt("a group of two letters, repeated at least three times")
    sys_tok = None
    # warmup (load weights into the GTT pool)
    print(f"[warmup] {getattr(b, 'model', '?')} ...", flush=True)
    b.complete([{"role": "user", "content": "ping"}])
    # the kainos shape
    n = args.runs
    rows = []
    for i in range(n):
        content, info = b.raw_chat(messages)
        if "prompt_eval_count" in info:  # ollama native
            rows.append({
                "prompt_t": info["prompt_eval_count"],
                "prompt_ps": (info["prompt_eval_count"] /
                              (info["prompt_eval_duration"] / 1e9)),
                "gen_t": info["eval_count"],
                "gen_s": (info["eval_count"] /
                          (info["eval_duration"] / 1e9)),
                "wall": info["_wall"],
                "json_ok": _is_json(content),
            })
        else:  # mgmt/openai: usage only
            u = info.get("raw", {}).get("usage", {})
            rows.append({
                "prompt_t": u.get("prompt_tokens"),
                "gen_t": u.get("completion_tokens"),
                "gen_s": (u.get("completion_tokens") or 0) / max(info["_wall"], 1e-9),
                "wall": info["_wall"],
                "json_ok": _is_json(content),
            })
    import statistics

    def agg(k):
        vals = [r[k] for r in rows if r.get(k) is not None]
        return round(statistics.median(vals), 1) if vals else None

    print(json.dumps({
        "model": getattr(b, "model", "?"),
        "runs": n,
        "prompt_tokens": agg("prompt_t"),
        "prompt_tok_s": agg("prompt_ps"),
        "gen_tokens": agg("gen_t"),
        "gen_tok_s": agg("gen_s"),
        "wall_s": agg("wall"),
        "json_ok_rate": round(sum(r["json_ok"] for r in rows) / len(rows), 2),
    }, indent=1))


def _is_json(s: str) -> bool:
    s = s.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.startswith("json"):
            s = s[4:]
    try:
        json.loads(s)
        return True
    except ValueError:
        return False


# ──────────────────────────────────────────────────────────────────────────
# quality
# ──────────────────────────────────────────────────────────────────────────

def cmd_quality(args) -> None:
    b = make_backend(args)
    from kainos.regex.emitter import emit, UnresolvedError
    kernel = LLMKernel(backend=b, max_attempts=2)
    results = []
    for desc, pos, neg in CASES:
        r: dict = {"desc": desc}
        try:
            interps = kernel.parse(desc)
            r["valid"] = True
            r["attempts"] = len(kernel._backend.calls) if hasattr(b, "calls") else None
            node = interps[0].ir
            try:
                rx = emit(node)
                r["realized"] = rx
                import re
                rxp = re.compile(rx)
                # fullmatch semantics: the example must match the WHOLE pattern
                # (unanchored dialect patterns match a span; search() would let
                # neg examples match as substrings)
                ok = all(rxp.fullmatch(p) for p in pos) and \
                    not any(rxp.fullmatch(x) for x in neg)
                r["behavior"] = "PASS" if ok else \
                    f"FAIL pos={[p for p in pos if not rxp.fullmatch(p)]} " \
                    f"neg={[x for x in neg if rxp.fullmatch(x)]}"
            except (UnresolvedError, Exception) as e:  # noqa: BLE001
                r["realized"] = f"unresolved/refused ({type(e).__name__})"
                r["behavior"] = "UNRESOLVED"
        except Exception as e:  # noqa: BLE001
            r["valid"] = False
            r["error"] = str(e)[:200]
        results.append(r)
        print(f"  [{'V' if r.get('valid') else 'X'}] {r.get('behavior', r.get('error', ''))[:80]}  {desc[:50]}",
              flush=True)
    n_valid = sum(1 for r in results if r.get("valid"))
    n_pass = sum(1 for r in results if r.get("behavior") == "PASS")
    print(json.dumps({
        "model": getattr(b, "model", "?"),
        "cases": len(results),
        "valid_ast": n_valid,
        "behavior_pass": n_pass,
        "unresolved": sum(1 for r in results if r.get("behavior") == "UNRESOLVED"),
        "failed": [r["desc"] for r in results
                   if r.get("behavior", "").startswith("FAIL") or not r.get("valid")],
        "details": results,
    }, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("speed", "quality"):
        p = sub.add_parser(name)
        p.add_argument("--endpoint", help="ollama native base (http://127.0.0.1:11434)")
        p.add_argument("--mgmt", action="store_true", help="route via MGMT broker")
        p.add_argument("--mgmt-url", default="http://127.0.0.1:7900")
        p.add_argument("--name", help="MGMT resource name (e.g. vast-ai)")
        p.add_argument("--model")
        p.add_argument("--max-tokens", type=int, default=2048)
        p.add_argument("--runs", type=int, default=3)
        p.set_defaults(fn={"speed": cmd_speed, "quality": cmd_quality}[name])
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
