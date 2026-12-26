#!/usr/bin/env python3
"""Capture live Prometheus/DCGM/vLLM/KEDA/HPA telemetry snapshot for benchmark evidence."""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def query_scalar(prom_url: str, expr: str) -> float | None:
    url = f"{prom_url.rstrip('/')}/api/v1/query?query={urllib.parse.quote(expr)}"
    try:
        data = json.loads(urllib.request.urlopen(url, timeout=10).read())
        res = data.get("data", {}).get("result", [])
        if not res:
            return None
        return round(float(res[0]["value"][1]), 3)
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Save live Prometheus telemetry & autoscaling evidence")
    parser.add_argument("--prom-url", default="http://127.0.0.1:9090")
    parser.add_argument("--out", default="benchmarks/results/eks-t4-telemetry-snapshot.json")
    args = parser.parse_args()

    base = args.prom_url.rstrip("/")
    targets = json.loads(urllib.request.urlopen(f"{base}/api/v1/targets", timeout=10).read())["data"]["activeTargets"]
    alerts = json.loads(urllib.request.urlopen(f"{base}/api/v1/alerts", timeout=10).read())["data"]["alerts"]

    snapshot = {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cluster_health": {
            "scrape_targets_total": len(targets),
            "scrape_targets_up": sum(1 for t in targets if t.get("health") == "up"),
            "scrape_targets_down": [t["labels"].get("job") for t in targets if t.get("health") != "up"],
            "firing_alerts": [a["labels"].get("alertname") for a in alerts if a.get("state") == "firing"],
            "ready_k8s_nodes": query_scalar(base, 'sum(kube_node_status_condition{condition="Ready",status="true"})'),
        },
        "gpu_dcgm_15m_peaks": {
            "sm_compute_util_pct": query_scalar(base, "max_over_time(max(DCGM_FI_DEV_GPU_UTIL_RATIO * 100)[15m:])"),
            "mem_bw_util_pct": query_scalar(base, "max_over_time(max(DCGM_FI_DEV_MEMORY_UTIL_RATIO * 100)[15m:])"),
            "vram_used_mib": query_scalar(base, "max_over_time(max(DCGM_FI_DEV_FB_USED_BYTES / 1048576)[15m:])"),
            "vram_free_mib_min": query_scalar(base, "min_over_time(min(DCGM_FI_DEV_FB_FREE_BYTES / 1048576)[15m:])"),
            "power_watts": query_scalar(base, "max_over_time(max(DCGM_FI_DEV_BOARD_POWER_WATTS)[15m:])"),
            "temp_celsius": query_scalar(base, "max_over_time(max(DCGM_FI_DEV_GPU_TEMP_CELSIUS)[15m:])"),
        },
        "vllm_engine_15m_peaks": {
            "kv_cache_usage_pct": query_scalar(base, "max_over_time(max(vllm:kv_cache_usage_perc * 100)[15m:])"),
            "running_requests": query_scalar(base, "max_over_time(sum(vllm:num_requests_running)[15m:])"),
            "waiting_queue": query_scalar(base, "max_over_time(sum(vllm:num_requests_waiting)[15m:])"),
            "total_preemptions": query_scalar(base, "sum(vllm:num_preemptions_total)"),
            "prefix_cache_hit_rate_pct": query_scalar(
                base,
                "max_over_time((sum(rate(vllm:prefix_cache_hits_total[2m])) / clamp_min(sum(rate(vllm:prefix_cache_queries_total[2m])), 1) * 100)[15m:])",
            ),
            "peak_decode_tok_s": query_scalar(base, "max_over_time(sum(rate(vllm:generation_tokens_total[1m]))[15m:])"),
            "peak_prefill_tok_s": query_scalar(base, "max_over_time(sum(rate(vllm:prompt_tokens_total[1m]))[15m:])"),
        },
        "autoscaling_and_gateway": {
            "keda_operator_up": query_scalar(base, 'max(up{job="keda"})'),
            "litellm_targets_up": query_scalar(base, 'sum(up{job="litellm"})'),
            "litellm_hpa_current_replicas": query_scalar(
                base, 'max(kube_horizontalpodautoscaler_status_current_replicas{namespace="llm"})'
            ),
            "litellm_hpa_max_replicas": query_scalar(
                base, 'max(kube_horizontalpodautoscaler_spec_max_replicas{namespace="llm"})'
            ),
            "vllm_available_replicas": query_scalar(
                base, 'max(kube_deployment_status_replicas_available{namespace="llm",deployment="vllm"})'
            ),
            "vllm_hpa_desired_replicas_peak_15m": query_scalar(
                base, 'max_over_time(max(kube_horizontalpodautoscaler_status_desired_replicas{namespace="llm",horizontalpodautoscaler=~".*vllm.*"})[15m:])'
            ),
            "router_requests_total": query_scalar(base, "sum(kv_router_requests_total)"),
        },
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(snapshot, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
