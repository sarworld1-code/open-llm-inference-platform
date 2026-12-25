# Benchmarks & Empirical Evidence

This directory contains the workload generators, quality/quantization gates, KV-cache capacity planner, structured benchmark artifacts (`results/`), generated Pareto charts (`charts/`), and live cluster screenshots (`screenshots/`).

## Directory Layout

```text
benchmarks/
├── README.md                  # Methodology, SLO definitions, results & reproduction commands
├── llm_load_test.py           # Staged & custom SSE load generator (TTFT, ITL, SLO Goodput, $/1M, --json-out)
├── llm_eval_gate.py           # Fast accuracy + JSON-schema + latency SLO promotion gate
├── run_guidellm.py            # Wrapper for GuideLLM (vLLM / llm-d industry-standard benchmark sweeps)
├── run_lm_eval.py             # Wrapper for EleutherAI lm-evaluation-harness (GSM8K / MMLU quantization eval)
├── kv_capacity_planner.py     # GQA-aware KV-cache VRAM & roofline capacity calculator
├── render_report.py           # Builds Markdown comparison tables & SVG Pareto charts from results/*.json
├── results/                   # Raw JSON benchmark runs (Tier 0, Tier 1 T4, Tier 2 4x T4 / 4x L4)
├── charts/                    # Generated SVG Pareto & scaling charts
└── screenshots/               # Live Grafana (vLLM + DCGM), Lab UI, and nvidia-smi captures
```

## SLO Targets & Goodput Definition

Raw throughput (`tok/s`) hides tail latency degradation. Every run in `llm_load_test.py` reports **SLO-constrained Goodput** — the percentage of requests that simultaneously satisfy:

- **HTTP `200`** (no `429` backpressure / `5xx` errors / timeouts)
- **TTFT <= `500 ms`** (configurable via `--slo-ttft-ms`)
- **Per-request ITL p95 <= `50 ms`** (configurable via `--slo-itl-ms`, ~20 tok/s human reading floor)

## Reproduction Commands

### 1. Run a Staged 5-Stage Benchmark & Save JSON Artifact
```bash
# Tier 0 (Local) or Tier 1/2 (AWS EKS via `python cli.py eks-tunnel`)
python benchmarks/llm_load_test.py \
  --url http://127.0.0.1:4000/v1/chat/completions \
  --model prod-qwen-7b-l4 \
  --api-key sk-local-dev-key \
  --profile eks-g6-12xlarge-tp4-fp8kv \
  --gpu-usd-hr 4.60 \
  --json-out benchmarks/results/eks-g6-12xlarge-tp4-fp8kv.json
```

### 2. Run Prefix-Cache A/B Comparison (`--shared-prefix` vs. Unique Prompts)
```bash
python benchmarks/llm_load_test.py \
  --custom --stage-name prefix-cache-on --concurrency 16 --duration 90 \
  --long-prompt-prob 1.0 --prompt-chunks 30 --shared-prefix \
  --api-key sk-local-dev-key --model prod-qwen-7b-l4 \
  --profile eks-prefix-on --json-out benchmarks/results/prefix-on.json
```

### 3. Run Quality + JSON + Latency Eval Gate
```bash
python benchmarks/llm_eval_gate.py \
  --url http://127.0.0.1:4000/v1/chat/completions \
  --model prod-qwen-7b-l4 \
  --api-key sk-local-dev-key
```

### 4. Check KV-Cache Capacity & TP vs. DP Sizing
```bash
python benchmarks/kv_capacity_planner.py --model qwen2.5-7b --gpu l4 --tp 1 --weight-dtype bf16 --kv-dtype fp8 --context-len 16384
python benchmarks/kv_capacity_planner.py --model qwen2.5-7b --gpu l4 --tp 4 --weight-dtype bf16 --kv-dtype fp8 --context-len 16384
```

### 5. Run Industry-Standard GuideLLM Sweep & `lm-eval` Quantization Check
```bash
# GuideLLM sweep (pip install guidellm)
python benchmarks/run_guidellm.py --url http://127.0.0.1:4000/v1 --model prod-qwen-7b-l4 --rate-type sweep

# lm-evaluation-harness GSM8K accuracy check (pip install 'lm-eval[api]')
python benchmarks/run_lm_eval.py --url http://127.0.0.1:4000/v1 --model prod-qwen-7b-l4 --tasks gsm8k --limit 50
```

### 6. Render Comparison Table & SVG Pareto Charts
```bash
python benchmarks/render_report.py
```

---

## Recorded Benchmark Results

<!-- BENCHMARK_TABLE_START -->
_Run `llm_load_test.py --json-out benchmarks/results/<profile>.json` and `python benchmarks/render_report.py` to populate live numbers and SVG charts._
<!-- BENCHMARK_TABLE_END -->

## Visual Evidence (`screenshots/` & `charts/`)

Once live runs are captured, place screenshots in `benchmarks/screenshots/`:
- `grafana-vllm-dashboard.png` — TTFT/ITL percentiles, KV cache utilization, waiting/running queue, prefix cache hit rate
- `grafana-gpu-dcgm-dashboard.png` — DCGM GPU utilization, HBM/GDDR memory, power & temperature across `gpu="0..3"`
- `lab-ui-live-load.png` — Interactive Inference Learning Lab streaming KPIs & load scenario output
