# Rung 3 (Multi-GPU Single-Node `TP=4`): `Qwen/Qwen2.5-7B-Instruct` (BF16, `4× NVIDIA L4 96 GB`)

## Test Conditions & Parallelism Topology

| Dimension | Configuration |
|---|---|
| **Model** | `Qwen/Qwen2.5-7B-Instruct` (7.61B params, GQA: 28 layers, 4 KV heads, `head_dim=128`) |
| **GPU Topology** | **Multi-GPU, Single-Node** (`1` GPU node, **`4× NVIDIA L4 24 GB = 96 GB GDDR6`**, Ada Lovelace SM 8.9, PCIe) |
| **AWS Instance & Rate** | `g6.12xlarge` (`48 vCPU`, `192 GB RAM`, `$4.60/hr` On-Demand GPU node) on AWS EKS `1.37` |
| **Parallelism** | **`TP=4, PP=1, DP=1`** (single-node 4-GPU Tensor Parallelism via `distributedExecutorBackend=mp` + NCCL AllReduce, `32 GiB` `/dev/shm`) |
| **Weight / KV Precision** | **Native BF16 (`--dtype bfloat16`)** weights (~3.55 GiB/GPU sharded) · **Native BF16** KV cache (`56 KiB/token` total, `14 KiB/token/GPU`) · **FlashAttention-2** |
| **vLLM Engine Settings** | `vLLM v0.35.0` · `maxModelLen=16384` · `gpuMemoryUtilization=0.90` · `maxNumSeqs=96` · Chunked Prefill ON (`maxNumBatchedTokens=2048`) · Automatic Prefix Caching ON |
| **Gateway & Router** | `LiteLLM v1.114.2` (HPA `2→7`, `maxParallelRequests=96`, `rpm=1200`, Redis `8.6.10`) → L7 KV-Aware Consistent-Hash Router (`inference-router`) |
| **Helm Profile** | `charts/llm/values-eks-multi-gpu-l4.yaml` |
| **Eval Gate Incident** | **Caught uncalibrated FP8 KV corruption!** `40%` FAIL (`--kv-cache-dtype fp8`) → **`80%` PASS (`worst_e2e = 0.92 s`)** with native BF16 KV ([before](results/eks-l4-tp4-eval-gate-fp8kv-corrupted.json) vs [after](results/eks-l4-tp4-eval-gate-bf16.json)) |
| **SLO Definition** | Interactive Goodput = HTTP `200` AND `TTFT <= 500 ms` AND `ITL p95 <= 50 ms` |

---

## Real-World Eval Gate Catch: Uncalibrated FP8 KV Corruption

During initial deployment of `Qwen2.5-7B-Instruct` with `--kv-cache-dtype fp8` (without per-layer KV calibration scales), the Argo CD `PostSync` **`llm-eval-gate`** Job automatically failed (`accuracy = 2/5 = 40%`), catching garbled tokens (`PagedNet'sagedAttention...`, repeated `{` in JSON output) caused by Qwen2.5 KV-cache outliers overflowing `fp8_e4m3`. Switching to native **BF16 KV cache** immediately restored **`EVAL_GATE=PASS` (`4/5 = 80%`, `worst_e2e = 0.92 s`)** while still leaving ~70 GiB of KV headroom across the `4× L4` GPUs.

---

## 1. Benchmark Results Summary (`g6.12xlarge`, `4× L4`, `$4.60/hr`)

| Profile | Model | Peak Out tok/s | Goodput (SLO) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `eks-g6-12xlarge-4x-l4-tp4-5stage` | `prod-qwen-7b-l4` | **793.6** | 20.9% | 13502 | 382.6 | **$2.46** | **$8.19** | [eks-g6-12xlarge-4x-l4-tp4-5stage.json](results/eks-g6-12xlarge-4x-l4-tp4-5stage.json) |
| `eks-l4-tp4-concurrency-sweep` | `prod-qwen-7b-l4` | 458.7 | 26.6% | 10888 | 37.5 | $4.03 | $13.43 | [eks-l4-tp4-concurrency-sweep.json](results/eks-l4-tp4-concurrency-sweep.json) |
| `eks-l4-tp4-prefix-off` | `prod-qwen-7b-l4` | 168.9 | 0.0% | 4169 | 87.2 | $7.57 | $25.24 | [eks-l4-tp4-prefix-off.json](results/eks-l4-tp4-prefix-off.json) |
| `eks-l4-tp4-prefix-on` | `prod-qwen-7b-l4` | **379.9** | **64.7%** | **729** | **44.8** | **$3.37** | **$11.23** | [eks-l4-tp4-prefix-on.json](results/eks-l4-tp4-prefix-on.json) |

