# GitOps Manifests (Argo CD Sync Waves)

Applications sync in deterministic order:
- **Wave `-2`**: `nvidia-device-plugin` (advertises `nvidia.com/gpu` on GPU nodes)
- **Wave `-1`**: `observability` (Prometheus, Grafana + vLLM/GPU dashboards, Loki, Promtail, Tempo, DCGM Exporter)
- **Wave `0`**: `llm` (vLLM, KV-aware `inference-router`, LiteLLM + Redis, KEDA, HPA, NetworkPolicies, `PostSync` eval gate)

Run `python cli.py eks-init` to render `__REPO_URL__`, `__TARGET_REVISION__`, and `__HELM_VALUES_FILE__` from your `config.yaml` into `.local/gitops-rendered/` before applying with `kubectl apply -f .local/gitops-rendered/`.

> **Enterprise pattern:** In multi-team production, move this `gitops/` folder into a separate environment repository (`<org>/llm-platform-env`) so CI/CD promotes immutable image/chart digests cleanly across `dev -> stage -> prod`.
