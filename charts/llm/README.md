# LLM Helm Chart

Deploys **vLLM**, the **L7 KV-aware inference router**, **LiteLLM + Redis**, **KEDA** autoscaling, **NetworkPolicies**, **PodDisruptionBudgets**, and the **Argo CD `PostSync` eval gate**.

## Profiles

- `values-eks-single-gpu.yaml` — Tier 1: `1x g4dn.xlarge` (`T4`, `Qwen2.5-1.5B-Instruct`, `FP16`, `TP=1`, KEDA enabled)
- `values-eks-multi-gpu.yaml` — Tier 2: `1x g4dn.12xlarge` (`4x T4`, `Qwen2.5-7B-Instruct`, `FP16`, `TP=4`, `mp` + NCCL, `32Gi` `/dev/shm`)
- `values-eks-multi-gpu-l4.yaml` — Tier 2: `1x g6.12xlarge` (`4x L4`, `Qwen2.5-7B-Instruct`, `BF16`, `FP8` KV cache, FlashAttention-2, `TP=4`)
- `values-eks-t4-awq-7b.yaml`, `values-eks-t4-speculative.yaml`, `values-eks-t4-kv-router.yaml`, `values-eks-t4-pd-disagg.yaml`, `values-eks-g4dn-lws-pp2.yaml` — Advanced optimization and distributed serving templates

See [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) for design decisions and production hardening guidance.
