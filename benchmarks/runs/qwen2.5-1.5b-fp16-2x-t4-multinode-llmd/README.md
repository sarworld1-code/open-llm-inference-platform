# Bonus Rung 6 (Multi-Node GPU + `llm-d` GAIE `v1`): `Qwen/Qwen2.5-1.5B-Instruct` (FP16, `2× g4dn.xlarge`, `DP=2`)

## Test Conditions & Parallelism Topology

| Dimension | Configuration |
|---|---|
| **Model** | `Qwen/Qwen2.5-1.5B-Instruct` (1.54B params, GQA: 28 layers, 2 KV heads, `head_dim=128`) |
| **GPU Topology** | **Multi-GPU, Multi-Node** (`2` physically separate GPU nodes: `ip-10-40-7-66` & `ip-10-40-46-88`, each `1× NVIDIA T4 16 GB GDDR6`, Turing SM 7.5, PCIe) |
| **AWS Instance & Rate** | `2× g4dn.xlarge` (`8 vCPU`, `32 GB RAM`, `32 GB` total VRAM, **`$1.052/hr`** On-Demand GPU fleet) on AWS EKS `1.37` |
| **Parallelism** | **`TP=1, PP=1, DP=2` (Multi-Node Data Parallelism)** — 2 independent `vLLM` pods across 2 GPU nodes (`keda.minReplicaCount=2, maxReplicaCount=2`) |
| **Weight / KV Precision** | **FP16 (`--dtype half`)** weights (~3.0 GiB per node) · **FP16** KV cache (`28 KiB/token`) |
| **vLLM Engine Settings** | `vLLM v0.35.0` · `maxModelLen=4096` · `gpuMemoryUtilization=0.85` · `maxNumSeqs=64` · Chunked Prefill ON (`maxNumBatchedTokens=1024`) · Automatic Prefix Caching ON |
| **Gateway & `llm-d` Router** | `LiteLLM v1.114.2` (HPA `2→6`, Redis `8.6.10`) → **Envoy Gateway `v1.8.1`** (`Gateway/llm-d-gateway` ClusterIP) → **`HTTPRoute`** → **`EnvoyExtensionPolicy` `ext_proc`** → **GAIE `v1.3.1` Endpoint Picker (`vllm-epp`)** (`queue-scorer: 2`, `kv-cache-utilization-scorer: 2`, `prefix-cache-scorer: 3` → `max-score-picker`) + `InferencePool` (`inference.networking.k8s.io/v1`) |
| **Helm Profile** | `charts/llm/values-eks-single-gpu.yaml` + `charts/llm/values-eks-llmd.yaml` |
| **SLO Definition** | Interactive Goodput = HTTP `200` AND `TTFT <= 500 ms` AND `ITL p95 <= 50 ms` |

---

## 1. Benchmark Results Summary (`2× g4dn.xlarge`, `2× T4 Multi-Node DP=2`, `$1.052/hr`)

| Profile | Model | Peak Out tok/s | Goodput (SLO) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `eks-2x-t4-llmd-5stage` | `lab-qwen-1.5b` | **713.4** | 11.0% | 5,656 | 148.7 | **$0.67** | **$2.23** | [eks-2x-t4-llmd-5stage.json](results/eks-2x-t4-llmd-5stage.json) |
| `eks-2x-t4-llmd-concurrency-sweep` | `lab-qwen-1.5b` | 468.1 | 25.7% | 6,506 | 47.5 | $1.17 | $3.91 | [eks-2x-t4-llmd-concurrency-sweep.json](results/eks-2x-t4-llmd-concurrency-sweep.json) |
| `eks-2x-t4-llmd-prefix-off` | `lab-qwen-1.5b` | 208.3 | 0.0% | 1,986 | 37.1 | $1.40 | $4.68 | [eks-2x-t4-llmd-prefix-off.json](results/eks-2x-t4-llmd-prefix-off.json) |
| `eks-2x-t4-llmd-prefix-on` | `lab-qwen-1.5b` | **314.0** | **73.4%** | **790** | **37.0** | **$0.93** | **$3.10** | [eks-2x-t4-llmd-prefix-on.json](results/eks-2x-t4-llmd-prefix-on.json) |

### Comparison vs. Rung 1 (`1× T4` Single-Node vs `2× T4` Multi-Node + `llm-d` GAIE `v1`)

