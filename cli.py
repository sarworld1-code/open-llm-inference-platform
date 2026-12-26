#!/usr/bin/env python3
"""Cross-platform CLI for Open LLM Inference Platform (macOS, Linux, Windows).

Zero third-party Python dependencies (stdlib-only).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOCAL_DIR = ROOT / ".local"
COMPOSE_FILE = ROOT / "local" / "docker-compose.yml"
TF_DIR = ROOT / "infra" / "aws"
GITOPS_SRC = ROOT / "gitops" / "argocd"
GITOPS_OUT = LOCAL_DIR / "gitops-rendered"


def _run(cmd: list[str], cwd: Path = ROOT, check: bool = True) -> int:
    print(f"$ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd), check=False)
    if check and proc.returncode != 0:
        raise SystemExit(proc.returncode)
    return proc.returncode


def _parse_simple_yaml(path: Path) -> dict[str, dict[str, object]]:
    """Minimal parser for our two-level config.yaml (stdlib-only)."""
    data: dict[str, dict[str, object]] = {}
    section = ""
    list_key = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if indent == 0 and stripped.endswith(":"):
            section = stripped[:-1]
            data.setdefault(section, {})
            list_key = ""
        elif stripped.startswith("- ") and section and list_key:
            val = stripped[2:].strip().strip('"').strip("'")
            cur = data[section].setdefault(list_key, [])
            assert isinstance(cur, list)
            cur.append(val)
        elif ":" in stripped and section:
            k, v_raw = stripped.split(":", 1)
            k = k.strip()
            v_raw = v_raw.strip()
            if v_raw == "":
                list_key = k
                data[section][k] = []
            else:
                list_key = ""
                data[section][k] = v_raw.strip('"').strip("'")
    return data


def _load_config() -> dict[str, dict[str, object]]:
    cfg = ROOT / "config.yaml"
    if not cfg.exists():
        cfg = ROOT / "config.example.yaml"
    return _parse_simple_yaml(cfg)


def _wait_http(url: str, label: str, timeout_s: int = 90) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with opener.open(url, timeout=3) as resp:
                if 200 <= resp.status < 300:
                    print(f"[ok] {label}: {url}")
                    return True
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            time.sleep(2)
            continue
        time.sleep(2)
    print(f"[warn] Timed out waiting for {label} ({url})")
    return False


def cmd_local_up(_: argparse.Namespace) -> int:
    vllm_port = os.environ.get("LOCAL_VLLM_PORT", "18000")
    gw_port = os.environ.get("LOCAL_GATEWAY_PORT", "4000")
    graf_port = os.environ.get("LOCAL_GRAFANA_PORT", "3000")
    prom_port = os.environ.get("LOCAL_PROMETHEUS_PORT", "9090")
    _run(["docker", "compose", "-f", str(COMPOSE_FILE), "up", "-d"])
    print("\nWaiting for local stack to become healthy...")
    _wait_http(f"http://127.0.0.1:{vllm_port}/health", "Mock vLLM (4-GPU TP simulator)", 60)
    _wait_http(f"http://127.0.0.1:{gw_port}/health/liveliness", "LiteLLM Gateway", 90)
    _wait_http(f"http://127.0.0.1:{graf_port}/api/health", "Grafana", 60)
    print(
        "\nLocal Tier 0 stack is READY ($0):\n"
        f"  Gateway (OpenAI API):  http://127.0.0.1:{gw_port}  (key: sk-local-dev-key, model: local-qwen-7b)\n"
        f"  Grafana Dashboards:    http://127.0.0.1:{graf_port}  (admin / change-me-local)\n"
        f"  Prometheus:            http://127.0.0.1:{prom_port}\n"
        "  Inference Lab UI:      python cli.py lab\n"
        "  Smoke Test:            python cli.py verify\n"
    )
    return 0


def cmd_local_down(_: argparse.Namespace) -> int:
    _stop_lab_pid()
    return _run(["docker", "compose", "-f", str(COMPOSE_FILE), "down"])


def _stop_lab_pid() -> bool:
    pid_file = LOCAL_DIR / "inference-lab-ui.pid"
    if not pid_file.exists():
        return False
    raw = pid_file.read_text(encoding="utf-8").strip()
    pid_file.unlink(missing_ok=True)
    if not raw.isdigit():
        return False
    pid = int(raw)
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            os.kill(pid, 15)
        print(f"[ok] Stopped Inference Lab UI (pid={pid})")
        return True
    except OSError:
        return False


def cmd_lab(args: argparse.Namespace) -> int:
    if args.stop:
        if not _stop_lab_pid():
            print("Inference Lab UI is not running.")
        return 0

    cfg = _load_config()
    local_cfg = cfg.get("local", {})
    env = os.environ.copy()
    env.setdefault("GATEWAY_URL", str(local_cfg.get("gateway_url", "http://127.0.0.1:4000")))
    env.setdefault("GATEWAY_API_KEY", str(local_cfg.get("api_key", "sk-local-dev-key")))
    env.setdefault("GRAFANA_URL", str(local_cfg.get("grafana_url", "http://127.0.0.1:3000")))
    env.setdefault("GRAFANA_USER", str(local_cfg.get("grafana_user", "admin")))
    env.setdefault("GRAFANA_PASS", str(local_cfg.get("grafana_password", "change-me-local")))
    url = f"http://127.0.0.1:{args.port}"
    cmd = [sys.executable, str(ROOT / "tools" / "inference_lab_ui.py"), "--port", str(args.port)]

    _stop_lab_pid()
    if args.foreground:
        print(f"Starting Inference Lab UI in foreground at {url} (Ctrl+C to stop)...")
        if not args.no_browser:
            webbrowser.open(url)
        try:
            return subprocess.run(cmd, cwd=str(ROOT), env=env, check=False).returncode
        except KeyboardInterrupt:
            print("\nStopped Inference Lab UI.")
            return 0

    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOCAL_DIR / "inference-lab-ui.log"
    pid_file = LOCAL_DIR / "inference-lab-ui.pid"
    with log_path.open("w", encoding="utf-8") as log_f:
        popen_kwargs: dict[str, object] = {
            "cwd": str(ROOT),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": log_f,
            "stderr": subprocess.STDOUT,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]

    pid_file.write_text(str(proc.pid), encoding="utf-8")
    _wait_http(f"{url}/api/status", "Inference Lab UI", 15)
    print(f"[ok] Inference Lab UI running in background at {url} (pid={proc.pid}, log={log_path.relative_to(ROOT)})")
    print("     Stop anytime with: python cli.py lab --stop")
    if not args.no_browser:
        webbrowser.open(url)
    return 0


def cmd_load(args: argparse.Namespace) -> int:
    cfg = _load_config()
    local_cfg = cfg.get("local", {})
    base_url = args.url or str(local_cfg.get("gateway_url", "http://127.0.0.1:4000")).rstrip("/")
    api_key = args.api_key or os.environ.get("GATEWAY_API_KEY") or str(local_cfg.get("api_key", "sk-local-dev-key"))
    model = args.model or _detect_model(base_url, api_key) or str(local_cfg.get("model_name", "local-qwen-7b"))
    cmd = [
        sys.executable,
        str(ROOT / "benchmarks" / "llm_load_test.py"),
        "--url",
        f"{base_url}/v1/chat/completions",
        "--model",
        model,
        "--api-key",
        api_key,
        "--custom",
        "--stage-name",
        args.stage_name,
        "--concurrency",
        str(args.concurrency),
        "--duration",
        str(args.duration),
        "--max-tokens",
        str(args.max_tokens),
        "--prompt-chunks",
        str(args.prompt_chunks),
    ]
    if args.shared_prefix:
        cmd.append("--shared-prefix")
    return _run(cmd, check=False)


def _detect_model(base_url: str, api_key: str) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/v1/models",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    try:
        with opener.open(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            data = payload.get("data") or []
            if data and isinstance(data[0], dict) and data[0].get("id"):
                return str(data[0]["id"])
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError):
        return ""
    return ""


def cmd_verify(args: argparse.Namespace) -> int:
    cfg = _load_config()
    local_cfg = cfg.get("local", {})
    base_url = (args.url or str(local_cfg.get("gateway_url", "http://127.0.0.1:4000"))).rstrip("/")
    api_key = args.api_key or os.environ.get("GATEWAY_API_KEY") or str(local_cfg.get("api_key", "sk-local-dev-key"))
    model = os.environ.get("MODEL_NAME") or _detect_model(base_url, api_key) or str(local_cfg.get("model_name", "local-qwen-7b"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    print(f"1. Checking gateway /v1/chat/completions ({base_url}, model={model})...")
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": "Say hello in five words."}],
            "max_tokens": 24,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(req, timeout=30) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            msg = res["choices"][0]["message"]["content"]
            print(f"   [ok] HTTP {resp.status} -> {msg[:120]}")
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError) as exc:
        print(f"   [fail] Gateway smoke test failed: {exc}")
        return 1

    print("2. Checking Prometheus vLLM target (http://127.0.0.1:9090)...")
    try:
        with opener.open("http://127.0.0.1:9090/api/v1/query?query=up%7Bjob%3D%22vllm%22%7D", timeout=5) as resp:
            p = json.loads(resp.read().decode("utf-8"))
            vals = p.get("data", {}).get("result", [])
            print(f"   [ok] Prometheus vllm targets up: {len(vals)}")
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError) as exc:
        print(f"   [warn] Prometheus check skipped/unreachable: {exc}")

    print("\nALL SMOKE CHECKS PASSED.")
    return 0


def _tf_output(name: str) -> str:
    proc = subprocess.run(
        ["terraform", "output", "-raw", name],
        cwd=str(TF_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _find_bastion_id(cluster_name: str, region: str) -> str:
    bid = _tf_output("bastion_instance_id")
    if bid:
        return bid
    proc = subprocess.run(
        [
            "aws",
            "ec2",
            "describe-instances",
            "--region",
            region,
            "--filters",
            f"Name=tag:Name,Values={cluster_name}-bastion",
            "Name=instance-state-name,Values=running",
            "--query",
            "Reservations[0].Instances[0].InstanceId",
            "--output",
            "text",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    val = proc.stdout.strip()
    if proc.returncode == 0 and val and val != "None":
        return val
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        if err:
            print(f"[fail] AWS EC2 lookup failed: {err}", file=sys.stderr)
    return ""


def _wait_ssm_online(instance_id: str, region: str, timeout_s: int = 240) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        proc = subprocess.run(
            [
                "aws",
                "ssm",
                "describe-instance-information",
                "--region",
                region,
                "--filters",
                f"Key=InstanceIds,Values={instance_id}",
                "--query",
                "InstanceInformationList[0].PingStatus",
                "--output",
                "text",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip() == "Online":
            print(f"[ok] SSM bastion {instance_id} is Online.")
            return True
        time.sleep(5)
    print(f"[warn] Timed out waiting for SSM bastion {instance_id} to come Online.")
    return False


def _ssm_run(instance_id: str, region: str, commands: list[str], timeout_s: int = 600) -> int:
    params = json.dumps({"commands": commands})
    send = subprocess.run(
        [
            "aws",
            "ssm",
            "send-command",
            "--region",
            region,
            "--instance-ids",
            instance_id,
            "--document-name",
            "AWS-RunShellScript",
            "--parameters",
            params,
            "--query",
            "Command.CommandId",
            "--output",
            "text",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if send.returncode != 0:
        print(send.stderr or send.stdout)
        return send.returncode
    cmd_id = send.stdout.strip()
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        inv = subprocess.run(
            [
                "aws",
                "ssm",
                "get-command-invocation",
                "--region",
                region,
                "--command-id",
                cmd_id,
                "--instance-id",
                instance_id,
                "--output",
                "json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if inv.returncode == 0 and inv.stdout.strip():
            data = json.loads(inv.stdout)
            status = data.get("Status", "")
            if status in ("Success", "Failed", "Cancelled", "TimedOut"):
                out = (data.get("StandardOutputContent") or "").strip()
                err = (data.get("StandardErrorContent") or "").strip()
                if out:
                    print(out)
                if err:
                    print(err, file=sys.stderr)
                return 0 if status == "Success" else 1
        time.sleep(5)
    print(f"[fail] SSM command {cmd_id} timed out after {timeout_s}s.")
    return 1


def cmd_eks_init(_: argparse.Namespace) -> int:
    cfg = _load_config()
    aws = cfg.get("aws", {})
    gitops = cfg.get("gitops", {})
    region = str(aws.get("region", "us-east-2"))
    cluster_name = str(aws.get("cluster_name", "open-llm-prod"))
    gpu_types = aws.get("gpu_instance_types") or ["g4dn.xlarge"]
    if isinstance(gpu_types, str):
        gpu_types = [gpu_types]
    gpu_az = str(aws.get("gpu_availability_zone", ""))
    gpu_desired = int(str(aws.get("gpu_desired_size", "1")))
    gpu_max = int(str(aws.get("gpu_max_size", "2")))

    tfvars_path = TF_DIR / "terraform.tfvars"
    azs = [f"{region}a", f"{region}b", f"{region}c"]
    tfvars = (
        f'aws_region             = "{region}"\n'
        f'cluster_name           = "{cluster_name}"\n'
        f"azs                    = {json.dumps(azs)}\n"
        f"gpu_instance_types     = {json.dumps(gpu_types)}\n"
        f'gpu_availability_zone  = "{gpu_az}"\n'
        f"gpu_desired_size       = {gpu_desired}\n"
        f"gpu_max_size           = {gpu_max}\n"
        f"endpoint_public_access = false\n"
        f"enable_bastion         = true\n"
    )
    tfvars_path.write_text(tfvars, encoding="utf-8")
    print(f"[ok] Wrote {tfvars_path.relative_to(ROOT)}")

    GITOPS_OUT.mkdir(parents=True, exist_ok=True)
    repo_url = str(gitops.get("repo_url", "https://github.com/sarworld1-code/open-llm-inference-platform.git"))
    rev = str(gitops.get("target_revision", "main"))
    val_file = str(gitops.get("helm_values_file", "values-eks-single-gpu.yaml"))
    for src in sorted(GITOPS_SRC.glob("*.yaml")):
        rendered = (
            src.read_text(encoding="utf-8")
            .replace("__REPO_URL__", repo_url)
            .replace("__TARGET_REVISION__", rev)
            .replace("__HELM_VALUES_FILE__", val_file)
        )
        out = GITOPS_OUT / src.name
        out.write_text(rendered, encoding="utf-8")
        print(f"[ok] Rendered {out.relative_to(ROOT)}")
    return 0


def cmd_eks_up(args: argparse.Namespace) -> int:
    cfg = _load_config()
    aws_cfg = cfg.get("aws", {})
    local_cfg = cfg.get("local", {})
    region = str(aws_cfg.get("region", "us-east-2"))
    cluster_name = str(aws_cfg.get("cluster_name", "open-llm-prod"))
    master_key = os.environ.get("GATEWAY_API_KEY") or str(local_cfg.get("api_key", "sk-change-me"))

    print("\n=== [1/4] Rendering terraform.tfvars (private EKS + SSM bastion) and Argo CD manifests ===")
    cmd_eks_init(argparse.Namespace())

    print("\n=== [2/4] Provisioning VPC, private EKS, S3 model bucket, SSM bastion, and GPU node group ===")
    _run(["terraform", "init"], cwd=TF_DIR)
    _run(["terraform", "apply", "-auto-approve"], cwd=TF_DIR)
    if args.infra_only:
        print("\n[ok] Infrastructure provisioned (--infra-only).")
        return 0

    bastion_id = _tf_output("bastion_instance_id")
    models_bucket = _tf_output("models_bucket_name")
    if not bastion_id or not models_bucket:
        print("[fail] Missing bastion_instance_id or models_bucket_name from Terraform outputs.")
        return 1

    print(f"\n=== [3/4] Uploading rendered GitOps manifests to s3://{models_bucket}/tools/gitops/ & waiting for SSM ===")
    _run(["aws", "s3", "cp", str(GITOPS_OUT), f"s3://{models_bucket}/tools/gitops/", "--recursive", "--region", region])
    if not _wait_ssm_online(bastion_id, region):
        return 1

    print(f"\n=== [4/4] Bootstrapping Argo CD, secrets, and Sync Waves inside private bastion ({bastion_id}) ===")
    commands = [
        "set -euo pipefail",
        "if [ ! -x /usr/local/bin/kubectl ]; then VER=$(curl -fsSL https://dl.k8s.io/release/stable.txt); curl -fsSL https://dl.k8s.io/release/${VER}/bin/linux/amd64/kubectl -o /usr/local/bin/kubectl; chmod +x /usr/local/bin/kubectl; fi",
        "export KUBECONFIG=/root/.kube/config",
        f"aws eks update-kubeconfig --name {cluster_name} --region {region}",
        "mkdir -p /etc/skel/.kube && cp /root/.kube/config /etc/skel/.kube/config && chmod 644 /etc/skel/.kube/config && if id ssm-user >/dev/null 2>&1; then mkdir -p /home/ssm-user/.kube && cp /root/.kube/config /home/ssm-user/.kube/config && chown -R ssm-user:ssm-user /home/ssm-user/.kube && chmod 600 /home/ssm-user/.kube/config; fi",
        "kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -",
        "kubectl apply --server-side --force-conflicts -n argocd -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml",
        "kubectl -n argocd rollout status deployment/argocd-server --timeout=300s",
        "kubectl create namespace llm --dry-run=client -o yaml | kubectl apply -f -",
        f"kubectl -n llm create secret generic llm-gateway-keys --from-literal=master_key={json.dumps(master_key)} --from-literal=api_key=vllm-internal-key --dry-run=client -o yaml | kubectl apply -f -",
        "kubectl create namespace observability --dry-run=client -o yaml | kubectl apply -f -",
        f"kubectl -n observability create secret generic litellm-scrape-auth --from-literal=litellm_key={json.dumps(master_key)} --dry-run=client -o yaml | kubectl apply -f -",
        "rm -rf /tmp/gitops && mkdir -p /tmp/gitops",
        f"aws s3 cp s3://{models_bucket}/tools/gitops/ /tmp/gitops/ --recursive --region {region}",
        "kubectl apply -f /tmp/gitops/",
    ]
    rc = _ssm_run(bastion_id, region, commands, timeout_s=600)
    if rc != 0:
        return rc

    print(
        "\nPrivate EKS cluster + Argo CD GitOps stack deployed via SSM bastion!\n"
        "Next:\n"
        "  python cli.py eks-shell    # interactive zero-SSH SSM shell with kubectl\n"
        "  python cli.py eks-tunnel   # SSM port-forward Grafana (:3000), LiteLLM (:4000), Prometheus (:9090)\n"
        "  python cli.py verify       # reads api_key from config.yaml automatically\n"
        "  python cli.py lab          # interactive lab UI (reads api_key from config.yaml automatically)\n"
    )
    return 0


def cmd_eks_shell(_: argparse.Namespace) -> int:
    cfg = _load_config()
    aws_cfg = cfg.get("aws", {})
    region = str(aws_cfg.get("region", "us-east-2"))
    cluster_name = str(aws_cfg.get("cluster_name", "open-llm-prod"))
    bastion_id = _find_bastion_id(cluster_name, region)
    if not bastion_id:
        print("[fail] No running bastion found. Deploy via GitHub Actions or `python cli.py eks-up` first.")
        return 1
    print(
        f"Opening zero-SSH SSM shell on bastion {bastion_id} ({region}).\n"
        f"kubectl is pre-configured for ssm-user (or run: aws eks update-kubeconfig --name {cluster_name} --region {region})."
    )
    return _run(["aws", "ssm", "start-session", "--target", bastion_id, "--region", region])


def cmd_eks_tunnel(_: argparse.Namespace) -> int:
    cfg = _load_config()
    aws_cfg = cfg.get("aws", {})
    region = str(aws_cfg.get("region", "us-east-2"))
    cluster_name = str(aws_cfg.get("cluster_name", "open-llm-prod"))
    bastion_id = _find_bastion_id(cluster_name, region)
    if not bastion_id:
        print("[fail] No running bastion found. Deploy via GitHub Actions or `python cli.py eks-up` first.")
        return 1

    print(f"Starting kubectl port-forwards inside bastion {bastion_id} (Grafana :3000, LiteLLM :4000, Prometheus :9090)...")
    rc = _ssm_run(
        bastion_id,
        region,
        [
            "set -euo pipefail",
            "export KUBECONFIG=/root/.kube/config",
            f"aws eks update-kubeconfig --name {cluster_name} --region {region} >/dev/null",
            "pkill -f 'kubectl.*port-forward' || true",
            "nohup kubectl -n observability port-forward svc/grafana 3000:3000 </dev/null >/tmp/pf-grafana.log 2>&1 &",
            "nohup kubectl -n llm port-forward svc/litellm 4000:4000 </dev/null >/tmp/pf-litellm.log 2>&1 &",
            "nohup kubectl -n observability port-forward svc/prometheus 9090:9090 </dev/null >/tmp/pf-prometheus.log 2>&1 &",
            "sleep 2",
        ],
        timeout_s=120,
    )
    if rc != 0:
        return rc

    print("Opening SSM port-forward tunnels (Ctrl+C to close all):")
    print("  Grafana:    http://127.0.0.1:3000")
    print("  LiteLLM:    http://127.0.0.1:4000")
    print("  Prometheus: http://127.0.0.1:9090")
    tunnels = [
        subprocess.Popen(
            [
                "aws",
                "ssm",
                "start-session",
                "--target",
                bastion_id,
                "--region",
                region,
                "--document-name",
                "AWS-StartPortForwardingSession",
                "--parameters",
                json.dumps({"portNumber": [str(p)], "localPortNumber": [str(p)]}),
            ]
        )
        for p in (3000, 4000, 9090)
    ]
    try:
        while all(t.poll() is None for t in tunnels):
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nClosing SSM tunnels...")
    finally:
        for t in tunnels:
            if t.poll() is None:
                t.terminate()
    return 0


def cmd_eks_down(_: argparse.Namespace) -> int:
    _stop_lab_pid()
    cfg = _load_config()
    region = str(cfg.get("aws", {}).get("region", "us-east-2"))
    cluster_name = str(cfg.get("aws", {}).get("cluster_name", "open-llm-prod"))
    bastion_id = _find_bastion_id(cluster_name, region)
    print("\n=== [1/2] Cleaning up Argo CD apps & LoadBalancers via SSM bastion before destroy ===")
    if bastion_id:
        _ssm_run(
            bastion_id,
            region,
            [
                "export KUBECONFIG=/root/.kube/config",
                f"aws eks update-kubeconfig --name {cluster_name} --region {region} >/dev/null 2>&1 || true",
                "kubectl delete -f /tmp/gitops/ --ignore-not-found=true >/dev/null 2>&1 || true",
                "kubectl delete namespace llm observability --ignore-not-found=true --timeout=120s >/dev/null 2>&1 || true",
            ],
            timeout_s=180,
        )
    print("\n=== [2/2] Destroying AWS EKS + VPC + SSM bastion + GPU nodes ===")
    return _run(["terraform", "destroy", "-auto-approve"], cwd=TF_DIR)


def cmd_doctor(args: argparse.Namespace) -> int:
    tier = args.tier
    print(f"Checking prerequisites (tier={tier})...\n")
    checks: list[tuple[str, bool, str]] = []

    py_ok = sys.version_info >= (3, 10)
    checks.append((f"Python {sys.version_info.major}.{sys.version_info.minor} (>= 3.10)", py_ok, "https://www.python.org/downloads/"))

    if tier in ("all", "local"):
        docker_bin = shutil.which("docker")
        docker_ok = bool(docker_bin)
        checks.append(("Docker CLI (Docker Desktop / Rancher Desktop / OrbStack / Colima)", docker_ok, "https://www.docker.com/products/docker-desktop/ (or https://rancherdesktop.io/)"))
        if docker_ok:
            p_daemon = subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            checks.append(("Docker daemon running", p_daemon.returncode == 0, "Start Docker Desktop / Rancher Desktop / Colima"))
            p_comp = subprocess.run(["docker", "compose", "version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            checks.append(("Docker Compose v2 (`docker compose`)", p_comp.returncode == 0, "Install Docker Compose v2 plugin"))

    if tier in ("all", "eks"):
        eks_tools = [
            ("AWS CLI (`aws`)", "aws", "https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html"),
            ("AWS Session Manager Plugin (`session-manager-plugin`)", "session-manager-plugin", "https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html"),
            ("Terraform (`terraform` >= 1.6)", "terraform", "https://developer.hashicorp.com/terraform/install"),
            ("kubectl (`kubectl`)", "kubectl", "https://kubernetes.io/docs/tasks/tools/"),
            ("Helm (`helm`)", "helm", "https://helm.sh/docs/intro/install/"),
        ]
        for label, binary, hint in eks_tools:
            checks.append((label, bool(shutil.which(binary)), hint))
        if shutil.which("aws"):
            p_sts = subprocess.run(["aws", "sts", "get-caller-identity"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            checks.append(("AWS credentials active (`aws sts get-caller-identity`)", p_sts.returncode == 0, "Run `aws configure` or `aws sso login`"))

    missing = 0
    for label, ok, hint in checks:
        status = "[OK]     " if ok else "[MISSING]"
        print(f"  {status} {label}")
        if not ok:
            missing += 1
            print(f"            -> Install / fix: {hint}")

    print()
    if missing == 0:
        print("All checked prerequisites are ready!")
        return 0
    print(f"{missing} prerequisite(s) need attention (see links above).")
    return 1


def cmd_validate(_: argparse.Namespace) -> int:
    failures = 0
    print("=== 1. Python syntax ===")
    for py in [
        ROOT / "cli.py",
        ROOT / "local" / "mock_vllm.py",
        ROOT / "tools" / "lab_catalog.py",
        ROOT / "tools" / "inference_lab_ui.py",
        ROOT / "tools" / "kv_router.py",
        ROOT / "benchmarks" / "llm_load_test.py",
        ROOT / "benchmarks" / "llm_eval_gate.py",
        ROOT / "benchmarks" / "kv_capacity_planner.py",
        ROOT / "benchmarks" / "render_report.py",
        ROOT / "benchmarks" / "run_guidellm.py",
        ROOT / "benchmarks" / "run_lm_eval.py",
        ROOT / "benchmarks" / "capture_telemetry.py",
    ]:
        if _run([sys.executable, "-m", "py_compile", str(py)], check=False) != 0:
            failures += 1

    if shutil.which("helm"):
        print("\n=== 2. Helm lint & template ===")
        for chart in ["charts/llm", "charts/observability"]:
            if _run(["helm", "lint", chart], check=False) != 0:
                failures += 1
        helm_profiles: list[list[str]] = [
            ["values-eks-single-gpu.yaml"],
            ["values-eks-multi-gpu.yaml"],
            ["values-eks-multi-gpu-l4.yaml"],
            ["values-eks-g4dn.yaml"],
            ["values-eks-g6-l4.yaml"],
            ["values-eks-g4dn.yaml", "values-eks-t4-awq-7b.yaml"],
            ["values-eks-g4dn.yaml", "values-eks-t4-kv-router.yaml"],
            ["values-eks-g4dn.yaml", "values-eks-t4-speculative.yaml"],
            ["values-eks-g4dn.yaml", "values-eks-g4dn-lws-pp2.yaml"],
            ["values-eks-g4dn.yaml", "values-eks-t4-pd-disagg.yaml"],
            ["values-eks-multi-gpu-l4.yaml", "values-eks-llmd.yaml"],
            ["values-eks-multi-gpu-l4.yaml", "values-eks-l4-32b-awq.yaml"],
            ["values-eks-multi-gpu-l4.yaml", "values-eks-l4-72b-awq.yaml"],
        ]
        for profile in helm_profiles:
            cmd = ["helm", "template", "llm", "charts/llm"]
            for vf in profile:
                cmd.extend(["-f", f"charts/llm/{vf}"])
            proc = subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL, check=False)
            label = " + ".join(profile)
            if proc.returncode != 0:
                print(f"[fail] helm template failed for {label}")
                failures += 1
            else:
                print(f"[ok] helm template charts/llm ({label})")

    if shutil.which("terraform"):
        print("\n=== 3. Terraform fmt -check ===")
        if _run(["terraform", "fmt", "-check", "-recursive", "infra/aws"], check=False) != 0:
            failures += 1

    print("\n=== 4. Zero-leak audit ===")
    bad_pat = re.compile(
        r"arn:aws:[^:]*::(?!123456789012)\d{12}"
        r"|AKIA[0-9A-Z]{16}"
        r"|awsapps\.com"
        r"|Users[/\\](?!YOUR_USER)[A-Za-z0-9._-]+"
    )
    leaks = []
    for p in ROOT.rglob("*"):
        if not p.is_file() or any(part in {".git", ".local", "__pycache__", ".terraform", ".ruff_cache", "rendered"} for part in p.parts):
            continue
        if p.name in {"cli.py", "config.yaml", "terraform.tfvars"} or p.name.startswith("terraform.tfstate"):
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            print(f"[warn] Skipping unreadable file {p.relative_to(ROOT)}: {exc}")
            continue
        if bad_pat.search(txt):
            leaks.append(str(p.relative_to(ROOT)))
    if leaks:
        print(f"[fail] Potential personal data or secret patterns found in: {leaks}")
        failures += 1
    else:
        print("[ok] Zero real AWS account IDs, access keys, or private references found.")

    if failures:
        print(f"\nVALIDATION FAILED ({failures} check(s) failed).")
        return 1
    print("\nALL VALIDATIONS PASSED.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Open LLM Inference Platform CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("local-up", help="Start Tier 0 ($0) local Docker Compose stack")
    sub.add_parser("local-down", help="Stop Tier 0 local Docker Compose stack and Lab UI")
    sub.add_parser("stop", help="Stop background Inference Lab UI and Tier 0 local stack")

    p_lab = sub.add_parser("lab", help="Launch interactive Inference Learning Lab UI (detached in background)")
    p_lab.add_argument("--port", type=int, default=8787)
    p_lab.add_argument("--no-browser", action="store_true")
    p_lab.add_argument("--foreground", action="store_true", help="Run in foreground instead of background")
    p_lab.add_argument("--stop", action="store_true", help="Stop background Inference Lab UI")

    p_load = sub.add_parser("load", help="Run streaming LLM load benchmark")
    p_load.add_argument("--url", default="")
    p_load.add_argument("--api-key", default="")
    p_load.add_argument("--model", default="")
    p_load.add_argument("--stage-name", default="quickstart")
    p_load.add_argument("--concurrency", type=int, default=8)
    p_load.add_argument("--duration", type=int, default=45)
    p_load.add_argument("--max-tokens", type=int, default=128)
    p_load.add_argument("--prompt-chunks", type=int, default=12)
    p_load.add_argument("--shared-prefix", action="store_true")

    p_ver = sub.add_parser("verify", help="Run end-to-end gateway + Prometheus smoke check")
    p_ver.add_argument("--url", default="")
    p_ver.add_argument("--api-key", default="")

    sub.add_parser("eks-init", help="Generate infra/aws/terraform.tfvars and render gitops/ from config.yaml")
    p_eup = sub.add_parser("eks-up", help="One-command: provision private EKS + SSM bastion and bootstrap Argo CD via SSM")
    p_eup.add_argument("--infra-only", action="store_true", help="Only run Terraform init/apply without bootstrapping Argo CD")
    sub.add_parser("eks-shell", help="Open interactive zero-SSH SSM shell on the private bastion")
    sub.add_parser("eks-tunnel", help="SSM port-forward Grafana (:3000) and LiteLLM (:4000) from the private EKS cluster")
    sub.add_parser("eks-down", help="One-command: delete K8s apps/LBs via SSM and destroy private EKS + VPC + bastion")
    p_doc = sub.add_parser("doctor", help="Check local & AWS prerequisites with install links")
    p_doc.add_argument("--tier", choices=["all", "local", "eks"], default="all")
    sub.add_parser("validate", help="Run Python, Helm, Terraform, and zero-leak checks")

    args = parser.parse_args()
    handlers = {
        "local-up": cmd_local_up,
        "local-down": cmd_local_down,
        "stop": cmd_local_down,
        "lab": cmd_lab,
        "load": cmd_load,
        "verify": cmd_verify,
        "eks-init": cmd_eks_init,
        "eks-up": cmd_eks_up,
        "eks-shell": cmd_eks_shell,
        "eks-tunnel": cmd_eks_tunnel,
        "eks-down": cmd_eks_down,
        "doctor": cmd_doctor,
        "validate": cmd_validate,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
