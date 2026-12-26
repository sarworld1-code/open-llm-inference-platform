# GitOps Manifests (Argo CD Sync Waves)

Applications sync in deterministic order:
- **Wave `-2`**: `nvidia-device-plugin` (advertises `nvidia.com/gpu`), `keda`, `metrics-server`, `envoy-gateway` (Envoy Gateway `v1.8.1`), `gaie-crds` (`llm-d` GAIE `v1` CRDs), `kyverno` (Policy-as-Code admission controller), and `external-secrets` (External Secrets Operator)
- **Wave `-1`**: `observability` (Prometheus, Grafana + vLLM/GPU dashboards, Loki, Promtail, Tempo, DCGM Exporter, GPU Node Healer) and `kyverno-policies` (`Enforce` ClusterPolicies for `llm`: no `:latest`, non-root + read-only rootfs, required CPU/memory limits)
- **Wave `0`**: `llm` (vLLM, **`llm-d`** `InferencePool` + EPP or lightweight `inference-router`, LiteLLM + Redis, KEDA, HPA, NetworkPolicies, `PostSync` eval gate)
- **Optional Production Add-Ons:**
  - `gitops/karpenter/gpu-nodepool.yaml` — Karpenter `NodePool` + `EC2NodeClass` with `[g6, g5, g4dn]` fallback and `WhenEmpty` disruption protection.
  - `gitops/security/aws-cluster-secret-store.yaml` — AWS Secrets Manager `ClusterSecretStore` for ESO.

Run `python cli.py eks-init` to render `__REPO_URL__`, `__TARGET_REVISION__`, and `__HELM_VALUES_FILE__` from your `config.yaml` into `.local/gitops-rendered/` before applying with `kubectl apply -f .local/gitops-rendered/`.

> **Enterprise pattern:** In multi-team production, move this `gitops/` folder into a separate environment repository (`<org>/llm-platform-env`) so CI/CD promotes immutable image/chart digests cleanly across `dev -> stage -> prod`.
