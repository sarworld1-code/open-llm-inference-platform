# Open LLM Inference Platform

A **production-grade, open-source Kubernetes LLM Inference Platform** (AWS EKS focus; Azure & GCP planned) built with **vLLM `v0.35.0`**, **`llm-d` + Gateway API Inference Extension (`GAIE v1.3.1` + Envoy Gateway `v1.8.1`)**, **LiteLLM + Redis**, **KEDA**, **Kyverno (`Enforce`)**, **External Secrets Operator**, **Karpenter**, **Argo CD GitOps**, **Terraform + GitHub Actions OIDC**, **Grafana / Prometheus / Loki / Tempo / DCGM `4.10.0`**, and a **6-rung live AWS EKS benchmark ladder** (from `1.5B` single-GPU up to `72B AWQ TP=4` and **Multi-Node `2× T4 DP=2`**).

---

## What Each Tier Includes (and Verified Versions)

| Capability | Tier 0: Local (Docker) | Tier 1: AWS EKS `1.37` (Single GPU) | Tier 2: AWS EKS `1.37` (Multi-GPU `TP=4`) |
|---|---|---|---|
| **Cost** | **\$0** | ~\$0.53/hr GPU (+ ~\$0.32/hr EKS/`2x t3.large`/NAT) | ~\$3.91–\$4.60/hr GPU (+ ~\$0.32/hr EKS/`2x t3.large`/NAT) |
| **Deployment Model** | Local Docker Compose | **GitHub Actions OIDC** (recommended) or local CLI | **GitHub Actions OIDC** (recommended) or local CLI |
| **LLM Inference Engine** | Simulated (`mock_vllm.py`) | **vLLM `v0.35.0`** (`Qwen2.5-1.5B`, FP16, `TP=1`) | **vLLM `v0.35.0`** (`Qwen2.5-7B`, `TP=4`, NCCL + `mp`) |
| **LiteLLM Gateway + Redis** | `v1.114.2` + Redis `8.6.10` | `v1.114.2` (2 replicas, HPA, PDB) + Redis `8.6.10` | `v1.114.2` (2 replicas, HPA, PDB) + Redis `8.6.10` |
| **Observability (LGTM)** | Prometheus `v3.17.0`, Grafana `13.4.0`, Loki `3.7.11`, Tempo `2.10.11` | LGTM + Promtail `3.6.11` + Alertmanager `v0.35.1` | LGTM + Promtail `3.6.11` + Alertmanager `v0.35.1` |
| **GPU Telemetry (DCGM)** | Simulated 4-GPU curves | **NVIDIA DCGM Exporter `4.10.0`** (`1x T4`) | **NVIDIA DCGM Exporter `4.10.0`** (`4x T4` or `4x L4`) |
| **GitOps & Add-ons** | Not included | Argo CD (Sync Waves `-2 -> -1 -> 0`), KEDA `2.21.2`, Metrics Server `3.14.0`, NVIDIA Device Plugin `0.20.2` | Same as Tier 1 |
| **KV-Aware Router** | Not included | `inference-router` (prefix + queue-aware) | `inference-router` (prefix + queue-aware) |
| **Security & Eval Gate** | Prompt redaction only | Private EKS API, zero-SSH SSM bastion, non-root `UID 10001`, NetworkPolicies, `PostSync` eval gate | Same as Tier 1 |
| **Multi-GPU / Precision** | Not included | Single GPU (`FP16`) | `TP=4` on T4 (`FP16`) or L4 (`BF16` + `FP8` KV + FA-2) |
| **Interactive Lab UI** | `http://127.0.0.1:8787` | Live load + live Prometheus KPIs + Loki pod logs | Live load + live Prometheus KPIs + Loki pod logs |

---

## Live 6-Rung Benchmark & Autoscaling Highlights (AWS EKS `1.37`, `us-east-2`)

Measured end-to-end across **6 live AWS EKS configurations** (`1× T4` → `4× L4 TP=4` → **Multi-Node `2× T4 DP=2` + `llm-d` GAIE `v1.3.1`**) with **100% green Prometheus scrape targets (`26/26`–`32/32 UP`) and `0` firing alerts** (all JSON artifacts, SVG charts, row-aligned Grafana screenshots & Plain-English Metrics Glossary in [benchmarks/README.md](benchmarks/README.md)):

