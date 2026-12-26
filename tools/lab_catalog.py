#!/usr/bin/env python3
"""Full 33-scenario LLM Inference Field Guide catalog & metric deep-dive playbooks.

Every config reference points to an actual file in this repository so the Lab UI can
render inline code snippets (/api/snippet), VS Code links, and GitHub blob links.
"""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path
from typing import Any

GH_REPO = "https://github.com/sarworld1-code/open-llm-inference-platform/blob/main"
AWS_REGION = "us-east-2"
CLUSTER_NAME = "open-llm-prod"


def loki_url(grafana_url: str, expr: str) -> str:
    panes = {"a": {"datasource": "loki", "queries": [{"expr": expr}]}}
    return f"{grafana_url}/explore?schemaVersion=1&panes=" + urllib.parse.quote(json.dumps(panes))


def tempo_url(grafana_url: str, traceql: str = '{ resource.service.name = "litellm" }') -> str:
    panes = {"a": {"datasource": "tempo", "queries": [{"queryType": "traceql", "query": traceql, "limit": 20}]}}
    return f"{grafana_url}/explore?schemaVersion=1&panes=" + urllib.parse.quote(json.dumps(panes))


def prom_url(prom_base: str, expr: str) -> str:
    return f"{prom_base}/graph?g0.expr=" + urllib.parse.quote(expr) + "&g0.tab=0"


def cfg(repo_root: Path, rel_path: str, start: int, end: int, note: str) -> dict[str, Any]:
    abs_path = (repo_root / rel_path).resolve()
    return {
        "path": rel_path,
        "start": start,
        "end": end,
        "note": note,
        "absPath": str(abs_path),
        "vscodeUrl": "vscode://file/" + abs_path.as_posix() + f":{start}",
        "githubUrl": f"{GH_REPO}/{rel_path}#L{start}-L{end}",
    }


METRIC_DETAILS: dict[str, dict[str, str]] = {
    "ttft_itl": {
        "metric": "vllm:time_to_first_token_seconds_bucket & vllm:time_per_output_token_seconds_bucket",
        "query": "histogram_quantile(0.95, sum by (le) (rate(vllm:time_to_first_token_seconds_bucket[2m])))",
        "measures": "TTFT = time until user sees token #1 (Queue Wait + Prefill). ITL/TPOT = gap between consecutive output tokens during Decode.",
        "utility": "Primary user-facing SLAs for interactive chat & voice AI (target TTFT <500ms, ITL <50ms = ~20+ tok/s reading speed).",
        "action": "High TTFT -> check Waiting Queue, enable Prefix Caching, or add GPU replicas. High ITL -> check Preemptions, enable Chunked Prefill, or lower max_num_batched_tokens.",
    },
    "throughput": {
        "metric": "rate(vllm:prompt_tokens_total[1m]) vs rate(vllm:generation_tokens_total[1m])",
        "query": "sum(rate(vllm:generation_tokens_total[1m]))  # and sum(rate(vllm:prompt_tokens_total[1m]))",
        "measures": "Prompt tok/s = input prompt tokens digested/sec (building KV cache). Generation tok/s = output tokens generated/sec back to users.",
        "utility": "Reveals workload regime (Prompt >> Gen = RAG/compute-bound; Gen >> Prompt = chat/bandwidth-bound) and directly drives $/1M token unit economics.",
        "action": "Low Gen tok/s at low concurrency -> normal (increase batching or use quantization/speculative decoding). Falling Gen tok/s under heavy load -> check KV cache saturation or prefill storms.",
    },
    "kv_preemption": {
        "metric": "vllm:gpu_cache_usage_perc, vllm:num_preemptions_total, vllm:num_requests_waiting",
        "query": "max(vllm:gpu_cache_usage_perc)  # alerts > 0.90; KEDA triggers > 0.80",
        "measures": "KV Cache % = fullness of PagedAttention KV block pool (KEDA trigger >80%). Preemptions = active requests evicted/recomputed when KV hits 100%.",
        "utility": "Leading indicator of GPU memory saturation BEFORE latency collapses; drives proactive KEDA scale-out.",
        "action": "KV >85% sustained -> scale GPU replicas, enable Prefix Caching, lower max_model_len/max_num_seqs, or use FP8/INT4 quantization to free VRAM for KV blocks.",
    },
    "prefix_cache": {
        "metric": "vllm:gpu_prefix_cache_hit_rate",
        "query": "vllm:gpu_prefix_cache_hit_rate",
        "measures": "Fraction of incoming prompt tokens whose KV cache blocks were already computed in VRAM and reused without running Prefill math.",
        "utility": "Huge TTFT & GPU cost saver for multi-turn chat, RAG over shared docs, and long system prompts (cuts Prefill compute 5-10x).",
        "action": "If hit rate stays ~0% despite repeated system prompts -> check if unique IDs/timestamps appear at the START of prompts, or at 4+ GPUs add an L7 KV-cache-aware router (llm-d).",
    },
    "e2e_stages": {
        "metric": "vllm:e2e / request_queue_time / request_prefill_time / request_decode_time",
        "query": "histogram_quantile(0.95, sum by (le) (rate(vllm:request_prefill_time_seconds_bucket[2m])))",
        "measures": "Decomposes every request's total duration into its 3 physical parts: Queue Wait + Prefill + Decode.",
        "utility": "Eliminates guesswork during latency incidents — shows in 2 seconds whether slowness is queueing, long prompts, or long generated outputs.",
        "action": "High Queue -> add GPUs or shed at LiteLLM. High Prefill -> prefix caching / chunked prefill / prefill disaggregation. High Decode -> lower max_tokens, quantize, or use faster HBM GPU.",
    },
    "sm_membw": {
        "metric": "DCGM_FI_DEV_GPU_UTIL (SM Compute) vs DCGM_FI_DEV_MEM_COPY_UTIL (Memory Bandwidth)",
        "query": "DCGM_FI_DEV_GPU_UTIL  # compare with DCGM_FI_DEV_MEM_COPY_UTIL",
        "measures": "SM = % of time GPU compute cores run math kernels. Mem BW = % of time VRAM bus (320 GB/s on T4) hauls weights & KV cache.",
        "utility": "Tells you whether you are Compute-bound (Prefill/big batches) or Memory-Bandwidth-bound (Decode streaming) so you pick the right hardware & optimization.",
        "action": "Pair with GPU Power (70W T4): High SM + ~70W = truly compute-saturated (add GPUs/FP8). High Mem BW + ~45-55W = bandwidth-bound (batch more users, quantize weights, or upgrade to higher-HBM GPU).",
    },
    "vram_power": {
        "metric": "DCGM_FI_DEV_FB_USED / FREE, DCGM_FI_DEV_POWER_USAGE, DCGM_FI_DEV_GPU_TEMP",
        "query": "DCGM_FI_DEV_POWER_USAGE  # and DCGM_FI_DEV_FB_USED, DCGM_FI_DEV_GPU_TEMP",
        "measures": "Physical VRAM allocated (~85% pre-reserved by vLLM upfront), real electrical draw (T4 TDP = 70W), and silicon temperature.",
        "utility": "Power draw is the truest indicator of real Tensor Core utilization; VRAM + Temp + Power catch silent thermal throttling or NVIDIA Xid hardware faults.",
        "action": "Flat ~85% VRAM at idle is normal (vLLM reserves KV pool upfront). Power stuck at 0W or Temp >82C -> inspect Loki for CUDA/Xid errors and cordon/drain/replace the GPU node.",
    },
    "redis_hpa": {
        "metric": "redis_up, redis_keyspace_hits/misses, redis_memory_used_bytes, container_cpu_usage",
        "query": 'rate(redis_keyspace_hits_total{job="litellm-redis"}[1m])',
        "measures": "Health & load of the shared Redis 8.6 store enforcing global maxParallelRequests=24 / rpm=600 across all 2-6 LiteLLM replicas, plus LiteLLM CPU driving HPA.",
        "utility": "Prevents single-pod rate-limit drift and protects finite GPUs from traffic storms via fast HTTP 429 shedding.",
        "action": "If Redis evicts keys -> increase maxmemory. If 429s fire while GPUs are idle -> raise maxParallelRequests in values-eks-single-gpu.yaml. If LiteLLM hits 6/6 pods -> raise HPA maxReplicas.",
    },
    "loki": {
        "metric": "Promtail 3.6 DaemonSet (/var/log/pods) -> Loki 3.7 (LogQL)",
        "query": '{namespace="llm"}',
        "measures": "Structured & raw stdout/stderr logs from every container across CPU + GPU nodes, indexed by K8s labels.",
        "utility": "Ground-truth root cause when a metric spikes: exact HTTP 400/429 reasons, vLLM KV preemptions, CUDA/Xid stack traces, and KEDA/CA scaling decisions.",
        "action": "Filter narrowly by {namespace, app} first, then pipe |= or |~ regex. Never log raw customer prompts here (keep ZDR in prod).",
    },
    "tempo": {
        "metric": "LiteLLM OpenTelemetry OTLP HTTP (/v1/traces) -> Grafana Tempo 2.10",
        "query": '{ resource.service.name = "litellm" }',
        "measures": "Per-request distributed trace waterfall (trace_id, service, duration, token metadata, status) with raw prompts redacted (turnOffMessageLogging=true).",
        "utility": "Pinpoints where a single slow or failed request spent time (gateway auth/429 vs vLLM inference) and links straight to pod logs in Loki.",
        "action": "Compare fast (<50ms) rejected 400/429 spans vs slow proxied vLLM spans; click 'Logs for this span' to jump into Loki.",
    },
    "prom_alerts": {
        "metric": "Prometheus rules.yml -> Alertmanager v0.35 (:9093)",
        "query": 'ALERTS{alertstate="firing"}',
        "measures": "Continuously evaluates SLO & health expressions every 15s with 'for:' debounce windows before routing firing alerts to Alertmanager.",
        "utility": "Automates on-call paging (VllmTargetDown, VllmKvCacheHigh, LitellmRedisDown, KedaDown, GpuXidError) without alert fatigue from brief blips.",
        "action": "Check Inactive -> Pending -> Firing state. Wire Alertmanager webhookUrl (Slack/PagerDuty) in charts/observability/values.yaml for live paging.",
    },
    "prom_targets": {
        "metric": "up{job=...} via kubernetes_sd_configs (role: pod, pod_ready=true)",
        "query": "min by (job) (up)",
        "measures": "Scrape health of every individual Ready pod IP across platform jobs (vllm, litellm, redis, exporters, loki, tempo, keda, argocd).",
        "utility": "Proves observability coverage has zero blind spots — every scaled vLLM & LiteLLM replica is scraped individually (never hidden behind ClusterIP VIP).",
        "action": "If a job shows DOWN -> inspect lastError on Status -> Targets (404 = wrong path, connection refused = port/probe, 401 = litellm-scrape-auth secret).",
    },
    "argocd": {
        "metric": "Argo CD Sync Waves (-2 -> -1 -> 0)",
        "query": "kubectl -n argocd get applications -o wide",
        "measures": "Live drift detection between Git desired state and the private EKS 1.37 cluster.",
        "utility": "Guarantees zero manual drift, declarative self-healing, and safe autoscaling via ignoreDifferences on /spec/replicas.",
        "action": "If Unknown -> verify repo visibility or ARGOCD_REPO_TOKEN secret. If OutOfSync -> inspect App Diff. If Degraded -> describe unhealthy child resources.",
    },
    "kubectl_pods": {
        "metric": "Kubernetes API: Pods, HPA (metrics-server 3.14), KEDA 2.21 ScaledObject, NetworkPolicies",
        "query": "kubectl -n llm get pods,hpa,scaledobject -o wide",
        "measures": "Real-time pod placement, container readiness, HPA CPU utilization, and KEDA external metric targets (queue/4 and KV/800m).",
        "utility": "Authoritative live control-plane inspection when verifying scaling bounds, security policies, or startup/readiness probes.",
        "action": "Check READY, RESTARTS, NODE placement, and TARGETS columns; run kubectl describe on any Pending or CrashLoopBackOff pod.",
    },
    "kubectl_events": {
        "metric": "Kubernetes Namespace Events (Scheduler, KEDA, Cluster Autoscaler, kubelet)",
        "query": "kubectl -n llm get events --sort-by=.lastTimestamp | tail -n 25",
        "measures": "Exact chronological timeline of scaling & scheduling: FailedScheduling -> TriggeredScaleUp -> Scheduled -> Pulling -> Started -> Ready.",
        "utility": "Pinpoints exact cold-start bottlenecks (EC2 boot vs image pull vs weight load) and why a Pending pod did or did not trigger a new node.",
        "action": "If stuck Pending: look for NotTriggerScaleUp (hit max ASG size), untolerated taint, or InsufficientInstanceCapacity in AWS.",
    },
    "aws_asg": {
        "metric": "AWS EC2 Auto Scaling Groups (eks-gpu / eks-cpu) & EC2 Instances",
        "query": "aws autoscaling describe-auto-scaling-groups --region us-east-2 --query \"AutoScalingGroups[?contains(AutoScalingGroupName,'eks-gpu')].[AutoScalingGroupName,DesiredCapacity,MinSize,MaxSize]\" --output table",
        "measures": "Underlying AWS EC2 Desired/Min/Max capacity backing the EKS managed node groups.",
        "utility": "Ground-truth cloud billing & hardware view — confirms GPU instances launch on surge and terminate cleanly after cooldown.",
        "action": "Check Activity History for scale-out/scale-in events or AWS InsufficientInstanceCapacity. Verify gpu_max_size matches budget.",
    },
    "aws_cw": {
        "metric": "CloudWatch External Alarms & EKS Control-Plane Logs",
        "query": "aws logs describe-log-groups --region us-east-2 --log-group-name-prefix /aws/eks/open-llm-prod",
        "measures": "Out-of-band AWS-native telemetry outside the EKS cluster (api, audit, authenticator logs retained 30 days).",
        "utility": "Dead-man's switch: still captures control-plane audit trails even if in-cluster Prometheus/Grafana goes down.",
        "action": "Attach an SNS topic + CloudWatch alarm on queue depth in always-on prod so external alarms page during full cluster outages.",
    },
    "aws_sm": {
        "metric": "AWS Secrets Manager -> External Secrets Operator (ESO)",
        "query": "kubectl -n llm get secret llm-gateway-keys && kubectl -n observability get secret litellm-scrape-auth",
        "measures": "Zero plaintext secrets in Git — injected by GitHub Actions OIDC / cli.py (or synced every 1m via ESO when useExternalSecret: true).",
        "utility": "Clean separation between public chart manifests and private runtime credentials with rotatable keys.",
        "action": "For shared clusters, enable litellmScrapeAuth.useExternalSecret=true with AWS Secrets Manager + IAM Pod Identity.",
    },
    "bastion_log": {
        "metric": "Client-side SSE benchmark summary (Live Load Log tab)",
        "query": "python cli.py verify",
        "measures": "End-to-end client-observed TTFT, ITL, E2E, HTTP 200/429/400 counts, aggregate tok/s, and $/1M output tokens.",
        "utility": "Validates true user experience including network + gateway + streaming overhead (catches issues server-only metrics miss).",
        "action": "Compare 429s (gateway shedding), 400s (input validation), and $/1M@30% util across experiments in the Live Load Log tab.",
    },
    "model_opt": {
        "metric": "vLLM Engine Optimization (Quantization / Speculative / Multi-LoRA / Guided Decoding)",
        "query": "vllm:spec_decode_draft_acceptance_rate  # or vllm:lora_requests_info",
        "measures": "Model-level levers that change bytes/token, tokens/forward-pass, multi-tenant density, or output grammar constraints.",
        "utility": "Delivers 2x-50x cost/latency wins without buying bigger GPUs — always A/B benchmark ITL, TTFT, and accuracy before promoting.",
        "action": "Switch Helm values profile (e.g. values-eks-t4-awq-7b.yaml or values-eks-t4-speculative.yaml), push to main for Argo sync, and re-run.",
    },
    "frontier": {
        "metric": "Multi-GPU & Distributed Serving (MoE/EP, TP/PP, LWS, EFA RDMA, llm-d, Disaggregation, MIG)",
        "query": "DCGM_FI_DEV_GPU_UTIL  # compare across all GPU devices/nodes for stragglers",
        "measures": "Inter-GPU & inter-node topologies required once models exceed 1 GPU (>16-80 GB) or fleets exceed ~4 replicas.",
        "utility": "Prevents catastrophic scaling mistakes (like running TP over Ethernet, blind round-robin killing prefix cache, or prefill stalling decode).",
        "action": "Keep TP inside NVLink, span PP/EP across EFA/InfiniBand with LeaderWorkerSet + Kueue, and add llm-d + LMCache/Disaggregation at scale.",
    },
}


