# ADR-0002: KV-Prefix Consistent-Hash Ring with Queue & KV Spillover

## Status
Accepted

## Context
vLLM's Automatic Prefix Caching (`--enable-prefix-caching`) reuses KV-cache blocks across requests sharing a system prompt, RAG context, or multi-turn conversation history. Standard Kubernetes L4 `ClusterIP` Services (or naive modulo hashing `hash(key) % N`) break prefix locality:
- L4 `ClusterIP` pins long-lived HTTP/1.1 keep-alive connections or distributes identical prefixes randomly across pods.
- Modulo hashing remaps `~(N-1)/N` of all prefix keys whenever a single replica is added or removed, invalidating warm KV caches fleet-wide.

## Decision
Provide a two-tier KV-aware routing architecture:
1. **Production EKS (`llm-d` + GAIE `v1`, `charts/llm/templates/gaie-inferencepool.yaml` + `values-eks-llmd.yaml`):**
   - Envoy Gateway (`gitops/argocd/envoy-gateway.yaml`) + GAIE `v1` CRDs (`gitops/argocd/gaie-crds.yaml`) installed in Argo CD Sync Wave `-2`.
   - LiteLLM routes to an internal `ClusterIP` Envoy Gateway → `HTTPRoute` → `InferencePool` (`inference.networking.k8s.io/v1`) → `llm-d-inference-scheduler` (EPP via gRPC `ext_proc`) for wire-speed KV-cache-aware + queue/load-aware scheduling and NIXL P/D disaggregation (`vllm-pd-disagg.yaml` with `llm-d-routing-sidecar`).
2. **Zero-CRD Fallback / Tier 0 Learning Reference (`charts/llm/templates/inference-router.yaml`, `tools/kv_router.py`):**
   - Virtual-Node Consistent Hash Ring (64 vnodes per pod IP) + 2s `/metrics` spillover (`waiting > best + 2` or `kv >= 0.85`) + Prometheus `/metrics` (`kv_router_requests_total`), useful when Gateway API/GAIE CRDs are not installed.

## Consequences
- Preserves prefix cache hit rates on multi-replica deployments without requiring Gateway API CRDs.
- Keeps a clean migration path to Kubernetes Gateway API Inference Extension (`charts/llm/templates/gaie-inferencepool.yaml`) when Envoy Gateway / kgateway is adopted.
