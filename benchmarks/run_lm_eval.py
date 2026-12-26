#!/usr/bin/env python3
"""Cross-platform wrapper for EleutherAI lm-evaluation-harness (lm-eval).

Runs real quantization / engine-upgrade accuracy checks (e.g., GSM8K, MMLU)
against any live OpenAI-compatible LiteLLM or vLLM endpoint to verify FP8/AWQ
accuracy retention beyond the fast PostSync smoke gate.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def build_command(args: argparse.Namespace) -> list[str]:
    model_args = (
        f"model={args.model},"
        f"base_url={args.url.rstrip('/')}/chat/completions,"
        f"num_concurrent={args.concurrency},"
        f"max_retries=2,"
        f"tokenized_requests=False"
    )
    cmd = [
        "lm_eval",
        "--model",
        "local-chat-completions",
        "--model_args",
        model_args,
        "--tasks",
        args.tasks,
        "--apply_chat_template",
        "--output_path",
        args.output_dir,
    ]
    if args.limit > 0:
        cmd.extend(["--limit", str(args.limit)])
    return cmd


def main() -> int:
    parser = argparse.ArgumentParser(description="Run lm-evaluation-harness quantization/accuracy eval")
    parser.add_argument("--url", default="http://127.0.0.1:4000/v1")
    parser.add_argument("--model", default="prod-qwen-7b-l4")
    parser.add_argument("--api-key", default=os.environ.get("LITELLM_API_KEY", "sk-local-dev-key"))
    parser.add_argument("--tasks", default="gsm8k", help="Comma-separated lm-eval tasks (e.g. gsm8k,mmlu)")
    parser.add_argument("--limit", type=int, default=50, help="Examples per task (0 = full benchmark)")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--output-dir", default="benchmarks/results/lm-eval")
    parser.add_argument("--dry-run", action="store_true", help="Print the lm_eval command without executing")
    args = parser.parse_args()

    cmd = build_command(args)
    if args.dry_run:
        print(" ".join(cmd))
        return 0

    if not shutil.which("lm_eval"):
        print("lm-evaluation-harness is not installed. Install with: pip install 'lm-eval[api]'", file=sys.stderr)
        print(f"Command ready to run:\n  OPENAI_API_KEY=<key> {' '.join(cmd)}", file=sys.stderr)
        return 2

    Path(args.output_dir).mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["OPENAI_API_KEY"] = args.api_key
    print(f"$ {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