| Experiment (`Qwen2.5-1.5B-Instruct`, FP16 on `1× T4`) | Out tok/s | TTFT p50 / p95 | ITL p95 | $/1M @100% | Key Takeaway |
|---|---:|---:|---:|---:|---|
| **Interactive SLO Sweet Spot (`c=4`)** | 229.1 | **148 / 199 ms** | **22.5 ms** | $0.64 | **`100.0%` SLO goodput**, 3.75× throughput vs `c=1` |
| **Steady Batching Peak (`c=24`)** | **776.4** | 1371 / 2529 ms | 86.9 ms | **$0.19** | **12.7×** throughput vs `c=1`, **92%** lower cost/token |
| **Prefill Storm (`c=48`) + Burst (`c=60`)** | 226.9 | 4432 / 9663 ms | 414.5 ms | $0.64 | `1,784` clean `HTTP 429` sheds, **`0` 5xx / `0` OOM / `0` preemptions** |
| **Prefix-Cache A/B (`c=8`, ~1.8k-tok RAG)** | 145.2 → **250.9** | 581 → **247 ms** (p50) | 83.1 → **65.3 ms** | $1.01 → **$0.58** | **7.6× lower TTFT p95** (`2994 → 396ms`), **42%** lower cost |
| **Live Autoscaling & GPU Saturation** | **4,454** prefill / **729** decode | `100%` SM / `100%` Mem BW | `73 W` / `47 °C` | **26/26 UP · 0 alerts** | LiteLLM HPA **`2 → 6`**, KEDA **`vllm` `1 → 2`** (`queue=19`) |
| **Rung 2: `Qwen2.5-7B-AWQ` (4-bit, `1× T4`)** | **425.5** peak (`154` @ `c=4`) | 6531 → **258 ms** (p50 RAG) | **30.0 ms** (`c=4`) | **$0.34** (`$0.95` @ `c=4`) | Eval **PASS (80%)**, **25.3×** faster RAG TTFT p50 ([Full Pack →](benchmarks/runs/qwen2.5-7b-awq-1x-t4/README.md)) |
| **Rung 3: `Qwen2.5-7B` BF16 (`4× L4`, `TP=4`)** | **793.6** peak (`9,404` prefill) | 4169 → **729 ms** (p95 RAG) | **16.9 ms** (`c=1`) | **$1.61** (`$3.75` @ `c=8`) | 4-GPU NCCL lockstep, HPA **`2→7`**, Eval caught FP8 KV bug ([Full Pack →](benchmarks/runs/qwen2.5-7b-bf16-4x-l4-tp4/README.md)) |
| **Rung 4: `Qwen2.5-32B-AWQ` (`4× L4`, `TP=4`)** | **446.9** peak (`132` @ `c=4`) | 4362 → **224 ms** (p50 RAG) | **35.0 ms** (`c=4`) | **$2.86** (`$9.65` @ `c=4`) | Eval **PASS (`100%` 5/5)**, **19.5×** RAG TTFT p50, KEDA **`1→2`** ([Full Pack →](benchmarks/runs/qwen2.5-32b-awq-4x-l4-tp4/README.md)) |
| **Rung 5: `Qwen2.5-72B-AWQ` (`4× L4`, `TP=4`)** | **182.0** peak (`20.1` @ `c=1`) | 8774 → **312 ms** (p50 RAG) | **47.2 ms** (`c=1` roofline) | **$7.02** (`-89%` vs `c=1`) | Eval **PASS (`100%` 5/5)**, **28.1×** RAG TTFT p50, HPA **`7/8`**, **27/27 UP** ([Full Pack →](benchmarks/runs/qwen2.5-72b-awq-4x-l4-tp4/README.md)) |
| **Bonus Rung 6: Multi-Node `2× T4` (`DP=2`) + `llm-d` GAIE `v1`** | **713.4** peak (**`+87%`** burst) | **324 ms** (`c=6`, `2.4×` faster) | **23.2 ms** (`c=24`, `3.7×` lower) | **$0.41** (`$1.052/hr` fleet) | **49.7%/50.3%** split across 2 GPU nodes (`vllm-epp` `ext_proc`), **73.4%** RAG Goodput, **32/32 UP** ([Full Pack →](benchmarks/runs/qwen2.5-1.5b-fp16-2x-t4-multinode-llmd/README.md)) |

![Inference Pareto Frontier](benchmarks/runs/qwen2.5-1.5b-fp16-1x-t4/charts/pareto_throughput_vs_itl.svg)

<details open>
<summary><strong>Live Cluster Screenshots — Small Model Baseline (<code>Qwen2.5-1.5B</code> FP16 on <code>1× T4</code>)</strong></summary>

#### Platform Health — 26/26 Scrape Targets `UP` (100% Green) & `0` Active Firing Alerts
![Grafana All Platform Scrape Targets UP and Zero Alerts](benchmarks/runs/qwen2.5-1.5b-fp16-1x-t4/screenshots/grafana-platform-health-all-green.png)

#### Grafana — vLLM Inference (TTFT, ITL/TPOT, 4.5K tok/s Prefill, KV Cache & Prefix Cache Hit Rate)
![Grafana vLLM Dashboard](benchmarks/runs/qwen2.5-1.5b-fp16-1x-t4/screenshots/grafana-vllm-dashboard.png)

#### Grafana — FinOps (`$/1M` Tokens Unit Economics, `$0.526/hr` Burn Rate) & 3-Layer Autoscaling (HPA `2→6`, KEDA `1→2`)
![Grafana vLLM FinOps and Autoscaling](benchmarks/runs/qwen2.5-1.5b-fp16-1x-t4/screenshots/grafana-vllm-finops-and-autoscaling.png)

#### Grafana — E2E Stage Breakdown (Queue vs. Prefill vs. Decode) & Request Outcomes (`0` Preemptions)
![Grafana vLLM E2E Latency and Outcomes](benchmarks/runs/qwen2.5-1.5b-fp16-1x-t4/screenshots/grafana-vllm-latency-and-outcomes.png)

