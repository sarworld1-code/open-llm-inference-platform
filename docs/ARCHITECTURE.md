# Production Architecture & Design Decisions

## 1. Why LLM Serving Differs from Stateless REST APIs
- **GPU KV Cache State:** Blind round-robin load balancing destroys KV prefix cache reuse. `charts/llm` supports two production L7 routing tiers between LiteLLM and vLLM:
  1. **Lightweight KV-Aware Router (`router.enabled: true`)** — 64-vnode consistent-hash ring (`tools/kv_router.py`) polling live vLLM `/metrics` with queue & KV-cache spillover.
  2. **`llm-d` + Kubernetes Gateway API Inference Extension (`gaie.enabled: true`, `values-eks-llmd.yaml`)** — **Envoy Gateway `v1.8.1`** (`Gateway/llm-d-gateway` ClusterIP) → **`HTTPRoute`** → **`EnvoyExtensionPolicy` `ext_proc`** → **GAIE `v1.3.1` Endpoint Picker (`vllm-epp`)** (`queue-scorer: 2`, `kv-cache-utilization-scorer: 2`, `prefix-cache-scorer: 3` → `max-score-picker`) + `InferencePool` (`inference.networking.k8s.io/v1`). Verified live across 2 separate `g4dn.xlarge` nodes (`49.7% / 50.3%` split, `32/32` Prometheus targets UP, `0` alerts).
