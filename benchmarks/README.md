# Benchmarks & Empirical Evidence (Organized by Model & GPU Tier)

Every model/GPU benchmark pack is self-contained under `benchmarks/runs/<model>-<precision>-<gpu>/` with raw JSON artifacts (`results/`), generated SVG Pareto charts (`charts/`), 2× retina Grafana & Lab UI screenshots (`screenshots/`), and an engineering analysis (`README.md`).

## Directory Layout

```text
benchmarks/
├── README.md                              # Cross-model comparison matrix & reproduction guide
├── llm_load_test.py                       # Staged & custom SSE load generator (TTFT, ITL, SLO Goodput, $/1M, --json-out)
├── llm_eval_gate.py                       # Accuracy + JSON-schema + latency SLO promotion gate
├── capture_telemetry.py                   # Live Prometheus/DCGM/vLLM/KEDA/HPA telemetry snapshotter
├── kv_capacity_planner.py                 # GQA-aware KV-cache VRAM & TP vs. DP capacity calculator
├── render_report.py                       # Generates Markdown tables & SVG Pareto charts from results/*.json
├── run_guidellm.py                        # Wrapper for GuideLLM (vLLM / llm-d industry-standard sweeps)
├── run_lm_eval.py                         # Wrapper for EleutherAI lm-evaluation-harness (GSM8K / MMLU)
└── runs/
    └── qwen2.5-1.5b-fp16-1x-t4/           # Tier 1 Small Model Baseline (LIVE VERIFIED)
        ├── README.md
        ├── results/
        ├── charts/
        └── screenshots/
```

---

## Cross-Model Benchmark Ladder (Small → Largest)

| Rung & Model | GPU Topology | Parallelism & Precision | Interactive Sweet Spot (`100%` Goodput) | Peak Throughput (`$/1M` @100%) | Prefix-Cache Speedup (TTFT p95) | Autoscaling & Health | Evidence Pack |
|---|---|---|---|---|---|---|---|
| **1. `Qwen2.5-1.5B-Instruct`** *(Small)* | **Single-GPU** (`1× T4 16 GB`, `g4dn.xlarge`, `$0.526/hr`) | `TP=1, PP=1, DP=1` · **FP16** | `c=4`: `229 tok/s`, `TTFT p95 199ms`, `ITL p95 22.5ms` | **`776.4 tok/s`** (**`$0.19/1M`**) | **7.6×** (`2,994 → 396ms`) | HPA `2→6`, KEDA `1→2`, **26/26 UP · 0 alerts** | **[View Pack →](runs/qwen2.5-1.5b-fp16-1x-t4/README.md)** |
| **2. `Qwen2.5-7B-Instruct-AWQ`** *(Quantized 7B)* | **Single-GPU** (`1× T4 16 GB`, `g4dn.xlarge`, `$0.526/hr`) | `TP=1, PP=1, DP=1` · **AWQ 4-bit** + FP16 KV | `c=4`: `154 tok/s`, `TTFT p95 305ms`, `ITL p95 30.0ms` | **`425.5 tok/s`** (**`$0.34/1M`**) | **25.3×** p50 (`6,531 → 258ms`) | Eval **PASS (80%)**, HPA `6/6`, **26/26 UP · 0 alerts** | **[View Pack →](runs/qwen2.5-7b-awq-1x-t4/README.md)** |
| **3. `Qwen2.5-7B-Instruct`** *(Multi-GPU `TP=4`)* | **Multi-GPU Single-Node** (`4× L4 96 GB`, `g6.12xlarge`, `$4.60/hr`) | **`TP=4, PP=1, DP=1`** (NCCL + `mp`) · **BF16 + FA-2** | `c=8`: `341 tok/s`, `TTFT p95 444ms`, `ITL p95 35.3ms` (`96.8%`) | **`793.6 tok/s`** (**`$1.61/1M`**) | **5.7×** p95 (`4,169 → 729ms`) | Eval caught FP8 KV bug (`40%→80%`), HPA `2→7`, **27/27 UP · 0 alerts** | **[View Pack →](runs/qwen2.5-7b-bf16-4x-l4-tp4/README.md)** |
| **4. `Qwen2.5-32B-Instruct-AWQ`** *(True Multi-GPU `TP=4`)* | **Multi-GPU Single-Node** (`4× L4 96 GB`, `g6.12xlarge`, `$4.60/hr`) | **`TP=4, PP=1, DP=1`** (mandatory, NCCL + `mp`) · **AWQ 4-bit** + FP16 KV | `c=4`: `132 tok/s`, `TTFT p95 390ms`, `ITL p95 35.0ms` (`100%`) | **`446.9 tok/s`** (**`$2.86/1M`**) | **19.5×** p50 (`4,362 → 224ms`) | Eval **PASS (100% 5/5)**, HPA `6/8`, KEDA `1→2`, **26/26 UP · 0 alerts** | **[View Pack →](runs/qwen2.5-32b-awq-4x-l4-tp4/README.md)** |
| **5. `Llama-3.1-70B-Instruct-AWQ`** *(Frontier 70B)* | **Multi-GPU Single-Node** (`4× L4 96 GB`) or **Multi-Node** (`PP=2 × TP=4`, LWS) | **`TP=4`** (or **`PP=2 × TP=4`**) · **AWQ 4-bit / FP8** | _Planned_ | _Planned_ | _Planned_ | Multi-GPU / LWS Ray Pipeline Parallelism | `runs/llama3.1-70b-awq-4x-l4/` |

---

## How to Record a New Model Pack

```bash
RUN_DIR="benchmarks/runs/qwen2.5-7b-bf16-fp8kv-4x-l4"

# 1. Run staged 5-stage benchmark + save structured JSON
python benchmarks/llm_load_test.py \
  --url http://127.0.0.1:4000/v1/chat/completions \
  --model prod-qwen-7b-l4 --api-key sk-local-dev-key \
  --gpu-usd-hr 4.60 --profile eks-g6-12xlarge-4x-l4-tp4 \
  --json-out "$RUN_DIR/results/eks-5stage.json"

# 2. Capture live Prometheus/DCGM/vLLM/KEDA/HPA telemetry snapshot
python benchmarks/capture_telemetry.py --out "$RUN_DIR/results/telemetry-snapshot.json"

# 3. Render SVG Pareto & TTFT charts for that model pack
python benchmarks/render_report.py --results-dir "$RUN_DIR/results" --charts-dir "$RUN_DIR/charts"

# 4. Run KV-cache capacity sizing & optional GuideLLM / lm-eval checks
python benchmarks/kv_capacity_planner.py --model qwen2.5-7b --gpu l4 --tp 4 --weight-dtype bf16 --kv-dtype fp8 --context-len 16384
python benchmarks/run_guidellm.py --url http://127.0.0.1:4000/v1 --model prod-qwen-7b-l4 --output "$RUN_DIR/results/guidellm.json"
python benchmarks/run_lm_eval.py --url http://127.0.0.1:4000/v1 --model prod-qwen-7b-l4 --tasks gsm8k --limit 50 --output-dir "$RUN_DIR/results/lm-eval"
```