def resolve_detail(row: dict[str, Any]) -> dict[str, str]:
    ref = row.get("ref")
    if ref and ref in METRIC_DETAILS:
        return METRIC_DETAILS[ref]
    hay = f"{row.get('tool', '')} {row.get('where', '')} {row.get('copy', '')}".lower()
    if "loki" in hay:
        return METRIC_DETAILS["loki"]
    if "tempo" in hay:
        return METRIC_DETAILS["tempo"]
    if "argo" in hay:
        return METRIC_DETAILS["argocd"]
    if "cloudwatch" in hay:
        return METRIC_DETAILS["aws_cw"]
    if "secrets manager" in hay or "secret" in hay:
        return METRIC_DETAILS["aws_sm"]
    if "auto scaling" in hay or "asg" in hay or "ec2" in hay or "aws console" in hay:
        return METRIC_DETAILS["aws_asg"]
    if "load log" in hay or "verify" in hay:
        return METRIC_DETAILS["bastion_log"]
    if "alerts" in hay:
        return METRIC_DETAILS["prom_alerts"]
    if "targets" in hay:
        return METRIC_DETAILS["prom_targets"]
    if "events" in hay or "cordon" in hay or "drain" in hay:
        return METRIC_DETAILS["kubectl_events"]
    if "kubectl" in hay or "eks" in hay:
        return METRIC_DETAILS["kubectl_pods"]
    if "redis" in hay:
        return METRIC_DETAILS["redis_hpa"]
    if "sm compute" in hay or "mem bw" in hay or "silicon" in hay:
        return METRIC_DETAILS["sm_membw"]
    if "power" in hay or "vram" in hay or "temp" in hay:
        return METRIC_DETAILS["vram_power"]
    if "prefix" in hay:
        return METRIC_DETAILS["prefix_cache"]
    if "preempt" in hay or "kv cache" in hay:
        return METRIC_DETAILS["kv_preemption"]
    if "stage breakdown" in hay or "finish reason" in hay:
        return METRIC_DETAILS["e2e_stages"]
    if "throughput" in hay or "generation_tokens" in hay:
        return METRIC_DETAILS["throughput"]
    if "ttft" in hay or "itl" in hay:
        return METRIC_DETAILS["ttft_itl"]
    if "spec_decode" in hay or "lora" in hay or "json_schema" in hay or "guided" in hay:
        return METRIC_DETAILS["model_opt"]
    return METRIC_DETAILS["frontier"]


