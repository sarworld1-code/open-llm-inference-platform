# Rung 5 (`72B` Dense, Multi-GPU `TP=4` Mandatory): `Qwen/Qwen2.5-72B-Instruct-AWQ` (AWQ 4-bit, `4× NVIDIA L4 96 GB`)

## Test Conditions & Parallelism Topology

| Dimension | Configuration |
|---|---|
| **Model** | `Qwen/Qwen2.5-72B-Instruct-AWQ` (**72.7B params**, GQA: 80 layers, 8 KV heads, `head_dim=128`) |
| **GPU Topology** | **Multi-GPU, Single-Node** (`1` GPU node, **`4× NVIDIA L4 24 GB = 96 GB GDDR6`**, Ada Lovelace SM 8.9, PCIe) |
| **AWS Instance & Rate** | `g6.12xlarge` (`48 vCPU`, `192 GB RAM`, `$4.60/hr` On-Demand GPU node) on AWS EKS `1.37` |
| **Parallelism** | **`TP=4, PP=1, DP=1`** (**mandatory multi-GPU** — ~41.5 GiB weights sharded `~10.4 GiB/GPU`; `distributedExecutorBackend=mp` + NCCL AllReduce, `32 GiB` `/dev/shm`) |
| **Weight / KV Precision** | **AWQ 4-bit (W4A16, `--quantization awq --dtype half`)** weights (~41.5 GiB total) · **FP16** KV cache (`320 KiB/token` total, `80 KiB/token/GPU`) |
| **vLLM Engine Settings** | `vLLM v0.35.0` · `maxModelLen=4096` · `gpuMemoryUtilization=0.90` · `maxNumSeqs=24` · Chunked Prefill ON (`maxNumBatchedTokens=2048`) · Automatic Prefix Caching ON |
| **Gateway & Router** | `LiteLLM v1.114.2` (HPA `2→7`, `maxParallelRequests=24`, `rpm=1200`, Redis `8.6.10`) → L7 KV-Aware Consistent-Hash Router (`inference-router`) |
| **Helm Profile** | `charts/llm/values-eks-multi-gpu-l4.yaml` + `charts/llm/values-eks-l4-72b-awq.yaml` |
| **Eval Gate** | **`PASS` (`5/5 = 100%`, `worst_e2e = 2.37 s`)** ([eks-l4-72b-awq-eval-gate.json](results/eks-l4-72b-awq-eval-gate.json)) |
| **SLO Definition** | Interactive Goodput = HTTP `200` AND `TTFT <= 500 ms` AND `ITL p95 <= 50 ms` |

---

## 1. Benchmark Results Summary (`g6.12xlarge`, `4× L4`, `$4.60/hr`)

| Profile | Model | Peak Out tok/s | Goodput (`ITL<=50ms`) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `eks-g6-12xlarge-4x-l4-72b-awq-5stage` | `prod-qwen-72b-awq-l4` | **182.0** | 0.0% | 28036 | 131.5 | **$12.60** | **$42.00** | [eks-g6-12xlarge-4x-l4-72b-awq-5stage.json](results/eks-g6-12xlarge-4x-l4-72b-awq-5stage.json) |
| `eks-l4-72b-awq-concurrency-sweep` | `prod-qwen-72b-awq-l4` | 166.7 | 0.0% | 1760 | 79.0 | $13.96 | $46.54 | [eks-l4-72b-awq-concurrency-sweep.json](results/eks-l4-72b-awq-concurrency-sweep.json) |
| `eks-l4-72b-awq-prefix-off` | `prod-qwen-72b-awq-l4` | 23.2 | 0.0% | 11321 | 62.0 | $54.98 | $183.26 | [eks-l4-72b-awq-prefix-off.json](results/eks-l4-72b-awq-prefix-off.json) |
| `eks-l4-72b-awq-prefix-on` | `prod-qwen-72b-awq-l4` | **59.4** | 0.0% | **3403** | 64.5 | **$21.51** | **$71.69** | [eks-l4-72b-awq-prefix-on.json](results/eks-l4-72b-awq-prefix-on.json) |

