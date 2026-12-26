# Rung 1 (Small Model Baseline): `Qwen/Qwen2.5-1.5B-Instruct` (FP16, Single-GPU `1× T4`)

## Test Conditions & Parallelism Topology

| Dimension | Configuration |
|---|---|
| **Model** | `Qwen/Qwen2.5-1.5B-Instruct` (1.54B params, GQA: 28 layers, 2 KV heads, `head_dim=128`) |
| **GPU Topology** | **Single-GPU, Single-Node** (`1` GPU node, `1× NVIDIA T4 16 GB GDDR6`, Turing SM 7.5, PCIe) |
| **AWS Instance & Rate** | `g4dn.xlarge` (`4 vCPU`, `16 GB RAM`, `$0.526/hr` On-Demand GPU node) on AWS EKS `1.37` |
| **Parallelism** | **`TP=1, PP=1, DP=1`** (single-GPU executor; KEDA `ScaledObject` min=1, max=2) |
| **Weight / KV Precision** | **FP16 (`--dtype half`)** weights (~3.0 GiB) · **FP16** KV cache (`28 KiB/token`) |
| **vLLM Engine Settings** | `vLLM v0.35.0` · `maxModelLen=4096` · `gpuMemoryUtilization=0.85` · `maxNumSeqs=64` · Chunked Prefill ON (`maxNumBatchedTokens=1024`) · Automatic Prefix Caching ON |
| **Gateway & Router** | `LiteLLM v1.114.2` (HPA `2→6`, `maxParallelRequests=24`, `rpm=600`, Redis `8.6.10`) → L7 KV-Aware Consistent-Hash Router (`inference-router`) |
| **Helm Profile** | `charts/llm/values-eks-single-gpu.yaml` |
| **SLO Definition** | Interactive Goodput = HTTP `200` AND `TTFT <= 500 ms` AND `ITL p95 <= 50 ms` |

---

## 1. Benchmark Results Summary (`g4dn.xlarge`, `1× T4`, `$0.526/hr`)

| Profile | Model | Peak Out tok/s | Goodput (SLO) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `eks-g4dn-xlarge-1x-t4-5stage` | `lab-qwen-1.5b` | **776.4** | 6.8% | 7813 | 123.8 | **$0.37** | **$1.25** | [eks-g4dn-xlarge-1x-t4-5stage.json](results/eks-g4dn-xlarge-1x-t4-5stage.json) |
| `eks-t4-concurrency-sweep` | `lab-qwen-1.5b` | 501.7 | 27.9% | 3286 | 45.5 | $0.47 | $1.56 | [eks-t4-concurrency-sweep.json](results/eks-t4-concurrency-sweep.json) |
| `eks-t4-prefix-off` | `lab-qwen-1.5b` | 145.2 | 40.4% | 2994 | 83.1 | $1.01 | $3.35 | [eks-t4-prefix-off.json](results/eks-t4-prefix-off.json) |
| `eks-t4-prefix-on` | `lab-qwen-1.5b` | **250.9** | 15.0% | **396** | **65.3** | **$0.58** | **$1.94** | [eks-t4-prefix-on.json](results/eks-t4-prefix-on.json) |

## 2. Concurrency Scaling Sweep (`c = 1 → 24`, Exact SLO Knee)

| Concurrency | OK / 429 / Err | RPS | Out tok/s | SLO Goodput (`TTFT<=500ms, ITL<=50ms`) | TTFT p50 / p95 | ITL p50 / p95 | E2E p95 | $/1M @100% |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `c = 1` | 11 / 0 / 0 | 0.50 | 61.1 | **100.0%** | 111 / 406 ms | 14.6 / 20.4 ms | 2.5 s | $2.39 |
| `c = 4` | 41 / 0 / 0 | 1.86 | **229.1** | **100.0%** | **148 / 199 ms** | **15.2 / 22.5 ms** | **2.3 s** | **$0.64** |
| `c = 8` | 75 / 0 / 0 | 3.26 | **368.5** | 66.7% | 360 / 700 ms | 14.8 / 36.3 ms | 3.0 s | **$0.40** |
| `c = 12` | 73 / 0 / 0 | 3.04 | 348.1 | 2.7% | 981 / 3285 ms | 1.7 / 73.2 ms | 5.2 s | $0.42 |
| `c = 16` | 70 / 0 / 0 | 2.91 | 335.0 | 0.0% | 1943 / 3886 ms | 0.7 / 53.3 ms | 6.8 s | $0.44 |
| `c = 24` | 102 / 1 / 0 | 4.25 | **501.7** | 0.0% | 1975 / 3403 ms | 0.8 / 81.3 ms | 7.1 s | **$0.29** |

