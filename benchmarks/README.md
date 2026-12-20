# Benchmarks

Stdlib-only workload clients and qualification checks for the Open LLM Inference Platform (runs identically against Tier 0 Local Docker and Tier 1/2 AWS EKS via SSM tunnel).

- **`llm_load_test.py`** — Staged 5-stage and custom SSE streaming load generator measuring TTFT, ITL/TPOT, E2E latency, throughput (`tok/s`), HTTP `200`/`429`/`400` counts, and estimated `$/1M` output tokens (supports `--shared-prefix`, `--arrival-mode poisson`, `--max-tokens-mode lognormal`, and `--cancel-prob`).
- **`llm_eval_gate.py`** — Standalone accuracy, guided JSON schema, and latency SLO qualification gate (mirrors the Argo CD `PostSync` `llm-eval-gate` Job).

See [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md) and [docs/LEARNING_PATH.md](../docs/LEARNING_PATH.md) for architecture details and benchmark drills.
