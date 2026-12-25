"""Unit tests for benchmark metrics, KV-cache capacity planner, and SVG report renderer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "benchmarks"))

import kv_capacity_planner as kcp
import llm_load_test as llt
import render_report as rr


def test_compute_stage_metrics_goodput_and_cost() -> None:
    results = [
        llt.ReqResult("s1", 200, ttft_s=0.18, e2e_s=1.5, itl_samples=[0.02, 0.03, 0.04], prompt_tokens=100, output_tokens=100),
        llt.ReqResult("s1", 200, ttft_s=0.80, e2e_s=2.5, itl_samples=[0.02, 0.03], prompt_tokens=100, output_tokens=100),  # fails TTFT SLO
        llt.ReqResult("s1", 200, ttft_s=0.20, e2e_s=3.0, itl_samples=[0.02, 0.09], prompt_tokens=100, output_tokens=100),  # fails ITL SLO
        llt.ReqResult("s1", 429, ttft_s=None, e2e_s=0.05, error="HTTP 429"),
    ]
    m = llt.compute_stage_metrics("s1", results, elapsed_s=10.0, gpu_usd_hr=0.526, slo_ttft_ms=500.0, slo_itl_ms=50.0)
    assert m["ok"] == 3
    assert m["http_429"] == 1
    assert m["goodput_pct"] == 25.0  # 1 of 4 meets both TTFT<=500ms & ITL<=50ms
    assert m["output_tok_s"] == 30.0
    assert float(m["usd_per_1m_at_100pct"]) > 0.0
    assert float(m["usd_per_1m_at_30pct"]) > float(m["usd_per_1m_at_100pct"])


def test_kv_capacity_planner_gqa_math_and_dp_guidance() -> None:
    # Qwen2.5-7B: 28 layers, 4 KV heads, head_dim 128 -> FP16 KV = 2*28*4*128*2 = 57,344 B = 56 KiB/tok
    res_fp16 = kcp.compute_capacity(kcp.MODELS["qwen2.5-7b"], kcp.GPUS["l4"], tp=1, weight_dtype="bf16", kv_dtype="fp16")
    assert res_fp16["fits"] is True
    assert res_fp16["kv_kb_per_token_total"] == 56.0

    # FP8 KV halves KV footprint to 28 KiB/tok
    res_fp8 = kcp.compute_capacity(kcp.MODELS["qwen2.5-7b"], kcp.GPUS["l4"], tp=1, weight_dtype="bf16", kv_dtype="fp8")
    assert res_fp8["kv_kb_per_token_total"] == 28.0
    assert int(res_fp8["total_kv_tokens"]) == int(res_fp16["total_kv_tokens"]) * 2

    # TP=4 on 4x L4 for 7B should warn that DP=4 is better for throughput/cost
    res_tp4 = kcp.compute_capacity(kcp.MODELS["qwen2.5-7b"], kcp.GPUS["l4"], tp=4, weight_dtype="bf16", kv_dtype="fp8")
    assert "DP=4" in str(res_tp4["recommendation"])

    # Llama 70B FP16 on 1x T4 must report OOM
    res_oom = kcp.compute_capacity(kcp.MODELS["llama3.1-70b"], kcp.GPUS["t4"], tp=1, weight_dtype="fp16", kv_dtype="fp16")
    assert res_oom["fits"] is False


def test_render_report_generates_markdown_and_svg(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    sample = {
        "profile": "eks-g4dn-t4",
        "model": "lab-qwen-1.5b",
        "stages": [
            {"stage": "1-baseline", "concurrency": 6, "output_tok_s": 320.0, "ttft_p95_ms": 110.0, "itl_p95_ms": 22.0},
            {"stage": "2-steady", "concurrency": 24, "output_tok_s": 915.0, "ttft_p95_ms": 183.0, "itl_p95_ms": 49.0},
        ],
        "total": {
            "goodput_pct": 94.5,
            "ttft_p95_ms": 183.0,
            "itl_p95_ms": 49.0,
            "usd_per_1m_at_100pct": 0.16,
            "usd_per_1m_at_30pct": 0.53,
        },
    }
    (results_dir / "sample.json").write_text(json.dumps(sample), encoding="utf-8")
    runs = rr.load_runs(results_dir)
    assert len(runs) == 1
    md = rr.render_markdown_table(runs)
    assert "eks-g4dn-t4" in md
    assert "915.0" in md
    svg = rr.render_svg_scatter("Test", "X", "Y", [("s1", [(320.0, 22.0, "c6"), (915.0, 49.0, "c24")])], slo_y=50.0, slo_label="SLO")
    assert svg.startswith("<svg")
    assert "SLO" in svg