| Workload / Metric | Rung 1 (`1× T4`, `DP=1`) | Bonus Rung 6 (`2× T4`, `DP=2` + `llm-d`) | Multi-Node + `llm-d` Delta |
|---|---:|---:|---|
| **Interactive Baseline (`c=6`) Goodput** | 86.9% | **98.8%** (`100.0%` cooldown) | **+11.9 pp** (`TTFT p95`: `768 → 324 ms`, **2.4× faster**) |
| **RAG Shared Prefix (`c=8`, ~1.8k tok) Goodput** | 15.0% | **73.4%** | **4.9× higher SLO Goodput** (`ITL p95`: `65.3 → 37.0 ms`) |
| **RAG Shared Prefix Throughput** | 250.9 tok/s | **314.0 tok/s** | **+25.1%** |
| **Prefill Storm (`c=48`) Throughput** | 226.9 tok/s | **324.1 tok/s** | **+42.8%** (`0` 5xx/OOM) |
| **Burst Backpressure (`c=60`) Throughput** | 206.6 tok/s | **385.6 tok/s** | **+86.6%** (`0` 5xx/OOM) |
| **Per-Node Traffic Balance** | 100% / 0% | **49.7% / 50.3%** (`94,401` vs `95,693` tok) | Near-exact multi-node balance (`714` vs `715` reqs) |

---

## 2. Concurrency Scaling Sweep (`c = 1 → 24`)

| Concurrency | OK / 429 / Err | RPS | Out tok/s | SLO Goodput (`TTFT<=500ms, ITL<=50ms`) | TTFT p50 / p95 | ITL p50 / p95 | E2E p95 | $/1M @100% |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| `c = 1` | 16 / 0 / 0 | 0.73 | 59.2 | **93.8%** | 113 / 468 ms | 14.6 / 20.6 ms | 2.0 s | $4.93 |
| `c = 4` | 52 / 0 / 0 | 2.36 | **229.6** | **100.0%** | **153 / 300 ms** | **14.8 / 23.3 ms** | **2.2 s** | **$1.27** |
| `c = 8` | 67 / 0 / 0 | 3.03 | **322.3** | 26.9% | 697 / 1,381 ms | 4.3 / 47.6 ms | 3.4 s | **$0.91** |
| `c = 12` | 51 / 0 / 0 | 2.03 | 210.0 | 0.0% | 2,781 / 4,143 ms | 1.4 / 19.8 ms | 6.4 s | $1.39 |
| `c = 16` | 48 / 0 / 0 | 1.77 | 209.0 | 0.0% | 4,713 / 6,506 ms | 1.4 / 34.0 ms | 9.9 s | $1.40 |
| `c = 24` | 97 / 0 / 0 | 4.19 | **468.1** | 0.0% | 2,872 / 5,498 ms | 0.1 / 8.1 ms | 7.3 s | **$0.62** |

---

## 3. Automatic Prefix Caching A/B (`c = 8`, ~1.8k-Token RAG Prompts across `2` Nodes)

| Mode | Out tok/s | SLO Goodput | TTFT p50 | TTFT p95 | ITL p95 | E2E p95 | $/1M @100% | Delta |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Unique prefixes (`prefix-off`) | 208.3 | 0.0% | 955 ms | 1,986 ms | 37.1 ms | 5.9 s | $1.40 | Baseline |
| Shared prefix (`prefix-on`) | **314.0** | **73.4%** | **264 ms** | **790 ms** | **37.0 ms** | **3.7 s** | **$0.93** | **0% → 73.4% SLO Goodput · 3.6× lower TTFT p50 · 1.51× throughput · 34% lower cost** |

---

## 4. Staged 5-Stage Load, Prefill Storm & Backpressure (`2,766` Requests)

