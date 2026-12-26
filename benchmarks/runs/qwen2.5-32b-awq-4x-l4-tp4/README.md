# Rung 4 (True Multi-GPU `TP=4` Mandatory): `Qwen/Qwen2.5-32B-Instruct-AWQ` (AWQ 4-bit, `4× NVIDIA L4 96 GB`)

## Test Conditions & Parallelism Topology

| Dimension | Configuration |
|---|---|
| **Model** | `Qwen/Qwen2.5-32B-Instruct-AWQ` (**32.5B params**, GQA: 64 layers, 8 KV heads, `head_dim=128`) |
| **GPU Topology** | **Multi-GPU, Single-Node** (`1` GPU node, **`4× NVIDIA L4 24 GB = 96 GB GDDR6`**, Ada Lovelace SM 8.9, PCIe) |
| **AWS Instance & Rate** | `g6.12xlarge` (`48 vCPU`, `192 GB RAM`, `$4.60/hr` On-Demand GPU node) on AWS EKS `1.37` |
| **Parallelism** | **`TP=4, PP=1, DP=1`** (**mandatory multi-GPU** — ~19.3 GiB weights + KV cache cannot fit cleanly on 1× 24 GB L4; `distributedExecutorBackend=mp` + NCCL AllReduce, `32 GiB` `/dev/shm`) |
| **Weight / KV Precision** | **AWQ 4-bit (W4A16, `--quantization awq --dtype half`)** weights (~4.8 GiB/GPU sharded) · **FP16** KV cache (`256 KiB/token` total, `64 KiB/token/GPU`) |
| **vLLM Engine Settings** | `vLLM v0.35.0` · `maxModelLen=8192` · `gpuMemoryUtilization=0.90` · `maxNumSeqs=48` · Chunked Prefill ON (`maxNumBatchedTokens=2048`) · Automatic Prefix Caching ON |
| **Gateway & Router** | `LiteLLM v1.114.2` (HPA `2→6`, `maxParallelRequests=48`, `rpm=1200`, Redis `8.6.10`) → L7 KV-Aware Consistent-Hash Router (`inference-router`) |
| **Helm Profile** | `charts/llm/values-eks-multi-gpu-l4.yaml` + `charts/llm/values-eks-l4-32b-awq.yaml` |
| **Eval Gate** | **`PASS` (`5/5 = 100%`, `worst_e2e = 1.60 s`)** — first rung to hit perfect `100%` accuracy ([eks-l4-32b-awq-eval-gate.json](results/eks-l4-32b-awq-eval-gate.json)) |
| **SLO Definition** | Interactive Goodput = HTTP `200` AND `TTFT <= 500 ms` AND `ITL p95 <= 50 ms` |

---

## 1. Benchmark Results Summary (`g6.12xlarge`, `4× L4`, `$4.60/hr`)

| Profile | Model | Peak Out tok/s | Goodput (SLO) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `eks-g6-12xlarge-4x-l4-32b-awq-5stage` | `prod-qwen-32b-awq-l4` | **446.9** | 4.8% | 21571 | 126.3 | **$5.22** | **$17.39** | [eks-g6-12xlarge-4x-l4-32b-awq-5stage.json](results/eks-g6-12xlarge-4x-l4-32b-awq-5stage.json) |
| `eks-l4-32b-awq-concurrency-sweep` | `prod-qwen-32b-awq-l4` | 371.4 | 30.7% | 2154 | 70.4 | $6.21 | $20.71 | [eks-l4-32b-awq-concurrency-sweep.json](results/eks-l4-32b-awq-concurrency-sweep.json) |
| `eks-l4-32b-awq-prefix-off` | `prod-qwen-32b-awq-l4` | 52.2 | 0.0% | 7595 | 48.7 | $24.49 | $81.65 | [eks-l4-32b-awq-prefix-off.json](results/eks-l4-32b-awq-prefix-off.json) |
| `eks-l4-32b-awq-prefix-on` | `prod-qwen-32b-awq-l4` | **157.9** | **42.0%** | **1634** | 52.3 | **$8.10** | **$26.98** | [eks-l4-32b-awq-prefix-on.json](results/eks-l4-32b-awq-prefix-on.json) |

