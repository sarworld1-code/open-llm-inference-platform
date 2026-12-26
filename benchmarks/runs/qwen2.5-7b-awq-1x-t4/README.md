# Rung 2 (Quantized 7B Model): `Qwen/Qwen2.5-7B-Instruct-AWQ` (AWQ 4-bit, Single-GPU `1× T4`)

## Test Conditions & Parallelism Topology

| Dimension | Configuration |
|---|---|
| **Model** | `Qwen/Qwen2.5-7B-Instruct-AWQ` (7.61B params, GQA: 28 layers, 4 KV heads, `head_dim=128`) |
| **GPU Topology** | **Single-GPU, Single-Node** (`1` GPU node, `1× NVIDIA T4 16 GB GDDR6`, Turing SM 7.5, PCIe) |
| **AWS Instance & Rate** | `g4dn.xlarge` (`4 vCPU`, `16 GB RAM`, `$0.526/hr` On-Demand GPU node) on AWS EKS `1.37` |
| **Parallelism** | **`TP=1, PP=1, DP=1`** (single-GPU executor; KEDA `ScaledObject` min=1, max=2) |
| **Weight / KV Precision** | **AWQ 4-bit (W4A16, `--quantization awq --dtype half`)** weights (~4.5 GiB vs ~14.2 GiB FP16) · **FP16** KV cache (`56 KiB/token`) |
| **vLLM Engine Settings** | `vLLM v0.35.0` · `maxModelLen=4096` · `gpuMemoryUtilization=0.88` · `maxNumSeqs=32` · Chunked Prefill ON (`maxNumBatchedTokens=1024`) · Automatic Prefix Caching ON |
| **Gateway & Router** | `LiteLLM v1.114.2` (HPA `2→6`, `maxParallelRequests=16`, `rpm=600`, Redis `8.6.10`) → L7 KV-Aware Consistent-Hash Router (`inference-router`) |
| **Helm Profile** | `charts/llm/values-eks-single-gpu.yaml` + `charts/llm/values-eks-t4-awq-7b.yaml` |
| **Eval Gate** | **`PASS` (`4/5 = 80%`, `worst_e2e = 1.36 s`)** — up from `1.5B` FP16's `60%` ([eks-t4-7b-awq-eval-gate.json](results/eks-t4-7b-awq-eval-gate.json)) |
| **SLO Definition** | Interactive Goodput = HTTP `200` AND `TTFT <= 500 ms` AND `ITL p95 <= 50 ms` |

---

## 1. Executive Summary (`g4dn.xlarge`, `1× T4`, `$0.526/hr`)

| Profile | Model | Peak Out tok/s | Goodput (SLO) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `eks-g4dn-xlarge-1x-t4-7b-awq-5stage` | `lab-qwen-7b-awq` | **425.5** | 3.6% | 11870 | 82.8 | **$0.77** | **$2.58** | [eks-g4dn-xlarge-1x-t4-7b-awq-5stage.json](results/eks-g4dn-xlarge-1x-t4-7b-awq-5stage.json) |
| `eks-t4-7b-awq-concurrency-sweep` | `lab-qwen-7b-awq` | 363.1 | 38.2% | 1289 | 61.3 | $0.70 | $2.35 | [eks-t4-7b-awq-concurrency-sweep.json](results/eks-t4-7b-awq-concurrency-sweep.json) |
| `eks-t4-7b-awq-prefix-off` | `lab-qwen-7b-awq` | 32.9 | 0.0% | 8264 | 43.1 | $4.44 | $14.81 | [eks-t4-7b-awq-prefix-off.json](results/eks-t4-7b-awq-prefix-off.json) |
| `eks-t4-7b-awq-prefix-on` | `lab-qwen-7b-awq` | **94.5** | **76.1%** | **2698** | 43.7 | **$1.55** | **$5.16** | [eks-t4-7b-awq-prefix-on.json](results/eks-t4-7b-awq-prefix-on.json) |

