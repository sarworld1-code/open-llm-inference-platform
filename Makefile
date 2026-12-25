PYTHON ?= python3

.PHONY: help doctor local-up local-down lab load verify eks-init eks-up eks-down validate test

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