## 2. Concurrency Scaling Sweep (`c = 1 → 24`, Exact SLO Knee)

| Concurrency | OK / 429 / Err | RPS | Out tok/s | SLO Goodput (`TTFT<=500ms, ITL<=50ms`) | TTFT p50 / p95 | ITL p50 / p95 | E2E p95 | $/1M @100% |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `c = 1` | 7 / 0 / 0 | 0.30 | 38.1 | **100.0%** | 162 / 256 ms | **24.5 / 31.6 ms** | 3.6 s | $33.49 |
| `c = 2` | 12 / 0 / 0 | 0.52 | 70.8 | **100.0%** | 188 / 244 ms | 25.3 / 32.1 ms | 3.8 s | $18.05 |
| `c = 4` | 24 / 0 / 0 | 1.04 | **132.4** | **100.0%** | **256 / 390 ms** | **26.1 / 35.0 ms** | **4.1 s** | **$9.65** |
| `c = 8` | 41 / 0 / 0 | 1.71 | **228.7** | 58.5% | 411 / 642 ms | 28.8 / 40.3 ms | 4.8 s | **$5.59** |
| `c = 16` | 67 / 0 / 0 | 2.68 | 350.4 | 4.5% | 585 / 935 ms | 34.9 / 60.9 ms | 6.3 s | $3.65 |
| `c = 24` | 77 / 0 / 0 | 2.85 | **371.4** | 0.0% | 1564 / 2291 ms | 39.1 / 107.0 ms | 9.7 s | **$3.44** |

## 3. Automatic Prefix Caching A/B (`c = 6`, ~1.8k-Token RAG Prompts)

| Mode | Out tok/s | SLO Goodput | TTFT p50 | TTFT p95 | ITL p95 | $/1M @100% | Delta |
|---|---:|---:|---:|---:|---:|---:|---|
| Unique prefixes (`prefix-off`) | 52.2 | 0.0% | 4,362 ms | 7,595 ms | 48.7 ms | $24.49 | Baseline |
| Shared prefix (`prefix-on`) | **157.9** | **42.0%** | **224 ms** | **1,634 ms** | 52.3 ms | **$8.10** | **19.5× faster TTFT p50 · 3.0× throughput · 67% lower cost** |

## 4. Staged 5-Stage Load Up to `c = 60` (`1,019` Requests, `0` 5xx / `0` OOM)

| Stage | Concurrency | OK / 429 / Err | Out tok/s | SLO Goodput | TTFT p50 / p95 | ITL p50 / p95 | $/1M @100% | Observed Behavior |
|---|---:|---|---:|---:|---:|---:|---:|---|
| `1-baseline` | 6 | 45 / 0 / 0 | 173.4 | **84.4%** | 342 / 807 ms | 29.1 / 40.0 ms | $7.37 | Interactive 32B baseline |
| `2-steady-batching` | 24 | 118 / 0 / 0 | **446.9** | 0.0% | 1086 / 1592 ms | 41.5 / 81.2 ms | **$2.86** | **11.7×** throughput vs `c=1` |
| `3-prefill-storm` | 48 | 65 / 0 / 0 | 184.2 | 0.0% | 8882 / 25733 ms | 66.2 / 1399.6 ms | $6.94 | Saturated `48` concurrent 32B streams |
| `4-burst-backpressure` | 60 | 48 / **699** / 0 | 188.0 | 0.0% | 15812 / 26363 ms | 63.4 / 1363.7 ms | $6.80 | LiteLLM `maxParallelRequests=48` sheds burst cleanly |
| `5-cooldown` | 6 | 44 / 0 / 0 | 172.2 | 25.0% | **290 / 761 ms** | 29.1 / 50.7 ms | $7.42 | Clean recovery (`0` OOM / `0` preemptions) |

