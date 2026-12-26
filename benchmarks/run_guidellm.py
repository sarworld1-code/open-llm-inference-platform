#!/usr/bin/env python3
"""GuideLLM runner and SLO gate for LiteLLM / vLLM endpoints.

Runs `guidellm benchmark` against a local or EKS-tunneled OpenAI endpoint,
parses the output JSON, prints a per-rate summary, and exits non-zero if
TTFT p95 or ITL p95 violates the configured SLO thresholds.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def build_command(args: argparse.Namespace) -> list[str]:
    return [
        "guidellm",
        "benchmark",
        "--target",
        args.url.rstrip("/"),
        "--model",
        args.model,
        "--rate-type",
        args.rate_type,
        "--max-seconds",
        str(args.max_seconds),
        "--data",
        f"prompt_tokens={args.prompt_tokens},output_tokens={args.output_tokens}",
        "--output-path",
        args.output,
    ]


def _nested_get(obj: dict[str, Any], *keys: str) -> float | None:
    cur: Any = obj
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return float(cur) if isinstance(cur, (int, float)) else None


def evaluate_guidellm_report(
    report_path: Path,
    slo_ttft_ms: float,
    slo_itl_ms: float,
) -> tuple[bool, list[dict[str, Any]]]:
    """Parse GuideLLM JSON output and check whether at least one rate meets SLO."""
    data = json.loads(report_path.read_text(encoding="utf-8"))
    benchmarks = data.get("benchmarks", [])
    rows: list[dict[str, Any]] = []
    any_pass = False

    for idx, bench in enumerate(benchmarks):
        metrics = bench.get("metrics", {})
        ttft_p95 = _nested_get(metrics, "time_to_first_token_ms", "successful", "percentiles", "p95")
        itl_p95 = _nested_get(metrics, "inter_token_latency_ms", "successful", "percentiles", "p95")
        out_tps = _nested_get(metrics, "output_tokens_per_second", "successful", "mean")
        rate = bench.get("config", {}).get("strategy", {}).get("rate", f"run-{idx + 1}")
        passed = (
            ttft_p95 is not None
            and itl_p95 is not None
            and ttft_p95 <= slo_ttft_ms
            and itl_p95 <= slo_itl_ms
        )
        any_pass = any_pass or passed
        rows.append(
            {
                "rate": rate,
                "ttft_p95_ms": ttft_p95,
                "itl_p95_ms": itl_p95,
                "out_tok_s": out_tps,
                "slo_pass": passed,
            }
        )
    return any_pass, rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Run GuideLLM benchmark and enforce TTFT/ITL SLOs")
    parser.add_argument("--url", default="http://127.0.0.1:4000/v1")
    parser.add_argument("--model", default="lab-qwen-1.5b")
    parser.add_argument("--api-key", default=os.environ.get("LITELLM_API_KEY", "sk-local-dev-key"))
    parser.add_argument("--rate-type", choices=["sweep", "synchronous", "throughput", "poisson"], default="sweep")
    parser.add_argument("--max-seconds", type=int, default=120)
    parser.add_argument("--prompt-tokens", type=int, default=512)
    parser.add_argument("--output-tokens", type=int, default=128)
    parser.add_argument("--output", default="benchmarks/results/guidellm-sweep.json")
    parser.add_argument("--slo-ttft-ms", type=float, default=500.0)
    parser.add_argument("--slo-itl-ms", type=float, default=50.0)
    parser.add_argument("--check-only", default="", help="Validate an existing GuideLLM JSON report without running")
    parser.add_argument("--dry-run", action="store_true", help="Print the guidellm command without executing")
    args = parser.parse_args()

    if args.check_only:
        report_path = Path(args.check_only)
    else:
        cmd = build_command(args)
        if args.dry_run:
            print(" ".join(cmd))
            return 0
        if not shutil.which("guidellm"):
            print("GuideLLM is not installed. Install with: pip install guidellm", file=sys.stderr)
            print(f"Command ready to run:\n  OPENAI_API_KEY=<key> {' '.join(cmd)}", file=sys.stderr)
            return 2
        report_path = Path(args.output)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["OPENAI_API_KEY"] = args.api_key
        print(f"$ {' '.join(cmd)}", flush=True)
        rc = subprocess.run(cmd, env=env, check=False).returncode
        if rc != 0:
            return rc

    if not report_path.exists():
        print(f"GuideLLM report not found: {report_path}", file=sys.stderr)
        return 1

    passed, rows = evaluate_guidellm_report(report_path, args.slo_ttft_ms, args.slo_itl_ms)
    for r in rows:
        status = "PASS" if r["slo_pass"] else "FAIL"
        print(
            f"[{status}] rate={r['rate']} | TTFT p95={r['ttft_p95_ms']}ms "
            f"| ITL p95={r['itl_p95_ms']}ms | out_tok/s={r['out_tok_s']}"
        )
    print(f"GUIDELLM_SLO_GATE={'PASS' if passed else 'FAIL'} (TTFT<={args.slo_ttft_ms}ms, ITL<={args.slo_itl_ms}ms)")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
