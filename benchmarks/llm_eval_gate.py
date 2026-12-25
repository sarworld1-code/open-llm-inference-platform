#!/usr/bin/env python3
"""Production LLM Quality + JSON + Latency Eval Gate (stdlib-only).

Runs a deterministic golden suite against LiteLLM or vLLM (/v1/chat/completions)
to catch silent accuracy, JSON-schema, or latency regressions before promoting
a new model revision, quantization (FP16 -> AWQ/FP8), or engine version.

Exits 0 on PASS, 1 on FAIL.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class EvalCase:
    name: str
    prompt: str
    kind: str  # "contains_any" | "json_keys"
    expected: tuple[str, ...]
    max_tokens: int = 128


GOLDEN_SUITE: list[EvalCase] = [
    EvalCase(
        name="arithmetic_sanity",
        prompt="Compute 17 * 24. Reply with the final integer only.",
        kind="contains_any",
        expected=("408",),
        max_tokens=32,
    ),
    EvalCase(
        name="kv_cache_concept",
        prompt="In LLM inference, what does PagedAttention manage? Answer in one short sentence.",
        kind="contains_any",
        expected=("kv", "key-value", "memory", "block"),
        max_tokens=96,
    ),
    EvalCase(
        name="json_triage_schema",
        prompt=(
            'Return ONLY valid JSON with keys "severity" and "component" for this alert: '
            '"DCGM_FI_DEV_XID_ERRORS > 0 on GPU node ip-10-40-12-5".'
        ),
        kind="json_keys",
        expected=("severity", "component"),
        max_tokens=128,
    ),
    EvalCase(
        name="json_http429_schema",
        prompt=(
            'Return ONLY valid JSON with keys "status_code" (number) and "action" (string) '
            "explaining how an inference gateway sheds overload."
        ),
        kind="json_keys",
        expected=("status_code", "action"),
        max_tokens=128,
    ),
    EvalCase(
        name="prefill_vs_decode",
        prompt="Which LLM phase is compute-bound: prefill or decode? Reply with one word.",
        kind="contains_any",
        expected=("prefill",),
        max_tokens=24,
    ),
]


def call_chat(url: str, api_key: str, model: str, case: EvalCase, timeout_s: float) -> tuple[bool, float, str]:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Unsupported URL scheme: {url}")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": case.prompt}],
        "max_tokens": case.max_tokens,
        "temperature": 0.0,
        "stream": False,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return False, time.perf_counter() - t0, f"request failed: {exc}"
    latency_s = time.perf_counter() - t0

    choices = body.get("choices") or []
    if not choices:
        return False, latency_s, "empty choices"
    text = str((choices[0].get("message") or {}).get("content") or "").strip()
    if not text:
        return False, latency_s, "empty content"

    if case.kind == "contains_any":
        low = text.lower()
        ok = any(tok.lower() in low for tok in case.expected)
        return ok, latency_s, f"got={text[:90]!r}"

    if case.kind == "json_keys":
        cleaned = text
        if cleaned.startswith("```"):
            lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()
        try:
            obj = json.loads(cleaned)
        except json.JSONDecodeError:
            return False, latency_s, f"invalid JSON: {text[:90]!r}"
        if not isinstance(obj, dict):
            return False, latency_s, "JSON root is not object"
        missing = [k for k in case.expected if k not in obj]
        if missing:
            return False, latency_s, f"missing keys {missing}"
        return True, latency_s, f"keys_ok={list(obj.keys())}"

    return False, latency_s, f"unknown kind {case.kind}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Production LLM quality + latency eval gate")
    parser.add_argument("--url", default="http://127.0.0.1:4000/v1/chat/completions")
    parser.add_argument("--model", default="lab-qwen-1.5b")
    parser.add_argument("--api-key", default=os.environ.get("LITELLM_API_KEY", ""))
    parser.add_argument("--min-pass-rate", type=float, default=0.80)
    parser.add_argument("--max-e2e-s", type=float, default=15.0)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--json-out", default="", help="Optional path to save structured eval gate JSON")
    args = parser.parse_args()

    if not args.api_key:
        print("ERROR: pass --api-key or set LITELLM_API_KEY", file=sys.stderr)
        return 2

    passed = 0
    latencies: list[float] = []
    case_records: list[dict[str, object]] = []
    for case in GOLDEN_SUITE:
        ok, lat, detail = call_chat(args.url, args.api_key, args.model, case, args.timeout)
        latencies.append(lat)
        if ok:
            passed += 1
        case_records.append({"name": case.name, "passed": ok, "latency_ms": round(lat * 1000, 1), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {case.name:<22} | {lat * 1000:6.1f}ms | {detail}")

    rate = passed / len(GOLDEN_SUITE)
    worst_s = max(latencies) if latencies else 0.0
    gate_ok = rate >= args.min_pass_rate and worst_s <= args.max_e2e_s
    print(
        f"\nEVAL_GATE={'PASS' if gate_ok else 'FAIL'} | accuracy={passed}/{len(GOLDEN_SUITE)} ({rate:.0%}) "
        f"| worst_e2e={worst_s:.2f}s (slo<={args.max_e2e_s:.2f}s)"
    )
    if args.json_out:
        out_dir = os.path.dirname(os.path.abspath(args.json_out))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "model": args.model,
                    "gate_passed": gate_ok,
                    "passed": passed,
                    "total": len(GOLDEN_SUITE),
                    "pass_rate": round(rate, 4),
                    "worst_e2e_s": round(worst_s, 3),
                    "cases": case_records,
                },
                fh,
                indent=2,
            )
    return 0 if gate_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