## 2. Concurrency Scaling Sweep (`c = 1 → 48`, Exact SLO Knee)

| Concurrency | OK / 429 / Err | RPS | Out tok/s | SLO Goodput (`TTFT<=500ms, ITL<=50ms`) | TTFT p50 / p95 | ITL p50 / p95 | E2E p95 | $/1M @100% |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `c = 1` | 8 / 0 / 0 | 0.38 | 53.3 | **100.0%** | 124 / 304 ms | **16.9 / 24.3 ms** | 2.6 s | $23.99 |
| `c = 4` | 34 / 0 / 0 | 1.48 | 184.6 | 91.2% | 196 / 326 ms | 18.1 / 30.2 ms | 3.0 s | $6.92 |
| `c = 8` | 62 / 0 / 0 | 2.69 | **340.8** | **96.8%** | **259 / 444 ms** | **18.9 / 35.3 ms** | **3.2 s** | **$3.75** |
| `c = 16` | 84 / 0 / 0 | 3.65 | **458.7** | 2.4% | 1396 / 2190 ms | 4.2 / 104.6 ms | 5.0 s | **$2.79** |
| `c = 32` | 88 / 0 / 0 | 2.75 | 357.6 | 0.0% | 4470 / 8886 ms | 0.1 / 16.3 ms | 13.1 s | $3.57 |
| `c = 48` | 103 / 0 / 0 | 3.31 | 431.0 | 0.0% | 10043 / 13123 ms | 0.1 / 8.7 ms | 15.7 s | $2.96 |

## 3. Automatic Prefix Caching A/B (`c = 12`, ~1.8k-Token RAG Prompts)

| Mode | Out tok/s | SLO Goodput | TTFT p50 / p95 | ITL p95 | $/1M @100% | Delta |
|---|---:|---:|---:|---:|---:|---|
| Unique prefixes (`prefix-off`) | 168.9 | 0.0% | 2,722 / 4,169 ms | 87.2 ms | $7.57 | Baseline |
| Shared prefix (`prefix-on`) | **379.9** | **64.7%** | **729 ms** (p95) | **44.8 ms** | **$3.37** | **5.7× lower TTFT p95 · 2.25× throughput · 55% lower cost** |

## 4. Staged 5-Stage Load Up to `c = 96` (`756 / 756` Requests, `0` Errors)

| Stage | Concurrency | OK / 429 / Err | Out tok/s | SLO Goodput | TTFT p50 / p95 | ITL p50 / p95 | $/1M @100% | Observed Behavior |
|---|---:|---|---:|---:|---:|---:|---:|---|
| `1-baseline` | 10 | 106 / 0 / 0 | 384.2 | 61.3% | 419 / 716 ms | 20.5 / 39.1 ms | $3.33 | Interactive baseline |
| `2-steady-batching` | 38 | 215 / 0 / 0 | **793.6** | 0.0% | 3039 / 4796 ms | 0.2 / 196.8 ms | **$1.61** | **14.9×** throughput vs `c=1` |
| `3-prefill-storm` | 77 | 154 / 0 / 0 | 448.7 | 0.0% | 8272 / 15060 ms | 0.1 / 436.2 ms | $2.85 | `9.4K tok/s` prefill peak, `0` errors/OOM |
| `4-burst-backpressure` | 96 | 184 / 0 / 0 | 503.1 | 0.0% | 8344 / 11949 ms | 0.1 / 431.4 ms | $2.54 | Sustained `88` concurrent running reqs |
| `5-cooldown` | 10 | 97 / 0 / 0 | 391.2 | **95.9%** | **343 / 473 ms** | **20.8 / 34.6 ms** | $3.27 | Instant full recovery |

