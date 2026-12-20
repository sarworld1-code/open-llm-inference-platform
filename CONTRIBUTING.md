# Contributing to Open LLM Inference Platform

Contributions, bug reports, new GPU profiles (L4, A10G, A100, H100, MIG, multi-node LWS/Ray), and Grafana dashboard improvements are welcome!

## Development Checks

Before opening a pull request, run:

```bash
python cli.py validate
```

This verifies:
- All Python files compile cleanly (`py_compile`)
- Helm charts pass `helm lint` and `helm template` across all GPU profiles
- Terraform files pass `terraform fmt -check`
- `local/docker-compose.yml` is valid
- No personal AWS account IDs, secrets, or private profiles were committed

## Guidelines
- Keep scripts cross-platform (Python stdlib preferred over OS-specific shell scripts).
- Never commit `.env`, `config.yaml`, `*.tfvars`, or real API keys.
- Document any new vLLM or GPU tuning flag with the *why* (latency/VRAM/throughput tradeoff).