| Stage | Concurrency | OK / 429 / Err | Out tok/s | SLO Goodput | TTFT p50 / p95 | ITL p50 / p95 | $/1M @100% | Observed Behavior |
|---|---:|---|---:|---:|---:|---:|---:|---|
| `1-baseline` | 6 | 166 / 0 / 0 | 347.1 | **98.8%** | 175 / 324 ms | 15.0 / 27.7 ms | $0.84 | Near-100% interactive SLO across 2 nodes (`2.4×` faster TTFT p95 than 1× T4) |
| `2-steady-batching` | 24 | 351 / 0 / 0 | **713.4** | 0.0% | 2,625 / 3,298 ms | 0.1 / 23.2 ms | **$0.41** | Clean continuous batching; ITL p95 `23.2 ms` (vs `86.9 ms` on 1× T4!) |
| `3-prefill-storm` | 48 | 170 / **1,170** / 0 | **324.1** | 0.0% | 3,570 / 6,595 ms | 1.0 / 295.9 ms | $0.90 | **+43%** throughput vs 1× T4 under heavy long-prompt storm; `0` 5xx/OOM |
| `4-burst-backpressure` | 60 | 141 / **628** / 0 | **385.6** | 0.0% | 4,178 / 7,797 ms | 0.5 / 238.1 ms | $0.76 | **+87%** throughput vs 1× T4 while LiteLLM sheds excess cleanly (`0` 5xx) |
| `5-cooldown` | 6 | 140 / 0 / 0 | 342.3 | **100.0%** | 188 / 325 ms | 15.0 / 27.0 ms | $0.85 | Instant **100% SLO** recovery |

---

## 5. Live Multi-Node Telemetry, `llm-d` GAIE `v1` & Autoscaling Proof

Captured directly from Prometheus ([eks-2x-t4-llmd-telemetry-snapshot.json](results/eks-2x-t4-llmd-telemetry-snapshot.json)):

| Category | Metric | Measured Live Value | Proof |
|---|---|---|---|
| **Multi-Node Distribution** | `vllm:generation_tokens_total` | **`94,401` (`nqh9r`) vs `95,693` (`9s7t2`)** | **49.7% / 50.3%** split across 2 physical `g4dn.xlarge` nodes (`714` vs `715` reqs) |
| **Dual-Node GPU Compute** | `DCGM_FI_DEV_GPU_UTIL_RATIO` | **`100%` SM on BOTH T4 nodes** | Both `ip-10-40-7-66` & `ip-10-40-46-88` saturated simultaneously (`71.1 W`, `50°C`) |
| **vLLM Engine** | Peak Prefill / Decode / Prefix Hit | **`2,898 tok/s` · `734.6 tok/s` · `76.8%` hit** | `7.05%` peak KV cache · **`0` preemptions** across 2,766 requests |
| **Gateway & `llm-d` EPP** | `vllm-epp` + `HTTPRoute` + `EnvoyExtensionPolicy` | **`1/1 Running` · `ResolvedRefs: True`** | GAIE `v1.3.1` `ext_proc` (`queue:2`, `kv:2`, `prefix:3`) scraped cleanly on `:9090` |
| **Autoscaling** | LiteLLM HPA / KEDA / Nodes | **HPA `2 → 6` (`6/6` max) · KEDA `2/2` · `4` K8s nodes** | 2 CPU nodes + 2 GPU nodes (`2× g4dn.xlarge`) |
| **Cluster Health** | Prometheus Scrape Targets & Alerts | **`32/32` UP · `0` firing alerts** | Zero `DOWN` targets, zero `5xx`, zero OOMs |

---

## 6. Generated Charts & Live Grafana Evidence

### Throughput vs Latency & TTFT Scaling Charts
![Throughput vs ITL Pareto Frontier](charts/pareto_throughput_vs_itl.svg)
![TTFT vs Concurrency](charts/ttft_vs_concurrency.svg)

### Live Grafana Dashboards (Multi-Node `2× T4` + `llm-d` GAIE `v1`)

**1. Multi-Node GPU & Node Health (`4` Ready Nodes, BOTH `ip-10-40-7-66` & `ip-10-40-46-88` at 100% SM Compute & 70W)**
![Grafana GPU DCGM Dashboard](screenshots/grafana-gpu-dcgm-dashboard.png)

**2. vLLM Inference Engine (BOTH `vllm` Pods Active in Lockstep, `0` Preemptions, ~3K tok/s Prefill, ~78% Prefix Cache Hit)**
![Grafana vLLM Dashboard](screenshots/grafana-vllm-dashboard.png)

**3. 3-Layer Autoscaling (`vllm-epp: 1`, `vllm: 2`, LiteLLM HPA `2→6`), Live `$1.052/hr` Fleet Burn Rate & `0` Firing Alerts**
![Grafana FinOps & Autoscaling](screenshots/grafana-vllm-finops-and-autoscaling.png)
