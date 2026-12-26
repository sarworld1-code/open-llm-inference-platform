#!/usr/bin/env python3
"""EleutherAI lm-evaluation-harness runner and accuracy regression gate.

Runs `lm_eval` (e.g., GSM8K, MMLU) against any OpenAI-compatible LiteLLM or
vLLM endpoint, parses the resulting JSON metrics, and exits non-zero if any
task drops below `--min-score`.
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

PREFERRED_METRICS = (
    "exact_match,strict-match",
    "exact_match,flexible-extract",
    "exact_match,none",
    "acc_norm,none",
    "acc,none",
    "exact_match",
    "acc",
)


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


def _pick_metric(task_metrics: dict[str, Any]) -> tuple[str, float | None]:
    for key in PREFERRED_METRICS:
        val = task_metrics.get(key)
        if isinstance(val, (int, float)):
            return key, float(val)
    for key, val in task_metrics.items():
        if not key.endswith("_stderr") and isinstance(val, (int, float)):
            return key, float(val)
    return "unknown", None


def evaluate_lm_eval_report(report_path: Path, min_score: float) -> tuple[bool, list[dict[str, Any]]]:
    """Parse lm-eval results JSON and enforce a minimum score across all tasks."""
    data = json.loads(report_path.read_text(encoding="utf-8"))
    results = data.get("results", {})
    rows: list[dict[str, Any]] = []
    all_pass = bool(results)

    for task, metrics in sorted(results.items()):
        metric_name, score = _pick_metric(metrics if isinstance(metrics, dict) else {})
        passed = score is not None and score >= min_score
        all_pass = all_pass and passed
        rows.append({"task": task, "metric": metric_name, "score": score, "passed": passed})
    return all_pass, rows


def _find_latest_report(output_dir: Path) -> Path | None:
    candidates = sorted(output_dir.rglob("results*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Run lm-evaluation-harness and enforce accuracy floor")
    parser.add_argument("--url", default="http://127.0.0.1:4000/v1")
    parser.add_argument("--model", default="lab-qwen-1.5b")
    parser.add_argument("--api-key", default=os.environ.get("LITELLM_API_KEY", "sk-local-dev-key"))
    parser.add_argument("--tasks", default="gsm8k", help="Comma-separated lm-eval tasks (e.g. gsm8k,mmlu)")
    parser.add_argument("--limit", type=int, default=50, help="Examples per task (0 = full benchmark)")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--output-dir", default="benchmarks/results/lm-eval")
    parser.add_argument("--min-score", type=float, default=0.60, help="Minimum required task score (0.0-1.0)")
    parser.add_argument("--check-only", default="", help="Validate an existing lm-eval results JSON without running")
    parser.add_argument("--dry-run", action="store_true", help="Print the lm_eval command without executing")
    args = parser.parse_args()

    if args.check_only:
        report_path: Path | None = Path(args.check_only)
    else:
        cmd = build_command(args)
        if args.dry_run:
            print(" ".join(cmd))
            return 0
        if not shutil.which("lm_eval"):
            print("lm-evaluation-harness is not installed. Install with: pip install 'lm-eval[api]'", file=sys.stderr)
            print(f"Command ready to run:\n  OPENAI_API_KEY=<key> {' '.join(cmd)}", file=sys.stderr)
            return 2
        out_dir = Path(args.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["OPENAI_API_KEY"] = args.api_key
        print(f"$ {' '.join(cmd)}", flush=True)
        rc = subprocess.run(cmd, env=env, check=False).returncode
        if rc != 0:
            return rc
        report_path = _find_latest_report(out_dir)

    if not report_path or not report_path.exists():
        print(f"lm-eval results JSON not found under: {args.output_dir}", file=sys.stderr)
        return 1

    passed, rows = evaluate_lm_eval_report(report_path, args.min_score)
    for r in rows:
        status = "PASS" if r["passed"] else "FAIL"
        pct = f"{r['score'] * 100:.1f}%" if r["score"] is not None else "n/a"
        print(f"[{status}] task={r['task']} | {r['metric']}={pct} (min={args.min_score * 100:.1f}%)")
    print(f"LM_EVAL_GATE={'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
