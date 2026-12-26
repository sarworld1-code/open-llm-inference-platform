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
| **5. `Qwen2.5-72B-Instruct-AWQ`** *(Frontier `72B` `TP=4`)* | **Multi-GPU Single-Node** (`4× L4 96 GB`, `g6.12xlarge`, `$4.60/hr`) | **`TP=4, PP=1, DP=1`** (mandatory, NCCL + `mp`) · **AWQ 4-bit** + FP16 KV | `c=1`: `20.1 tok/s`, `47.2ms` ITL (within 7% of GDDR6 roofline) | **`182.0 tok/s`** (**`$7.02/1M`**) | **28.1×** p50 (`8,774 → 312ms`) | Eval **PASS (100% 5/5)**, HPA `7/8`, KEDA `1→2`, **27/27 UP · 0 alerts** | **[View Pack →](runs/qwen2.5-72b-awq-4x-l4-tp4/README.md)** |
| **6. `Qwen2.5-1.5B-Instruct`** *(Bonus: Multi-Node + `llm-d` GAIE `v1`)* | **Multi-GPU Multi-Node** (`2× T4 32 GB`, `2× g4dn.xlarge`, `$1.052/hr`) | **`TP=1, PP=1, DP=2`** (Envoy Gateway + GAIE `v1.3.1` `vllm-epp` `ext_proc`) · **FP16** | `c=6`: `347 tok/s`, `98.8%` (`100%` cooldown), `TTFT p95 324ms` | **`713.4 tok/s`** (**`$0.41/1M`**) | **4.9×** RAG Goodput (`0%→73.4%`, `3.6×` p50) | **49.7%/50.3%** split across 2 GPU nodes, HPA `2→6`, **32/32 UP · 0 alerts** | **[View Pack →](runs/qwen2.5-1.5b-fp16-2x-t4-multinode-llmd/README.md)** |
| **7. `[TODO]` `Llama-3.1-405B` / `DeepSeek-V3/R1 (671B MoE)`** *(Large Frontier)* | **Single-Node `8× H100/H200`** (`p5.48xlarge` `640 GB` or `p5e.48xlarge` `1,128 GB` HBM3e, NVSwitch) | **`TP=8`** (dense) or **`DP=8 + EP=8`** (MoE) · **FP8** (`~405–671 GB` weights) | Target: `TTFT <= 500ms`, `ITL <= 35ms` | Target: `1,500–3,000+ tok/s` | Multi-node KV offload / prefix cache | **Requires:** AWS `P5`/`P5e` quota (`192` vCPU), Capacity Block, NVMe/FSx Lustre weight cache, NCCL NVLink | `TODO` (planned) |
| **8. `[TODO]` `1T+` Parameter Frontier MoE** *(e.g., `Kimi-K2` 1T / 1T–2T MoE)* | **Multi-Node `16×–32× H200/B200`** (`2–3× p5e.48xlarge` = `2.2–3.4 TB` HBM3e, or `1× p6-b200.48xlarge` `1.44 TB` in FP4) | **Multi-Node Hybrid `TP=8 × PP=2` or `EP=16`** (`LWS` + `EFA/RDMA`) + **`llm-d` P/D Disagg (`NixlConnector`)** · **FP8 (`~1 TB`) / FP4 (`~500 GB`)** | Target: `TTFT <= 800ms`, `ITL <= 40ms` | Target: `2,000–5,000+ tok/s` (P/D disaggregated) | `llm-d` prefix-aware + KV transfer over EFA RDMA | **Requires:** `384+` vCPU `P5e`/`P6` Capacity Block, `3,200 Gbps` EFAv2/v3 + Cluster Placement Group, FSx Lustre (`10+ GB/s`), `LeaderWorkerSet` CRD (`values-eks-g4dn-lws-pp2.yaml` pattern), `pdDisagg.enabled=true` | `TODO` (planned) |

### Side-by-Side Metric Comparison (All 6 Rungs at a Glance)

| Metric | Rung 1 (`1.5B` FP16, `1× T4`) | Rung 2 (`7B` AWQ, `1× T4`) | Rung 3 (`7B` BF16, `4× L4 TP=4`) | Rung 4 (`32B` AWQ, `4× L4 TP=4`) | Rung 5 (`72B` AWQ, `4× L4 TP=4`) | Bonus Rung 6 (`1.5B` FP16, `2× T4 DP=2` + `llm-d`) |
|---|---:|---:|---:|---:|---:|---:|
| **GPU Nodes / GPUs** | 1 node / `1× T4` | 1 node / `1× T4` | 1 node / `4× L4` | 1 node / `4× L4` | 1 node / `4× L4` | **2 nodes / `2× T4`** |
| **Parallelism** | `TP=1, DP=1` | `TP=1, DP=1` | **`TP=4`** (NCCL) | **`TP=4`** (NCCL) | **`TP=4`** (NCCL) | **`DP=2`** (`llm-d` GAIE `v1`) |
| **Fleet GPU $/hr** | `$0.526` | `$0.526` | `$4.60` | `$4.60` | `$4.60` | `$1.052` |
| **Eval Gate Accuracy** | Baseline | **80% PASS** | **80% PASS** *(caught FP8 KV bug)* | **100% PASS (5/5)** | **100% PASS (5/5)** | Multi-node parity |
| **`c=1` Single-User ITL p50** | `14.6 ms` (`61 tok/s`) | `21.6 ms` (`46 tok/s`) | **`16.9 ms`** (`59 tok/s`) | `27.8 ms` (`36 tok/s`) | **`47.2 ms`** (`20.1 tok/s`) | `14.6 ms` (`59 tok/s`) |
| **Peak Decode `tok/s`** | `776.4` | `425.5` | **`793.6`** | `446.9` | `182.0` | `713.4` (`+87%` burst vs R1) |
| **Peak Prefill `tok/s`** | `4,454` | `3,120` | **`9,404`** | `4,280` | `2,140` | `2,898` |
| **Peak KV Cache Usage** | `11.5%` | `12.6%` | `7.1%` | `19.4%` | **`25.9%`** | `7.05%` |
| **Preemptions / OOM / 5xx** | **`0`** | **`0`** | **`0`** | **`0`** | **`0`** | **`0`** |
| **RAG Prefix-Cache Speedup** | `7.6×` p95 | `25.3×` p50 | `5.7×` p95 | `19.5×` p50 | **`28.1×`** p50 | **`4.9×` RAG Goodput** (`0%→73.4%`) |
| **Best `$/1M` Output (@100%)** | **`$0.19`** | **`$0.34`** | `$1.61` | `$2.86` | `$7.02` | `$0.41` |
| **Realistic `$/1M` (@30% util)** | **`$0.63`** | **`$1.13`** | `$5.37` | `$9.53` | `$23.40` | `$1.37` |
| **Autoscaling Observed** | HPA `2→6`, KEDA `1→2` | HPA `6/6` | HPA `2→7` | HPA `6/8`, KEDA `1→2` | HPA `7/8`, KEDA `1→2` | HPA `2→6`, **49.7%/50.3%** split |
| **Prometheus Health** | `26/26 UP · 0 alerts` | `26/26 UP · 0 alerts` | `27/27 UP · 0 alerts` | `26/26 UP · 0 alerts` | `27/27 UP · 0 alerts` | **`32/32 UP · 0 alerts`** |