- **Prefill vs Decode Physics:** Long prompts (compute-bound Prefill) stall active streaming users (memory-bandwidth-bound Decode). Chunked prefill (`enableChunkedPrefill: true`) and `maxNumBatchedTokens` bound prefill slices to protect ITL.
- **Autoscaling Signals:** CPU % is meaningless for GPU inference. `charts/llm` scales `vllm` via KEDA on `vllm:num_requests_waiting` and `avg(vllm:kv_cache_usage_perc)` (with legacy `gpu_cache_usage_perc` fallback), while HPA scales stateless `litellm` pods on CPU (`2 → 6–8` replicas). See [ADR-0001](adr/0001-keda-queue-and-kv-autoscaling.md).
- **Hardened Non-Root Containers (`UID 10001`) & Policy-as-Code:** `vllm`, `litellm`, and `vllm-epp` run with `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, and `USER`/`LOGNAME`/`TORCHINDUCTOR_CACHE_DIR`/`TRITON_CACHE_DIR` inside writable `/tmp`. Enforced cluster-wide by **Kyverno** (`3` `Enforce` ClusterPolicies in `gitops/policies/kyverno-llm-policies.yaml`) and **External Secrets Operator** (`gitops/security/aws-cluster-secret-store.yaml`).
- **GPU Rollout Strategy:** Single-replica multi-GPU deployments use `strategy: type: Recreate` so Kubernetes frees all 4 GPUs before scheduling the replacement pod, avoiding `Insufficient nvidia.com/gpu` rollout deadlocks. Stateless `litellm` uses `maxSurge: 0, maxUnavailable: 1` with `150m` CPU request so rolling updates never stall on `2× t3.large` CPU nodes.
- **Automated Quality & Regression Gating:** Argo CD `PostSync` `llm-eval-gate` validates arithmetic, concept accuracy, JSON schema adherence, and latency SLOs before promoting traffic. In live Rung 3 testing, this gate caught severe token corruption (`40%` accuracy) caused by uncalibrated `--kv-cache-dtype fp8` on `Qwen2.5-7B-Instruct` — switching to native BF16 KV restored `80%` PASS.

## Engineering Decision Records (ADRs) & Live 6-Rung Benchmarks
- [ADR-0001: KEDA Autoscaling on Queue Depth and Average KV Cache Pressure](adr/0001-keda-queue-and-kv-autoscaling.md)
- [ADR-0002: KV-Prefix Consistent-Hash Ring with Queue & KV Spillover](adr/0002-kv-aware-consistent-hash-routing.md)
- [ADR-0003: Parallelism (TP vs. DP), KV-Cache Sizing, and Cold-Start Tradeoffs](adr/0003-parallelism-and-kv-sizing.md)
- [6-Rung Live AWS EKS Benchmark Ladder, Plain-English Metrics Glossary & Capacity Planner](../benchmarks/README.md)

## 2. Included GPU, Quantization & Parallelism Profiles (`charts/llm/`)
- `values-eks-single-gpu.yaml`: `1× T4` (`g4dn.xlarge`, `$0.526/hr`), `Qwen2.5-1.5B-Instruct`, `TP=1`, FP16 (`half`), KEDA enabled.
- `values-eks-t4-awq-7b.yaml`: `1× T4` (`g4dn.xlarge`), `Qwen2.5-7B-Instruct-AWQ`, `TP=1`, AWQ 4-bit + FP16 activations.
- `values-eks-multi-gpu.yaml`: `4× T4` (`g4dn.12xlarge`), `Qwen2.5-7B-Instruct`, `TP=4`, `mp` + NCCL, FP16 (`half`).
- `values-eks-multi-gpu-l4.yaml`: `4× L4` (`g6.12xlarge`, `$4.60/hr`), `Qwen2.5-7B-Instruct`, `TP=4`, `BF16` + native BF16 KV cache + FlashAttention-2.
- `values-eks-l4-32b-awq.yaml`: `4× L4` (`g6.12xlarge`), `Qwen2.5-32B-Instruct-AWQ`, mandatory `TP=4`, AWQ 4-bit + `--dtype half` + FlashAttention-2.
- `values-eks-l4-72b-awq.yaml`: `4× L4` (`g6.12xlarge`), `Qwen2.5-72B-Instruct-AWQ`, mandatory `TP=4`, AWQ 4-bit + `--dtype half` + FlashAttention-2 (`TORCH_COMPILE_DISABLE=1` for fast startup).
- `values-eks-llmd.yaml`: Production **`llm-d` + GAIE `v1.3.1`** overlay (Envoy Gateway `v1.8.1` + `EnvoyExtensionPolicy` `ext_proc` → `vllm-epp` + `InferencePool` `v1`).
- `values-eks-g4dn-lws-pp2.yaml`, `values-eks-t4-speculative.yaml`, `values-eks-t4-pd-disagg.yaml`: Multi-node `PP=2` (LeaderWorkerSet + Ray), speculative decoding, and Prefill/Decode disaggregation (`NixlConnector` + `llm-d-routing-sidecar`).

## 3. Empirical Production Learnings (Verified on AWS EKS `1.37`)
1. **Uncalibrated FP8 KV Cache Can Silently Corrupt Outputs:** Always gate quantization changes with `llm-eval-gate.py`. Uncalibrated `--kv-cache-dtype fp8` dropped `Qwen2.5-7B-Instruct` eval accuracy to `40%`; native BF16 KV restored `80%` PASS (and `100%` on 32B/72B AWQ).
2. **AWQ 4-bit on NVIDIA L4 Requires `--dtype half`:** vLLM's AWQ kernels expect FP16 activations (`--dtype half`), not `bfloat16`.
3. **DCGM `4.10.0` & vLLM `v0.35.0` OpenMetrics Renames:** Dashboards, KEDA ScaledObjects, and alerts use `or` fallbacks for `DCGM_FI_DEV_GPU_UTIL_RATIO * 100`, `DCGM_FI_DEV_FB_USED_BYTES / 1048576`, `vllm:kv_cache_usage_perc`, `vllm:request_time_per_output_token_seconds_bucket`, and `vllm:prefix_cache_hits_total`.
4. **GAIE `v1.3.1` EPP on Vanilla Envoy Gateway `v1.8.1`:** Use public `registry.k8s.io/gateway-api-inference-extension/epp:v1.3.1`, mount `EndpointPickerConfig` via `--config-file`, pass `--metrics-endpoint-auth=false` for Prometheus scraping, grant `inferencemodelrewrites` RBAC, use the default gRPC health probe on `:9003`, and attach `vllm-epp:9002` (`appProtocol: kubernetes.io/h2c`) via `EnvoyExtensionPolicy` `extProc`.
5. **LiteLLM Multi-Worker Prometheus & Tight CPU Nodes:** Set `litellm.prometheusCallback: true` + `PROMETHEUS_MULTIPROC_DIR=/tmp`, and use `150m` CPU requests + `maxSurge: 0, maxUnavailable: 1` for zero-deadlock rollouts.
6. **Hardware-Aware GPU Node Healer:** Filter `gpu-node-healer` strictly to fatal hardware XIDs (`48, 63, 64, 74, 79, 92, 94, 95`) + ECC DBE with a `MAX_CORDON_RATIO=0.5` fleet circuit breaker.

## 4. Production Hardening Checklist (For External Customer Traffic)
1. **Public Edge & Auth:** Put ALB/Envoy Gateway + ACM TLS + WAF in front of LiteLLM and enable LiteLLM Postgres (`litellm.postgres.enabled: true`) for per-tenant virtual keys and spend budgets. See [README.md -> How Access & Exposure Works](../README.md#how-access--exposure-works-local---company-internal---public-internet).
2. **Private Model Mirroring:** Mirror Hugging Face weights to private S3 and set `model.s3Uri` (or FSx Lustre / NVMe hostPath) for fast, deterministic cold starts.
3. **Karpenter Multi-AZ Fallback:** Deploy `gitops/karpenter/gpu-nodepool.yaml` across `[g6.12xlarge, g5.12xlarge, g4dn.12xlarge]` in all 3 AZs so EC2 capacity stockouts never block scaling.
4. **Durable Telemetry & Alerting:** Back Loki/Tempo with S3, remote-write Prometheus to AMP/Thanos/Mimir, and wire Alertmanager to PagerDuty/Slack.