## 5. Live 4-GPU Telemetry, Autoscaling & Cluster Health Proof

Captured directly from Prometheus ([eks-l4-32b-awq-telemetry-snapshot.json](results/eks-l4-32b-awq-telemetry-snapshot.json)):

| Category | Metric | Measured Live Value | Proof |
|---|---|---:|---|
| **Cluster Health** | Prometheus Scrape Targets `UP` | **26 / 26 (100%)** | Zero down targets, **0 firing alerts** |
| **Autoscaling** | LiteLLM HPA / KEDA `vllm` Desired | **`6 / 8` · `1 → 2` desired** | Both HPA and KEDA reacted live (`waiting=42 > 8`) |
| **NVIDIA DCGM (`4× L4`)** | Peak SM Compute / Mem BW Util | **100.0% / 86.0%** | All 4 GPUs (`gpu="0..3"`) in symmetric 32B NCCL lockstep |
| **NVIDIA DCGM (`4× L4`)** | Peak VRAM / Power / Temp per GPU | **21,534 MiB / 72.6 W / 83 °C** | Full 4-GPU thermal & TDP utilization (`< 85 °C` throttle limit) |
| **vLLM Engine (`TP=4`)** | Peak Prefill / Decode Throughput | **3,025 / 465 tok/s** | **`19.4%`** peak KV cache (`256 KiB/tok`), **0 preemptions**, **`91.7%`** prefix hit rate |

## 6. What These Results Mean (`32B AWQ` vs. `7B BF16` on the Exact Same `4× L4`)

1. **Where `TP=4` on `4× L4` Actually Shines:** Unlike `7B` (which fits on 1 L4), **`Qwen2.5-32B-AWQ`** (~19.3 GiB weights) genuinely requires multi-GPU sharding for production KV headroom. On the exact same `$4.60/hr` `g6.12xlarge`, `32B` hit **`5/5 (100%)` Eval Gate accuracy** (vs `80%` on 7B and `60%` on 1.5B) while still streaming **`38–40 tok/s` per user (`c=1..4`) at `100%` SLO goodput** and **`446.9 tok/s` (`$2.86/1M`)** at batch peak.
2. **Prefix Caching Is Mandatory for 32B RAG:** Unique ~1.8k-tok RAG prompts on 32B cost **`$24.49/1M`** (`4.4s` TTFT p50); enabling shared-prefix caching (`91.7%` hit rate) cut `TTFT p50` by **`19.5×`** (`4,362 → 224 ms`), tripled throughput (`52 → 158 tok/s`), and slashed cost **67%** to **`$8.10/1M`**.

## 7. Pareto & Scaling Charts (`charts/`)

![Inference Pareto Frontier](charts/pareto_throughput_vs_itl.svg)

![Prefill Scaling: TTFT p95 vs Concurrency](charts/ttft_vs_concurrency.svg)

## 8. Live 4-GPU Cluster Screenshots (`screenshots/`)

### Grafana — NVIDIA DCGM 4-GPU Lockstep (`Qwen2.5-32B-AWQ`: `100%` SM Compute, `75 W × 4`, `81–83 °C`)
![Grafana 4x L4 32B-AWQ DCGM Lockstep](screenshots/grafana-gpu-dcgm-dashboard.png)

### Grafana — vLLM Inference (`32B AWQ TP=4`: `3K tok/s` Prefill, `48` Running + `42` Waiting, `92%` Prefix Cache Hit)
![Grafana vLLM 32B-AWQ Dashboard](screenshots/grafana-vllm-dashboard.png)

### Grafana — FinOps & 3-Layer Autoscaling (LiteLLM HPA `2→6`, KEDA `vllm` `1→2`, `0` Firing Alerts)
![Grafana FinOps and Autoscaling 32B-AWQ](screenshots/grafana-vllm-finops-and-autoscaling.png)