## 2. Concurrency Scaling Sweep (`c = 1 → 16`, Exact SLO Knee)

| Concurrency | OK / 429 / Err | RPS | Out tok/s | SLO Goodput (`TTFT<=500ms, ITL<=50ms`) | TTFT p50 / p95 | ITL p50 / p95 | E2E p95 | $/1M @100% |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `c = 1` | 7 / 0 / 0 | 0.33 | 43.5 | **100.0%** | 126 / 186 ms | 21.7 / 27.2 ms | 3.2 s | $3.36 |
| `c = 2` | 15 / 0 / 0 | 0.62 | 81.6 | **100.0%** | 159 / 200 ms | 22.1 / 29.3 ms | 3.3 s | $1.79 |
| `c = 4` | 26 / 0 / 0 | 1.18 | **154.0** | **100.0%** | **225 / 305 ms** | **22.8 / 30.0 ms** | **3.6 s** | **$0.95** |
| `c = 8` | 43 / 0 / 0 | 1.87 | **256.4** | 62.8% | 456 / 566 ms | 24.0 / 38.1 ms | 4.2 s | **$0.57** |
| `c = 12` | 60 / 0 / 0 | 2.50 | 322.6 | 15.0% | 504 / 807 ms | 27.8 / 52.6 ms | 5.1 s | $0.45 |
| `c = 16` | 69 / 0 / 0 | 2.87 | **363.1** | 0.0% | 990 / 1485 ms | 25.2 / 93.9 ms | 6.1 s | **$0.40** |

## 3. Automatic Prefix Caching A/B (`c = 4`, ~1.8k-Token RAG Prompts)

| Mode | Out tok/s | SLO Goodput | TTFT p50 | TTFT p95 | ITL p95 | E2E p95 | $/1M @100% | Delta |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Unique prefixes (`prefix-off`) | 32.9 | 0.0% | 6,531 ms | 8,264 ms | 43.1 ms | 11.4 s | $4.44 | Baseline |
| Shared prefix (`prefix-on`) | **94.5** | **76.1%** | **258 ms** | **2,698 ms** | 43.7 ms | **4.5 s** | **$1.55** | **25.3× faster TTFT p50 · 2.87× throughput · 65% lower cost** |

## 4. Staged 5-Stage Load, Prefill Storm & Backpressure (`2,372` Requests)

| Stage | Concurrency | OK / 429 / Err | Out tok/s | SLO Goodput | TTFT p50 / p95 | ITL p50 / p95 | $/1M @100% | Observed Behavior |
|---|---:|---|---:|---:|---:|---:|---:|---|
| `1-baseline` | 4 | 41 / 0 / 0 | 150.6 | **100.0%** | 228 / 408 ms | 23.0 / 30.9 ms | $0.97 | Clean interactive baseline |
| `2-steady-batching` | 17 | 112 / 104 / 0 | **425.5** | 5.1% | 738 / 1095 ms | 29.8 / 55.5 ms | **$0.34** | **9.8×** throughput vs `c=1`, LiteLLM caps at 16 |
| `3-prefill-storm` | 34 | 32 / **1263** / 0 | 88.5 | 0.0% | 6553 / 17521 ms | 46.5 / 951.6 ms | $1.65 | Clean `HTTP 429` shedding (`0` 5xx / `0` OOM) |
| `4-burst-backpressure` | 42 | 31 / **751** / 0 | 102.3 | 0.0% | 4401 / 15510 ms | 39.1 / 431.1 ms | $1.43 | Sustained admission control |
| `5-cooldown` | 4 | 38 / 0 / 0 | 152.0 | **89.5%** | 236 / 312 ms | 23.0 / 36.0 ms | $0.96 | Instant full recovery |

## 5. Live GPU Telemetry, Autoscaling & Cluster Health Proof

Captured directly from Prometheus ([eks-t4-7b-awq-telemetry-snapshot.json](results/eks-t4-7b-awq-telemetry-snapshot.json)):

