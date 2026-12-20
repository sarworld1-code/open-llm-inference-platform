# AWS Account Bootstrap Guide (From Scratch)

Follow this one-time setup before deploying Tier 1 or Tier 2 through **GitHub Actions OIDC**. It creates your **KMS-encrypted S3 remote state bucket**, your **least-privilege GitHub OIDC deploy role**, an optional **monthly cost budget**, and verifies your **GPU service quotas**.

---

## Step 1 — Authenticate AWS CLI & Verify Identity

1. **Have an AWS account ready.** If you don't have one, create it at [aws.amazon.com](https://aws.amazon.com/) and **enable MFA on the root user**. Never run Terraform as root.
2. **Authenticate your CLI** using one of these options:
   - **Option A — AWS IAM Identity Center / SSO (Recommended):**
     ```bash
     aws configure sso               # follow prompts: SSO start URL, region, account, role, profile name
     aws sso login --profile my-admin
     ```
     - **macOS / Linux:**
       ```bash
       # Clear stale AWS_* env vars first — they override AWS_PROFILE / --profile
       unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE
       export AWS_PROFILE=my-admin
       export AWS_DEFAULT_REGION=us-east-2
       ```
     - **Windows PowerShell:**
       ```powershell
       # Clear stale AWS_* env vars first — they override AWS_PROFILE / --profile
       Remove-Item Env:AWS_ACCESS_KEY_ID, Env:AWS_SECRET_ACCESS_KEY, Env:AWS_SESSION_TOKEN, Env:AWS_PROFILE -ErrorAction SilentlyContinue
       $env:AWS_PROFILE = "my-admin"
       $env:AWS_DEFAULT_REGION = "us-east-2"
       ```
     *(If using AWS Organizations and assuming a workload-account role from an admin profile:)*
     ```powershell
     Remove-Item Env:AWS_ACCESS_KEY_ID, Env:AWS_SECRET_ACCESS_KEY, Env:AWS_SESSION_TOKEN, Env:AWS_PROFILE -ErrorAction SilentlyContinue
     $creds = aws sts assume-role --profile my-admin --role-arn arn:aws:iam::<ACCOUNT_ID>:role/<ROLE_NAME> --role-session-name open-llm-bootstrap --output json | ConvertFrom-Json
     $env:AWS_ACCESS_KEY_ID     = $creds.Credentials.AccessKeyId
     $env:AWS_SECRET_ACCESS_KEY = $creds.Credentials.SecretAccessKey
     $env:AWS_SESSION_TOKEN     = $creds.Credentials.SessionToken
     $env:AWS_DEFAULT_REGION    = "us-east-2"
     ```
   - **Option B — IAM Admin User (Simpler for a personal sandbox):**
     In **AWS Console -> IAM -> Users -> Create user**, attach `AdministratorAccess`, create a CLI access key under **Security credentials**, and run:
     ```bash
     aws configure                   # enter Access Key ID, Secret Access Key, default region (e.g. us-east-2), format: json
     ```
3. **Verify your identity before running Terraform:**
   ```bash
   aws sts get-caller-identity
   ```
   **Expected output (example):**
   ```json
   {
       "UserId": "AROAEXAMPLE1234567890:open-llm-bootstrap",
       "Account": "123456789012",
       "Arn": "arn:aws:sts::123456789012:assumed-role/OrganizationAccountAccessRole/open-llm-bootstrap"
   }
   ```
   *(With Option B, `Arn` will look like `arn:aws:iam::123456789012:user/your-admin`.)*

   **What to check:**
   - **`Account`** matches the 12-digit target account you intend to deploy into.
   - **`Arn`** is an assumed role or IAM user — **not** `arn:aws:iam::...:root`.
   - **`InvalidClientTokenId`:** stale `AWS_ACCESS_KEY_ID` / `AWS_SESSION_TOKEN` env vars in your current shell override `--profile` and `AWS_PROFILE` (common after an earlier `assume-role` session or `aws sso login --profile ...` without setting `AWS_PROFILE`). Clear them first:
     - **PowerShell:** `Remove-Item Env:AWS_ACCESS_KEY_ID, Env:AWS_SECRET_ACCESS_KEY, Env:AWS_SESSION_TOKEN, Env:AWS_PROFILE -ErrorAction SilentlyContinue`
     - **macOS / Linux:** `unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE`
   - **`Unable to locate credentials`:** re-run `aws configure` (Option B) or set `AWS_PROFILE` / assumed-role env vars after `aws sso login` (Option A).
   - **`ExpiredToken` / `ExpiredTokenException`:** re-run `aws sso login` and refresh your assumed-role credentials (STS tokens expire after 1 hour by default).

