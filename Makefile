PYTHON ?= python3
MODEL ?= lab-qwen-1.5b
URL ?= http://127.0.0.1:4000/v1
SLO_TTFT_MS ?= 500
SLO_ITL_MS ?= 50
MIN_SCORE ?= 0.60

.PHONY: help doctor local-up local-down lab load verify eks-init eks-up eks-down validate test bench-guidellm bench-lm-eval

help:
	@echo "Open LLM Inference Platform"
	@echo ""
	@echo "  Tier 0 (Local Laptop - $$0, 5 min):"
	@echo "    make local-up      Start local stack (Mock vLLM + LiteLLM + Redis + Grafana/Prom/Loki/Tempo)"
	@echo "    make lab           Launch the interactive Inference Learning Lab UI (http://127.0.0.1:8787)"
	@echo "    make load          Run a quick benchmark against the local gateway"
	@echo "    make local-down    Stop and remove local containers"
	@echo ""
	@echo "  Tier 1/2 (AWS EKS - Single-GPU or Multi-GPU TP=4):"
	@echo "    make eks-init      Render gitops/ and infra/aws/terraform.tfvars from config.yaml"
	@echo "    make eks-up        Provision VPC + private EKS + Argo CD + Observability + vLLM"
	@echo "    make eks-down      Destroy EKS + VPC so GPUs stop billing"
	@echo ""
	@echo "  Quality & Benchmarks:"
	@echo "    make doctor        Check local & AWS prerequisites with install links"
	@echo "    make validate      Lint Helm charts, check Terraform formatting, verify Python syntax"
	@echo "    make test          Run pytest unit tests"
	@echo "    make bench-guidellm Run GuideLLM sweep + TTFT/ITL SLO gate against $(URL)"
	@echo "    make bench-lm-eval  Run lm-eval accuracy gate (GSM8K) against $(URL)"

doctor:
	$(PYTHON) cli.py doctor

local-up:
	$(PYTHON) cli.py local-up

local-down:
	$(PYTHON) cli.py local-down

lab:
	$(PYTHON) cli.py lab

load:
	$(PYTHON) cli.py load --duration 45 --concurrency 8

verify:
	$(PYTHON) cli.py verify

eks-init:
	$(PYTHON) cli.py eks-init

eks-up:
	$(PYTHON) cli.py eks-up

eks-down:
	$(PYTHON) cli.py eks-down

validate:
	$(PYTHON) cli.py validate

test:
	$(PYTHON) -m pytest -q

bench-guidellm:
	$(PYTHON) benchmarks/run_guidellm.py --url $(URL) --model $(MODEL) --slo-ttft-ms $(SLO_TTFT_MS) --slo-itl-ms $(SLO_ITL_MS)

bench-lm-eval:
	$(PYTHON) benchmarks/run_lm_eval.py --url $(URL) --model $(MODEL) --tasks gsm8k --limit 50 --min-score $(MIN_SCORE)
