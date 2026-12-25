#!/usr/bin/env python3
"""KV-Cache & GPU Memory Capacity Planner for LLM Inference (stdlib-only).

Computes exact weight footprint, GQA-aware KV-cache bytes per token, usable KV
token budget, max concurrent sequences at target context length, and TP vs. DP
parallelism guidance for common NVIDIA GPUs (T4, L4, A10G, A100, H100).
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    name: str
    params_b: float
    num_layers: int
    num_kv_heads: int
    head_dim: int


@dataclass(frozen=True)
class GpuSpec:
    name: str
    vram_gb: float
    bandwidth_gb_s: float
    usd_per_hr: float
    supports_bf16: bool
    supports_fp8: bool


MODELS: dict[str, ModelSpec] = {
    "qwen2.5-1.5b": ModelSpec("Qwen/Qwen2.5-1.5B-Instruct", 1.54, 28, 2, 128),
    "qwen2.5-7b": ModelSpec("Qwen/Qwen2.5-7B-Instruct", 7.61, 28, 4, 128),
    "qwen2.5-14b": ModelSpec("Qwen/Qwen2.5-14B-Instruct", 14.77, 48, 8, 128),
    "llama3.1-8b": ModelSpec("meta-llama/Llama-3.1-8B-Instruct", 8.03, 32, 8, 128),
    "llama3.1-70b": ModelSpec("meta-llama/Llama-3.1-70B-Instruct", 70.55, 80, 8, 128),
}

GPUS: dict[str, GpuSpec] = {
    "t4": GpuSpec("NVIDIA T4 16GB (g4dn)", 16.0, 300.0, 0.526, False, False),
    "l4": GpuSpec("NVIDIA L4 24GB (g6)", 24.0, 300.0, 0.805, True, True),
    "a10g": GpuSpec("NVIDIA A10G 24GB (g5)", 24.0, 600.0, 1.006, True, False),
    "a100-80g": GpuSpec("NVIDIA A100 80GB (p4de)", 80.0, 2039.0, 4.10, True, False),
    "h100-80g": GpuSpec("NVIDIA H100 80GB (p5)", 80.0, 3350.0, 6.89, True, True),
}

DTYPE_BYTES: dict[str, float] = {
    "fp16": 2.0,
    "bf16": 2.0,
    "fp8": 1.0,
    "awq": 0.55,  # 4-bit weights + group scale/zero-point overhead
    "gptq": 0.55,
}


def compute_capacity(
    model: ModelSpec,
    gpu: GpuSpec,
    tp: int = 1,
    weight_dtype: str = "fp16",
    kv_dtype: str = "fp16",
    gpu_mem_util: float = 0.85,
    context_len: int = 4096,
    activation_overhead_gb: float = 1.2,
) -> dict[str, object]:
    """Compute per-GPU memory budget, KV token capacity, and theoretical decode ceiling."""
    w_bytes = DTYPE_BYTES[weight_dtype]
    kv_bytes = DTYPE_BYTES[kv_dtype]

    total_weights_gb = (model.params_b * 1e9 * w_bytes) / (1024**3)
    weights_per_gpu_gb = total_weights_gb / tp
    usable_vram_per_gpu_gb = gpu.vram_gb * gpu_mem_util
    kv_budget_per_gpu_gb = usable_vram_per_gpu_gb - weights_per_gpu_gb - activation_overhead_gb
    fits = kv_budget_per_gpu_gb > 0.25

    # Exact KV cache bytes per token across all layers (K + V = 2 tensors)
    kv_bytes_per_token_total = 2 * model.num_layers * model.num_kv_heads * model.head_dim * kv_bytes
    kv_bytes_per_token_per_gpu = kv_bytes_per_token_total / tp

    total_kv_tokens = int((max(0.0, kv_budget_per_gpu_gb) * (1024**3)) / kv_bytes_per_token_per_gpu) if fits else 0
    max_concurrent_at_ctx = total_kv_tokens // max(1, context_len)

    # Roofline memory-bandwidth upper bound for single-sequence decode (tok/s)
    # Assumes ~75% effective HBM/GDDR bandwidth efficiency for weight reads.
    eff_bw_gb_s = gpu.bandwidth_gb_s * tp * 0.75
    theoretical_decode_tok_s_c1 = eff_bw_gb_s / max(total_weights_gb, 0.1)

    recommendation = "OK"
    if not fits:
        recommendation = "OOM: increase TP, use AWQ/FP8 quantization, or choose a larger GPU."
    elif tp > 1 and total_weights_gb + activation_overhead_gb + 2.0 < gpu.vram_gb * gpu_mem_util:
        recommendation = (
            f"Fits on 1x {gpu.name.split()[1]}: prefer DP={tp} (TP=1) for max throughput & lowest $/1M tokens; "
            f"use TP={tp} only if strict single-stream latency SLO requires it."
        )

    return {
        "model": model.name,
        "gpu": gpu.name,
        "tp": tp,
        "weight_dtype": weight_dtype,
        "kv_dtype": kv_dtype,
        "gpu_mem_util": gpu_mem_util,
        "context_len": context_len,
        "fits": fits,
        "total_weights_gb": round(total_weights_gb, 2),
        "weights_per_gpu_gb": round(weights_per_gpu_gb, 2),
        "kv_budget_per_gpu_gb": round(max(0.0, kv_budget_per_gpu_gb), 2),
        "kv_kb_per_token_total": round(kv_bytes_per_token_total / 1024.0, 2),
        "total_kv_tokens": total_kv_tokens,
        "max_concurrent_at_ctx": max_concurrent_at_ctx,
        "theoretical_decode_tok_s_c1": round(theoretical_decode_tok_s_c1, 1),
        "recommendation": recommendation,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="GQA-aware KV-cache & VRAM capacity planner")
    parser.add_argument("--model", choices=sorted(MODELS.keys()), default="qwen2.5-7b")
    parser.add_argument("--gpu", choices=sorted(GPUS.keys()), default="l4")
    parser.add_argument("--tp", type=int, default=1)
    parser.add_argument("--weight-dtype", choices=sorted(DTYPE_BYTES.keys()), default="bf16")
    parser.add_argument("--kv-dtype", choices=["fp16", "bf16", "fp8"], default="fp8")
    parser.add_argument("--gpu-mem-util", type=float, default=0.85)
    parser.add_argument("--context-len", type=int, default=4096)
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args()

    res = compute_capacity(
        MODELS[args.model],
        GPUS[args.gpu],
        tp=max(1, args.tp),
        weight_dtype=args.weight_dtype,
        kv_dtype=args.kv_dtype,
        gpu_mem_util=args.gpu_mem_util,
        context_len=args.context_len,
    )
    if args.json:
        print(json.dumps(res, indent=2))
        return 0

    print(f"Model: {res['model']} ({res['weight_dtype'].upper()} weights, {res['kv_dtype'].upper()} KV)")
    print(f"Hardware: {res['tp']}x {res['gpu']} (gpu_memory_utilization={res['gpu_mem_util']})")
    print(f"  Weights/GPU:         {res['weights_per_gpu_gb']} GB (total {res['total_weights_gb']} GB)")
    print(f"  KV Budget/GPU:       {res['kv_budget_per_gpu_gb']} GB")
    print(f"  KV Footprint/Token:  {res['kv_kb_per_token_total']} KiB (total across TP)")
    print(f"  Total KV Capacity:   {res['total_kv_tokens']:,} tokens")
    print(f"  Max Concurrency:     {res['max_concurrent_at_ctx']} full {res['context_len']}-tok sequences")
    print(f"  Roofline c=1 Decode: ~{res['theoretical_decode_tok_s_c1']} tok/s (bandwidth bound)")
    print(f"  Guidance:            {res['recommendation']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