---

## Step 2 — Run One-Time Terraform Bootstrap (`infra/aws/bootstrap`)

### Why this step runs locally once (and what happens to its state)
- **Chicken-and-egg:** GitHub Actions cannot authenticate to AWS until the **GitHub OIDC IAM role** exists, and Terraform cannot store remote state in S3 until the **S3 state bucket** exists. Running `infra/aws/bootstrap` **once from your laptop** creates those prerequisites so every future EKS deployment runs cleanly in CI/CD with remote S3 state.
- **Bootstrap state file:** `infra/aws/bootstrap` writes a local `terraform.tfstate` file that is **gitignored**. You only run this once per AWS account; the EKS cluster itself (`infra/aws/`) stores its state remotely in the S3 bucket created here.

### What it creates (production-hardened defaults)
- **Customer-managed KMS key** (`enable_key_rotation = true`) + private, versioned, ACL-disabled, **TLS-only S3 bucket** (`<project_prefix>-<account>-<region>-tfstate`) for remote Terraform state.
- **GitHub Actions OIDC Provider + least-privilege IAM role** (`<project_prefix>-github-terraform`) locked strictly to **`environment:aws-prod`** (supports both legacy and immutable-ID GitHub OIDC `sub` claims), 1-hour max session duration, zero static AWS keys, and explicit `Deny` on `iam:CreateUser`, `iam:CreateAccessKey`, `iam:CreateLoginProfile`, `organizations:*`, `account:*`, and CloudTrail tampering.
- **Optional AWS Monthly Cost Budget** email alert (default \$50/mo, created when `budget_alert_email` is set).

> **Existing AWS accounts:** If your account already has an IAM OIDC provider for `token.actions.githubusercontent.com`, set **`create_oidc_provider = false`** in `terraform.tfvars` (otherwise Terraform will report `EntityAlreadyExists`).

### Commands

**macOS / Linux:**
```bash
cd infra/aws/bootstrap
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars:
#   github_repo          = "<YOUR_GITHUB_USER>/open-llm-inference-platform"
#   create_oidc_provider = true   # set false if token.actions.githubusercontent.com already exists
#   budget_alert_email   = ""     # optional email for 80% monthly spend alert

terraform init
terraform apply

ROLE_ARN=$(terraform output -raw github_actions_role_arn)
STATE_BUCKET=$(terraform output -raw tfstate_bucket_name)
echo "AWS_ROLE_ARN=$ROLE_ARN"
echo "TF_STATE_BUCKET=$STATE_BUCKET"
cd ../../..
```

**Windows PowerShell:**
```powershell
cd infra\aws\bootstrap
Copy-Item terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars:
#   github_repo          = "<YOUR_GITHUB_USER>/open-llm-inference-platform"
#   create_oidc_provider = true   # set false if token.actions.githubusercontent.com already exists
#   budget_alert_email   = ""     # optional email for 80% monthly spend alert

terraform init
terraform apply

$ROLE_ARN     = terraform output -raw github_actions_role_arn
$STATE_BUCKET = terraform output -raw tfstate_bucket_name
Write-Host "AWS_ROLE_ARN    = $ROLE_ARN"
Write-Host "TF_STATE_BUCKET = $STATE_BUCKET"
cd ..\..\..
```

### Verify in the AWS Console UI
- **S3:** search `<project_prefix>-<account>-<region>-tfstate` -> confirm *Versioning: Enabled* and *Block all public access: On*.
- **IAM -> Identity providers:** confirm `token.actions.githubusercontent.com`.
- **IAM -> Roles:** inspect `<project_prefix>-github-terraform` -> **Trust relationships** (restricted to `environment:aws-prod`).
- **Billing -> Budgets** (if email set): confirm `<project_prefix>-monthly-budget`.

