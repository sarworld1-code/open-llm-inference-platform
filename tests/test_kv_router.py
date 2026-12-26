"""Unit tests for the L7 KV-Prefix & Queue-Aware Inference Router."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from kv_router import (
    ConsistentHashRing,
    RouterState,
    extract_prefix_key,
    parse_vllm_metrics,
)


def test_consistent_hash_ring_minimal_remapping() -> None:
    nodes_3 = ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
    nodes_4 = nodes_3 + ["10.0.0.4"]
    ring_3 = ConsistentHashRing(nodes_3, vnodes=64)
    ring_4 = ConsistentHashRing(nodes_4, vnodes=64)

    keys = [f"session-prefix-{i}" for i in range(400)]
    moved = sum(1 for k in keys if ring_3.get_node(k) != ring_4.get_node(k))
    # Ideal consistent hashing moves ~1/4 (25%) of keys; modulo hashing moves ~75%.
    assert 0.12 <= (moved / len(keys)) <= 0.40


def test_parse_vllm_metrics_supports_v1_and_legacy() -> None:
    v1_sample = """
# HELP vllm:num_requests_waiting Number of requests waiting.
vllm:num_requests_waiting{model_name="qwen"} 5.0
vllm:kv_cache_usage_perc{model_name="qwen"} 0.72
"""
    assert parse_vllm_metrics(v1_sample) == (5.0, 0.72)

    legacy_sample = """
vllm:num_requests_waiting 3.0
vllm:gpu_cache_usage_perc 0.61
"""
    assert parse_vllm_metrics(legacy_sample) == (3.0, 0.61)


def test_extract_prefix_key_prefers_header_then_messages() -> None:
    body = json.dumps({"messages": [{"role": "system", "content": "You are concise."}, {"role": "user", "content": "Hi"}]}).encode()
    assert extract_prefix_key(body, {"x-session-id": "sess-42"}) == "sess-42"
    assert extract_prefix_key(body, {}) == "You are concise.Hi"
    assert extract_prefix_key(b"not-json", {}) == "default"


def test_router_state_primary_hit_and_spillover() -> None:
    state = RouterState(max_queue_delta=2.0, max_kv_ratio=0.85)
    assert state.pick_pod("abc") == (None, "no_backend")

    state.update_pods({"10.0.0.1": {"waiting": 1.0, "kv": 0.40}})
    assert state.pick_pod("abc") == ("10.0.0.1", "single_pod")

    state.update_pods(
        {
            "10.0.0.1": {"waiting": 1.0, "kv": 0.40},
            "10.0.0.2": {"waiting": 1.0, "kv": 0.40},
        }
    )
    primary, outcome = state.pick_pod("shared-rag-doc-v1")
    assert outcome == "primary_hit"
    assert primary in {"10.0.0.1", "10.0.0.2"}

    # Saturate primary KV cache -> must spill over to the other pod
    other = "10.0.0.2" if primary == "10.0.0.1" else "10.0.0.1"
    state.update_pods(
        {
            primary: {"waiting": 1.0, "kv": 0.92},
            other: {"waiting": 0.0, "kv": 0.30},
        }
    )
    picked, outcome2 = state.pick_pod("shared-rag-doc-v1")
    assert outcome2 == "spillover"
    assert picked == other

    prom = state.render_prometheus_metrics()
    assert 'kv_router_requests_total{outcome="primary_hit"} 1' in prom
    assert 'kv_router_requests_total{outcome="spillover"} 1' in prom
    assert "kv_router_healthy_backends 2" in prom