**Decision Guide (When to Pick Each Topology):**
- **Lowest cost (`$0.19–$0.34/1M`):** `1× T4` (`1.5B FP16` or `7B AWQ`) — ideal for high-volume classification, extraction, and routing.
- **Best interactive tail latency & RAG Goodput under burst:** Multi-Node **`DP=2` + `llm-d` GAIE `v1`** (`2.4×` faster `c=6` TTFT p95, `4.9×` higher RAG SLO Goodput, `+87%` burst throughput over `1× T4`).
- **Best quality-per-dollar for complex reasoning (`100%` Eval Gate):** **`Qwen2.5-32B-AWQ` (`4× L4`, `TP=4`)** at `$2.86/1M` (`100%` goodput at `c=4`, `35ms` ITL).
- **Maximum frontier capability on 4× L4:** **`Qwen2.5-72B-AWQ` (`4× L4`, `TP=4`)** at `$7.02/1M` (`20.1 tok/s` `c=1`, `28.1×` RAG prefix speedup).

---

## Plain-English Metrics Glossary (How to Read These Benchmarks)

| Metric | Plain-English Meaning | What Good Looks Like |
|---|---|---|
| **TTFT** (`ms`) | **Time To First Token** — wait time from hitting Send until the first token streams (Prefill + Queue wait). | `<= 500 ms` for interactive chat |
| **ITL / TPOT** (`ms`) | **Inter-Token Latency** — gap between streamed tokens during Decode (`50 ms` = `20 tok/s` reading speed). | `<= 50 ms` (`15–35 ms` feels instant) |
| **E2E** (`s`) | **End-to-End Latency** — total time until the response finishes (`TTFT + ITL × output_tokens`). | Low tail (`p95`) under load |
| **p50 / p95 / p99** | Median (`p50`) vs. slowest 5% (`p95`) and 1% (`p99`) tail users. | Tight `p95/p50` ratio |
| **SLO Goodput** (`%`) | % of requests returning HTTP `200` **and** meeting **both** `TTFT <= 500 ms` and `ITL p95 <= 50 ms`. | `>= 95%` at target interactive concurrency |
| **Prefill vs. Decode `tok/s`** | Prompt ingestion speed (compute-bound Tensor Cores) vs. aggregate output token generation (memory-bandwidth-bound). | High batching gain over `c=1` |
| **`$/1M` Tokens (`@100%` / `@30%`)** | `(GPU $/hr) / (out_tok/s × 3600) × 1,000,000` at peak saturation vs. realistic 30% 24/7 fleet utilization. | Drops `5–10×` via continuous batching |
| **KV Cache % & Preemptions** | % of GPU KV memory used by active prompts/conversations; **Preemptions** = forced pauses/recomputations when KV hits 100%. | **`0` preemptions** |
| **Prefix Cache Hit Rate** (`%`) | % of prompt tokens reused from GPU VRAM without recomputing Prefill (shared system prompt / RAG docs). | `80–95%+` on RAG/multi-turn (`7–28×` faster TTFT) |
| **HTTP `429` Backpressure** | LiteLLM intentionally shedding excess burst requests above `maxParallelRequests` to prevent OOM/preemptions. | Clean `429`s with **`0` 5xx / `0` OOM** |
| **DCGM SM / Mem BW Util** (`%`) | GPU compute core & VRAM bus busyness; `100%` under load proves the GPU (not CPU/network) is the true bottleneck. | `90–100%` under saturation, `< 85 °C` |
| **Parallelism (`TP` / `PP` / `DP`)** | **`TP`** splits layers across GPUs on 1 node (low latency / large models); **`PP`** splits across nodes; **`DP`** runs independent replicas behind `llm-d` (best `$/1M`). | Match to model size & SLO |
| **HPA vs. KEDA** | **HPA** scales stateless LiteLLM pods on CPU; **KEDA** scales stateful GPU `vLLM` pods on `num_requests_waiting` & `avg(kv_cache_usage_perc)`. | Closed-loop scaling with `0` alerts |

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
