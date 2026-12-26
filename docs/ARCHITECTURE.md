# Architecture notes

## Design choices

Standard round-robin load balancing breaks vLLM prefix cache reuse across replicas. `charts/llm` supports two L7 routing options between LiteLLM and vLLM:
1. A lightweight Python consistent-hash router (`router.enabled: true`, `tools/kv_router.py`) that polls vLLM `/metrics` and spills over when queue depth or KV cache usage rises.
2. Envoy Gateway `v1.8.1` with Gateway API Inference Extension `v1.3.1` (`gaie.enabled: true`, `values-eks-llmd.yaml`). Traffic flows through `Gateway/llm-d-gateway` (ClusterIP), `HTTPRoute`, and an `EnvoyExtensionPolicy` `ext_proc` filter calling `vllm-epp:9002` (`queue-scorer`, `kv-cache-utilization-scorer`, `prefix-cache-scorer`), while `InferencePool` `v1` tracks the vLLM pods.

Other runtime choices in the chart:
- Chunked prefill (`enableChunkedPrefill: true`) and `maxNumBatchedTokens` bound prefill batch sizes so long prompts do not stall active decode streams.
- GPU pods scale via KEDA on `vllm:num_requests_waiting` and `avg(vllm:kv_cache_usage_perc)` (with legacy `gpu_cache_usage_perc` fallback) rather than CPU. LiteLLM scales on CPU via HPA. See [ADR-0001](adr/0001-keda-queue-and-kv-autoscaling.md).
- `vllm`, `litellm`, and `vllm-epp` run non-root (`UID 10001`) with a read-only root filesystem, `allowPrivilegeEscalation: false`, and all Linux capabilities dropped. Cache paths (`TORCHINDUCTOR_CACHE_DIR`, `TRITON_CACHE_DIR`) point to writable `/tmp`. Kyverno enforces these rules in namespace `llm`.
- Single-replica multi-GPU deployments use `strategy: type: Recreate` so Kubernetes releases all GPUs before scheduling the replacement pod. `litellm` uses `maxSurge: 0, maxUnavailable: 1` with a `150m` CPU request so rolling updates do not deadlock on `2x t3.large` CPU nodes.
- An Argo CD `PostSync` job (`llm-eval-gate`) checks arithmetic, concept answers, JSON schema output, and latency bounds after sync.

## ADRs and benchmarks
- [ADR-0001: KEDA autoscaling on queue depth and average KV cache pressure](adr/0001-keda-queue-and-kv-autoscaling.md)
- [ADR-0002: KV-prefix consistent-hash ring with queue and KV spillover](adr/0002-kv-aware-consistent-hash-routing.md)
- [ADR-0003: Parallelism (TP vs. DP), KV-cache sizing, and cold-start tradeoffs](adr/0003-parallelism-and-kv-sizing.md)
- [Benchmarks, metrics glossary, and capacity planner](../benchmarks/README.md)