## 5. Live 4-GPU Telemetry, Autoscaling & Cluster Health Proof

Captured directly from Prometheus ([eks-l4-tp4-telemetry-snapshot.json](results/eks-l4-tp4-telemetry-snapshot.json)):

| Category | Metric | Measured Live Value | Proof |
|---|---|---:|---|
| **Cluster Health** | Prometheus Scrape Targets `UP` | **27 / 27 (100%)** | Zero down targets, **0 firing alerts** |
| **Gateway Autoscaling** | LiteLLM HPA Replicas | **`2 → 7` (max 8)** | HPA scaled LiteLLM automatically under `c = 96` load |
| **NVIDIA DCGM (`4× L4`)** | Peak SM Compute / Mem BW Util | **100.0% / 99.0%** | All 4 GPUs (`gpu="0..3"`) move in symmetric NCCL lockstep |
| **NVIDIA DCGM (`4× L4`)** | Peak VRAM / Power / Temp per GPU | **21,534 MiB / 72.9 W / 75 °C** | Symmetric `~21 GiB × 4` allocation, zero thermal throttling |
| **vLLM Engine (`TP=4`)** | Peak Prefill / Decode Throughput | **9,404 / 781 tok/s** | **`88` concurrent running**, **0 preemptions**, `7.55%` KV cache, **`92.4%`** prefix hit rate |

## 6. What These Results Mean (`4× L4 TP=4` vs. `1× T4 AWQ`)

1. **Multi-GPU `TP=4` Doubles Interactive Capacity & Cuts Single-Stream ITL:** Compared to `7B-AWQ` on `1× T4` (`c=4` SLO knee at `154 tok/s`, `21.7 ms` c=1 ITL), `4× L4 TP=4` supports **`c = 8` at `96.8%` SLO goodput (`340.8 tok/s`)**, cuts single-stream decode ITL to **`16.9 ms`**, and hits **`9,404 tok/s` prefill** (`4.7×` faster prefill).
2. **Empirical Proof of ADR-0003 (`TP=4` PCIe Overhead vs. `$/1M` Cost):** Because `g6.12xlarge` (`$4.60/hr`) costs **8.7×** more per hour than `g4dn.xlarge` (`$0.526/hr`), running `TP=4` over PCIe for a `7B` model that fits on 1 L4 yields `$1.61/1M` at peak vs. `$0.34/1M` on `1× T4 AWQ`. **Sizing rule:** Use `TP=4` on `g6.12xlarge` when you need low single-stream latency or for models that *exceed* single-GPU VRAM (`32B`–`70B`); use `DP=4` (`4× TP=1` behind `llm-d`) when optimizing `7B` throughput and `$/1M` cost.

## 7. Pareto & Scaling Charts (`charts/`)

![Inference Pareto Frontier](charts/pareto_throughput_vs_itl.svg)

![Prefill Scaling: TTFT p95 vs Concurrency](charts/ttft_vs_concurrency.svg)

## 8. Live 4-GPU Cluster Screenshots (`screenshots/`)

### Grafana — NVIDIA DCGM 4-GPU Lockstep (`gpu="0..3"` at `100%` SM Compute, `21 GiB × 4`, `72 W × 4`)
![Grafana 4x L4 DCGM Lockstep](screenshots/grafana-gpu-dcgm-dashboard.png)

### Grafana — vLLM Inference (`TP=4`: `9.4K tok/s` Prefill, `88` Concurrent Requests, `92%` Prefix Cache Hit)
![Grafana vLLM 4x L4 TP=4 Dashboard](screenshots/grafana-vllm-dashboard.png)

### Grafana — FinOps & 3-Layer Autoscaling (LiteLLM HPA `2 → 7`, `0` Firing Alerts)
![Grafana FinOps and Autoscaling 4x L4 TP=4](screenshots/grafana-vllm-finops-and-autoscaling.png)
