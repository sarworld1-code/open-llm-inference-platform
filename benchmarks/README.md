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

## Recorded Benchmark Results (Live AWS EKS `1.37`, `g4dn.xlarge` `1× T4`)

### 1. Summary Across Live Runs
<!-- BENCHMARK_TABLE_START -->
| Profile | Model | Peak Out tok/s | Goodput (SLO) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `eks-g4dn-xlarge-1x-t4-fp16` | `lab-qwen-1.5b` | 646.0 | 8.6% | 9489 | 173.1 | $0.41 | $1.36 | [eks-g4dn-xlarge-1x-t4-fp16.json](results/eks-g4dn-xlarge-1x-t4-fp16.json) |
| `eks-t4-prefix-off` | `lab-qwen-1.5b` | 90.1 | 0.0% | 5782 | 308.9 | $1.62 | $5.41 | [eks-t4-prefix-off.json](results/eks-t4-prefix-off.json) |
| `eks-t4-prefix-on` | `lab-qwen-1.5b` | 245.2 | 5.5% | 1338 | 64.6 | $0.60 | $1.99 | [eks-t4-prefix-on.json](results/eks-t4-prefix-on.json) |
<!-- BENCHMARK_TABLE_END -->

### 2. Staged 5-Stage Load Profile (`g4dn.xlarge`, `1× T4`, `Qwen2.5-1.5B-Instruct`, FP16)
| Stage | Concurrency | OK / 429 / Err | Out tok/s | SLO Goodput | TTFT p50 / p95 | ITL p50 / p95 | $/1M @100% | Behavior Observed |
|---|---:|---|---:|---:|---:|---:|---:|---|
| `1-baseline` | 6 | 74 / 0 / 0 | 311.4 | **87.8%** | 240 / 518 ms | 15.0 / 34.2 ms | $0.47 | Low-latency baseline |
| `2-steady-batching` | 24 | 170 / 0 / 0 | **646.0** | 0.0% | 2588 / 3512 ms | 0.3 / 134.0 ms | **$0.23** | 2.1× throughput via continuous batching |
| `3-prefill-storm` | 48 | 55 / **702** / 0 | 198.3 | 0.0% | 7814 / 13490 ms | 2.3 / 395.7 ms | $0.74 | LiteLLM `maxParallelRequests=24` sheds overload cleanly (`0` 5xx/OOM) |
| `4-burst-backpressure` | 60 | 52 / **401** / 0 | 264.7 | 0.0% | 4940 / 11886 ms | 0.4 / 299.8 ms | $0.55 | Sustained backpressure protection |
| `5-cooldown` | 6 | 66 / 0 / 0 | 308.9 | **100.0%** | 240 / 357 ms | 15.4 / 28.8 ms | $0.47 | Immediate full recovery |

### 3. Automatic Prefix Caching A/B (`c=8`, ~1.8k-token RAG Prompts, `1× T4`)
| Mode | Out tok/s | TTFT p50 | TTFT p95 | ITL p95 | $/1M @100% | Delta |
|---|---:|---:|---:|---:|---:|---|
| Unique prefixes (`prefix-off`) | 90.1 | 3,585 ms | 5,782 ms | 308.9 ms | $1.62 | Baseline |
| Shared prefix (`prefix-on`) | **245.2** | **296 ms** | **1,338 ms** | **64.6 ms** | **$0.60** | **12.1× faster TTFT p50 · 2.7× throughput · 63% lower cost** |

## Pareto & Scaling Charts (`charts/`)

![Inference Pareto Frontier: Throughput vs Decode Latency](charts/pareto_throughput_vs_itl.svg)

![Prefill Scaling: TTFT p95 vs Concurrency](charts/ttft_vs_concurrency.svg)

## Visual Evidence (`screenshots/`)

### Grafana — vLLM LLM Inference (TTFT, ITL/TPOT, Throughput, KV Cache & Prefix Cache Hit Rate)
![Grafana vLLM LLM Inference Dashboard](screenshots/grafana-vllm-dashboard.png)

### Grafana — Kubernetes, GPU & CPU (NVIDIA DCGM SM Compute, Memory Bandwidth, VRAM, Power & Temp)
![Grafana Kubernetes GPU & CPU DCGM Dashboard](screenshots/grafana-gpu-dcgm-dashboard.png)

### Interactive Inference Learning Lab UI (Live EKS KPIs & Load Runner)
![Inference Learning Lab UI](screenshots/lab-ui-live-load.png)