| Category | Metric | Measured Live Value | Proof |
|---|---|---:|---|
| **Cluster Health** | Prometheus Scrape Targets `UP` | **26 / 26 (100%)** | Zero down targets, **0 firing alerts** |
| **Gateway Autoscaling** | LiteLLM HPA Replicas | **6 / 6 (`UP`)** | Full horizontal gateway scaling sustained under 7B burst |
| **NVIDIA DCGM (T4)** | Peak SM Compute / Mem BW Util | **100.0% / 96.0%** | Full T4 saturation on AWQ Marlin/W4A16 kernels |
| **NVIDIA DCGM (T4)** | VRAM Used / Power / Temp | **12,577 MiB / 71.8 W / 47 °C** | 7B model fits comfortably inside `16 GB` T4 with `2.5 GiB` free |
| **vLLM Engine** | Peak Prefill / Decode Throughput | **2,003 / 414 tok/s** | **0 preemptions**, **`14.9%`** peak KV cache (`2×` 1.5B's `8.6%`, matching `56 vs 28 KiB/tok` GQA math!), **`89.2%`** prefix hit rate |

## 6. What These Results Mean (`7B AWQ` vs. `1.5B FP16` on the Same `1× T4`)

1. **4-Bit Quantization Unlocks 5× Larger Models on Commodity GPUs:** `Qwen2.5-7B` in FP16 (~14.2 GiB weights) would OOM on a `16 GB` T4 once KV cache is allocated. AWQ 4-bit shrinks weights to **~4.5 GiB**, leaving `~8 GiB` for KV cache, passing the Eval Gate (**`80%` vs `1.5B`'s `60%`**), and delivering **`425.5 tok/s` (`$0.34/1M` @ 100%)** on a `$0.526/hr` GPU.
2. **Prefix Caching Matters Even More on Larger Models (`25.3×` TTFT p50 Speedup):** Because 7B prefill takes ~4× more FLOPs than 1.5B, unique ~1.8k-tok RAG prompts hit `6,531 ms` TTFT p50 (`0%` goodput). Shared-prefix KV reuse (`89.2%` hit rate) collapsed TTFT p50 to **`258 ms`** (**25.3× faster!**), lifted SLO goodput from **`0% → 76.1%`**, and cut cost **65%** (`$4.44 → $1.55/1M`).
3. **GQA KV-Cache Math Verified Empirically:** Peak KV cache usage nearly doubled (`8.6%` on 1.5B → `14.9%` on 7B AWQ), directly matching the `2×` GQA KV-head increase (`2` KV heads = `28 KiB/tok` vs `4` KV heads = `56 KiB/tok`).

## 7. Pareto & Scaling Charts (`charts/`)

![Inference Pareto Frontier](charts/pareto_throughput_vs_itl.svg)

![Prefill Scaling: TTFT p95 vs Concurrency](charts/ttft_vs_concurrency.svg)

## 8. Live Cluster Screenshots (`screenshots/`)

### Grafana — vLLM Inference (`Qwen2.5-7B-AWQ`: TTFT, ITL/TPOT, `2K tok/s` Prefill & `89%` Prefix Cache Hit)
![Grafana vLLM 7B-AWQ Dashboard](screenshots/grafana-vllm-dashboard.png)

### Grafana — FinOps (`$/1M` Tokens, `$0.526/hr` Burn Rate) & 3-Layer Autoscaling (`0` Firing Alerts)
![Grafana FinOps and Autoscaling 7B-AWQ](screenshots/grafana-vllm-finops-and-autoscaling.png)

### Grafana — NVIDIA DCGM GPU Telemetry (`100%` SM Compute, `12.3 GiB` VRAM, `71.8 W` Power & `47 °C`)
![Grafana DCGM GPU 7B-AWQ Dashboard](screenshots/grafana-gpu-dcgm-dashboard.png)
