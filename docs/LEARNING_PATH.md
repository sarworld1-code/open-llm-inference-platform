# LLM Inference Learning Path & Deep-Dive References

Follow these stages in order — every concept maps directly to a live scenario in `python cli.py lab` and a real panel in Grafana.

## Stage 1 — Core GPU Inference Physics (Tier 0 Local or Tier 1 GPU)
1. **Prefill (TTFT) vs Decode (ITL):** Understand why prompt ingestion is compute-bound (SM Tensor Cores) while token streaming is memory-bandwidth-bound (HBM/GDDR reads).
2. **Continuous Batching & Unit Economics (`$/1M tokens`):** See why batching multiple streaming requests multiplies GPU throughput and slashes cost per million output tokens.
3. **PagedAttention & KV Cache Pressure:** Understand how vLLM manages KV cache in fixed-size blocks (`gpuMemoryUtilization`) and what happens when KV approaches 100% (queueing and preemption).
4. **Automatic Prefix Caching:** Measure how shared system prompts / RAG contexts reuse KV blocks and cut TTFT 2–4×.
5. **Context-Length Guardrails (`maxModelLen`):** Verify why oversized requests must fail fast with HTTP 400 before triggering CUDA OOM.

## Stage 2 — Production Platform & GitOps (Tier 1 Single GPU on EKS)
1. **Argo CD Sync Waves (`-2 -> -1 -> 0`):** NVIDIA device plugin + KEDA + metrics-server -> Observability (LGTM + DCGM) -> LLM serving stack + `PostSync` eval gate.
2. **LLM-Aware Autoscaling:** Scale `vllm` via KEDA on `vllm:num_requests_waiting` & `vllm:gpu_cache_usage_perc` (never CPU %), while HPA scales `litellm` on CPU.
3. **Gateway & Privacy Telemetry:** LiteLLM virtual keys, Redis RPM/TPM rate limiting, and OpenTelemetry traces to Grafana Tempo with `turn_off_message_logging: true`.

## Stage 3 — Multi-GPU & Distributed Serving Architectures (Tier 2 `TP=4` on EKS)
1. **Single-Node Tensor Parallelism (`TP=4`):** Shard model weights across 4 GPUs (`values-eks-multi-gpu.yaml`) using `distributedExecutorBackend: mp` + NCCL AllReduce; verify symmetric VRAM and lockstep `DCGM_FI_DEV_GPU_UTIL` across `gpu="0..3"`.
2. **Silicon Precision (`FP16` vs `BF16` + `FP8` KV Cache):** Compare T4 (`SM75`, FP16 + xFormers) vs L4 (`SM89`, BF16 + FP8 KV cache + FlashAttention-2 in `values-eks-multi-gpu-l4.yaml`).
3. **KV-Aware Routing (`DP=2 × TP=2`):** Run 2 `vllm` replicas (`TP=2` each) on a 4-GPU node behind `inference-router` (`mode: kv-aware`) to preserve prefix cache hits across replicas.
4. **Multi-Node & Disaggregated Serving:** Explore `values-eks-g4dn-lws-pp2.yaml` (LeaderWorkerSet + Ray `PP=2`) and `values-eks-t4-pd-disagg.yaml` (Prefill/Decode disaggregation).

---

## Official Deep-Dive Links
- **vLLM Documentation & Engine Architecture:** https://docs.vllm.ai/
- **PagedAttention Paper (SOSP '23):** https://arxiv.org/abs/2309.06180
- **FlashAttention-2 Paper:** https://arxiv.org/abs/2307.08691
- **NVIDIA NCCL Collective Operations:** https://docs.nvidia.com/deeplearning/nccl/user-guide/docs/
- **NVIDIA DCGM Exporter Metrics:** https://docs.nvidia.com/datacenter/dcgm/latest/
- **llm-d (Kubernetes Distributed Inference & KV-Aware Routing):** https://llm-d.ai/
- **Kubernetes Gateway API Inference Extension (GAIE):** https://gateway-api-inference-extension.sigs.k8s.io/
- **KEDA Prometheus Scaler:** https://keda.sh/docs/latest/scalers/prometheus/
- **Argo CD Sync Waves & Hooks:** https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/
- **LiteLLM Proxy Gateway:** https://docs.litellm.ai/docs/simple_proxy