## 2. Concurrency Scaling Sweep (`c = 1 → 16`, Silicon Bandwidth Roofline)

| Concurrency | OK / 429 / Err | RPS | Out tok/s | TTFT p50 / p95 | ITL p50 / p95 | E2E p95 | $/1M @100% |
|---:|---|---:|---:|---:|---:|---:|---:|
| `c = 1` | 4 / 0 / 0 | 0.16 | **20.1** | **198 / 338 ms** | **47.2 / 52.9 ms** | 6.2 s | $63.42 |
| `c = 2` | 8 / 0 / 0 | 0.31 | 38.1 | 280 / 365 ms | 48.2 / 56.5 ms | 6.6 s | $33.57 |
| `c = 4` | 12 / 0 / 0 | 0.57 | 72.3 | 372 / 568 ms | 51.0 / 59.3 ms | 7.0 s | $17.67 |
| `c = 8` | 24 / 0 / 0 | 0.96 | 120.7 | 659 / 969 ms | 56.2 / 65.9 ms | 8.3 s | $10.59 |
| `c = 12` | 25 / 0 / 0 | 0.96 | 123.0 | 1199 / 1316 ms | 67.5 / 80.2 ms | 10.3 s | $10.39 |
| `c = 16` | 36 / 0 / 0 | 1.33 | **166.7** | 945 / 1762 ms | 68.1 / 85.2 ms | 11.0 s | **$7.66** |

## 3. Automatic Prefix Caching A/B (`c = 4`, ~1.8k-Token RAG Prompts)

| Mode | Out tok/s | TTFT p50 | TTFT p95 | ITL p95 | E2E p95 | $/1M @100% | Delta |
|---|---:|---:|---:|---:|---:|---:|---|
| Unique prefixes (`prefix-off`) | 23.2 | 8,774 ms | 11,321 ms | 62.0 ms | 16.6 s | $54.98 | Baseline |
| Shared prefix (`prefix-on`) | **59.4** | **312 ms** | **3,403 ms** | 64.5 ms | **8.4 s** | **$21.51** | **28.1× faster TTFT p50 · 2.56× throughput · 61% lower cost** |

## 4. Staged 5-Stage Load Up to `c = 42` (`1,704` Requests, `0` 5xx / `0` OOM)

| Stage | Concurrency | OK / 429 / Err | Out tok/s | TTFT p50 / p95 | ITL p50 / p95 | $/1M @100% | Observed Behavior |
|---|---:|---|---:|---:|---:|---:|---|
| `1-baseline` | 4 | 20 / 0 / 0 | 68.7 | **301 / 649 ms** | 51.7 / 61.5 ms | $18.59 | Interactive 72B baseline |
| `2-steady-batching` | 17 | 52 / 0 / 0 | **182.0** | 1129 / 1768 ms | 74.0 / 89.1 ms | **$7.02** | **9.1×** throughput vs `c=1`, **89%** lower cost |
| `3-prefill-storm` | 34 | 39 / **787** / 0 | 71.2 | 19244 / 33480 ms | 80.9 / 2547.1 ms | $17.96 | LiteLLM `maxParallelRequests=24` sheds burst cleanly |
| `4-burst-backpressure` | 42 | 24 / **766** / 0 | 116.5 | 7647 / 17069 ms | 80.0 / 147.8 ms | $10.96 | Sustained admission control (`0` OOM/preemptions) |
| `5-cooldown` | 4 | 16 / 0 / 0 | 67.7 | 565 / 588 ms | 52.0 / 67.9 ms | $18.88 | Clean recovery |

## 5. Live 4-GPU Telemetry, Autoscaling & Cluster Health Proof

