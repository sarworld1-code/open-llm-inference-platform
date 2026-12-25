# Production Architecture & Design Decisions

## 1. Why LLM Serving Differs from Stateless REST APIs
- **GPU KV Cache State:** Blind round-robin load balancing destroys KV prefix cache reuse. `charts/llm` includes an optional KV-aware `inference-router` (`router.enabled: true`) between LiteLLM and vLLM.
- **Prefill vs Decode Physics:** Long prompts (compute-bound Prefill) stall active streaming users (memory-bandwidth-bound Decode). Chunked prefill (`enableChunkedPrefill: true`) and `maxNumBatchedTokens` bound prefill slices to protect ITL.
- **Autoscaling Signals:** CPU % is meaningless for GPU inference. `charts/llm` scales `vllm` via KEDA on `vllm:num_requests_waiting` and `avg(vllm:kv_cache_usage_perc)` (with legacy `gpu_cache_usage_perc` fallback), while HPA scales stateless `litellm` pods on CPU. See [ADR-0001](adr/0001-keda-queue-and-kv-autoscaling.md).
- **Hardened Non-Root Containers (`UID 10001`):** `vllm` runs with `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, and `USER`/`LOGNAME`/`TORCHINDUCTOR_CACHE_DIR`/`TRITON_CACHE_DIR` explicitly set inside writable `/tmp` so PyTorch Inductor works on `TP > 1` without `/etc/passwd` lookups.
- **GPU Rollout Strategy:** Single-replica multi-GPU deployments use `strategy: type: Recreate` so Kubernetes frees all 4 GPUs before scheduling the replacement pod, avoiding `Insufficient nvidia.com/gpu` rollout deadlocks.

## Engineering Decision Records (ADRs) & Benchmarks
- [ADR-0001: KEDA Autoscaling on Queue Depth and Average KV Cache Pressure](adr/0001-keda-queue-and-kv-autoscaling.md)
- [ADR-0002: KV-Prefix Consistent-Hash Ring with Queue & KV Spillover](adr/0002-kv-aware-consistent-hash-routing.md)
- [ADR-0003: Parallelism (TP vs. DP), KV-Cache Sizing, and Cold-Start Tradeoffs](adr/0003-parallelism-and-kv-sizing.md)
- [Benchmarks, SLO Goodput & Capacity Planner](../benchmarks/README.md)

## 2. Included GPU & Parallelism Profiles (`charts/llm/`)
- `values-eks-single-gpu.yaml`: `1× T4` (`g4dn.xlarge`), `Qwen2.5-1.5B-Instruct`, `TP=1`, KEDA enabled.
- `values-eks-multi-gpu.yaml`: `4× T4` (`g4dn.12xlarge`), `Qwen2.5-7B-Instruct`, `TP=4`, `mp` + NCCL, FP16 (`half`).
- `values-eks-multi-gpu-l4.yaml`: `4× L4` (`g6.12xlarge`), `Qwen2.5-7B-Instruct`, `TP=4`, `BF16` + `--kv-cache-dtype fp8` + FlashAttention-2.
- `values-eks-g4dn-lws-pp2.yaml`: Multi-node `PP=2` with LeaderWorkerSet + Ray.
- `values-eks-t4-awq-7b.yaml`, `values-eks-t4-speculative.yaml`, `values-eks-t4-pd-disagg.yaml`: Quantization, speculative decoding, and Prefill/Decode disaggregation templates.

## 3. Production Hardening Checklist (For External Customer Traffic)
1. **Public Edge & Auth:** Put ALB/Envoy Gateway + ACM TLS + WAF in front of LiteLLM and enable LiteLLM Postgres (`litellm.postgres.enabled: true`) for per-tenant virtual keys and spend budgets. See exact manifests and comparison table in [README.md -> How Access & Exposure Works](../README.md#how-access--exposure-works-local---company-internal---public-internet).
2. **Private Model Mirroring:** Mirror Hugging Face weights to private S3 and set `model.s3Uri` (or FSx Lustre / NVMe hostPath) for fast, deterministic cold starts.
3. **Karpenter Multi-AZ Fallback:** Replace static single-AZ GPU node groups with Karpenter across `[g6.12xlarge, g5.12xlarge, g4dn.12xlarge]` in all 3 AZs so EC2 capacity stockouts never block scaling.
4. **Durable Telemetry & Alerting:** Back Loki/Tempo with S3, remote-write Prometheus to AMP/Thanos/Mimir, and wire Alertmanager to PagerDuty/Slack.