#### Grafana — NVIDIA DCGM GPU Telemetry (100% SM Compute & Mem BW, 12.3 GiB VRAM, 73 W T4 Power & Temp)
![Grafana DCGM GPU Dashboard](benchmarks/runs/qwen2.5-1.5b-fp16-1x-t4/screenshots/grafana-gpu-dcgm-dashboard.png)

#### Interactive Inference Learning Lab UI (Live EKS Load Streaming)
![Inference Learning Lab UI](benchmarks/runs/qwen2.5-1.5b-fp16-1x-t4/screenshots/lab-ui-live-load.png)

</details>

---

## Architecture (AWS EKS Tiers 1 & 2)

```mermaid
flowchart LR
  Client["Client / Load Test / Lab UI"] --> LiteLLM["LiteLLM Gateway (RPM/TPM, OTel Redaction)"]
  LiteLLM --> Redis["Redis (Rate Limit State)"]
  LiteLLM --> Router["llm-d GAIE v1 (Envoy Gateway + vllm-epp) / KV Router"]
  Router --> vLLM["vLLM v0.35.0 (TP=1 / TP=4 / Multi-Node DP=2, NCCL)"]
  vLLM --> Prom["Prometheus v3.17.0 + DCGM 4.10.0"]
  LiteLLM --> Tempo["Grafana Tempo 2.10.11 (Traces)"]
  vLLM --> Loki["Grafana Loki 3.7.11 (Logs)"]
  Prom --> Grafana["Grafana 13.4.0 (vLLM & GPU Dashboards)"]
  Tempo --> Grafana
  Loki --> Grafana
  Prom --> KEDA["KEDA 2.21.2 (Queue & KV% Autoscaling)"]
```

---

## Tier 0 — Local Laptop Setup (\$0, ~5 Minutes)