Captured directly from Prometheus ([eks-l4-72b-awq-telemetry-snapshot.json](results/eks-l4-72b-awq-telemetry-snapshot.json)):

| Category | Metric | Measured Live Value | Proof |
|---|---|---:|---|
| **Cluster Health** | Prometheus Scrape Targets `UP` | **27 / 27 (100%)** | Zero down targets, **0 firing alerts** |
| **Autoscaling** | LiteLLM HPA / KEDA `vllm` Desired | **`7 / 8` · `1 → 2` desired** | Both HPA and KEDA triggered live (`waiting=9 > 8`) |
| **NVIDIA DCGM (`4× L4`)** | Peak SM Compute / Mem BW Util | **100.0% / 99.0%** | Textbook memory-bandwidth saturation across `gpu="0..3"` |
| **NVIDIA DCGM (`4× L4`)** | Peak VRAM / Power / Temp per GPU | **20,168 MiB / 72.5 W / 83 °C** | Symmetric `~20 GiB × 4` allocation, `< 85 °C` throttle limit |
| **vLLM Engine (`TP=4`)** | Peak Prefill / Decode Throughput | **1,183 / 203.6 tok/s** | **`25.9%`** peak KV cache (`320 KiB/tok`), **0 preemptions**, **`87.3%`** prefix hit rate |

## 6. What These Results Mean (Silicon Roofline Proof for `72B`)

1. **Measured Within 7% of the Hardware Memory-Bandwidth Roofline:**
   `4× NVIDIA L4` provides `4 × 300 GB/s = 1,200 GB/s` peak GDDR6 bandwidth (~`900 GB/s` effective). Reading `41.5 GB` of 72B AWQ weights once per decode step bounds single-stream speed to **`900 / 41.5 = ~21.7 tok/s` (`46 ms/tok`)**. Our live EKS cluster measured **`20.1 tok/s` (`47.2 ms` ITL p50)** — proving empirically that the serving stack is hardware-optimal and why **HBM GPUs (`A100` 2,039 GB/s or `H100` 3,350 GB/s)** are required if you need `< 30 ms` ITL on `70B+` models, whereas **`4× L4` (`$4.60/hr`)** is a cost-effective `~$7/1M` batch/reasoning engine!
2. **Prefix Caching Delivers `28.1×` TTFT Speedup on `72B` RAG:**
   Across the entire **48× scaling ladder**, RAG prefix-cache TTFT speedup scaled monotonically with model compute: `7.6×` (`1.5B`) → `19.5×` (`32B`) → **`28.1×` (`72B`, `8,774 → 312 ms`)**, cutting 72B RAG cost **61%** (`$54.98 → $21.51/1M`).

## 7. Pareto & Scaling Charts (`charts/`)

![Inference Pareto Frontier](charts/pareto_throughput_vs_itl.svg)

![Prefill Scaling: TTFT p95 vs Concurrency](charts/ttft_vs_concurrency.svg)

## 8. Live 4-GPU Cluster Screenshots (`screenshots/`)

### Grafana — NVIDIA DCGM 4-GPU Lockstep (`Qwen2.5-72B-AWQ`: `100%` SM, `99%` Mem BW, `19.7 GiB × 4`, `81–83 °C`)
![Grafana 4x L4 72B-AWQ DCGM Lockstep](screenshots/grafana-gpu-dcgm-dashboard.png)

### Grafana — vLLM Inference (`72B AWQ TP=4`: `25.9%` KV Cache, `87%` Prefix Cache Hit, `0` Preemptions)
![Grafana vLLM 72B-AWQ Dashboard](screenshots/grafana-vllm-dashboard.png)

### Grafana — FinOps & 3-Layer Autoscaling (LiteLLM HPA `2→7`, KEDA `vllm` `1→2`, `0` Firing Alerts)
![Grafana FinOps and Autoscaling 72B-AWQ](screenshots/grafana-vllm-finops-and-autoscaling.png)