## 3. Automatic Prefix Caching A/B (`c = 8`, ~1.8k-Token RAG Prompts)

| Mode | Out tok/s | TTFT p50 | TTFT p95 | ITL p95 | E2E p95 | $/1M @100% | Delta |
|---|---:|---:|---:|---:|---:|---:|---|
| Unique prefixes (`prefix-off`) | 145.2 | 581 ms | 2,994 ms | 83.1 ms | 9.5 s | $1.01 | Baseline |
| Shared prefix (`prefix-on`) | **250.9** | **247 ms** | **396 ms** | **65.3 ms** | **3.0 s** | **$0.58** | **7.6× lower TTFT p95 · 1.73× throughput · 42% lower cost** |

## 4. Staged 5-Stage Load, Prefill Storm & Backpressure (`2,327` Requests)

| Stage | Concurrency | OK / 429 / Err | Out tok/s | SLO Goodput | TTFT p50 / p95 | ITL p50 / p95 | $/1M @100% | Observed Behavior |
|---|---:|---|---:|---:|---:|---:|---:|---|
| `1-baseline` | 6 | 99 / 0 / 0 | 326.3 | **86.9%** | 169 / 768 ms | 15.5 / 27.9 ms | $0.45 | Clean interactive baseline |
| `2-steady-batching` | 24 | 238 / 0 / 0 | **776.4** | 0.0% | 1371 / 2529 ms | 1.2 / 86.9 ms | **$0.19** | **2.4×** throughput via continuous batching |
| `3-prefill-storm` | 48 | 74 / **1087** / 0 | 226.9 | 0.0% | 4432 / 9663 ms | 14.7 / 414.5 ms | $0.64 | LiteLLM `maxParallelRequests=24` sheds burst cleanly (`0` 5xx/OOM) |
| `4-burst-backpressure` | 60 | 50 / **697** / 0 | 206.6 | 0.0% | 6510 / 12601 ms | 30.3 / 356.2 ms | $0.71 | Sustained admission control under 2.5× overload |
| `5-cooldown` | 6 | 82 / 0 / 0 | 321.6 | **89.0%** | 198 / 348 ms | 15.2 / 28.1 ms | $0.45 | Instant full recovery |

## 5. Live GPU Telemetry, Autoscaling & Cluster Health Proof

Captured directly from Prometheus ([eks-t4-telemetry-snapshot.json](results/eks-t4-telemetry-snapshot.json)):

| Category | Metric | Measured Live Value | Proof |
|---|---|---:|---|
| **Cluster Health** | Prometheus Scrape Targets `UP` | **26 / 26 (100%)** | Zero down targets (`keda`, `litellm`, `vllm`, `dcgm-exporter`, `inference-router`, LGTM all `UP`) |
| **Alerting** | Active Firing Alerts | **0** | Zero firing alerts across all cluster rules |
| **Gateway Autoscaling** | LiteLLM HPA Replicas | **`2 → 6` (max 6)** | HPA scaled LiteLLM automatically under load (`6/6` pods scraped `UP`) |
| **GPU Autoscaling** | KEDA `ScaledObject` Desired Replicas | **`1 → 2` desired** | KEDA triggered scale-out when `vllm:num_requests_waiting` peaked at **`19`** (`> 4` threshold) |
| **NVIDIA DCGM (T4)** | Peak SM Compute / Mem BW Util | **100.0% / 100.0%** | Full T4 silicon saturation under batching |
| **NVIDIA DCGM (T4)** | VRAM Used / Power / Temp | **12,573 MiB / 73.0 W / 47 °C** | Full 70W+ TDP utilization, zero thermal throttling |
| **vLLM Engine** | Peak Prefill / Decode Throughput | **4,454 / 729 tok/s** | Zero KV preemptions (`0`), peak **`88.7%`** prefix-cache hit rate |
| **KV-Aware Router** | Routed Requests (`kv_router_requests_total`) | **1,650** | Consistent-hash ring routing verified via `/metrics` |