### Requirements
- **Hardware:** `4` CPU cores, `6–8 GB` RAM available to Docker, `~3 GB` free disk. No GPU or AWS account needed.
- **Tools:**
  - **Python `>= 3.10`** (stdlib-only, no `pip install`) — [Install Python](https://www.python.org/downloads/)
  - **Docker + Compose v2** — [Docker Desktop](https://www.docker.com/products/docker-desktop/), [Rancher Desktop](https://rancherdesktop.io/), [OrbStack](https://orbstack.dev/), or [Colima](https://github.com/abiosoft/colima)
- **Preflight:** `python cli.py doctor --tier local` *(use `python3` on macOS/Linux)*

### What to Expect
Starts in ~60–90 seconds with real **LiteLLM + Redis + Prometheus + Grafana + Loki + Tempo** (OTel prompt redaction enabled) and the **live-streaming Lab UI**. Uses `mock_vllm.py` for realistic TTFT/ITL/KV/400 behavior without downloading LLM weights.

> **New to LLM inference?** Start with **[docs/TIER_0_GUIDE.md](docs/TIER_0_GUIDE.md)** for plain-English explanations of Prefill vs Decode, KV cache, Continuous Batching, Prefix Caching, and links to deeper resources such as the [Modular LLM Inference Handbook](https://handbook.modular.com/).

### Setup
```bash
git clone https://github.com/sarworld1-code/open-llm-inference-platform.git
cd open-llm-inference-platform

python cli.py doctor --tier local
python cli.py local-up
python cli.py verify
python cli.py lab
```

Open:
- **Inference Lab UI:** `http://127.0.0.1:8787`
- **Grafana:** `http://127.0.0.1:3000` (`admin` / `change-me-local`)
- **OpenAI API:** `http://127.0.0.1:4000/v1/chat/completions` (`Authorization: Bearer sk-local-dev-key`, model `local-qwen-7b`)

Tear down when finished (stops both the Lab UI and Docker stack):
```bash
python cli.py stop
```

---

## Tier 1 — AWS EKS Single-GPU Setup (`1x g4dn.xlarge`, EKS `1.37`)

Deploys a **strictly private EKS `1.37` cluster** (`endpoint_public_access = false`, `enable_bastion = true`) running real **vLLM `v0.35.0`** (`Qwen/Qwen2.5-1.5B-Instruct`, `TP=1` on `1x NVIDIA T4`), Argo CD GitOps, KEDA, LGTM observability, and DCGM Exporter.

### Requirements
- **AWS Account & Quotas:** Follow **[docs/AWS_BOOTSTRAP.md](docs/AWS_BOOTSTRAP.md)** once from scratch (creates KMS-encrypted S3 remote state, keyless GitHub Actions OIDC role, optional monthly budget alert, and requests **`>= 4` vCPUs** for **`Running On-Demand G and VT instances`**).
- **GitHub Fork:** [Fork this repository](https://github.com/sarworld1-code/open-llm-inference-platform/fork) so Argo CD syncs from your fork's `main` branch and GitHub Actions runs with your AWS OIDC role. Keep the fork **Public** so Argo CD can sync charts without extra credentials *(or see [Troubleshooting](#argo-cd-llm--observability-show-sync-status--unknown-no-pods) if using a Private fork)*.
- **Cloud Resources Provisioned:** `1` VPC (`1` NAT GW), private EKS `1.37` control plane, `2x t3.large` CPU nodes, `1x t3.micro` zero-SSH SSM bastion (no public IP, no inbound ports, IMDSv2 required, encrypted `20 GB gp3`), `1x g4dn.xlarge` GPU node (`4 vCPU`, `16 GB RAM`, `1x T4 16 GB VRAM`, `100 GB` EBS), `1` private S3 models bucket.
- **Local CLI Tools** (only needed to connect/verify — Terraform runs in GitHub Actions):
  - [Python `>= 3.10`](https://www.python.org/downloads/)
  - [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) & [Session Manager Plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html)
  - Optional: [GitHub CLI (`gh`)](https://cli.github.com/) (`winget install GitHub.cli` / `brew install gh`, then `gh auth login`) to configure secrets and trigger/watch workflows from the terminal
  - Optional (only for Option B local CLI deploys): [Terraform `>= 1.6`](https://developer.hashicorp.com/terraform/install), [kubectl](https://kubernetes.io/docs/tasks/tools/), [Helm](https://helm.sh/docs/intro/install/)
- **Preflight:** `python cli.py doctor --tier eks`

### Deploy & Verify (GitHub Actions OIDC — Standard Production Path)

1. **Complete one-time bootstrap:** Follow **[docs/AWS_BOOTSTRAP.md](docs/AWS_BOOTSTRAP.md)** to configure:
   - GitHub Environment: **`aws-prod`**
   - Repository secret: **`AWS_ROLE_ARN`** *(optional: **`GATEWAY_API_KEY`**, defaults to `sk-local-dev-key`)*
   - Repository variable: **`TF_STATE_BUCKET`** *(optional: `AWS_REGION`, `CLUSTER_NAME`)*

2. **Deploy via GitHub Actions:**
   - Open your fork -> **Actions -> `AWS EKS Terraform (OIDC)` -> Run workflow**
   - Select **`branch: main`**, **`action: plan`** (optional preview) or **`action: apply`**, **`gpu_instance_type: g4dn.xlarge`**, leave `gpu_availability_zone` blank.
   - Or trigger and watch it from the terminal with [GitHub CLI (`gh`)](https://cli.github.com/):
     ```bash
     gh workflow run terraform-aws.yml --repo <OWNER>/<REPO> -f action=apply -f gpu_instance_type=g4dn.xlarge
     gh run watch --repo <OWNER>/<REPO>
     ```
   - Wait **~16 minutes**. The workflow uses KMS-encrypted S3 remote state (`use_lockfile = true`), provisions the private cluster and zero-SSH SSM bastion, uploads rendered Argo CD manifests to S3, installs Argo CD (`--server-side`), creates `llm/llm-gateway-keys` and `observability/litellm-scrape-auth`, pre-configures `/home/ssm-user/.kube/config`, and applies Sync Waves (`-2 -> -1 -> 0`).

3. **Connect & verify from your laptop (no local `terraform.tfstate` required):**
   ```bash
   cp config.example.yaml config.yaml
   # Optional: edit aws.region, aws.cluster_name, or local.api_key to match your workflow

   # Inspect Argo CD & pods inside the private bastion (kubectl is pre-configured for ssm-user)
   python cli.py eks-shell
   ```
   Inside the bastion shell:
   ```bash
   # One-time if your bastion was created before /etc/skel/.kube/config was populated:
   aws eks update-kubeconfig --name open-llm-prod --region us-east-2

   kubectl -n argocd get applications
   kubectl get nodes -o wide
   kubectl -n observability get pods
   kubectl -n llm get pods,jobs -o wide
   ```
   *(If `llm` or `observability` show `Sync Status = Unknown` with no pods, your fork may be **Private** — see [Troubleshooting: Argo CD Unknown / Private Fork Options](#argo-cd-llm--observability-show-sync-status--unknown-no-pods) to make it public or register a read-only GitHub PAT Secret.)*
   Wait ~3–6 minutes until `vllm` and `litellm` show `1/1 Running`, then `exit`.

4. **Tunnel & launch the live Lab UI:**
   - **Terminal 1** (keep open):
     ```bash
     python cli.py eks-tunnel
     ```
     Forwards Grafana (`:3000`), LiteLLM (`:4000`), and Prometheus (`:9090`) over SSM.
   - **Terminal 2:**
     ```bash
     python cli.py verify
     python cli.py lab
     ```
   Open `http://127.0.0.1:8787` (Lab UI) and `http://127.0.0.1:3000` (Grafana, `admin` / `change-me-local`).

5. **Tear down when finished** (stops ~\$0.85/hr GPU + EKS + NAT billing):
   - Open **Actions -> `AWS EKS Terraform (OIDC)` -> Run workflow**
   - Select **`action: destroy`** and **`gpu_instance_type: g4dn.xlarge`**, or via `gh`:
     ```bash
     gh workflow run terraform-aws.yml --repo <OWNER>/<REPO> -f action=destroy -f gpu_instance_type=g4dn.xlarge
     ```
   *(Runs SSM workload cleanup first, then `terraform destroy`.)*

---

## Tier 2 — AWS EKS Multi-GPU (`TP=4`, EKS `1.37`)

Same private EKS `1.37` cluster and GitOps stack as Tier 1 — scales the GPU node and Helm profile to run **4-GPU Tensor Parallelism (`TP=4`)** over NCCL + `mp` on `Qwen/Qwen2.5-7B-Instruct`.

### Requirements
- Everything in [Tier 1 Requirements](#requirements-1), **plus:**
- **AWS GPU Quota:** Request **`>= 48` vCPUs** under **Amazon EC2 -> `Running On-Demand G and VT instances`** (`g4dn.12xlarge` and `g6.12xlarge` each need `48` vCPUs).

### What to Expect
`Qwen/Qwen2.5-7B-Instruct` is sharded across all 4 GPUs on a single GPU node via NCCL + `mp` (`~3.55 GB` weights per GPU; all 4 GPUs `gpu="0..3"` move in lockstep in Grafana DCGM panels).
- **`g4dn.12xlarge`** (~\$3.91/hr, `4x T4 = 64 GB VRAM`): `values-eks-multi-gpu.yaml` (`FP16`, model alias `prod-qwen-7b-t4`, `TP=4`, `mp`, `32Gi` `/dev/shm`).
- **`g6.12xlarge`** (~\$4.60/hr, `4x L4 = 96 GB VRAM`): `values-eks-multi-gpu-l4.yaml` (adds native `BF16`, `FP8` KV cache, FlashAttention-2, model alias `prod-qwen-7b-l4`, `TP=4`, `mp`, `32Gi` `/dev/shm`).

### Deploy, Verify, and Tear Down
1. Run **Actions -> `AWS EKS Terraform (OIDC)` -> Run workflow** with **`action: apply`** and **`gpu_instance_type: g4dn.12xlarge`** (or **`g6.12xlarge`**), or via `gh` *(running `apply` with the new GPU type replaces the GPU node group automatically if upgrading from Tier 1)*:
   ```bash
   gh workflow run terraform-aws.yml --repo <OWNER>/<REPO> -f action=apply -f gpu_instance_type=g4dn.12xlarge
   ```
2. Verify all 4 GPUs are active via the private bastion:
   ```bash
   python cli.py eks-shell
   # inside bastion:
   kubectl -n llm exec deploy/vllm -- nvidia-smi
   ```
3. Run `python cli.py eks-tunnel`, then in Terminal 2 run `python cli.py verify` and `python cli.py lab`. Watch all 4 GPUs spike symmetrically in Grafana's **GPU & CPU Dashboard**.
4. Tear down via **Actions -> `AWS EKS Terraform (OIDC)` -> Run workflow** with **`action: destroy`** and the matching **`gpu_instance_type`**, or via `gh`:
   ```bash
   gh workflow run terraform-aws.yml --repo <OWNER>/<REPO> -f action=destroy -f gpu_instance_type=g4dn.12xlarge
   ```

---

## Optional: Local Developer CLI (`eks-up` / `eks-down`)

If you want to iterate directly from a laptop instead of GitHub Actions, `cli.py` also includes a local Terraform runner:

```bash
cp config.example.yaml config.yaml
# Edit config.yaml -> set gitops.repo_url to your fork URL and choose gpu_instance_types / helm_values_file

python cli.py doctor --tier eks
python cli.py eks-up
python cli.py eks-tunnel
# In another terminal:
python cli.py verify
python cli.py lab
# Tear down:
python cli.py eks-down
```

*(Note: `eks-up` stores state locally in `infra/aws/terraform.tfstate`. Do not mix local `eks-up` and GitHub Actions OIDC S3 state on the same cluster name.)*

---

## How Access & Exposure Works (Local -> Company Internal -> Public Internet)

By default, **nothing is exposed to your corporate network or the public internet**. Choose the access mode that matches who needs to call your LLM gateway:

| Mode | Where Inference Runs | Who Can Reach It | How Traffic Flows | TLS & Auth | Best Used For |
|---|---|---|---|---|---|
| **1. Tier 0 Local Docker** | Your laptop | Only you (`127.0.0.1`) | Browser / CLI -> `127.0.0.1:4000` | Local API key | \$0 learning & UI testing |
| **2. Tier 1/2 SSM Tunnel** *(default)* | Private AWS EKS subnets | Only you (laptop with AWS IAM) | Laptop -> AWS SSM -> Private bastion -> `ClusterIP` | AWS IAM + SSM encryption + API key | Solo dev, benchmarks & admin |
| **3. Company Internal Network** | Private AWS EKS subnets | Teammates & internal apps | VPN / Direct Connect / TGW -> Private Route 53 -> Internal ALB -> `litellm` | ACM TLS + LiteLLM virtual keys (+ SSO for Grafana) | Internal company AI platform |
| **4. Public Internet** | Private AWS EKS subnets | External customers & apps | Internet -> Route 53 -> AWS WAF v2 -> Internet-Facing ALB -> `litellm` | ACM TLS 1.3 + WAF + per-customer virtual keys | Public SaaS / customer API |

```mermaid
flowchart LR
  Laptop["Your Laptop (eks-tunnel)"] --> SSM["AWS SSM (IAM-auth)"] --> Bastion["Private Bastion"] --> ClusterIP["ClusterIP Services (litellm / grafana / prom)"]
  Corp["Company VPN / TGW / Direct Connect"] --> IntDNS["Private Route 53"] --> IntALB["Internal ALB (ACM TLS)"] --> LiteLLM["litellm:4000"]
  Public["Public Internet Clients"] --> PubDNS["Public Route 53"] --> WAF["AWS WAF v2 (Rate Limit)"] --> PubALB["Internet-Facing ALB (TLS 1.3)"] --> LiteLLM
  LiteLLM --> Router["inference-router"] --> vLLM["vllm-api:8000 (Private Only)"]
```

*(VPC note: `infra/aws/modules/vpc/main.tf` **already tags** private subnets with `kubernetes.io/role/internal-elb = 1` and public subnets with `kubernetes.io/role/elb = 1`, so both Internal and Public ALBs work without changing the VPC.)*

### Mode 1 & 2 — Local Docker vs Private EKS with SSM Tunnel (Default)
- **Tier 0 (Local Laptop):** Docker Compose binds services strictly to `127.0.0.1` (`:4000` LiteLLM, `:3000` Grafana, `:9090` Prometheus, `:18000` mock-vLLM) and the Lab UI binds `127.0.0.1:8787`. Nothing runs in AWS and nothing is reachable off your machine.
- **Tier 1 & Tier 2 (Private EKS Default):** `endpoint_public_access = false`, and all pods run in private VPC subnets behind `ClusterIP` Services with zero public IPs. `python cli.py eks-tunnel` starts `kubectl port-forward` inside the private `t3.micro` bastion and opens encrypted, **AWS IAM-authenticated SSM tunnels** to `127.0.0.1:3000`, `:4000`, and `:9090` on your laptop.
  - **Pros:** zero open inbound ports, no SSH keys, no VPN required, instant solo access.
  - **Limitation:** intended for **one engineer at a time** (your laptop must keep `eks-tunnel` open). It is **not** meant for teammates or other applications.

### Mode 3 — Expose Internally to Your Company (Private Corporate Network)
Use an **Internal AWS Application Load Balancer (ALB)** reachable only over your corporate network (AWS Client VPN, Site-to-Site VPN, Direct Connect, Transit Gateway, or Tailscale).

1. **Install the [AWS Load Balancer Controller](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/)** (with an IAM Role / Pod Identity policy for ELB management):
   ```bash
   helm repo add eks https://aws.github.io/eks-charts
   helm repo update
   helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller \
     -n kube-system \
     --set clusterName=open-llm-prod \
     --set serviceAccount.create=true \
     --set region=us-east-2 \
     --set vpcId=<YOUR_VPC_ID>
   ```
2. **Create TLS & private DNS:** issue an **ACM TLS certificate** for `llm.internal.company.com` and point a **Private Route 53** alias record at the ALB.
3. **Apply an internal `Ingress`** for `litellm` *(and optionally a separate internal `Ingress` for `grafana` on `grafana.internal.company.com`)*:
   ```yaml
   apiVersion: networking.k8s.io/v1
   kind: Ingress
   metadata:
     name: litellm-internal
     namespace: llm
     annotations:
       alb.ingress.kubernetes.io/scheme: internal
       alb.ingress.kubernetes.io/target-type: ip
       alb.ingress.kubernetes.io/listen-ports: '[{"HTTPS":443}]'
       alb.ingress.kubernetes.io/certificate-arn: arn:aws:acm:<REGION>:<ACCOUNT_ID>:certificate/<CERT_ID>
       alb.ingress.kubernetes.io/healthcheck-path: /health/liveliness
   spec:
     ingressClassName: alb
     rules:
       - host: llm.internal.company.com
         http:
           paths:
             - path: /
               pathType: Prefix
               backend:
                 service:
                   name: litellm
                   port:
                     number: 4000
   ```
4. **Alternatives:**
   - **Internal NLB (no ALB controller needed):** set `litellm.service.type: LoadBalancer` with annotation `service.beta.kubernetes.io/aws-load-balancer-scheme: internal` for same-VPC services.
   - **AWS PrivateLink (VPC Endpoint Service):** expose the internal NLB to other AWS accounts across your company without VPC peering or overlapping CIDR blocks.
5. **Recommended hardening for internal teams:**
   - Enable **`litellm.postgres.enabled: true`** for per-team virtual API keys, RPM/TPM limits, and spend caps.
   - Move Grafana's admin password into **`grafana.existingSecret`** (AWS Secrets Manager / ESO).
   - Wire corporate SSO/OIDC (Okta, Microsoft Entra ID, Google Workspace) into Grafana and keep `endpoint_public_access = false`.

### Mode 4 — Expose to the Public Internet (External Customers / Production API)
Route traffic through:
`Public Internet -> Route 53 -> AWS WAF v2 (rate limiting + managed rules) -> Internet-Facing ALB (ACM TLS 1.3) -> LiteLLM Gateway (ClusterIP) -> KV-Aware Router -> vLLM`

> **Security rule:** Expose **only `litellm:4000`** publicly. Keep **`vllm-api`, `prometheus`, `loki`, `tempo`, and `grafana`** strictly internal (SSM tunnel, VPN, or SSO proxy).

1. **Install the [AWS Load Balancer Controller](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/)** (uses the VPC's existing `kubernetes.io/role/elb = 1` public subnets).
2. **Create TLS & WAF:** issue a public **ACM TLS certificate** for `api.yourdomain.com` and attach an **AWS WAF v2 Web ACL** with IP rate-limiting and AWS Managed Rule groups.
3. **Apply an internet-facing `Ingress`:**
   ```yaml
   apiVersion: networking.k8s.io/v1
   kind: Ingress
   metadata:
     name: litellm-public
     namespace: llm
     annotations:
       alb.ingress.kubernetes.io/scheme: internet-facing
       alb.ingress.kubernetes.io/target-type: ip
       alb.ingress.kubernetes.io/listen-ports: '[{"HTTP":80},{"HTTPS":443}]'
       alb.ingress.kubernetes.io/ssl-redirect: "443"
       alb.ingress.kubernetes.io/ssl-policy: ELBSecurityPolicy-TLS13-1-2-2021-06
       alb.ingress.kubernetes.io/certificate-arn: arn:aws:acm:<REGION>:<ACCOUNT_ID>:certificate/<CERT_ID>
       alb.ingress.kubernetes.io/wafv2-acl-arn: arn:aws:wafv2:<REGION>:<ACCOUNT_ID>:regional/webacl/<NAME>/<ID>
       alb.ingress.kubernetes.io/healthcheck-path: /health/liveliness
   spec:
     ingressClassName: alb
     rules:
       - host: api.yourdomain.com
         http:
           paths:
             - path: /
               pathType: Prefix
               backend:
                 service:
                   name: litellm
                   port:
                     number: 4000
   ```
4. **Lock down keys & spend:** enable **`litellm.postgres.enabled: true`**, rotate **`GATEWAY_API_KEY`** to a strong secret, and issue scoped per-customer virtual keys (`POST /key/generate`) with RPM/TPM/dollar budgets instead of sharing the master key.
5. **Recommended hardening for public traffic:**
   - Put **CloudFront** (global TLS/DDoS caching edge) or **Envoy Gateway / Kong** (custom JWT/OAuth auth) in front of the ALB if you need edge auth beyond LiteLLM virtual keys.
   - Enable **`guardrails.enabled: true`** for PII / prompt-injection checks and keep **`turnOffMessageLogging: true`** (Zero Data Retention) in traces and logs.

---

## What Is Left for External Always-On Production

The stack runs end-to-end as-is for private/internal serving and learning. Before serving external customer traffic 24/7, add these org-specific layers (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)):

1. **Public Edge, TLS & Multi-Tenant Auth:** ALB / Envoy Gateway + ACM TLS + WAF + enable LiteLLM Postgres (`litellm.postgres.enabled: true`) for virtual tenant keys and spend budgets.
2. **Private S3 / NVMe Model Mirroring:** Mirror Hugging Face weights to the provisioned S3 bucket and set `model.s3Uri` for fast cold starts without public downloads.
3. **Karpenter Multi-AZ + Multi-Instance Fallback:** Replace the static GPU node group with Karpenter (`[g6.12xlarge, g5.12xlarge, g4dn.12xlarge]`) to absorb EC2 GPU stockouts automatically.
4. **Durable Telemetry & Alert Routing:** S3/object-store backends for Loki & Tempo, Prometheus remote-write (AMP/Mimir/Thanos), and Alertmanager routed to Slack/PagerDuty.
5. **Multi-Cloud Roots:** Azure AKS and GCP GKE Terraform roots (planned next).

---

## Troubleshooting

### Local Docker: `ports are not available` / `address already in use`
Override conflicting host ports before running `local-up`:
```bash
# macOS / Linux
LOCAL_GATEWAY_PORT=14000 LOCAL_GRAFANA_PORT=13000 LOCAL_PROMETHEUS_PORT=19090 LOCAL_VLLM_PORT=18000 python3 cli.py local-up

# Windows PowerShell
$env:LOCAL_GATEWAY_PORT="14000"; $env:LOCAL_GRAFANA_PORT="13000"; $env:LOCAL_PROMETHEUS_PORT="19090"; python cli.py local-up
```
*(Internal services `redis`, `loki`, and `tempo` stay inside the Docker network and don't bind host ports.)*

### Bootstrap: GitHub OIDC provider `EntityAlreadyExists`
Your AWS account already has an IAM OIDC provider for `token.actions.githubusercontent.com`. Set `create_oidc_provider = false` in `infra/aws/bootstrap/terraform.tfvars` and re-run `terraform apply`.

### AWS CLI: `ExpiredTokenException` mid-`apply` or `destroy`
Assumed-role STS tokens expire after 1 hour. Re-run `aws sso login` (if needed), refresh your STS credentials, and re-run the interrupted command — Terraform resumes safely from existing state.

### EC2 GPU: `InsufficientInstanceCapacity`
EC2 GPU stock varies by AZ. Pin a different AZ via `gpu_availability_zone` (workflow input or `config.yaml`) or switch between `g4dn.12xlarge` (`4x T4`) and `g6.12xlarge` (`4x L4`).

### Argo CD: `llm` / `observability` show `Sync Status = Unknown` (no pods)
`keda`, `metrics-server`, and `nvidia-device-plugin` pull from public Helm repositories, while `llm` and `observability` pull from your GitHub repository. If your fork/repo is **Private**, Argo CD fails with `authentication required` (`ComparisonError`) and creates no pods.

Confirm with:
```bash
kubectl -n argocd describe app llm | tail -n 20
```

Choose the option that matches your security posture:

- **Option 1 — Public Fork (Simplest for open-source / learning):**
  No credentials needed — Argo CD clones over HTTPS directly.
  ```bash
  gh repo edit <OWNER>/<REPO> --visibility public --accept-visibility-change-consequences
  ```
  *(Or GitHub **Settings -> Danger Zone -> Change repository visibility**.)*

- **Option 2 — Private Fork with GitHub App + AWS Secrets Manager + ESO (Enterprise Gold Standard):**
  Not tied to any human account, scoped read-only per repo, and auto-mints 1-hour installation tokens. Create a read-only **GitHub App** (`Contents: Read`) installed on your fork, store its private key in AWS Secrets Manager, and sync it via External Secrets Operator into an Argo CD repository Secret:
  ```yaml
  apiVersion: v1
  kind: Secret
  metadata:
    name: repo-open-llm
    namespace: argocd
    labels:
      argocd.argoproj.io/secret-type: repository
  stringData:
    type: git
    url: https://github.com/<OWNER>/<REPO>.git
    githubAppID: "<APP_ID>"
    githubAppInstallationID: "<INSTALLATION_ID>"
    githubAppPrivateKey: |
      -----BEGIN RSA PRIVATE KEY-----
      ...
      -----END RSA PRIVATE KEY-----
  ```

- **Option 3 — Private Fork with Fine-Grained Read-Only PAT or SSH Deploy Key (Fastest Private Setup):**
  Create a fine-grained GitHub PAT with **`Contents: Read`** scoped only to your fork:
  - **Zero-touch in CI:** set optional GitHub Actions repository secret **`ARGOCD_REPO_TOKEN`** before running `apply`. `.github/workflows/terraform-aws.yml` creates and labels `argocd/repo-open-llm` automatically.
  - **Or apply manually inside `eks-shell`:**
    ```bash
    kubectl -n argocd create secret generic repo-open-llm \
      --from-literal=type=git \
      --from-literal=url=https://github.com/<OWNER>/<REPO>.git \
      --from-literal=username=git \
      --from-literal=password=<READ_ONLY_GITHUB_PAT>
    kubectl -n argocd label secret repo-open-llm argocd.argoproj.io/secret-type=repository --overwrite
    ```

Argo CD reconciles automatically within ~3 minutes (or force refresh with `kubectl -n argocd patch app llm observability --type merge -p '{"metadata":{"annotations":{"argocd.argoproj.io/refresh":"hard"}}}'`).

### SSM Shell: `Permission denied: '/tmp/kubeconfig'`
Current versions write root automation kubeconfigs to `/root/.kube/config` and pre-populate `/home/ssm-user/.kube/config`. If inspecting a cluster bootstrapped by an older version, run inside `eks-shell`:
```bash
export KUBECONFIG=$HOME/.kube/config
aws eks update-kubeconfig --name open-llm-prod --region us-east-2
```

---

## Learning Path, Benchmarks & ADRs

- **[benchmarks/README.md](benchmarks/README.md)** — Staged SSE load testing, SLO-constrained goodput, GQA KV-cache capacity planner, SVG Pareto report generator, and live benchmark results/screenshots.
- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** & **[docs/adr/](docs/adr/)** — Production design decisions (KEDA queue/KV autoscaling, consistent-hash KV router, TP vs. DP & KV sizing) and GPU profiles.
- **[docs/TIER_0_GUIDE.md](docs/TIER_0_GUIDE.md)** — Beginner-friendly walkthrough of Tier 0, LLM inference fundamentals, and links to external handbooks ([Modular Handbook](https://handbook.modular.com/), NVIDIA, Anyscale, vLLM, PagedAttention).
- **[docs/AWS_BOOTSTRAP.md](docs/AWS_BOOTSTRAP.md)** — From-scratch AWS account authentication, KMS S3 state + OIDC bootstrap, GitHub Environment wiring, and GPU quota requests.
- **[docs/LEARNING_PATH.md](docs/LEARNING_PATH.md)** — Stage 1–3 hands-on drills + official references (vLLM, FlashAttention-2, NCCL, DCGM, `llm-d`, GAIE, KEDA, Argo CD, LiteLLM).

## License

Apache 2.0 — see [LICENSE](LICENSE).
