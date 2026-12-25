#!/usr/bin/env python3
"""Cross-platform wrapper for GuideLLM (vLLM / llm-d industry-standard benchmark suite).

Runs GuideLLM sweep or constant-rate benchmarks against LiteLLM or vLLM and
saves structured JSON artifacts into benchmarks/results/.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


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


def main() -> int:
    parser = argparse.ArgumentParser(description="Run GuideLLM benchmark against Open LLM Inference Platform")
    parser.add_argument("--url", default="http://127.0.0.1:4000/v1")
    parser.add_argument("--model", default="prod-qwen-7b-l4")
    parser.add_argument("--api-key", default=os.environ.get("LITELLM_API_KEY", "sk-local-dev-key"))
    parser.add_argument("--rate-type", choices=["sweep", "synchronous", "throughput", "poisson"], default="sweep")
    parser.add_argument("--max-seconds", type=int, default=120)
    parser.add_argument("--prompt-tokens", type=int, default=512)
    parser.add_argument("--output-tokens", type=int, default=128)
    parser.add_argument("--output", default="benchmarks/results/guidellm-sweep.json")
    parser.add_argument("--dry-run", action="store_true", help="Print the guidellm command without executing")
    args = parser.parse_args()

    cmd = build_command(args)
    if args.dry_run:
        print(" ".join(cmd))
        return 0

    if not shutil.which("guidellm"):
        print("GuideLLM is not installed. Install with: pip install guidellm", file=sys.stderr)
        print(f"Command ready to run:\n  OPENAI_API_KEY=<key> {' '.join(cmd)}", file=sys.stderr)
        return 2

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["OPENAI_API_KEY"] = args.api_key
    print(f"$ {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
