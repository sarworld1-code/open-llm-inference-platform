# Tier 0 Guide: Understanding LLM Inference & Using the Local Lab

This guide explains **what LLM inference is**, **what every container in Tier 0 is doing**, **how to use the Inference Lab UI**, and **what to observe in Grafana** — with external references so beginners can build real intuition at **\$0** before touching cloud GPUs.

---

## 1. What Is LLM Inference? (Plain-English Primer)

**Training** teaches a neural network its weights (done offline on hundreds/thousands of GPUs). **Inference** is running those frozen weights live to answer user prompts with low latency and predictable cost.

Every LLM request goes through **two completely different physical phases** on a GPU:

| Phase | What Happens | Hardware Bottleneck | Metric You Measure |
|---|---|---|---|
| **1. Prefill** | Reads your entire input prompt **in parallel** and builds the **KV Cache** (attention memory for every prompt token). | **Compute-bound** (GPU Tensor Cores / FLOPS) | **TTFT** (Time to First Token) |
| **2. Decode** | Generates **one output token at a time** sequentially, reading all model weights + KV cache from GPU VRAM on every single token. | **Memory-bandwidth-bound** (VRAM GB/s) | **ITL** (Inter-Token Latency, ms/token) & **Throughput (tok/s)** |

**Essential beginner reading:**
- [Modular LLM Inference Handbook](https://handbook.modular.com/) — clear visual walkthrough of prefill, decode, batching, KV cache, and quantization
- [NVIDIA: Mastering LLM Techniques — Inference Optimization](https://developer.nvidia.com/blog/mastering-llm-techniques-inference-optimization/) — GPU memory bandwidth vs compute explained
- [Databricks: LLM Inference Performance Engineering](https://www.databricks.com/blog/llm-inference-performance-engineering-best-practices) — TTFT, ITL, throughput, and cost tradeoffs
- [Hugging Face: KV Caching Explained](https://huggingface.co/docs/transformers/kv_cache) — why LLMs cache Keys and Values instead of recomputing past tokens

---

## 2. What Tier 0 Runs on Your Laptop (`local/docker-compose.yml`)

When you run `python cli.py local-up`, Docker starts a complete local mirror of a production LLM serving stack:

| Service | Local Address | Role in Production |
|---|---|---|
| **`litellm` + `redis`** | `http://127.0.0.1:4000` | **AI API Gateway** (like Kong/Envoy for LLMs): enforces API keys (`sk-local-dev-key`), per-key RPM/TPM rate limits in Redis, and sends OpenTelemetry traces to Tempo with **raw prompts redacted** (`turn_off_message_logging: true`). |
| **`mock-vllm`** | `http://127.0.0.1:18000` | **OpenAI-compatible vLLM simulator** (`local/mock_vllm.py`): runs on CPU at \$0 while reproducing real streaming SSE tokens, prefill TTFT proportional to prompt size, prefix-cache hits, decode ITL, `max_model_len=4096` HTTP 400 validation, and real vLLM + 4-GPU DCGM Prometheus metrics. |
| **`prometheus`** | `http://127.0.0.1:9090` | Scrapes `/metrics` from `mock-vllm` every 5 seconds (histograms for TTFT/ITL/E2E, KV cache %, prefix hit rate, and simulated 4-GPU DCGM utilization). |
| **`tempo`** | *(internal Docker)* | Stores distributed traces sent by LiteLLM over OTLP HTTP (`:4318`) so you can inspect per-request latency spans in Grafana. |
| **`loki`** | *(internal Docker)* | Log store (used for live Kubernetes pod logs in Tiers 1 & 2; in Tier 0, use the Lab UI's **Live Load Log** tab or `docker compose logs`). |
| **`grafana`** | `http://127.0.0.1:3000` | Preloaded with the exact **vLLM Inference Dashboard** and **GPU & CPU Dashboard** used on AWS EKS (`admin` / `change-me-local`). |
| **`Inference Lab UI`** | `http://127.0.0.1:8787` | Interactive workbench launched by `python cli.py lab`: live Prometheus KPI strip, scenario presets, sliders, streaming load logs, and Quick Chat tester. |

---

## 3. How to Use the Inference Lab UI (`http://127.0.0.1:8787`)

1. **Top KPI Strip (Live Prometheus Telemetry, 2s refresh):**
   - **Decode Throughput (`tok/s`):** Total output tokens/sec generated across all active requests.
   - **Active / Queued:** Requests currently running in the batch vs waiting for a slot.
   - **KV Cache Usage (%):** Simulated PagedAttention VRAM block occupancy (in EKS, KEDA scales out when this crosses 80%).
   - **Prefix Cache Hit (%):** Share of prompts reusing cached prefix KV blocks.
   - **GPU Ranks (DCGM):** Simulated 4-GPU utilization bars (`G0..G3`) moving in lockstep as in `TP=4`.
2. **Left Sidebar (5 Guided Scenarios):** Click any scenario to load its workload explanation, goal, expected behavior, and tuned slider presets.
3. **Controls & Tabs:**
   - Adjust **Concurrency**, **Duration**, **Prompt Chunks** (prompt length), **Max Tokens** (output length), and **Shared Prefix**, then click **Run Load**.
   - **Live Load Log:** Streams real-time `[live]` rows (`rps`, `out_tok/s`, `TTFT p50/p95`, `ITL p50/p95`, `E2E p95`, `$/1M@100%`, and errors) plus a final summary.
   - **Quick Chat Test:** Send a single prompt through LiteLLM -> `mock-vllm` and inspect exact round-trip latency and token counts.
   - **Where to Observe:** Direct links to the exact Grafana dashboards and Tempo Explore view for each scenario.

---

## 4. The 5 Core Concepts & Hands-On Scenarios

### Scenario 1 — Prefill (TTFT) vs Decode (ITL)
- **Concept:** Under low concurrency (`c=4`), there is zero queueing. `TTFT` measures pure prefill time; `ITL` measures pure streaming decode speed per token.
- **What to observe:** In **Live Load Log** and Grafana **vLLM Dashboard**, `TTFT p50 ≈ p95` and `ITL p50 ≈ p95` (tight tail latency because no requests are waiting in queue).
- **Learn deeper:** [Modular Handbook: Prefill & Decode](https://handbook.modular.com/) · [vLLM Performance Metrics](https://docs.vllm.ai/en/latest/design/metrics.html)

### Scenario 2 — Continuous Batching & `$/1M` Output Tokens
- **Concept:** Instead of waiting for every request in a static batch to finish, **continuous (iteration-level) batching** inserts new requests and evicts finished ones on every token step. Batching amortizes weight reads across many users — multiplying `out_tok/s` and slashing **cost per 1M tokens**.
- **What to observe:** Ramp to `c=16`. Watch **Decode Throughput (`tok/s`)** climb sharply and **`$/1M@100%`** drop in the Live Load Log compared to Scenario 1, while `ITL` rises only modestly.
- **Learn deeper:** [Anyscale: How Continuous Batching Enables 23× Throughput](https://www.anyscale.com/blog/continuous-batching-llm-inference) · [Modular Handbook: Batching](https://handbook.modular.com/)

### Scenario 3 — Automatic Prefix Caching (Shared System Prompt / RAG)
- **Concept:** In agents, chatbots, and RAG pipelines, many requests share the same long system prompt or retrieved document prefix. **Prefix caching** hashes KV blocks so repeat prefixes skip prefill computation.
- **What to observe:** Run with **Shared Prefix** checked (`c=10`, `28` chunks). Watch **Prefix Cache Hit %** climb above 60–80% in the KPI strip and Grafana, and watch **TTFT** drop 2–4× compared to unique prompts of the same length.
- **Learn deeper:** [vLLM Automatic Prefix Caching Docs](https://docs.vllm.ai/en/latest/features/automatic_prefix_caching.html)

### Scenario 4 — PagedAttention, KV Cache Pressure & Queueing
- **Concept:** Each active request stores Key/Value tensors for every token in its prompt + output. **PagedAttention** splits KV memory into fixed-size blocks (like OS virtual memory pages) to eliminate fragmentation. When concurrency and prompt lengths push KV cache toward 100%, new requests must **queue** (`Waiting`), spiking `TTFT p95` — which is why production clusters autoscale on **KV % & Waiting Queue** (via KEDA), never CPU %.
- **What to observe:** Run `c=28` with unique `32`-chunk prompts. Watch **KV Cache Usage %** and **Active / Queued** rise in the KPI strip and Grafana **vLLM Dashboard**, and observe `TTFT p95` diverge from `TTFT p50`.
- **Learn deeper:** [PagedAttention Paper (SOSP '23)](https://arxiv.org/abs/2309.06180) · [KEDA Prometheus Scaler](https://keda.sh/docs/latest/scalers/prometheus/)

### Scenario 5 — Oversized Context Guardrail (`max_model_len` -> HTTP 400)
- **Concept:** A single user sending a prompt larger than the engine's `max_model_len` (`4096` tokens here) would exhaust KV cache memory or crash workers with CUDA OOM if unchecked. Production engines reject oversized inputs immediately with **HTTP 400**.
- **What to observe:** Run `60` chunks + `256` max tokens (`> 4096` total tokens). In **Live Load Log**, confirm fast **`sample_err=HTTP 400`** rejections with zero HTTP 500s, zero timeouts, and healthy containers.
- **Learn deeper:** [LiteLLM Proxy & Guardrails](https://docs.litellm.ai/docs/simple_proxy)

---

## 5. What to Verify in Grafana (`http://127.0.0.1:3000`)

Log in with `admin` / `change-me-local`:
1. **LLM Inference -> vLLM Dashboard (`/d/llm-vllm-inference`):**
   - Check top-row live stats (`Running`, `Waiting`, `KV Cache %`, `Decode tok/s`).
   - Compare `TTFT p50/p95/p99` and `ITL p50/p95/p99` curves across Scenarios 1–4.
2. **LLM Inference -> GPU & CPU Dashboard (`/d/k8s-gpu-cpu-obs`):**
   - Watch simulated 4-GPU `DCGM_FI_DEV_GPU_UTIL` and `DCGM_FI_DEV_MEM_COPY_UTIL` rise together under load, while `DCGM_FI_DEV_FB_USED` stays flat at `13,250 MiB` per GPU (pre-allocated KV pool).
3. **Explore -> Tempo (`/explore` -> select `Tempo` -> `Search`):**
   - Open any trace from your Quick Chat Test or load run.
   - Verify the span waterfall shows request duration, model name, and status — and **zero raw prompt text** (`turn_off_message_logging: true`).
   - Learn deeper: [OpenTelemetry Distributed Tracing Concepts](https://opentelemetry.io/docs/concepts/signals/traces/)

---

## 6. Next Step: Real GPUs & Kubernetes

Once every metric and scenario above makes sense, move to **[Tier 1 (AWS EKS Single GPU)](../README.md#tier-1--aws-eks-single-gpu-setup-053hr-gpu)** and **[Tier 2 (Multi-GPU TP=4)](../README.md#tier-2--aws-eks-multi-gpu-tp4-setup-391460hr-gpu)** to see real vLLM weights, real NVIDIA DCGM silicon metrics, Argo CD Sync Waves, KEDA autoscaling, KV-aware routing, and NCCL `TP=4` sharding — and follow [docs/LEARNING_PATH.md](LEARNING_PATH.md) for deeper papers and architecture topics.