---

## Step 3 — Wire Your GitHub Fork (`aws-prod` Environment, Secret, and Variable)

1. **[Fork this repository](https://github.com/sarworld1-code/open-llm-inference-platform/fork)** to your GitHub account (Argo CD syncs manifests from your fork's `main` branch, and the OIDC trust policy is scoped to your fork). Keep the fork **Public** so Argo CD can sync charts without extra credentials, or if keeping it **Private**, register a read-only GitHub PAT in Argo CD (see [README.md -> Troubleshooting](../README.md#argo-cd-llm--observability-show-sync-status--unknown-no-pods)).
2. **Create the `aws-prod` Environment and set credentials** using either the GitHub UI or `gh`:

   - **Option A — GitHub Web UI:**
     1. **Settings -> Environments -> New environment** -> name it **`aws-prod`**. *(Recommended: restrict deployment branches to `main` and enable **Required reviewers**.)*
     2. **Settings -> Secrets and variables -> Actions -> Secrets -> New repository secret:**
        - **`AWS_ROLE_ARN`** = `<ROLE_ARN from Step 2>`
        - *(Optional)* **`GATEWAY_API_KEY`** = custom LiteLLM master API key (defaults to `sk-local-dev-key` if omitted)
        - *(Optional — Private forks only)* **`ARGOCD_REPO_TOKEN`** = fine-grained GitHub PAT (`Contents: Read`) so the workflow auto-creates `argocd/repo-open-llm`. For enterprise production, prefer a **GitHub App + AWS Secrets Manager + ESO** — see [README.md -> Troubleshooting](../README.md#argo-cd-llm--observability-show-sync-status--unknown-no-pods).
     3. **Settings -> Secrets and variables -> Actions -> Variables -> New repository variable:**
        - **`TF_STATE_BUCKET`** = `<STATE_BUCKET from Step 2>`
        - *(Optional)* **`AWS_REGION`** (default `us-east-2`), **`CLUSTER_NAME`** (default `open-llm-prod`)

   - **Option B — GitHub CLI (`gh`):**
     Install [GitHub CLI (`gh`)](https://cli.github.com/) (`winget install GitHub.cli` on Windows, `brew install gh` on macOS, or see the link for Linux), then sign in and wire your fork:
     ```bash
     gh auth login
     # Replace <OWNER>/<REPO> with your fork
     gh api -X PUT repos/<OWNER>/<REPO>/environments/aws-prod > /dev/null
     gh secret set AWS_ROLE_ARN --repo <OWNER>/<REPO> --body "$ROLE_ARN"
     gh variable set TF_STATE_BUCKET --repo <OWNER>/<REPO> --body "$STATE_BUCKET"
     ```
     *(In PowerShell, use `| Out-Null` and `$ROLE_ARN` / `$STATE_BUCKET`.)*

`.github/workflows/terraform-aws.yml` generates the S3 backend configuration dynamically from `TF_STATE_BUCKET` (`encrypt = true`, `use_lockfile = true`, Terraform `1.17.2`) — **no manual edits to `infra/aws/versions.tf` are needed**.

---

## Step 4 — Request AWS GPU Service Quotas

New AWS accounts default to **`0` GPU vCPUs**. Request quota before running Tier 1 or Tier 2:

1. Open [AWS Service Quotas](https://docs.aws.amazon.com/servicequotas/latest/userguide/request-quota-increase.html) in your target region (e.g. `us-east-2`).
2. Select **Amazon EC2 -> `Running On-Demand G and VT instances`**.
3. Request at least:
   - **Tier 1 (`1x g4dn.xlarge`):** **`4` vCPUs** (`8+` if testing KEDA scaling to 2 GPU nodes)
   - **Tier 2 (`1x g4dn.12xlarge` or `g6.12xlarge`, `TP=4`):** **`48` vCPUs**

Once approved, return to **[README.md -> Tier 1 Setup](../README.md#tier-1--aws-eks-single-gpu-setup-1x-g4dnxlarge-eks-137)**.