def build_scenarios(repo_root: Path, grafana_url: str, prom_base: str) -> list[dict[str, Any]]:
    gv = f"{grafana_url}/d/llm-vllm-inference"
    gi = f"{grafana_url}/d/k8s-gpu-cpu-obs"
    gt = tempo_url(grafana_url)
    aws_ec2 = f"https://{AWS_REGION}.console.aws.amazon.com/ec2/home?region={AWS_REGION}#Instances:"
    aws_asg = f"https://{AWS_REGION}.console.aws.amazon.com/ec2/home?region={AWS_REGION}#AutoScalingGroups:"
    aws_cw = f"https://{AWS_REGION}.console.aws.amazon.com/cloudwatch/home?region={AWS_REGION}#logsV2:log-groups"

    def c(rel_path: str, start: int, end: int, note: str) -> dict[str, Any]:
        return cfg(repo_root, rel_path, start, end, note)

    return [
        # === 1. Core GPU Physics ===
        {
            "id": "prefill-decode",
            "group": "Core GPU Physics",
            "availability": "live",
            "theme": "blue",
            "badge": "Baseline",
            "name": "1. Prefill vs Decode (TTFT vs ITL)",
            "real_life": "Low-traffic interactive chat (2 users, ~60-tok questions, 128-tok streamed answers).",
            "goal": "Isolate compute-bound Prefill (TTFT) from memory-bandwidth-bound Decode (ITL) with zero queueing.",
            "expect": "TTFT ~50-100ms, ITL ~18-35ms (~50 tok/s/user), Waiting Queue = 0, no scaling.",
            "observe": [
                "TTFT stays fast (~60-90ms) because short prompt Prefill finishes in 1 pass.",
                "ITL stays ~18-35ms — physically limited by T4 320 GB/s GDDR6 reading ~3 GB FP16 weights per token.",
                "GPU Mem BW Util rises faster than SM Compute Util (classic decode-bound signature).",
                "Tempo records end-to-end spans from LiteLLM with customer prompt text redacted (ZDR).",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 4, 27, "Model (Qwen2.5-1.5B), FP16 dtype (--dtype half for T4), maxModelLen=4096"),
                c("charts/llm/templates/vllm-deployment.yaml", 81, 120, "Exact vLLM CLI flags passed to vllm/vllm-openai:v0.35.0"),
                c("charts/observability/dashboards/llm-vllm-dashboard.json", 173, 231, "Grafana TTFT & ITL PromQL histogram_quantile definitions"),
            ],
            "params": {"mode": "custom", "stageName": "c01-prefill-decode", "concurrency": 2, "duration": 60, "longPromptProb": 0.0, "promptChunks": 10, "maxTokens": 128, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> TTFT p50/p95 & ITL p50/p95", "watch": "Compare p50 vs p95 under zero queue.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "ttft_itl"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> SM Compute vs Mem BW Util", "watch": "Mem BW % > SM % during streaming decode.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "sm_membw"},
                {"tool": "Grafana Traces (Tempo)", "where": "Explore -> Tempo -> Search", "watch": "Open a Trace ID -> verify latency & redacted prompt.", "url": gt, "urlLabel": "Tempo", "ref": "tempo"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="litellm"}', "watch": "Clean 200 OK completions.", "url": loki_url(grafana_url, '{namespace="llm", app="litellm"}'), "urlLabel": "Loki", "ref": "loki"},
            ],
        },
        {
            "id": "continuous-batching",
            "group": "Core GPU Physics",
            "availability": "live",
            "theme": "violet",
            "badge": "Economics",
            "name": "2. Continuous Batching & Cost/1M",
            "real_life": "Busy SaaS chatbot (20 active users streaming answers that finish at different lengths).",
            "goal": "See iteration-level batching amortize 1 GPU weight read across 20 tokens, multiplying tok/s ~10x and cutting $/1M ~3x.",
            "expect": "Decode jumps to ~1,000+ tok/s, T4 power climbs near 70W cap, ITL rises modestly (~25-45ms), $/1M drops sharply.",
            "observe": [
                "Running batch climbs to ~20 while Waiting Queue stays near 0.",
                "Aggregate Decode tok/s jumps ~10x vs Scenario 1 with only a modest ITL increase.",
                "GPU Power approaches T4's 70W limit and Redis hits/s rises tracking 20 active gateway requests.",
                "Live Load Log shows $/1M@100% drop dramatically from c=2 down to c=20.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 20, 27, "maxNumSeqs=64 caps simultaneous active sequences in vLLM scheduler"),
                c("charts/llm/values-eks-single-gpu.yaml", 78, 86, "LiteLLM maxParallelRequests=24 sized directly from T4 batching knee"),
                c("benchmarks/llm_load_test.py", 225, 250, "Exact throughput & $/1M output token formula"),
            ],
            "params": {"mode": "custom", "stageName": "c02-continuous-batching", "concurrency": 20, "duration": 90, "longPromptProb": 0.0, "promptChunks": 10, "maxTokens": 200, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Token Throughput & Scheduler Queue", "watch": "Running ~20, Decode ~1,000+ tok/s.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "throughput"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> Power Draw (70W T4) & Redis", "watch": "Power ~65-70W; Redis hits/s climbing.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "vram_power"},
                {"tool": "Prometheus", "where": "Graph -> generation_tokens_total rate", "copy": "sum(rate(vllm:generation_tokens_total[1m]))", "watch": "Live aggregate decode throughput.", "url": prom_url(prom_base, "sum(rate(vllm:generation_tokens_total[1m]))"), "urlLabel": "PromQL", "ref": "throughput"},
                {"tool": "Live Load Log", "where": "Switch to Live Load Log tab after run finishes", "watch": "Compare $/1M@100% vs Scenario 1.", "ref": "bastion_log"},
            ],
        },
        {
            "id": "paged-kv-preemption",
            "group": "Core GPU Physics",
            "availability": "live",
            "theme": "amber",
            "badge": "KV Pool",
            "name": "3. PagedAttention, KV Pressure & Preemption",
            "real_life": "Heavy long-context coding/RAG burst (56 users, 80% ~2,400-tok prompts + 256-tok outputs).",
            "goal": "Fill PagedAttention KV cache blocks toward VRAM capacity to observe KV %, queueing, and preemption risk.",
            "expect": "KV Cache climbs >60-90%, Waiting Queue rises, KEDA KV trigger (>80%) fires; at ~100% KV, preemptions spike ITL.",
            "observe": [
                "GPU Framebuffer VRAM stays flat (~14 GB pre-allocated by gpuMemoryUtilization=0.85) while logical KV Cache % rises dynamically.",
                "When KV Cache crosses 80%, KEDA's proactive KV trigger starts scaling vLLM 1 -> 2 before preemptions occur.",
                "If KV Cache reaches ~100%, vllm:num_preemptions_total increments (active KV blocks evicted/recomputed) and ITL spikes.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 20, 27, "gpuMemoryUtilization=0.85 reserves 85% of T4 16GB VRAM for weights + PagedAttention KV blocks"),
                c("charts/llm/templates/keda-scaledobject.yaml", 19, 34, "Proactive KEDA KV trigger: sum(vllm:gpu_cache_usage_perc) > 0.80"),
                c("charts/observability/templates/prometheus-configmap.yaml", 250, 276, "VllmKvCacheHigh (>90%) and VllmPreemptionsActive alert rules"),
            ],
            "params": {"mode": "custom", "stageName": "c03-kv-pressure", "concurrency": 56, "duration": 120, "longPromptProb": 0.80, "promptChunks": 40, "maxTokens": 256, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> GPU KV Cache Used, Preemptions, Scheduler Queue", "watch": "Logical KV % vs physical VRAM.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "kv_preemption"},
                {"tool": "Prometheus Alerts", "where": "Prometheus -> Alerts", "watch": "VllmKvCacheHigh (>90%) & VllmPreemptionsActive.", "url": f"{prom_base}/alerts", "urlLabel": "Alerts", "ref": "prom_alerts"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="vllm"} |~ "(?i)preempt|kv|cache|running"', "watch": "vLLM preemption warnings if KV saturates.", "url": loki_url(grafana_url, '{namespace="llm", app="vllm"} |~ "(?i)preempt|kv|cache|running"'), "urlLabel": "Loki", "ref": "loki"},
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell", "copy": "kubectl -n llm get hpa keda-hpa-vllm -w", "watch": "Watch both KEDA metrics: queue (/4) and KV (/800m).", "ref": "kubectl_pods"},
            ],
        },
        {
            "id": "prefix-caching",
            "group": "Core GPU Physics",
            "availability": "live",
            "theme": "emerald",
            "badge": "KV Reuse",
            "name": "4. Automatic Prefix Caching (KV Reuse)",
            "real_life": "Support bot / RAG app where every request shares the same ~1,800-tok system prompt or policy doc.",
            "goal": "Prove PagedAttention prefix hash reuse (--enable-prefix-caching) skips ~95% of Prefill compute on repeat prefixes.",
            "expect": "vllm:gpu_prefix_cache_hit_rate jumps from 0% to 70-95% and TTFT stays ~100ms despite ~1,800-tok prompts.",
            "observe": [
                "GPU Prefix Cache Hit Rate climbs from 0% to 70-95% within 15-30 seconds.",
                "TTFT p95 stays super fast despite ~1,800-tok prompts because Request #1's KV blocks are reused by Requests #2..N.",
                "A/B Proof: Uncheck 'Shared Prefix' below and re-run — watch Hit Rate collapse to 0% and TTFT jump 5-10x.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 21, 27, "enablePrefixCaching: true turns on Automatic Prefix Caching in vLLM"),
                c("benchmarks/llm_load_test.py", 76, 98, "How --shared-prefix puts unique [req-id] at the END instead of the START"),
            ],
            "params": {"mode": "custom", "stageName": "c04-prefix-caching", "concurrency": 12, "duration": 90, "longPromptProb": 1.0, "promptChunks": 30, "maxTokens": 96, "sharedPrefix": True},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Prefix Cache Hit Rate + TTFT p95", "watch": "Hit rate jumps 70-95% while TTFT stays low.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "prefix_cache"},
                {"tool": "Prometheus", "where": "Graph -> vllm:gpu_prefix_cache_hit_rate", "copy": "vllm:gpu_prefix_cache_hit_rate", "watch": "Live prefix block hash hit ratio.", "url": prom_url(prom_base, "vllm:gpu_prefix_cache_hit_rate"), "urlLabel": "PromQL", "ref": "prefix_cache"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="vllm"}', "watch": "vLLM engine stats print live GPU prefix cache hit rate.", "url": loki_url(grafana_url, '{namespace="llm", app="vllm"}'), "urlLabel": "Loki", "ref": "loki"},
            ],
        },
        {
            "id": "chunked-prefill",
            "group": "Core GPU Physics",
            "availability": "live",
            "theme": "blue",
            "badge": "Anti-Stall",
            "name": "5. Chunked Prefill (Anti-Stall)",
            "real_life": "Mixed production traffic: short interactive chats colliding with sudden ~2,000-tok document pastes (c=48).",
            "goal": "See how --enable-chunked-prefill + --max-num-batched-tokens 1024 prevents huge prefills from freezing active decodes.",
            "expect": "GPU SM hits 95-100%, Prompt tok/s surges, ITL p95 stays bounded (~160-190ms) instead of 300ms+ stalls.",
            "observe": [
                "GPU SM Compute Util pins near 95-100% (compute-bound prefill chunks).",
                "E2E Stage Breakdown shows Queue + Prefill absorbing the spike while Decode ITL stays bounded.",
                "Prompt tok/s spikes into thousands of tokens/sec.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 21, 25, "enableChunkedPrefill: true & maxNumBatchedTokens: 1024 (proved 318ms -> 185ms ITL improvement)"),
                c("charts/llm/templates/vllm-deployment.yaml", 103, 118, "CLI flags --enable-chunked-prefill and --max-num-batched-tokens"),
            ],
            "params": {"mode": "custom", "stageName": "c05-chunked-prefill", "concurrency": 48, "duration": 120, "longPromptProb": 0.50, "promptChunks": 30, "maxTokens": 160, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> E2E Stage Breakdown & ITL p95", "watch": "Queue + Prefill rise while ITL stays bounded.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "e2e_stages"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> GPU SM Compute Util", "watch": "SM Compute pins 95-100%.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "sm_membw"},
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell", "copy": "kubectl -n llm get deploy vllm -o jsonpath='{.spec.template.spec.containers[0].args}'", "watch": "Verify active chunked prefill flags.", "ref": "kubectl_pods"},
            ],
        },
        {
            "id": "flashattention-cudagraphs",
            "group": "Core GPU Physics",
            "availability": "live",
            "theme": "cyan",
            "badge": "Warmup",
            "name": "6. FlashAttention & CUDA Graphs (Startup & Decode Speed)",
            "real_life": "Pod startup warmup (compiling CUDA Graphs) + low-overhead decode execution (c=4, 160 out).",
            "goal": "Understand why vLLM spends ~40-60s after loading weights capturing CUDA Graphs (eliminating Python launch latency during decode) and how FlashAttention keeps attention memory O(N).",
            "expect": "Startup logs show CUDA Graph capture reserving ~0.5-1 GB VRAM; once ready, low-concurrency ITL is smooth with minimal CPU usage.",
            "observe": [
                "In vLLM startup logs (Loki), inspect CUDA Graph capture time and attention backend (XFormers/FlashAttention on T4 sm_75 vs L4 sm_89).",
                "During c=4 load, vLLM pod CPU stays tiny because replaying pre-captured CUDA Graphs skips Python dispatch per token.",
                "StartupProbe gives vLLM plenty of headroom so weight download + CUDA Graph capture never trigger false restart loops.",
            ],
            "configs": [
                c("charts/llm/values.yaml", 84, 100, "startupProbe, readinessProbe, livenessProbe tuning"),
                c("charts/llm/values-eks-single-gpu.yaml", 17, 27, "dtype: half (FP16 — T4 sm_75 lacks BF16 FlashAttention-2, uses FP16 kernels)"),
            ],
            "params": {"mode": "custom", "stageName": "c06-cudagraph-decode", "concurrency": 4, "duration": 60, "longPromptProb": 0.20, "promptChunks": 15, "maxTokens": 160, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki (set time to Last 3h to see vLLM boot)", "copy": '{namespace="llm", app="vllm"} |~ "(?i)graph|flash|xformers|memory|kv cache|started"', "watch": "Exact CUDA Graph capture time, weight GB, and KV block count at startup.", "url": loki_url(grafana_url, '{namespace="llm", app="vllm"} |~ "(?i)graph|flash|xformers|memory|kv cache|started"'), "urlLabel": "Loki Boot Logs", "ref": "loki"},
                {"tool": "Grafana CPU Usage", "where": "GPU & CPU Dashboard -> LLM Namespace Pod CPU Usage", "watch": "vLLM CPU stays remarkably low during CUDA Graph decode replay.", "url": gi, "urlLabel": "GPU & CPU", "ref": "sm_membw"},
            ],
        },
        # === 2. Real-Life Workloads ===
        {
            "id": "rag-summarization",
            "group": "Real-Life Workloads",
            "availability": "live",
            "theme": "blue",
            "badge": "Prefill",
            "name": "7. RAG / Summarization (Prefill-Heavy)",
            "real_life": "Document summarization / classification pipeline: 100% ~2,100-tok inputs, short 48-tok outputs (c=20).",
            "goal": "Contrast a pure compute-bound Prefill workload (high Prompt tok/s, SM-saturated) against interactive chat.",
            "expect": "Prompt tok/s >> Decode tok/s, GPU SM Util ~90-100%, TTFT dominates almost all of E2E latency.",
            "observe": [
                "Token Throughput chart shows Prompt tok/s towering over Generation tok/s.",
                "E2E Stage Breakdown shows Prefill time dominating while Decode time is tiny (<1s).",
                "GPU SM Compute Util >> GPU Mem BW Util (compute-bound regime).",
            ],
            "configs": [
                c("benchmarks/llm_load_test.py", 76, 98, "Long context prompt construction (~60 tokens per chunk * 35 = ~2,100 tokens)"),
                c("charts/llm/values-eks-single-gpu.yaml", 20, 25, "maxModelLen=4096 and chunked prefill token budget"),
            ],
            "params": {"mode": "custom", "stageName": "c07-rag-prefill", "concurrency": 20, "duration": 90, "longPromptProb": 1.0, "promptChunks": 35, "maxTokens": 48, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Token Throughput & E2E Stage Breakdown", "watch": "Prompt tok/s >> Decode tok/s.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "throughput"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> SM Compute vs Mem BW", "watch": "SM Compute dominates.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "sm_membw"},
                {"tool": "Grafana Traces (Tempo)", "where": "Explore -> Tempo -> Search", "watch": "Short decode, higher prefill share.", "url": gt, "urlLabel": "Tempo", "ref": "tempo"},
            ],
        },
        {
            "id": "reasoning-agents",
            "group": "Real-Life Workloads",
            "availability": "live",
            "theme": "violet",
            "badge": "Decode",
            "name": "8. Reasoning / Coding Agents (Decode-Heavy)",
            "real_life": "Chain-of-thought reasoning or code generation: moderate prompts (~600 tok) with long 400-tok outputs (c=12).",
            "goal": "See why reasoning models (o-series / DeepSeek-R1 style) hold KV slots 3-4x longer and make E2E latency Decode-dominated.",
            "expect": "Decode dominates E2E (~8-12s/req), KV cache stays occupied much longer, RPS is low even at steady tok/s.",
            "observe": [
                "E2E Stage Breakdown shows Decode time dominating (~8-12s) while Queue & Prefill are tiny.",
                "Completed Requests by Finish Reason shows 'length' (hitting 400-tok ceiling) vs 'stop'.",
                "Tempo shows long 8-12s request spans even when Waiting Queue = 0.",
            ],
            "configs": [
                c("charts/observability/dashboards/llm-vllm-dashboard.json", 321, 374, "E2E Stage Breakdown & Finish Reason dashboard panels"),
                c("charts/llm/values-eks-single-gpu.yaml", 25, 27, "maxNumSeqs=64 and gpuMemoryUtilization=0.85 govern concurrent long-decode capacity"),
            ],
            "params": {"mode": "custom", "stageName": "c08-reasoning-decode", "concurrency": 12, "duration": 120, "longPromptProb": 0.50, "promptChunks": 10, "maxTokens": 400, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> E2E Stage Breakdown & Finish Reason", "watch": "Decode dominates E2E; check finish_reason='length'.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "e2e_stages"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> GPU Mem BW Util", "watch": "Sustained bandwidth-bound streaming.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "sm_membw"},
                {"tool": "Grafana Traces (Tempo)", "where": "Explore -> Tempo -> Search", "watch": "Long 8-12s decode spans with zero queue.", "url": gt, "urlLabel": "Tempo", "ref": "tempo"},
            ],
        },
        {
            "id": "structured-tool-calling",
            "group": "Real-Life Workloads",
            "availability": "config",
            "theme": "amber",
            "badge": "JSON FSM",
            "name": "9. Structured Outputs / Tool Calling (Guided Decoding)",
            "real_life": "Production AI agents enforcing strict JSON schemas or function-call arguments via vLLM guided decoding (xgrammar / Outlines).",
            "goal": "Understand how Constrained/Guided Decoding builds a finite-state machine (FSM) on CPU to mask invalid token logits every decode step.",
            "expect": "First schema compile adds ~50-200ms CPU cost (cached afterwards); decode ITL stays nearly identical unless CPU is throttled.",
            "config_note": "Your live LiteLLM/vLLM endpoint already supports guided JSON via response_format={'type':'json_object'} — test via curl or Quick Chat.",
            "observe": [
                "Guaranteed valid JSON output on every response (no regex retry loops).",
                "First time a new JSON schema is seen, vLLM compiles its token mask FSM on CPU (slight TTFT bump, then cached).",
                "Watch vLLM CPU usage if running many distinct schemas concurrently — CPU throttling slows token sampling.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 35, 45, "vLLM CPU request=2 / limit=3 — CPU headroom prevents tokenizer & guided-decoding bottlenecks"),
                c("charts/llm/templates/eval-gate-job.yaml", 35, 65, "PostSync eval gate verifying guided json_object output"),
            ],
            "params": None,
            "look": [
                {"tool": "Test Live via Tunnel", "where": "Send a real json_object request through LiteLLM", "copy": 'curl -s http://127.0.0.1:4000/v1/chat/completions -H "Authorization: Bearer sk-local-dev-key" -H "Content-Type: application/json" -d \'{"model":"lab-qwen-1.5b","messages":[{"role":"user","content":"Extract city and temp: Paris is 22C"}],"response_format":{"type":"json_object"}}\'', "watch": "Returns guaranteed valid JSON.", "ref": "model_opt"},
                {"tool": "Grafana CPU Usage", "where": "GPU & CPU Dashboard -> LLM Namespace Pod CPU Usage", "watch": "Check vLLM CPU headroom during heavy tokenizer/FSM work.", "url": gi, "urlLabel": "GPU & CPU", "ref": "sm_membw"},
            ],
        },
        # === 3. Gateway, Security & Scaling ===
        {
            "id": "gateway-429-hpa",
            "group": "Gateway, Security & Scaling",
            "availability": "live",
            "theme": "violet",
            "badge": "HPA + 429",
            "name": "10. Gateway 429, Redis & LiteLLM HPA",
            "real_life": "Sudden traffic spike (60 users) hitting LiteLLM v1.114.2 configured with maxParallelRequests=24 and Redis 8.6.",
            "goal": "Verify distributed Redis rate limiting, fast HTTP 429 load shedding protecting vLLM, and Layer-1 CPU HPA (2->6).",
            "expect": "LiteLLM scales 2->6 pods, Redis ops spike, excess requests return fast HTTP 429 while vLLM stays healthy.",
            "observe": [
                "LiteLLM HPA scales pods 2 -> 4 -> 6 when average CPU crosses 70%.",
                "Redis hits/misses climb as all LiteLLM replicas share global concurrency state.",
                "Excess calls return HTTP 429 in <20ms while vLLM ITL stays completely calm.",
                "Argo CD stays Synced/Healthy despite replica drift thanks to ignoreDifferences on /spec/replicas.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 68, 86, "LiteLLM HPA (2..6 @ 70% CPU), Redis enabled, rpm=600, maxParallelRequests=24"),
                c("charts/llm/templates/litellm-hpa.yaml", 1, 25, "Kubernetes HorizontalPodAutoscaler targeting Deployment/litellm"),
                c("charts/llm/templates/litellm-redis.yaml", 1, 90, "Redis 8.6 + oliver006/redis_exporter v1.100 sidecar on :9121"),
                c("gitops/argocd/llm.yaml", 25, 37, "Argo CD ignoreDifferences on /spec/replicas for litellm & vllm"),
            ],
            "params": {"mode": "custom", "stageName": "c10-gateway-429", "concurrency": 60, "duration": 120, "longPromptProb": 0.25, "promptChunks": 20, "maxTokens": 160, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "GPU & CPU Dashboard -> LiteLLM Redis & Pod CPU", "watch": "All scaled LiteLLM pods scraped individually; Redis hits/s spike.", "url": gi, "urlLabel": "GPU & K8s", "ref": "redis_hpa"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="litellm"} |~ "429|RateLimit|parallel"', "watch": "Gateway 429 shedding logs.", "url": loki_url(grafana_url, '{namespace="llm", app="litellm"} |~ "429|RateLimit|parallel"'), "urlLabel": "Loki", "ref": "loki"},
                {"tool": "Grafana Traces (Tempo)", "where": "Explore -> Tempo -> Search", "watch": "Compare fast <20ms 429 spans vs 200 vLLM spans.", "url": gt, "urlLabel": "Tempo", "ref": "tempo"},
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell", "copy": "kubectl -n llm get hpa litellm -w", "watch": "CPU % crosses 70% -> REPLICAS 2 -> 6 -> 2.", "ref": "kubectl_pods"},
            ],
        },
        {
            "id": "gpu-3layer-autoscale",
            "group": "Gateway, Security & Scaling",
            "availability": "live",
            "theme": "emerald",
            "badge": "KEDA",
            "name": "11. 3-Layer GPU Autoscaling (KEDA + CA)",
            "real_life": "Sustained 4.5-min surge (72 concurrent mixed prompts) overwhelming 1 GPU so the cluster adds GPU Node #2.",
            "goal": "Watch the full relay race: Prometheus -> KEDA 2.21 (queue>4 or KV>80%) -> Pending Pod -> CA -> EC2 g4dn.xlarge #2.",
            "expect": "vLLM scales 1->2 (~3.5m for EC2 boot + image pull), Pod #2 splits load, then scales cleanly back 2->1 after cooldown.",
            "observe": [
                "0-30s: Waiting Queue > 4 (or KV > 80%) -> KEDA scales Deployment/vllm 1 -> 2 -> Pod #2 sits Pending (Insufficient nvidia.com/gpu).",
                "30-90s: Cluster Autoscaler / ASG launches EC2 g4dn.xlarge #2 (when configured).",
                "Once Ready, Pod #2 is auto-discovered by Prometheus pod-level SD without flashing DOWN while booting.",
                "After traffic ends: KEDA cools down (300s) -> scales 2 -> 1 cleanly.",
            ],
            "configs": [
                c("charts/llm/templates/keda-scaledobject.yaml", 1, 34, "Dual-trigger KEDA ScaledObject (waiting>4 OR sum(kv)>0.80) + fallback=1"),
                c("gitops/argocd/keda.yaml", 1, 23, "Argo CD Sync Wave -2 KEDA 2.21.2 Application"),
                c("infra/aws/modules/eks/main.tf", 247, 290, "EKS GPU node group (g4dn.xlarge, min=0..max=2, ASG tags, ignore_changes)"),
                c("charts/observability/templates/prometheus-configmap.yaml", 29, 55, "Pod-level SD with pod_ready=true so booting Pod #2 never flashes DOWN"),
            ],
            "params": {"mode": "custom", "stageName": "c11-3layer-gpu-scale", "concurrency": 72, "duration": 270, "longPromptProb": 0.50, "promptChunks": 30, "maxTokens": 180, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Replicas & Queue", "watch": "Watch vLLM desired 1->2 and queue split across pods.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "kubectl_pods"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki (KEDA)", "copy": '{namespace="keda"} |~ "(?i)scale|vllm|triggered"', "watch": "KEDA scaling decisions.", "url": loki_url(grafana_url, '{namespace="keda"} |~ "(?i)scale|vllm|triggered"'), "urlLabel": "Loki", "ref": "loki"},
                {"tool": "Prometheus Targets", "where": "Prometheus -> Status -> Targets", "watch": "Pod #2 IP auto-discovered once Ready.", "url": f"{prom_base}/targets", "urlLabel": "Targets", "ref": "prom_targets"},
                {"tool": "EKS Events", "where": "Inside eks-shell", "copy": "kubectl -n llm get events --sort-by=.lastTimestamp -w", "watch": "FailedScheduling -> Scheduled -> Pulled -> Ready.", "ref": "kubectl_events"},
                {"tool": "AWS Console", "where": "EC2 -> Auto Scaling Groups", "watch": "Desired 1 -> 2 -> 1 cleanly.", "url": aws_asg, "urlLabel": "AWS ASGs", "ref": "aws_asg"},
            ],
        },
        {
            "id": "zerotrust-secrets-gitops",
            "group": "Gateway, Security & Scaling",
            "availability": "live",
            "theme": "cyan",
            "badge": "Security",
            "name": "12. Zero-Trust NetPol, Secrets & ZDR Privacy",
            "real_life": "Normal production traffic passing through strict NetworkPolicies, private EKS API, zero-SSH bastion, PDBs, and Zero Data Retention.",
            "goal": "Verify every security boundary in the live cluster: vLLM blocks direct access except LiteLLM, router, and Prometheus, and Tempo/Loki hold metadata only.",
            "expect": "Only litellm, inference-router & observability reach vllm:8000; only litellm reaches redis:6379; Tempo/Loki contain zero raw prompt text.",
            "observe": [
                "Private EKS API (endpoint_public_access=false) with zero-SSH IMDSv2 SSM bastion.",
                "Every pod in llm runs non-root UID 10001, readOnlyRootFilesystem=true, capabilities drop ALL, automountServiceAccountToken=false.",
                "Tempo traces show model, latency, token counts — NEVER raw user prompt text (turnOffMessageLogging=true).",
                "Argo CD Sync Waves (-2 -> -1 -> 0) enforce exact boot order declaratively.",
            ],
            "configs": [
                c("charts/llm/templates/networkpolicy.yaml", 1, 86, "Zero-trust Ingress NetworkPolicies for vllm:8000, inference-router, and litellm-redis"),
                c("charts/llm/values-eks-single-gpu.yaml", 86, 95, "OpenTelemetry turnOffMessageLogging: true (ZDR) & PDB maxUnavailable: 1"),
                c("charts/observability/templates/litellm-scrape-externalsecret.yaml", 1, 24, "Optional ESO ExternalSecret toggle (useExternalSecret)"),
                c("infra/aws/bastion.tf", 94, 126, "Zero-SSH private SSM bastion with IMDSv2 & encrypted gp3 disk"),
            ],
            "params": {"mode": "custom", "stageName": "c12-security-zdr-check", "concurrency": 4, "duration": 40, "longPromptProb": 0.0, "promptChunks": 10, "maxTokens": 64, "sharedPrefix": False},
            "look": [
                {"tool": "Argo CD", "where": "Inside eks-shell", "copy": "kubectl -n argocd get applications -o wide", "watch": "All 5 Apps Synced/Healthy across Sync Waves -2, -1, 0.", "ref": "argocd"},
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell", "copy": "kubectl get networkpolicy,pdb -n llm", "watch": "Inspect live NetworkPolicies and PDBs.", "ref": "kubectl_pods"},
                {"tool": "Grafana Traces (Tempo)", "where": "Explore -> Tempo -> Search -> Span Attributes", "watch": "Confirm zero prompt/response content stored (ZDR).", "url": gt, "urlLabel": "Tempo", "ref": "tempo"},
                {"tool": "Secrets Check", "where": "Inside eks-shell", "copy": "kubectl -n llm get secret llm-gateway-keys && kubectl -n observability get secret litellm-scrape-auth", "watch": "Runtime secrets present without plaintext in Git.", "ref": "aws_sm"},
            ],
        },
        {
            "id": "full-5stage",
            "group": "Gateway, Security & Scaling",
            "availability": "live",
            "theme": "blue",
            "badge": "5-Stage",
            "name": "13. Full 5-Stage Load Curve (10m)",
            "real_life": "10-min staged traffic wave: Warmup -> Steady -> Prefill Storm -> Burst Spike -> Cooldown Recovery.",
            "goal": "Observe all 3 observability pillars (Metrics, Logs, Traces) and clean recovery across a complete load cycle.",
            "expect": "Textbook 5-stage curve across Grafana; Stage 5 snaps back to baseline TTFT/ITL with all targets green.",
            "observe": [
                "Compare all 5 stages across Grafana's Last 15m/30m view.",
                "Confirm Stage 5 (cooldown) returns TTFT/ITL cleanly to Stage 1 baseline.",
                "Verify Prometheus scrape targets stay green and Cluster Error Logs stay clean.",
            ],
            "configs": [
                c("benchmarks/llm_load_test.py", 50, 66, "The 5 staged benchmark phases (durations, concurrencies, long prompt ratios)"),
                c("docs/LEARNING_PATH.md", 1, 60, "Structured Stage 1-3 hands-on drills"),
            ],
            "params": {"mode": "staged", "stageName": "c13-5stage-prod", "concurrencyMult": 1.0, "durationScale": 0.5, "promptChunks": 30, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard (Last 30m)", "watch": "Full 5-stage curve & recovery.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "ttft_itl"},
                {"tool": "Grafana GPU & Alerts", "where": "GPU & CPU Dashboard", "watch": "Zero crashes or lingering alerts.", "url": gi, "urlLabel": "GPU & K8s", "ref": "vram_power"},
                {"tool": "AWS CloudWatch", "where": "EKS Control-Plane Log Group", "watch": "Control-plane audit logs retained 30d.", "url": aws_cw, "urlLabel": "CloudWatch", "ref": "aws_cw"},
            ],
        },
        # === 4. Overload & Failure Modes ===
        {
            "id": "extreme-overload",
            "group": "Overload & Failure Modes",
            "availability": "live",
            "theme": "rose",
            "badge": "Overload",
            "name": "14. Extreme Overload (Beyond Max GPU Cap)",
            "real_life": "Unthrottled viral spike / DDoS (110 users, 70% ~2,400-tok prompts) testing hard cost ceilings (gpu_max_size=2).",
            "goal": "See how the cluster degrades gracefully at your hard cost ceiling and watch alerts fire across Prometheus & Alertmanager.",
            "expect": "GPU pins at 100%, Waiting Queue spikes, KV Cache 90-100%, 429s shed excess at LiteLLM, alerts transition Pending -> Firing.",
            "observe": [
                "Waiting Queue climbs and TTFT spikes once the GPU saturates.",
                "Prometheus Alerts transition: Inactive -> Pending (for: 1m/2m) -> Firing (VllmQueueBacklog, VllmKvCacheHigh, VllmPreemptionsActive).",
                "Zero OOMKilled crashes — LiteLLM 429 shedding and hard ASG max=2 protect both stability and spend.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 95, 104, "KEDA maxReplicaCount: 2 hard cap"),
                c("infra/aws/modules/eks/main.tf", 259, 270, "Terraform gpu_max_size hard AWS ASG cost ceiling"),
                c("charts/observability/templates/prometheus-configmap.yaml", 234, 290, "Alert rules & 'for:' debounce windows routed to Alertmanager"),
                c("charts/observability/templates/alertmanager.yaml", 1, 35, "Alertmanager grouping & webhook receiver config"),
            ],
            "params": {"mode": "custom", "stageName": "c14-extreme-overload", "concurrency": 110, "duration": 180, "longPromptProb": 0.70, "promptChunks": 40, "maxTokens": 180, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Waiting Queue, KV Cache %, Preemptions", "watch": "Firing alerts reflect saturation.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "kv_preemption"},
                {"tool": "Prometheus Alerts", "where": "Prometheus -> Alerts", "watch": "Inactive -> Pending -> Firing lifecycle.", "url": f"{prom_base}/alerts", "urlLabel": "Alerts", "ref": "prom_alerts"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm"} |~ "(?i)preempt|429|oom"', "watch": "Shedding & preemption logs.", "url": loki_url(grafana_url, '{namespace="llm"} |~ "(?i)preempt|429|oom"'), "urlLabel": "Loki", "ref": "loki"},
            ],
        },
        {
            "id": "context-overflow-400",
            "group": "Overload & Failure Modes",
            "availability": "live",
            "theme": "rose",
            "badge": "HTTP 400",
            "name": "15. Context-Length Overflow (HTTP 400 Guard)",
            "real_life": "User pastes a giant ~4,500-token log/PDF exceeding max_model_len=4096 (c=4).",
            "goal": "Prove input validation rejects oversized prompts fast with HTTP 400 before they can blow up KV cache VRAM or trigger CUDA OOM.",
            "expect": "Fast HTTP 400 rejections, GPU VRAM stays flat, 0 pod restarts, clean error trail in Loki & Tempo.",
            "observe": [
                "Live Load Log shows sample_err=HTTP 400 (fast rejection, zero 500s or timeouts).",
                "Loki LiteLLM logs show token-limit BadRequest rejections.",
                "Tempo shows fast failed spans (<50ms); GPU VRAM and pod restarts remain untouched.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 17, 25, "vLLM maxModelLen: 4096 context ceiling"),
                c("local/mock_vllm.py", 1, 50, "Tier 0 mock engine matching HTTP 400 context-overflow guard"),
            ],
            "params": {"mode": "custom", "stageName": "c15-context-overflow", "concurrency": 4, "duration": 30, "longPromptProb": 1.0, "promptChunks": 75, "maxTokens": 128, "sharedPrefix": False},
            "look": [
                {"tool": "Live Load Log", "where": "Watch Live Load Log tab", "watch": "See err count rise with HTTP 400.", "ref": "bastion_log"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="litellm"} |~ "(?i)400|context|token|length|BadRequest"', "watch": "Gateway rejects oversized inputs cleanly.", "url": loki_url(grafana_url, '{namespace="llm", app="litellm"} |~ "(?i)400|context|token|length|BadRequest"'), "urlLabel": "Loki", "ref": "loki"},
                {"tool": "Grafana Traces (Tempo)", "where": "Explore -> Tempo -> Search", "watch": "Fast <50ms rejected spans.", "url": gt, "urlLabel": "Tempo", "ref": "tempo"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> VRAM & Restarts", "watch": "VRAM flat, 0 pod restarts.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "vram_power"},
            ],
        },
        {
            "id": "cold-start-xid-faults",
            "group": "Overload & Failure Modes",
            "availability": "config",
            "theme": "amber",
            "badge": "Day-2 Ops",
            "name": "16. Cold-Start Optimization & GPU Hardware Faults (Xid/ECC)",
            "real_life": "GPU Node #2 booting under spike (image pull + weight download) & silent NVIDIA Xid / ECC hardware faults on Day 2.",
            "goal": "Know why GPU scale-out takes ~3.5 min, how private S3 model mirroring cuts cold starts, and how to isolate & drain a bad GPU node.",
            "expect": "Image pull is typically ~65% of cold start; S3 mirroring removes HuggingFace egress, and DCGM + cordon/drain isolates Xid faults.",
            "config_note": "Set model.s3Uri in values-eks-single-gpu.yaml after mirroring weights to your provisioned private S3 models bucket (initContainer syncs via Pod Identity).",
            "observe": [
                "Break down cold start: EC2 boot (~45s) vs vLLM image pull (~2m) vs weight load + CUDA Graphs (~40s).",
                "DCGM temperature, power drop to 0W, or Xid errors signal hardware fault -> cordon, drain, replace node.",
                "Our gpu-node-healer CronJob polls Prometheus DCGM Xid/ECC metrics every minute automatically.",
            ],
            "configs": [
                c("charts/llm/values-eks-single-gpu.yaml", 4, 12, "cacheMode: emptyDir (avoids RWO EBS Multi-Attach) & optional s3Uri mirror"),
                c("charts/observability/templates/gpu-node-healer.yaml", 1, 75, "Automated DCGM Xid/ECC node cordon CronJob"),
                c("docs/ARCHITECTURE.md", 1, 80, "Architecture & cold-start tradeoffs"),
            ],
            "params": None,
            "look": [
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell (Day-2 GPU triage)", "copy": "kubectl cordon <gpu-node> && kubectl drain <gpu-node> --ignore-daemonsets --delete-emptydir-data", "watch": "Safely evicts workloads before terminating a faulted EC2 GPU node.", "ref": "kubectl_events"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> GPU Power, Temp & Pod Restarts", "watch": "Flatline power/temp or repeated CUDA restarts signal Xid/ECC fault.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "vram_power"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="vllm"} |~ "(?i)cuda|xid|ecc|nccl|oom|killed"', "watch": "Immediate CUDA/Xid/OOM error detection.", "url": loki_url(grafana_url, '{namespace="llm", app="vllm"} |~ "(?i)cuda|xid|ecc|nccl|oom|killed"'), "urlLabel": "Loki", "ref": "loki"},
            ],
        },
        # === 5. Model Optimizations ===
        {
            "id": "quantization",
            "group": "Model Optimizations",
            "availability": "config",
            "theme": "amber",
            "badge": "AWQ / FP8",
            "name": "17. Quantization (FP16 vs INT4 AWQ / FP8)",
            "real_life": "High-throughput decode (c=20) or fitting a larger 7B AWQ model onto a single 16 GB T4 GPU.",
            "goal": "Shrink weight precision 2x-4x (FP16 2B -> FP8 1B / AWQ INT4 0.5B) to free KV cache VRAM and speed up bandwidth-bound Decode.",
            "expect": "Half to quarter weight VRAM, larger KV pool, ~1.5-2.2x faster Decode tok/s (T4 uses AWQ INT4; FP8 requires L4/H100).",
            "config_note": "Deploy values-eks-t4-awq-7b.yaml on T4 (INT4 AWQ) or values-eks-multi-gpu-l4.yaml on L4 (native FP8 KV cache), then compare ITL & VRAM vs Scenario 2.",
            "observe": [
                "Weight VRAM drops 2x-4x in vLLM boot logs, dramatically expanding total KV cache token capacity.",
                "Because Decode reads 2x-4x fewer weight bytes per token, ITL drops and Decode tok/s climbs.",
                "Hardware rule: T4 (Turing) lacks native FP8 Tensor Cores (use AWQ/GPTQ INT4); L4/H100/B200 support native FP8.",
            ],
            "configs": [
                c("charts/llm/values-eks-t4-awq-7b.yaml", 1, 50, "7B AWQ INT4 profile fitting on a single 16 GB T4 GPU"),
                c("charts/llm/templates/vllm-deployment.yaml", 115, 130, "Passes --quantization flag conditionally to vLLM"),
            ],
            "params": {"mode": "custom", "stageName": "c17-quantization-ab", "concurrency": 20, "duration": 90, "longPromptProb": 0.0, "promptChunks": 10, "maxTokens": 200, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> ITL p50/p95, Decode tok/s, GPU KV Cache %", "watch": "Compare ITL and KV headroom before vs after.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "model_opt"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> VRAM Used vs Free", "watch": "Lower weight footprint -> more KV blocks.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "vram_power"},
            ],
        },
        {
            "id": "speculative-decoding",
            "group": "Model Optimizations",
            "availability": "config",
            "theme": "amber",
            "badge": "Draft+Verify",
            "name": "18. Speculative Decoding (Draft + Verify)",
            "real_life": "Ultra-low-latency coding autocomplete or voice AI (c=2, 200-tok output) where single-user ITL matters most.",
            "goal": "A tiny draft model (or n-gram lookup) guesses 5 tokens ahead; the target model verifies all 5 in ONE forward pass — slashing ITL losslessly.",
            "expect": "Big ITL drop at low concurrency (c=1..4) with identical output quality; loses benefit at high batch sizes (c=32+).",
            "config_note": "See charts/llm/values-eks-t4-speculative.yaml for ready-to-run [ngram] / draft-model flags, then compare c=2 ITL vs Scenario 1.",
            "observe": [
                "At c=2 (memory-bandwidth-bound), verifying 5 draft tokens costs ~the same VRAM read as 1 token -> 1.5-2.5x faster ITL.",
                "Watch vllm:spec_decode_draft_acceptance_rate (>70% on code/structured text = huge win).",
                "At c=32+, extra verify FLOPs compete with batch compute -> speculative decoding can slow aggregate throughput.",
            ],
            "configs": [
                c("charts/llm/values-eks-t4-speculative.yaml", 1, 50, "Ready-to-run speculative decoding profile"),
                c("charts/llm/values.yaml", 35, 42, "speculativeModel, numSpeculativeTokens, ngramPromptLookupMax"),
            ],
            "params": {"mode": "custom", "stageName": "c18-speculative-low-c", "concurrency": 2, "duration": 60, "longPromptProb": 0.0, "promptChunks": 10, "maxTokens": 200, "sharedPrefix": False},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> ITL p50/p95", "watch": "Compare c=2 ITL before vs after enabling draft/n-gram.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "model_opt"},
                {"tool": "Prometheus", "where": "Graph -> draft acceptance rate", "copy": "vllm:spec_decode_draft_acceptance_rate", "watch": "Higher acceptance rate = higher decode speedup.", "url": prom_url(prom_base, "vllm:spec_decode_draft_acceptance_rate"), "urlLabel": "PromQL", "ref": "model_opt"},
            ],
        },
        {
            "id": "lora-multitenant",
            "group": "Model Optimizations",
            "availability": "config",
            "theme": "amber",
            "badge": "Multi-LoRA",
            "name": "19. Multi-LoRA Serving (50 Fine-Tunes on 1 GPU)",
            "real_life": "B2B SaaS serving 20-50 customer-specific fine-tuned adapters on a single shared base GPU instead of 50 separate GPU deployments.",
            "goal": "Keep 1 base model in VRAM and dynamically hot-swap tiny ~20-100 MB LoRA adapter weights per request inside the same continuous batch (--enable-lora).",
            "expect": "Up to 50x lower GPU bill vs 1-deployment-per-customer; slight ~5-15% overhead from LoRA hooks + LRU swaps.",
            "config_note": "Set vllm.enableLora=true, maxLoras=8, maxLoraRank=32 in values.yaml and register each adapter alias in LiteLLM's extraModels.",
            "observe": [
                "LiteLLM routes model='customer-a' vs 'customer-b' to the SAME vllm-api service with zero extra GPU pods.",
                "Base weights stay pinned in VRAM; active LoRA adapters share a small reserved VRAM pool (LRU-evicted to CPU RAM).",
                "Watch vllm:lora_requests_info and ITL overhead when > max_loras adapters thrash concurrently.",
            ],
            "configs": [
                c("charts/llm/values.yaml", 38, 43, "enableLora, maxLoras, and maxLoraRank chart toggles"),
                c("charts/llm/templates/litellm-configmap.yaml", 1, 45, "LiteLLM model_list maps per-tenant model aliases to vLLM LoRA module names"),
            ],
            "params": None,
            "look": [
                {"tool": "vLLM Config", "where": "vllm-deployment.yaml args", "copy": "--enable-lora --max-loras 8 --max-lora-rank 32", "watch": "Serves multiple fine-tuned adapters in 1 continuous batch.", "ref": "model_opt"},
                {"tool": "Prometheus", "where": "Graph -> LoRA active adapters", "copy": "vllm:lora_requests_info", "watch": "Tracks running & waiting LoRA adapter slots.", "url": prom_url(prom_base, "vllm:lora_requests_info"), "urlLabel": "PromQL", "ref": "model_opt"},
            ],
        },
        # === 6. Multi-GPU & Frontier ===
        {
            "id": "moe-expert-parallel",
            "group": "Multi-GPU & Distributed",
            "availability": "frontier",
            "theme": "violet",
            "badge": "MoE / EP",
            "name": "20. Mixture of Experts (MoE) & Expert Parallelism",
            "real_life": "Large sparse MoE models (DeepSeek-V3 671B/37B active, Mixtral 8x7B, Qwen3-MoE) serving high-concurrency diverse prompts (c=64+).",
            "goal": "Sparse activation: ALL expert weights must sit in VRAM, while each token routes only to top-K experts (low FLOPs, huge VRAM footprint, All-to-All comms).",
            "expect": "At c=1 MoE is memory-bandwidth-bound; at c=64+ batching saturates experts, while narrow prompts create hot-expert GPU stragglers.",
            "config_note": "Requires multi-GPU node (4x/8x H100/A100) + MoE checkpoint with --tensor-parallel-size 8 --enable-expert-parallel.",
            "observe": [
                "Total VRAM scales with ALL parameters (671B), while compute FLOPs scale only with ACTIVE parameters (37B).",
                "Watch per-GPU SM Util in DCGM: hot/imbalanced experts show 1 straggler GPU pinned at 95% while peers idle at 45%.",
                "All-to-All token dispatch across GPUs requires NVLink (intra-node) or EFA/InfiniBand RDMA (multi-node).",
            ],
            "configs": [
                c("charts/llm/values.yaml", 42, 58, "tensorParallelSize, pipelineParallelSize, enableExpertParallel, and NCCL/EFA flags"),
                c("docs/ARCHITECTURE.md", 1, 80, "Multi-GPU & distributed scaling architecture"),
            ],
            "params": None,
            "look": [
                {"tool": "vLLM Command", "where": "8x H100 Pod or multi-node LeaderWorkerSet", "copy": "vllm serve deepseek-ai/DeepSeek-V3 --tensor-parallel-size 8 --enable-expert-parallel", "watch": "Activates Expert Parallelism across GPUs.", "ref": "frontier"},
                {"tool": "Grafana & DCGM", "where": "GPU & CPU Dashboard -> Per-GPU SM Util & VRAM", "watch": "Look for straggler GPU imbalance across devices.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "sm_membw"},
                {"tool": "AWS Console", "where": "EC2 -> p5.48xlarge (8x H100 NVLink + 3200 Gbps EFA)", "watch": "Placement group + EFA network interfaces.", "url": aws_ec2, "urlLabel": "AWS EC2", "ref": "aws_asg"},
            ],
        },
        {
            "id": "tp-pp-distributed",
            "group": "Multi-GPU & Distributed",
            "availability": "frontier",
            "theme": "violet",
            "badge": "TP / PP",
            "name": "21. Tensor (TP) & Pipeline Parallelism (PP)",
            "real_life": "Models too big for 1 GPU (70B = 140GB FP16 / 84GB FP8) or 1 server (405B+ across 2+ nodes).",
            "goal": "Slice layers horizontally inside 1 NVLink node (TP -> lower ITL + more VRAM) and vertically across nodes (PP -> fits giant models over EFA/InfiniBand).",
            "expect": "TP=4 cuts ITL ~3x via 4x combined HBM bandwidth (AllReduce ~160x/token); PP=2 spans servers with 1 tensor transfer per stage boundary.",
            "config_note": "TP=4 runs in ONE Pod (values-eks-multi-gpu.yaml / values-eks-multi-gpu-l4.yaml, nvidia.com/gpu: 4, 32Gi /dev/shm). Multi-node PP uses LeaderWorkerSet (values-eks-g4dn-lws-pp2.yaml).",
            "observe": [
                "Rule: Keep TP strictly inside 1 node (NVLink/PCIe); span PP/DP across nodes over EFA/InfiniBand.",
                "At c=1, TP reduces ITL dramatically while PP adds pipeline bubbles; PP shines at c=32+ micro-batching.",
                "In Loki NCCL logs, verify NVLink/EFA RDMA or SHM IPC is active — falling back to TCP kills latency 10x.",
            ],
            "configs": [
                c("charts/llm/values-eks-multi-gpu.yaml", 1, 60, "Tier 2 4x T4 TP=4 profile (FP16, mp, 32Gi /dev/shm)"),
                c("charts/llm/values-eks-g4dn-lws-pp2.yaml", 1, 50, "Multi-node LeaderWorkerSet PP=2 template"),
                c("charts/llm/templates/vllm-lws.yaml", 1, 80, "LeaderWorkerSet Kubernetes manifest"),
            ],
            "params": None,
            "look": [
                {"tool": "GPU Topology", "where": "Inside vLLM pod (Tier 2)", "copy": "kubectl -n llm exec deploy/vllm -- nvidia-smi topo -m", "watch": "Inspect PCIe/NVLink interconnect topology across GPUs.", "ref": "frontier"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="vllm"} |~ "(?i)nccl|efa|nvlink|allreduce"', "watch": "Confirm NCCL uses SHM/NVLink/EFA, never TCP fallback.", "url": loki_url(grafana_url, '{namespace="llm", app="vllm"} |~ "(?i)nccl|efa|nvlink|allreduce"'), "urlLabel": "Loki", "ref": "loki"},
            ],
        },
        {
            "id": "kv-aware-routing-lmcache",
            "group": "Multi-GPU & Distributed",
            "availability": "live",
            "theme": "emerald",
            "badge": "llm-d",
            "name": "22. L7 KV-Aware Routing & Tiered KV Cache (llm-d / LMCache)",
            "real_life": "Multi-turn chat & shared-doc RAG across 2+ GPU replicas (c=16+, Shared Prefix ON).",
            "goal": "Replace blind K8s Service round-robin (which drops prefix hits from 90% -> 1/N) with prefix-hash L7 routing (inference-router / llm-d EPP pattern) + tiered KV offloading.",
            "expect": "Warm multi-turn requests stick to the GPU pod holding their KV blocks, cutting TTFT and preventing cold recompute storms.",
            "config_note": "Already enabled in Tier 1 & Tier 2 via charts/llm/templates/inference-router.yaml (kv-aware mode).",
            "observe": [
                "inference-router polls every vLLM pod /metrics (waiting queue + KV %) and hashes the first 512 prompt chars.",
                "Spills over to the least-loaded pod automatically when the primary pod's queue grows or KV exceeds 85%.",
                "At hyperscale, pair with LMCache (VRAM -> Host RAM -> Redis/NIXL) and Gateway API Inference Extension (GAIE).",
            ],
            "configs": [
                c("charts/llm/templates/inference-router.yaml", 1, 90, "Live Python L7 KV-prefix & queue-aware router (llm-d EPP pattern)"),
                c("charts/llm/values-eks-t4-kv-router.yaml", 1, 45, "KV-aware router configuration profile"),
                c("charts/llm/templates/gaie-inferencepool.yaml", 1, 65, "Optional Gateway API Inference Extension (GAIE EPP v1.6.2) template"),
            ],
            "params": {"mode": "custom", "stageName": "c22-prefix-multigpu-demo", "concurrency": 16, "duration": 90, "longPromptProb": 1.0, "promptChunks": 30, "maxTokens": 96, "sharedPrefix": True},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Prefix Cache Hit Rate & TTFT p95", "watch": "Sustained high prefix hit rate across concurrent sessions.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "prefix_cache"},
                {"tool": "Router Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="inference-router"}', "watch": "Verify L7 proxy routing to healthy vLLM pod IPs.", "url": loki_url(grafana_url, '{namespace="llm", app="inference-router"}'), "urlLabel": "Loki", "ref": "loki"},
            ],
        },
        {
            "id": "pd-disaggregation",
            "group": "Multi-GPU & Distributed",
            "availability": "frontier",
            "theme": "cyan",
            "badge": "P/D Split",
            "name": "23. Prefill / Decode Disaggregation (Mooncake / Dynamo)",
            "real_life": "Large fleet serving 16K-32K token RAG prompts AND strict <30ms ITL interactive streaming simultaneously.",
            "goal": "Physically separate compute-bound Prefill GPUs from bandwidth-bound Decode GPUs, transferring KV blocks GPU-to-GPU over RDMA (NIXL / PyNCCL).",
            "expect": "Zero prefill-induced ITL jitter under massive prompt spikes, plus independent KEDA scaling of Prefill vs Decode pools.",
            "observe": [
                "Prefill pool runs compute-bound (~90% SM) and scales independently on TTFT / waiting queue.",
                "Finished KV blocks transfer GPU-to-GPU via PyNCCL / GPUDirect RDMA (NIXL) in milliseconds.",
                "Decode pool stays purely memory-bandwidth-bound with rock-flat ITL p99 even during 32K-token bursts.",
            ],
            "configs": [
                c("charts/llm/values-eks-t4-pd-disagg.yaml", 1, 50, "Prefill/Decode disaggregation profile"),
                c("charts/llm/templates/vllm-pd-disagg.yaml", 1, 70, "Producer (Prefill) + Consumer (Decode) vLLM deployments"),
            ],
            "params": None,
            "look": [
                {"tool": "vLLM KV Transfer", "where": "Prefill Deployment (producer) + Decode Deployment (consumer)", "copy": '--kv-transfer-config \'{"kv_connector":"NixlConnector","kv_role":"kv_producer"}\'', "watch": "Transfers KV blocks directly over RDMA/NVLink.", "ref": "frontier"},
            ],
        },
        {
            "id": "gpu-sharing-mig-mps",
            "group": "Multi-GPU & Distributed",
            "availability": "frontier",
            "theme": "violet",
            "badge": "MIG / MPS",
            "name": "24. GPU Sharing (Time-Slicing vs MPS vs MIG)",
            "real_life": "Running multiple small models (embeddings + reranker + 1.5B LLM) or dev sandboxes on 1 big A100/H100 GPU.",
            "goal": "Understand the 3 ways to share 1 physical GPU: Time-Slicing (no memory isolation), MPS (shared compute/VRAM), and MIG (hardware-isolated slices on A100/H100).",
            "expect": "On T4 (Tier 1), 1 pod = 1 whole GPU (exclusive); on A100/H100, MIG carves up to 7 hardware-isolated GPUs so one tenant cannot OOM another.",
            "observe": [
                "Time-Slicing: cheap for dev, risky for prod SLAs (noisy neighbor + shared VRAM OOM).",
                "MPS: overlaps CUDA kernels from multiple processes on 1 GPU, still lacks hard fault isolation.",
                "MIG (A100/H100/B200): hardware-enforced SM + HBM slices advertised as nvidia.com/mig-1g.10gb.",
            ],
            "configs": [
                c("gitops/argocd/nvidia-device-plugin.yaml", 1, 26, "NVIDIA Device Plugin 0.20.2 (Wave -2) advertising nvidia.com/gpu (and MIG slices)"),
                c("charts/llm/values-eks-single-gpu.yaml", 35, 46, "Exclusive GPU allocation today: requests/limits nvidia.com/gpu: 1"),
            ],
            "params": None,
            "look": [
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell", "copy": "kubectl get nodes -o custom-columns=NAME:.metadata.name,GPUS:.status.allocatable.nvidia\\.com/gpu", "watch": "See advertised GPUs per node from nvidia-device-plugin.", "ref": "kubectl_pods"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> Allocatable GPUs & VRAM", "watch": "1.5B model uses ~3GB weights; MIG lets an 80GB H100 host 7 isolated services.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "vram_power"},
            ],
        },
        # === 7. Production & Bleeding Edge ===
        {
            "id": "open-loop-poisson-prod",
            "group": "Advanced Serving & Reliability",
            "availability": "live",
            "theme": "emerald",
            "badge": "Poisson",
            "name": "25. Open-Loop Poisson & Log-Normal Prod Traffic",
            "real_life": "Real production users arrive independently (Poisson process) with heavy-tailed output lengths and shared system prompts.",
            "goal": "Eliminate coordinated omission and artificial max_tokens cutoffs using --arrival-mode poisson + --max-tokens-mode lognormal.",
            "expect": "80%+ requests end naturally on finish_reason='stop', prefix cache hit rate climbs, and p95 TTFT reflects real arrival jitter.",
            "observe": [
                "Open-loop Poisson keeps firing at target_rps even when the GPU slows down — exposing real queue blowup.",
                "Log-normal max_tokens produces realistic short + occasional long outputs instead of clipping every request.",
                "Compare Grafana finish_reason ('stop' vs 'length') and TTFT p95 against closed-loop runs.",
            ],
            "configs": [
                c("benchmarks/llm_load_test.py", 275, 345, "Open-loop Poisson arrival scheduler + log-normal max_tokens"),
            ],
            "params": {"mode": "custom", "stageName": "c25-poisson-prod", "concurrency": 24, "duration": 180, "longPromptProb": 0.25, "promptChunks": 25, "maxTokens": 384, "sharedPrefix": True, "arrivalMode": "poisson", "targetRps": 3.0, "maxTokensMode": "lognormal"},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> TTFT p50/p95 & Finish Reasons", "copy": "sum by(finished_reason)(rate(vllm:request_success_total[2m]))", "watch": "Verify most completions finish with 'stop' rather than 'length'.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "e2e_stages"},
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Prefix Cache Hit Rate", "copy": "avg(vllm:gpu_prefix_cache_hit_rate)", "watch": "Prefix hit rate climbs steadily with Shared Prefix enabled.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "prefix_cache"},
            ],
        },
        {
            "id": "eval-gate-and-zdr",
            "group": "Advanced Serving & Reliability",
            "availability": "live",
            "theme": "cyan",
            "badge": "Eval Gate",
            "name": "26. Automated Eval Gate (PostSync) & Zero Data Retention",
            "real_life": "Every model, quantization, or engine change must pass deterministic accuracy + JSON-schema + latency checks with zero prompt leakage.",
            "goal": "Verify Argo CD PostSync llm-eval-gate passes 3/3 (including guided json_object output) AND Loki/Tempo contain zero raw prompt text.",
            "expect": "job/llm-eval-gate shows Complete (1/1) with EVAL_GATE=PASS rate=1.00; Loki vllm logs show zero 'prompt:' lines.",
            "observe": [
                "Argo PostSync hook automatically gates rollout health on accuracy + structured JSON + latency SLO.",
                "vLLM --no-enable-log-requests + LiteLLM turnOffMessageLogging=true enforce end-to-end ZDR across Loki and Tempo.",
            ],
            "configs": [
                c("charts/llm/templates/eval-gate-job.yaml", 1, 90, "Argo CD PostSync Eval Gate Job"),
                c("benchmarks/llm_eval_gate.py", 1, 90, "Standalone Python golden + JSON + SLO eval gate CLI"),
                c("charts/llm/templates/vllm-deployment.yaml", 112, 122, "--no-enable-log-requests flag preventing raw prompt logs in Loki"),
            ],
            "params": None,
            "look": [
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell", "copy": "kubectl -n llm get jobs,pods -l app=llm-eval-gate && kubectl -n llm logs job/llm-eval-gate", "watch": "Confirm EVAL_GATE=PASS rate=1.00.", "ref": "kubectl_pods"},
                {"tool": "Grafana Logs (Loki)", "where": "Explore -> Loki", "copy": '{namespace="llm", app="vllm"} |= "prompt:"', "watch": "Must return 0 lines (ZDR verified).", "url": loki_url(grafana_url, '{namespace="llm", app="vllm"} |= "prompt:"'), "urlLabel": "Loki", "ref": "loki"},
            ],
        },
        {
            "id": "ada-l4-fp8-tp4",
            "group": "Advanced Serving & Reliability",
            "availability": "config",
            "theme": "violet",
            "badge": "L4 / TP=4",
            "name": "27. Ada L4 (BF16 / FP8 / FlashAttn-2) & Multi-GPU TP=4",
            "real_life": "Upgrading from Turing (T4) to Ada (g6.xlarge L4) or 4-GPU TP=4 (g4dn.12xlarge / g6.12xlarge) for native BF16, FP8 KV cache, and larger models.",
            "goal": "Exercise modern Ada serving (--dtype bfloat16 --kv-cache-dtype fp8) and 4-GPU Tensor Parallelism (TP=4 + NCCL + 32Gi /dev/shm).",
            "expect": "FP8 KV cache doubles KV token capacity vs FP16; TP=4 splits weights symmetrically across 4 GPUs (gpu=0..3).",
            "observe": [
                "Tier 2 values-eks-multi-gpu.yaml configures g4dn.12xlarge (4x T4, FP16, TP=4, mp, 32Gi /dev/shm).",
                "Tier 2 values-eks-multi-gpu-l4.yaml configures g6.12xlarge (4x L4, BF16, FP8 KV cache, TP=4, mp, 32Gi /dev/shm).",
            ],
            "configs": [
                c("charts/llm/values-eks-g6-l4.yaml", 1, 45, "1x L4 Ada profile (BF16 + FP8 KV cache)"),
                c("charts/llm/values-eks-multi-gpu-l4.yaml", 1, 65, "4x L4 TP=4 profile (BF16 + native BF16 KV + 32Gi /dev/shm)"),
                c("charts/llm/values-eks-multi-gpu.yaml", 1, 65, "4x T4 TP=4 profile (FP16 + 32Gi /dev/shm)"),
            ],
            "params": {"mode": "custom", "stageName": "c27-ada-l4-tp4", "concurrency": 24, "duration": 180, "longPromptProb": 0.30, "promptChunks": 35, "maxTokens": 256, "sharedPrefix": True, "arrivalMode": "poisson", "targetRps": 4.0, "maxTokensMode": "lognormal"},
            "look": [
                {"tool": "GPU Topology", "where": "Inside vLLM pod (Tier 2)", "copy": "kubectl -n llm exec deploy/vllm -- nvidia-smi topo -m", "watch": "Inspect PCIe/NVLink interconnect topology across GPUs.", "ref": "frontier"},
                {"tool": "Grafana GPU Silicon", "where": "GPU & CPU Dashboard -> VRAM & SM Util", "watch": "Observe balanced VRAM across all 4 GPUs under TP=4.", "url": gi, "urlLabel": "GPU Dashboard", "ref": "vram_power"},
            ],
        },
        {
            "id": "gpu-healer-supply-chain",
            "group": "Advanced Serving & Reliability",
            "availability": "live",
            "theme": "rose",
            "badge": "Healer",
            "name": "28. GPU Node Healer (DCGM Xid/ECC) & Supply-Chain Safety",
            "real_life": "GPUs suffer Xid 79 / double-bit ECC hardware faults and mutable container tags risk drift in production.",
            "goal": "Auto-cordon unhealthy GPU nodes via the gpu-node-healer CronJob and understand supply-chain hardening (SHA-pinned Actions & digest pinning).",
            "expect": "CronJob gpu-node-healer polls Prometheus DCGM Xid/ECC metrics every minute; GitHub Actions are SHA-pinned.",
            "observe": [
                "Hardware silicon faults (Xid/DBE) cannot be fixed by pod restarts — the node must be cordoned and replaced.",
                "Prometheus alerts GpuXidError, GpuThermalThrottling, and GpuEccDoubleBitError monitor DCGM 4.10 live.",
            ],
            "configs": [
                c("charts/observability/templates/gpu-node-healer.yaml", 1, 75, "Automated DCGM Xid/ECC node cordon CronJob"),
                c("charts/observability/templates/prometheus-configmap.yaml", 325, 351, "DCGM Xid, thermal throttling, and ECC double-bit error alerts"),
                c(".github/workflows/terraform-aws.yml", 40, 65, "SHA-pinned GitHub Actions with OIDC and persist-credentials: false"),
            ],
            "params": None,
            "look": [
                {"tool": "EKS (kubectl)", "where": "Inside eks-shell", "copy": "kubectl -n observability get cronjob,jobs", "watch": "Confirm gpu-node-healer runs cleanly every minute.", "ref": "kubectl_pods"},
                {"tool": "Prometheus Alerts", "where": "Prometheus -> Alerts", "copy": "DCGM_FI_DEV_XID_ERRORS", "watch": "Verify GpuXidError, GpuThermalThrottling, and GpuEccDoubleBitError rules loaded.", "url": f"{prom_base}/alerts", "urlLabel": "Prom Alerts", "ref": "prom_alerts"},
            ],
        },
        {
            "id": "batch-kueue-isolation",
            "group": "Advanced Serving & Reliability",
            "availability": "config",
            "theme": "amber",
            "badge": "Batch",
            "name": "29. Offline Batch Inference & Priority Isolation",
            "real_life": "Overnight document extraction, fraud scoring, or dataset labeling runs at 5-10x lower $/1M tokens without starving interactive chat SLOs.",
            "goal": "Run bounded-concurrency batch jobs (batch-job.yaml with 429/503 exponential backoff) and isolate interactive vs batch GPUs via priority classes.",
            "expect": "Batch jobs yield immediately on 429/503 so online chat TTFT p95 stays <500ms while idle GPU valleys are monetized.",
            "observe": [
                "Bounded concurrency (4 workers) + exponential backoff fills spare GPU cycles without queue blowup.",
                "At multi-team scale, add Kueue WorkloadPriorityClass (interactive=1000 vs batch=100).",
            ],
            "configs": [
                c("charts/llm/templates/batch-job.yaml", 1, 70, "Bounded-concurrency offline batch worker Job with 429/503 backoff"),
                c("charts/llm/values.yaml", 209, 226, "batchJob chart configuration defaults"),
            ],
            "params": None,
            "look": [
                {"tool": "Helm Render", "where": "Local / bastion", "copy": "helm template llm charts/llm -f charts/llm/values-eks-single-gpu.yaml --set batchJob.enabled=true", "watch": "Inspect bounded batch worker Job manifest.", "ref": "kubectl_pods"},
            ],
        },
        {
            "id": "engines-and-nsys-profiling",
            "group": "Advanced Serving & Reliability",
            "availability": "frontier",
            "theme": "cyan",
            "badge": "Engines",
            "name": "30. Serving Engines (vLLM / SGLang / TRT-LLM) & nsys Profiling",
            "real_life": "Choosing the right serving engine per workload and capturing Nsight Systems (nsys) timelines to spot Python scheduling gaps.",
            "goal": "Compare vLLM (broadest ecosystem), SGLang (RadixAttention prefix tree), and TensorRT-LLM (AOT FP8/FP4 engines).",
            "expect": "nsys trace reveals exact CUDA kernel gaps from Python tokenization/scheduler overhead; SGLang shines on multi-turn tree prefixes; TRT-LLM wins peak decode.",
            "observe": [
                "Prometheus tells you WHAT is slow (ITL/TTFT); an nsys 5-second trace shows WHY at the GPU kernel + CPU thread level.",
                "Custom Triton fused kernels (RMSNorm/RoPE/softmax) eliminate extra HBM round-trips.",
            ],
            "configs": [
                c("docs/TIER_0_GUIDE.md", 1, 80, "Core inference concepts and external handbooks"),
                c("docs/LEARNING_PATH.md", 1, 80, "Official deep-dive references across vLLM, FA-2, NCCL, DCGM, llm-d"),
            ],
            "params": None,
            "look": [
                {"tool": "Nsight Systems (nsys)", "where": "GPU pod / profiling box", "copy": "nsys profile -o vllm_trace --trace=cuda,nvtx,osrt python3 -m vllm.entrypoints.openai.api_server ...", "watch": "Inspect prefill GEMM vs memory-bound decode gaps and CPU Python overhead.", "ref": "frontier"},
            ],
        },
        {
            "id": "multi-model-and-fallbacks",
            "group": "Advanced Serving & Reliability",
            "availability": "config",
            "theme": "blue",
            "badge": "Fallbacks",
            "name": "31. Multi-Model Serving (Embeddings/Reranker) & Fallbacks",
            "real_life": "Production RAG apps hit an Embeddings model + Reranker + Chat LLM, with automatic gateway failover if the primary GPU pool saturates.",
            "goal": "Configure auxiliary models (litellm.config.extraModels) and automatic fallback routing (litellm.config.fallbacks) behind one LiteLLM gateway.",
            "expect": "Primary 429/5xx triggers clean fallback to a secondary model/endpoint without separate gateways.",
            "observe": [
                "LiteLLM normalizes chat, embeddings, and fallback routing behind one OpenAI-compatible API.",
                "Keep num_retries=0 on saturated single-model pools; use fallbacks ONLY to a separate healthy pool or external API.",
            ],
            "configs": [
                c("charts/llm/templates/litellm-configmap.yaml", 1, 50, "extraModels + fallbacks router_settings in LiteLLM ConfigMap"),
                c("charts/llm/values.yaml", 149, 169, "Gateway modelName, tpm, extraModels, fallbacks, and postgres hooks"),
            ],
            "params": None,
            "look": [
                {"tool": "Helm Render", "where": "Local / bastion", "copy": "helm template llm charts/llm -f charts/llm/values-eks-single-gpu.yaml --show-only templates/litellm-configmap.yaml", "watch": "Verify model_list and router_settings.fallbacks rendering.", "ref": "redis_hpa"},
            ],
        },
        {
            "id": "stream-cancel-graceful-drain",
            "group": "Advanced Serving & Reliability",
            "availability": "live",
            "theme": "emerald",
            "badge": "Resilience",
            "name": "32. Mid-Stream Disconnect Cancellation & Graceful Pod Drain",
            "real_life": "Users close browser tabs mid-response, and autoscalers terminate GPU pods during scale-down or rolling deploys while SSE streams are active.",
            "goal": "Verify upstream vLLM aborts abandoned SSE streams immediately AND preStop sleep drains active streams during pod termination.",
            "expect": "Cancelled requests stop consuming GPU decode cycles immediately; deleting a pod mid-load drains in-flight streams cleanly.",
            "observe": [
                "Set Cancel % = 30% and compare vllm:generation_tokens_total vs 0% cancel: GPU work drops proportionally.",
                "Run kubectl delete pod -l app=litellm mid-stream and watch active SSE streams finish instead of returning 502/reset.",
            ],
            "configs": [
                c("charts/llm/templates/inference-router.yaml", 88, 130, "Client disconnect propagation closing upstream vLLM socket"),
                c("charts/llm/templates/vllm-deployment.yaml", 30, 42, "terminationGracePeriodSeconds: 90 and preStop graceful drain"),
            ],
            "params": {"mode": "custom", "stageName": "c32-stream-cancel", "concurrency": 16, "duration": 120, "longPromptProb": 0.1, "promptChunks": 20, "maxTokens": 320, "sharedPrefix": True, "arrivalMode": "poisson", "targetRps": 3.0, "maxTokensMode": "fixed", "cancelProb": 0.3},
            "look": [
                {"tool": "Grafana Metrics", "where": "vLLM Dashboard -> Generation tok/s & Running Requests", "copy": "sum(rate(vllm:generation_tokens_total[1m]))", "watch": "Confirm GPU stops decoding cancelled streams instead of burning wasted tokens.", "url": gv, "urlLabel": "vLLM Dashboard", "ref": "throughput"},
                {"tool": "Chaos Test", "where": "Inside eks-shell", "copy": "kubectl -n llm delete pod -l app=litellm --wait=false", "watch": "Verify preStop drains active SSE streams without dropping clients.", "ref": "kubectl_events"},
            ],
        },
        {
            "id": "reasoning-tokens-and-cp",
            "group": "Advanced Serving & Reliability",
            "availability": "frontier",
            "theme": "violet",
            "badge": "CP / Think",
            "name": "33. Reasoning-Model Budgets (<think>) & Context Parallelism (CP)",
            "real_life": "Reasoning models (DeepSeek-R1 / QwQ / o-series) emit 1,000-10,000 hidden <think> tokens before answering, while 128k+ contexts overflow single-node KV VRAM.",
            "goal": "Understand why Time-to-First-Visible-Answer diverges from TTFT on reasoning models, and how Context Parallelism (CP / Ring Attention) shards 128k+ sequences.",
            "expect": "Reasoning multiplies decode-bound GPU time 5-20x per user (making TPM caps + KV offload essential); CP splits long sequences alongside TP.",
            "observe": [
                "TTFT looks fast (~150ms) because <think> starts immediately, but the user waits 15-40s for the visible answer.",
                "Always set reasoning token budgets / max_tokens + TPM limits so one loop cannot monopolize decode slots.",
            ],
            "configs": [
                c("charts/llm/values.yaml", 149, 169, "TPM + requestTimeout + maxParallelRequests gateway caps"),
                c("charts/llm/values-eks-multi-gpu-l4.yaml", 15, 40, "maxModelLen=16384 + fp8 KV cache capacity baseline"),
            ],
            "params": None,
            "look": [
                {"tool": "Architecture Reference", "where": "docs/ARCHITECTURE.md", "watch": "Compare TP (weights), PP (layers), EP (MoE experts), and CP (sequence tokens).", "ref": "frontier"},
            ],
        },
    ]
