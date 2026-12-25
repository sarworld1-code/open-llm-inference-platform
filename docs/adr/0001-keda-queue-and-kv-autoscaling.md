# ADR-0001: KEDA Autoscaling on Queue Depth and Average KV Cache Pressure

## Status
Accepted

## Context
Standard Kubernetes HPA signals fail for GPU LLM inference:
- **CPU utilization** stays low and uncorrelated with GPU saturation.
- **GPU utilization (`DCGM_FI_DEV_GPU_UTIL`)** pegs near 95–100% during continuous batching even at healthy latency, or looks artificially low during memory-bandwidth-bound decode at small batch sizes.
- Summing a percentage metric (`sum(vllm:kv_cache_usage_perc)`) across replicas causes runaway scaling: 2 replicas at 45% each sum to `0.90` and falsely breach an `0.80` threshold.

## Decision
Scale `vllm` deployments via KEDA (`charts/llm/templates/keda-scaledobject.yaml`) on two complementary Prometheus signals:
1. **`sum(vllm:num_requests_waiting)`** (default threshold `4`): reactive signal when requests are already queueing for KV blocks or scheduler slots.
2. **`avg(vllm:kv_cache_usage_perc) OR avg(vllm:gpu_cache_usage_perc)`** (threshold `0.80`): proactive signal that triggers scale-out *before* KV cache hits 100% and vLLM begins preempting/recomputing active decode sequences.

Stateless `litellm` gateway pods remain on standard Kubernetes HPA (CPU 70%).

## Consequences
- Prevents preemption cascades under traffic ramps while avoiding scale-out oscillation.
- Supports both vLLM v1 (`vllm:kv_cache_usage_perc`) and legacy (`vllm:gpu_cache_usage_perc`) metric names.
- GPU node cold starts still take 2–4 minutes (EBS/S3 weight load + CUDA graph capture); pair with LiteLLM `max_parallel_requests` backpressure (`429`) to protect in-flight ITL SLOs during scale-out.