## 6. What These Results Mean (Inference Engineering Analysis)

1. **Continuous Batching & FinOps (`$/1M` Tokens):** Moving from `c=1` (`61.1 tok/s`, `$2.39/1M`) to `c=4` (`229.1 tok/s`, **`100%` SLO goodput**, `$0.64/1M`) cuts cost **73%** with zero latency penalty. Pushing to `c=24` hits **`776.4 tok/s`** (**`$0.19/1M` @ 100% util**, `$0.63/1M` @ 30% realistic util) for batch/offline workloads.
2. **Exact SLO Knee (`c = 4 → 8`):** Interactive chat (`TTFT <= 500ms, ITL <= 50ms`) should cap per-replica concurrency around `c = 6..8`, while offline batch jobs can run at `c = 24`.
3. **Prefix Caching Eliminates Redundant Prefill (`7.6×` Lower TTFT p95):** On ~1.8k-token RAG prompts, `88.7%` KV prefix reuse cut `TTFT p95` from `2,994 ms` → **`396 ms`**, boosted throughput **1.73×**, and cut cost **42%**.
4. **Overload Protection (`0` 5xx / `0` OOM / `0` Preemptions):** Under 2.5× burst overload (`2,327` requests), LiteLLM + Redis shed `1,784` excess requests via `HTTP 429`, keeping KV cache at `8.64%` and recovering instantly in cooldown.
5. **Closed-Loop Autoscaling:** LiteLLM HPA scaled **`2 → 6`** live, and KEDA raised `vllm` desired replicas **`1 → 2`** on `waiting = 19` (with Karpenter enabled via `gitops/karpenter/gpu-nodepool.yaml`, a 2nd GPU node is provisioned while LiteLLM `429` protects in-flight ITL).

## 7. Pareto & Scaling Charts (`charts/`)

![Inference Pareto Frontier](charts/pareto_throughput_vs_itl.svg)

![Prefill Scaling: TTFT p95 vs Concurrency](charts/ttft_vs_concurrency.svg)

## 8. Live Cluster Screenshots (`screenshots/`)

### Grafana — vLLM Inference (TTFT, ITL/TPOT & 4.5K tok/s Prefill)
![Grafana vLLM Dashboard](screenshots/grafana-vllm-dashboard.png)

### Grafana — FinOps (`$/1M` Tokens, `$0.526/hr` Burn Rate) & 3-Layer Autoscaling (HPA `2→6`, KEDA `1→2`)
![Grafana FinOps and Autoscaling](screenshots/grafana-vllm-finops-and-autoscaling.png)

### Grafana — E2E Stage Breakdown (Queue vs. Prefill vs. Decode) & Request Outcomes (`0` Preemptions)
![Grafana E2E Latency and Outcomes](screenshots/grafana-vllm-latency-and-outcomes.png)

### Grafana — NVIDIA DCGM GPU Telemetry (`100%` SM Compute & Mem BW, `12.3 GiB` VRAM, `73 W` Power & `47 °C`)
![Grafana DCGM GPU Dashboard](screenshots/grafana-gpu-dcgm-dashboard.png)

### Grafana — All Platform Scrape Targets `UP` (26/26 Green) & Active Firing Alerts (`0`)
![Grafana Platform Health All Green](screenshots/grafana-platform-health-all-green.png)

### Interactive Inference Learning Lab UI (Live EKS Load Streaming)
![Inference Learning Lab UI](screenshots/lab-ui-live-load.png)
