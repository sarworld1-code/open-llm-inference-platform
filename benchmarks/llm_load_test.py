#!/usr/bin/env python3
"""Staged 10-minute OpenAI-compatible SSE load test for vLLM / LiteLLM.

Stdlib-only (runs on the private EKS bastion with no pip/internet).
Measures TTFT, ITL/TPOT, E2E latency, throughput (tok/s), HTTP error codes,
and estimated $/1M output tokens across 5 stages:
  1. 0:00-2:00  Warmup / baseline       (concurrency=6,  short prompts)
  2. 2:00-4:30  Steady batching         (concurrency=24, medium prompts)
  3. 4:30-7:00  Prefill storm + high c  (concurrency=48, mix of short + ~2k-tok prompts)
  4. 7:00-8:30  Burst / backpressure    (concurrency=60, heavy saturation / gateway cap)
  5. 8:30-10:00 Cooldown / recovery     (concurrency=6,  short prompts)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field

SHORT_PROMPTS = [
    "Explain continuous batching in LLM inference in 4 concise bullet points.",
    "What is the difference between TTFT and inter-token latency (ITL)?",
    "Why is LLM prefill compute-bound while decode is memory-bandwidth-bound?",
    "Explain PagedAttention and how KV cache blocks prevent memory fragmentation.",
    "Why does an NVIDIA T4 GPU require FP16 (--dtype half) instead of BF16?",
    "What happens to ITL when KV cache fills up and vLLM preempts requests?",
]

LONG_CONTEXT_BLOCK = (
    "Production inference telemetry log excerpt: "
    "Continuous batching schedules iteration-level decoding across active sequences "
    "while allocating fixed-size KV cache blocks on GPU HBM/GDDR memory. "
    "When prompt lengths grow to several thousand tokens, prefill saturates Tensor Cores "
    "and can stall co-located decode iterations unless chunked prefill bounds the token budget. "
)


@dataclass(frozen=True)
class Stage:
    name: str
    duration_s: int
    concurrency: int
    long_prompt_prob: float
    max_tokens: int


DEFAULT_STAGES = [
    Stage("1-baseline", 120, 6, 0.0, 160),
    Stage("2-steady-batching", 150, 24, 0.0, 220),
    Stage("3-prefill-storm", 150, 48, 0.50, 180),
    Stage("4-burst-backpressure", 90, 60, 0.35, 160),
    Stage("5-cooldown", 90, 6, 0.0, 128),
]


@dataclass
class ReqResult:
    stage: str
    status: int
    ttft_s: float | None = None
    e2e_s: float = 0.0
    itl_samples: list[float] = field(default_factory=list)
    prompt_tokens: int = 0
    output_tokens: int = 0
    error: str = ""


def build_prompt(
    req_id: int,
    long_prompt: bool,
    prompt_chunks: int = 30,
    shared_prefix: bool = False,
) -> str:
    base = random.choice(SHORT_PROMPTS)
    if not long_prompt:
        if shared_prefix:
            return f"System guide: {LONG_CONTEXT_BLOCK} Question ({req_id}): {base}"
        return f"[req-{req_id}] {base}"
    padding = " ".join(f"[chunk-{i}] {LONG_CONTEXT_BLOCK}" for i in range(max(1, prompt_chunks)))
    if shared_prefix:
        return (
            f"Read the following shared production telemetry document and answer the final question "
            f"in concise bullet points.\n\n{padding}\n\n[req-{req_id}] Question: {base}"
        )
    return (
        f"[req-{req_id}] Read the following technical telemetry context and summarize "
        f"the top 3 operational risks in concise bullet points.\n\n{padding}\n\nQuestion: {base}"
    )


def send_streaming_request(
    url: str,
    api_key: str,
    model: str,
    stage: Stage,
    req_id: int,
    timeout_s: float,
    prompt_chunks: int = 30,
    shared_prefix: bool = False,
    max_tokens_mode: str = "fixed",
    cancel_prob: float = 0.0,
) -> ReqResult:
    is_long = random.random() < stage.long_prompt_prob
    req_max_tokens = stage.max_tokens
    if max_tokens_mode == "lognormal":
        # Heavy-tailed realistic chat output length clamped to [16, stage.max_tokens].
        sample = round(random.lognormvariate(4.4, 0.7))
        req_max_tokens = max(16, min(stage.max_tokens, sample))
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": build_prompt(
                    req_id,
                    is_long,
                    prompt_chunks=prompt_chunks,
                    shared_prefix=shared_prefix,
                ),
            }
        ],
        "max_tokens": req_max_tokens,
        "temperature": 0.2,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Unsupported URL scheme: {url}")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")

    t0 = time.perf_counter()
    first_tok_t: float | None = None
    prev_tok_t: float | None = None
    itls: list[float] = []
    chunk_tokens = 0
    usage_prompt = 0
    usage_output = 0
    will_cancel = cancel_prob > 0.0 and random.random() < cancel_prob

    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = resp.status
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if body == "[DONE]":
                    break
                try:
                    event = json.loads(body)
                except json.JSONDecodeError:
                    continue
                usage = event.get("usage")
                if isinstance(usage, dict):
                    usage_prompt = int(usage.get("prompt_tokens") or usage_prompt)
                    usage_output = int(usage.get("completion_tokens") or usage_output)
                choices = event.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        now = time.perf_counter()
                        if first_tok_t is None:
                            first_tok_t = now
                        elif prev_tok_t is not None:
                            itls.append(now - prev_tok_t)
                        prev_tok_t = now
                        chunk_tokens += 1
                        if will_cancel and chunk_tokens >= 5:
                            break
        t_end = time.perf_counter()
        out_toks = usage_output if usage_output > 0 else chunk_tokens
        return ReqResult(
            stage=stage.name,
            status=status,
            ttft_s=(first_tok_t - t0) if first_tok_t is not None else None,
            e2e_s=t_end - t0,
            itl_samples=itls,
            prompt_tokens=usage_prompt,
            output_tokens=out_toks,
        )
    except urllib.error.HTTPError as exc:
        return ReqResult(
            stage=stage.name,
            status=exc.code,
            e2e_s=time.perf_counter() - t0,
            error=f"HTTP {exc.code}",
        )
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        return ReqResult(
            stage=stage.name,
            status=0,
            e2e_s=time.perf_counter() - t0,
            error=f"{type(exc).__name__}: {exc}",
        )


def pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, round((p / 100.0) * (len(s) - 1))))
    return s[idx]


def compute_stage_metrics(
    name: str,
    results: list[ReqResult],
    elapsed_s: float,
    gpu_usd_hr: float,
    slo_ttft_ms: float = 500.0,
    slo_itl_ms: float = 50.0,
) -> dict[str, object]:
    ok = [r for r in results if r.status == 200]
    err_429 = sum(1 for r in results if r.status == 429)
    err_other = len(results) - len(ok) - err_429
    ttfts = [r.ttft_s * 1000.0 for r in ok if r.ttft_s is not None]
    itls = [x * 1000.0 for r in ok for x in r.itl_samples]
    e2es = [r.e2e_s for r in ok]
    total_out = sum(r.output_tokens for r in ok)
    total_in = sum(r.prompt_tokens for r in ok)
    tok_s = total_out / max(elapsed_s, 1e-6)
    rps = len(ok) / max(elapsed_s, 1e-6)
    usd_per_1m = (gpu_usd_hr / (tok_s * 3600.0)) * 1_000_000.0 if tok_s > 0 else 0.0
    slo_pass = 0
    for r in ok:
        ttft_ok = r.ttft_s is not None and (r.ttft_s * 1000.0) <= slo_ttft_ms
        req_itl_p95 = pct([x * 1000.0 for x in r.itl_samples], 95) if r.itl_samples else 0.0
        itl_ok = req_itl_p95 <= slo_itl_ms
        if ttft_ok and itl_ok:
            slo_pass += 1
    goodput_pct = (100.0 * slo_pass / len(results)) if results else 0.0
    goodput_rps = slo_pass / max(elapsed_s, 1e-6)
    err_counts = Counter(r.error.split(":")[0][:28] for r in results if r.error)
    return {
        "stage": name,
        "elapsed_s": round(elapsed_s, 2),
        "total_requests": len(results),
        "ok": len(ok),
        "http_429": err_429,
        "err_other": err_other,
        "rps": round(rps, 3),
        "goodput_rps": round(goodput_rps, 3),
        "goodput_pct": round(goodput_pct, 1),
        "output_tok_s": round(tok_s, 2),
        "input_tokens": total_in,
        "output_tokens": total_out,
        "ttft_p50_ms": round(pct(ttfts, 50), 1),
        "ttft_p95_ms": round(pct(ttfts, 95), 1),
        "ttft_p99_ms": round(pct(ttfts, 99), 1),
        "itl_p50_ms": round(pct(itls, 50), 2),
        "itl_p95_ms": round(pct(itls, 95), 2),
        "itl_p99_ms": round(pct(itls, 99), 2),
        "e2e_p95_s": round(pct(e2es, 95), 2),
        "usd_per_1m_at_100pct": round(usd_per_1m, 3),
        "usd_per_1m_at_30pct": round(usd_per_1m / 0.30, 3) if usd_per_1m > 0 else 0.0,
        "slo_ttft_ms": slo_ttft_ms,
        "slo_itl_ms": slo_itl_ms,
        "errors": dict(err_counts.most_common(5)),
    }


def summarize_stage(
    name: str,
    results: list[ReqResult],
    elapsed_s: float,
    gpu_usd_hr: float,
    slo_ttft_ms: float = 500.0,
    slo_itl_ms: float = 50.0,
) -> str:
    m = compute_stage_metrics(name, results, elapsed_s, gpu_usd_hr, slo_ttft_ms, slo_itl_ms)
    err_counts = m["errors"]
    err_note = ""
    if isinstance(err_counts, dict) and err_counts:
        top = ", ".join(f"{k}:{v}" for k, v in list(err_counts.items())[:3])
        err_note = f" | errs=[{top}]"
    return (
        f"{name:<21} | ok={m['ok']:4d} 429={m['http_429']:3d} err={m['err_other']:2d} | "
        f"rps={m['rps']:4.2f} goodput={m['goodput_pct']:5.1f}% out_tok/s={m['output_tok_s']:6.1f} in_tok={m['input_tokens']:7d} | "
        f"TTFT p50/p95={m['ttft_p50_ms']:5.0f}/{m['ttft_p95_ms']:5.0f}ms | "
        f"ITL p50/p95={m['itl_p50_ms']:4.1f}/{m['itl_p95_ms']:4.1f}ms | "
        f"E2E p95={m['e2e_p95_s']:4.1f}s | $/1M@100%=${m['usd_per_1m_at_100pct']:4.2f}{err_note}"
    )


def run_stage(
    url: str,
    api_key: str,
    model: str,
    stage: Stage,
    timeout_s: float,
    req_counter: list[int],
    counter_lock: threading.Lock,
    gpu_usd_hr: float,
    prompt_chunks: int = 30,
    shared_prefix: bool = False,
    arrival_mode: str = "closed",
    target_rps: float = 0.0,
    max_tokens_mode: str = "fixed",
    cancel_prob: float = 0.0,
) -> tuple[list[ReqResult], float]:
    mode_desc = (
        f"poisson@{target_rps:.1f}rps"
        if arrival_mode == "poisson" and target_rps > 0
        else f"concurrency={stage.concurrency}"
    )
    print(
        f"\n>>> Stage {stage.name}: duration={stage.duration_s}s, "
        f"{mode_desc}, long_prompt_prob={stage.long_prompt_prob:.0%}, "
        f"max_tokens={stage.max_tokens}({max_tokens_mode}), "
        f"prompt_chunks={prompt_chunks}, shared_prefix={shared_prefix}",
        flush=True,
    )
    results: list[ReqResult] = []
    res_lock = threading.Lock()
    stop_at = time.monotonic() + stage.duration_s
    t_start = time.monotonic()

    if arrival_mode == "poisson" and target_rps > 0:
        max_inflight = max(stage.concurrency * 4, int(target_rps * 30), 64)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_inflight) as pool:
            futs: list[concurrent.futures.Future[ReqResult]] = []
            next_report = time.monotonic() + 30.0
            while time.monotonic() < stop_at:
                time.sleep(random.expovariate(target_rps))
                if time.monotonic() >= stop_at:
                    break
                with counter_lock:
                    req_counter[0] += 1
                    rid = req_counter[0]
                fut = pool.submit(
                    send_streaming_request,
                    url,
                    api_key,
                    model,
                    stage,
                    rid,
                    timeout_s,
                    prompt_chunks,
                    shared_prefix,
                    max_tokens_mode,
                    cancel_prob,
                )
                futs.append(fut)
                done_futs = [f for f in futs if f.done()]
                if done_futs:
                    with res_lock:
                        for df in done_futs:
                            results.append(df.result())
                    futs = [f for f in futs if not f.done()]
                now = time.monotonic()
                if now >= next_report:
                    with res_lock:
                        snap = list(results)
                    print("  [live] " + summarize_stage(stage.name, snap, now - t_start, gpu_usd_hr), flush=True)
                    next_report = now + 30.0
            for f in futs:
                results.append(f.result())
    else:

        def worker() -> None:
            while time.monotonic() < stop_at:
                with counter_lock:
                    req_counter[0] += 1
                    rid = req_counter[0]
                r = send_streaming_request(
                    url,
                    api_key,
                    model,
                    stage,
                    rid,
                    timeout_s,
                    prompt_chunks=prompt_chunks,
                    shared_prefix=shared_prefix,
                    max_tokens_mode=max_tokens_mode,
                    cancel_prob=cancel_prob,
                )
                with res_lock:
                    results.append(r)
                if r.status != 200:
                    time.sleep(0.25)

        with concurrent.futures.ThreadPoolExecutor(max_workers=stage.concurrency) as pool:
            futs = [pool.submit(worker) for _ in range(stage.concurrency)]
            next_report = time.monotonic() + 30.0
            while any(not f.done() for f in futs):
                time.sleep(1.0)
                now = time.monotonic()
                if now >= next_report:
                    with res_lock:
                        snap = list(results)
                    print("  [live] " + summarize_stage(stage.name, snap, now - t_start, gpu_usd_hr), flush=True)
                    next_report = now + 30.0
            for f in futs:
                f.result()

    elapsed = time.monotonic() - t_start
    print("  [done] " + summarize_stage(stage.name, results, elapsed, gpu_usd_hr), flush=True)
    return results, elapsed


def main() -> int:
    parser = argparse.ArgumentParser(description="Staged 10-minute LLM SSE load test")
    parser.add_argument("--url", default="http://127.0.0.1:4000/v1/chat/completions")
    parser.add_argument("--model", default="lab-qwen-1.5b")
    parser.add_argument("--api-key", default=os.environ.get("LITELLM_API_KEY", ""))
    parser.add_argument("--scale", type=float, default=1.0, help="Duration scale factor (1.0 = 10 min)")
    parser.add_argument("--concurrency-mult", type=float, default=1.0, help="Multiply stage concurrencies")
    parser.add_argument("--custom", action="store_true", help="Run a single custom stage with explicit parameters")
    parser.add_argument("--stage-name", default="custom-experiment", help="Label for custom stage")
    parser.add_argument("--concurrency", type=int, default=12, help="Concurrent workers in --custom mode")
    parser.add_argument("--duration", type=int, default=90, help="Duration seconds in --custom mode")
    parser.add_argument("--long-prompt-prob", type=float, default=0.0, help="Probability (0..1) of long prompt")
    parser.add_argument("--prompt-chunks", type=int, default=30, help="Number of ~60-tok blocks for long prompts")
    parser.add_argument("--max-tokens", type=int, default=160, help="Max output tokens in --custom mode")
    parser.add_argument(
        "--shared-prefix", action="store_true", help="Keep prompt prefix identical to trigger vLLM prefix caching"
    )
    parser.add_argument(
        "--arrival-mode",
        choices=["closed", "poisson"],
        default="closed",
        help="Closed-loop concurrency vs open-loop Poisson arrivals",
    )
    parser.add_argument("--target-rps", type=float, default=0.0, help="Target RPS for --arrival-mode poisson")
    parser.add_argument(
        "--max-tokens-mode",
        choices=["fixed", "lognormal"],
        default="fixed",
        help="Fixed max_tokens or heavy-tailed lognormal distribution",
    )
    parser.add_argument(
        "--cancel-prob",
        type=float,
        default=0.0,
        help="Probability (0..1) of client closing SSE stream after 5 tokens",
    )
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--gpu-usd-hr", type=float, default=0.526, help="GPU instance on-demand $/hr")
    parser.add_argument("--slo-ttft-ms", type=float, default=500.0, help="TTFT SLO threshold (ms) for goodput")
    parser.add_argument("--slo-itl-ms", type=float, default=50.0, help="ITL p95 SLO threshold (ms) for goodput")
    parser.add_argument("--profile", default="custom", help="Hardware/engine profile label (e.g. g4dn-1x-t4-fp16)")
    parser.add_argument("--json-out", default="", help="Optional path to write structured JSON benchmark artifact")
    args = parser.parse_args()

    if not args.api_key:
        print("ERROR: pass --api-key or set LITELLM_API_KEY", file=sys.stderr)
        return 2

    if args.custom:
        stages = [
            Stage(
                args.stage_name,
                max(5, args.duration),
                max(1, args.concurrency),
                min(1.0, max(0.0, args.long_prompt_prob)),
                max(8, args.max_tokens),
            )
        ]
    else:
        stages = [
            Stage(
                s.name,
                max(5, round(s.duration_s * args.scale)),
                max(1, round(s.concurrency * args.concurrency_mult)),
                s.long_prompt_prob,
                s.max_tokens,
            )
            for s in DEFAULT_STAGES
        ]
    total_s = sum(s.duration_s for s in stages)
    print(f"Starting staged load test: {len(stages)} stages, total ~{total_s}s ({total_s / 60:.1f} min)")
    print(
        f"Target: {args.url} | model={args.model} | shared_prefix={args.shared_prefix} | chunks={args.prompt_chunks}",
        flush=True,
    )

    req_counter = [0]
    counter_lock = threading.Lock()
    stage_summaries: list[str] = []
    stage_records: list[dict[str, object]] = []
    all_results: list[ReqResult] = []
    t0 = time.monotonic()

    for stage in stages:
        res, elapsed = run_stage(
            args.url,
            args.api_key,
            args.model,
            stage,
            args.timeout,
            req_counter,
            counter_lock,
            args.gpu_usd_hr,
            prompt_chunks=args.prompt_chunks,
            shared_prefix=args.shared_prefix,
            arrival_mode=args.arrival_mode,
            target_rps=args.target_rps,
            max_tokens_mode=args.max_tokens_mode,
            cancel_prob=min(1.0, max(0.0, args.cancel_prob)),
        )
        all_results.extend(res)
        rec = compute_stage_metrics(
            stage.name, res, elapsed, args.gpu_usd_hr, args.slo_ttft_ms, args.slo_itl_ms
        )
        rec["concurrency"] = stage.concurrency
        rec["long_prompt_prob"] = stage.long_prompt_prob
        rec["max_tokens"] = stage.max_tokens
        stage_records.append(rec)
        stage_summaries.append(
            summarize_stage(stage.name, res, elapsed, args.gpu_usd_hr, args.slo_ttft_ms, args.slo_itl_ms)
        )

    total_elapsed = time.monotonic() - t0
    total_rec = compute_stage_metrics(
        "TOTAL", all_results, total_elapsed, args.gpu_usd_hr, args.slo_ttft_ms, args.slo_itl_ms
    )
    print("\n" + "=" * 128)
    print("FINAL SUMMARY (save with --json-out benchmarks/results/<run>.json and run benchmarks/render_report.py)")
    print("=" * 128)
    for line in stage_summaries:
        print(line)
    print("-" * 128)
    print(
        summarize_stage("TOTAL", all_results, total_elapsed, args.gpu_usd_hr, args.slo_ttft_ms, args.slo_itl_ms)
    )
    if args.json_out:
        out_dir = os.path.dirname(os.path.abspath(args.json_out))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        artifact = {
            "schema_version": "1.0",
            "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "profile": args.profile,
            "model": args.model,
            "url": args.url,
            "gpu_usd_hr": args.gpu_usd_hr,
            "shared_prefix": args.shared_prefix,
            "arrival_mode": args.arrival_mode,
            "max_tokens_mode": args.max_tokens_mode,
            "slo_ttft_ms": args.slo_ttft_ms,
            "slo_itl_ms": args.slo_itl_ms,
            "stages": stage_records,
            "total": total_rec,
        }
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(artifact, fh, indent=2)
        print(f"Wrote structured benchmark artifact -> {args.json_out}")
    ok_total = sum(1 for r in all_results if r.status == 200)
    out_total = sum(r.output_tokens for r in all_results if r.status == 200)
    tok_s_total = out_total / max(total_elapsed, 1e-6)
    if tok_s_total > 0:
        usd_30 = (args.gpu_usd_hr / (tok_s_total * 0.30 * 3600.0)) * 1_000_000.0
        print(
            f"Realistic 30% avg utilization cost estimate: "
            f"${usd_30:.2f} / 1M output tokens (at ${args.gpu_usd_hr:.3f}/hr)"
        )
    print(f"Completed {ok_total}/{len(all_results)} requests in {total_elapsed:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