## GPU and parallelism profiles (`charts/llm/`)
- `values-eks-single-gpu.yaml`: `1x T4` (`g4dn.xlarge`, `$0.526/hr`), `Qwen2.5-1.5B-Instruct`, `TP=1`, FP16 (`half`).
- `values-eks-t4-awq-7b.yaml`: `1x T4` (`g4dn.xlarge`), `Qwen2.5-7B-Instruct-AWQ`, `TP=1`, AWQ 4-bit + FP16 activations.
- `values-eks-multi-gpu.yaml`: `4x T4` (`g4dn.12xlarge`), `Qwen2.5-7B-Instruct`, `TP=4`, `mp` + NCCL, FP16 (`half`).
- `values-eks-multi-gpu-l4.yaml`: `4x L4` (`g6.12xlarge`, `$4.60/hr`), `Qwen2.5-7B-Instruct`, `TP=4`, BF16 + native BF16 KV cache + FlashAttention-2.
- `values-eks-l4-32b-awq.yaml`: `4x L4` (`g6.12xlarge`), `Qwen2.5-32B-Instruct-AWQ`, `TP=4`, AWQ 4-bit + `--dtype half` + FlashAttention-2.
- `values-eks-l4-72b-awq.yaml`: `4x L4` (`g6.12xlarge`), `Qwen2.5-72B-Instruct-AWQ`, `TP=4`, AWQ 4-bit + `--dtype half` + `TORCH_COMPILE_DISABLE=1`.
- `values-eks-llmd.yaml`: `llm-d` + GAIE `v1.3.1` overlay (Envoy Gateway `v1.8.1` + `EnvoyExtensionPolicy` `ext_proc` + `vllm-epp` + `InferencePool` `v1`).
- `values-eks-g4dn-lws-pp2.yaml`, `values-eks-t4-speculative.yaml`, `values-eks-t4-pd-disagg.yaml`: Multi-node `PP=2` (LeaderWorkerSet + Ray), speculative decoding, and prefill/decode disaggregation (`NixlConnector` + `llm-d-routing-sidecar`).

## Notes from EKS 1.37 testing
- Uncalibrated `--kv-cache-dtype fp8` dropped `Qwen2.5-7B-Instruct` eval accuracy to 40% on L4; switching to native BF16 KV restored 80% pass.
- vLLM AWQ 4-bit kernels on L4 require `--dtype half` rather than `bfloat16`.
- DCGM `4.10.0` and vLLM `v0.35.0` renamed several OpenMetrics series (`DCGM_FI_DEV_GPU_UTIL_RATIO`, `DCGM_FI_DEV_FB_USED_BYTES`, `vllm:kv_cache_usage_perc`, `vllm:request_time_per_output_token_seconds_bucket`, `vllm:prefix_cache_hits_total`). Dashboards, KEDA queries, and alerts use `or` fallbacks for both old and new names.
- For GAIE `v1.3.1` EPP on vanilla Envoy Gateway `v1.8.1`, use `registry.k8s.io/gateway-api-inference-extension/epp:v1.3.1`, pass `--config-file` with an `EndpointPickerConfig`, add `--metrics-endpoint-auth=false` for Prometheus scraping, grant `inferencemodelrewrites` RBAC, use the default gRPC health probe on port `9003`, and attach `vllm-epp:9002` (`appProtocol: kubernetes.io/h2c`) through `EnvoyExtensionPolicy`.
- LiteLLM multi-worker Prometheus metrics require `litellm.prometheusCallback: true` and `PROMETHEUS_MULTIPROC_DIR=/tmp`.
- `gpu-node-healer` filters to fatal hardware XIDs (`48, 63, 64, 74, 79, 92, 94, 95`) and ECC double-bit errors, capped by `MAX_CORDON_RATIO=0.5`.

## Optional additions for locked-down or external clusters
- Mirror or rebuild all container images into a private registry (e.g., Amazon ECR with VPC interface endpoints `ecr.api` and `ecr.dkr`) instead of pulling from public Docker Hub/GHCR. Scan images with Trivy/Grype, generate SBOMs, sign with Cosign, pin immutable `@sha256:...` digests, and enforce registry allowlists + signature verification with Kyverno `verifyImages`.
- Put an ALB or Envoy Gateway with ACM TLS and WAF in front of LiteLLM, and enable Postgres (`litellm.postgres.enabled: true`) for per-tenant keys and budgets. See [README.md](../README.md#how-access--exposure-works-local---company-internal---public-internet).
- Mirror model weights to private S3 (`model.s3Uri`) or FSx for Lustre for faster cold starts.
- Use `gitops/karpenter/gpu-nodepool.yaml` across multiple instance families and AZs to handle EC2 GPU stockouts.
- Back Loki and Tempo with S3, remote-write Prometheus, and wire Alertmanager to Slack or PagerDuty.
