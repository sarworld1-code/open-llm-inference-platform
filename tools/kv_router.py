#!/usr/bin/env python3
"""L7 KV-Prefix & Queue-Aware Inference Router (stdlib-only).

Implements consistent hashing with virtual nodes (minimizing KV-cache remapping
when replicas scale up/down) combined with live vLLM /metrics polling for
queue-depth and KV-cache spillover (llm-d EPP pattern).

Exposes:
  - /health   -> 200 ok
  - /metrics  -> Prometheus counters for primary_hit, spillover, single_pod, no_backend
  - /*        -> Streaming HTTP/SSE proxy to selected vLLM backend pod
"""

from __future__ import annotations

import bisect
import hashlib
import http.client
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ConsistentHashRing:
    """Consistent hash ring with virtual nodes to minimize prefix remapping on scale events."""

    def __init__(self, nodes: list[str] | None = None, vnodes: int = 64) -> None:
        self.vnodes = max(1, vnodes)
        self._keys: list[int] = []
        self._ring: dict[int, str] = {}
        if nodes:
            self.rebuild(nodes)

    @staticmethod
    def _hash(value: str) -> int:
        return int(hashlib.sha256(value.encode("utf-8")).hexdigest()[:16], 16)

    def rebuild(self, nodes: list[str]) -> None:
        ring: dict[int, str] = {}
        keys: list[int] = []
        for node in sorted(set(nodes)):
            for i in range(self.vnodes):
                h = self._hash(f"{node}#{i}")
                if h not in ring:
                    ring[h] = node
                    keys.append(h)
        keys.sort()
        self._keys = keys
        self._ring = ring

    def get_node(self, key: str) -> str | None:
        if not self._keys:
            return None
        h = self._hash(key)
        idx = bisect.bisect_left(self._keys, h)
        if idx == len(self._keys):
            idx = 0
        return self._ring[self._keys[idx]]


def parse_vllm_metrics(metrics_text: str) -> tuple[float, float]:
    """Extract (num_requests_waiting, kv_cache_usage_ratio) from vLLM /metrics text."""
    waiting = 0.0
    kv = 0.0
    for line in metrics_text.splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith(("vllm:num_requests_waiting", "vllm_num_requests_waiting")):
            try:
                waiting = float(line.rsplit(" ", 1)[-1])
            except ValueError:
                pass
        elif line.startswith(
            ("vllm:kv_cache_usage_perc", "vllm:gpu_cache_usage_perc", "vllm_gpu_cache_usage_perc")
        ):
            try:
                kv = float(line.rsplit(" ", 1)[-1])
            except ValueError:
                pass
    return waiting, kv


def extract_prefix_key(body_bytes: bytes, headers: Mapping[str, str], prefix_chars: int = 1024) -> str:
    """Extract stable prefix affinity key from explicit session header or chat/prompt prefix."""
    for hname in ("x-session-id", "X-Session-Id", "x-prefix-hash", "X-Prefix-Hash"):
        val = headers.get(hname)
        if val:
            return val
    if not body_bytes:
        return "default"
    try:
        data = json.loads(body_bytes)
    except (ValueError, UnicodeDecodeError):
        return "default"
    msgs = data.get("messages") or []
    if isinstance(msgs, list) and msgs:
        parts: list[str] = []
        for msg in msgs[:2]:
            if isinstance(msg, dict):
                content = msg.get("content", "")
                if isinstance(content, str):
                    parts.append(content)
                elif isinstance(content, list):
                    parts.append(" ".join(str(p.get("text", "")) for p in content if isinstance(p, dict)))
        text = "".join(parts)[:prefix_chars]
        if text:
            return text
    prompt = str(data.get("prompt", ""))[:prefix_chars]
    return prompt or "default"


class RouterState:
    """Thread-safe backend telemetry + routing decisions + Prometheus metrics."""

    def __init__(
        self,
        max_queue_delta: float = 2.0,
        max_kv_ratio: float = 0.85,
        vnodes: int = 64,
    ) -> None:
        self.max_queue_delta = max_queue_delta
        self.max_kv_ratio = max_kv_ratio
        self._lock = threading.Lock()
        self._pod_stats: dict[str, dict[str, float]] = {}
        self._ring = ConsistentHashRing(vnodes=vnodes)
        self._counts = {
            "primary_hit": 0,
            "spillover": 0,
            "single_pod": 0,
            "no_backend": 0,
        }

    def update_pods(self, fresh: dict[str, dict[str, float]]) -> None:
        with self._lock:
            self._pod_stats = dict(fresh)
            self._ring.rebuild(list(fresh.keys()))

    def pick_pod(self, prefix_key: str) -> tuple[str | None, str]:
        with self._lock:
            if not self._pod_stats:
                self._counts["no_backend"] += 1
                return None, "no_backend"
            ips = sorted(self._pod_stats.keys())
            if len(ips) == 1:
                self._counts["single_pod"] += 1
                return ips[0], "single_pod"
            primary = self._ring.get_node(prefix_key) or ips[0]
            p_stat = self._pod_stats[primary]
            best = min(ips, key=lambda ip: (self._pod_stats[ip]["waiting"], self._pod_stats[ip]["kv"]))
            b_stat = self._pod_stats[best]
            if p_stat["waiting"] <= b_stat["waiting"] + self.max_queue_delta and p_stat["kv"] < self.max_kv_ratio:
                self._counts["primary_hit"] += 1
                return primary, "primary_hit"
            self._counts["spillover"] += 1
            return best, "spillover"

    def render_prometheus_metrics(self) -> str:
        with self._lock:
            lines = [
                "# HELP kv_router_requests_total Total routed requests by routing outcome.",
                "# TYPE kv_router_requests_total counter",
            ]
            for outcome, count in sorted(self._counts.items()):
                lines.append(f'kv_router_requests_total{{outcome="{outcome}"}} {count}')
            lines.extend(
                [
                    "# HELP kv_router_healthy_backends Number of healthy discovered vLLM backend pods.",
                    "# TYPE kv_router_healthy_backends gauge",
                    f"kv_router_healthy_backends {len(self._pod_stats)}",
                    "# HELP kv_router_backend_waiting_requests Last scraped waiting queue depth per backend pod.",
                    "# TYPE kv_router_backend_waiting_requests gauge",
                ]
            )
            for ip, stat in sorted(self._pod_stats.items()):
                lines.append(f'kv_router_backend_waiting_requests{{pod="{ip}"}} {stat["waiting"]}')
            lines.extend(
                [
                    "# HELP kv_router_backend_kv_cache_usage_ratio Last scraped KV cache usage ratio per backend pod.",
                    "# TYPE kv_router_backend_kv_cache_usage_ratio gauge",
                ]
            )
            for ip, stat in sorted(self._pod_stats.items()):
                lines.append(f'kv_router_backend_kv_cache_usage_ratio{{pod="{ip}"}} {stat["kv"]}')
            return "\n".join(lines) + "\n"


def run_server() -> None:
    headless = os.environ["VLLM_HEADLESS_HOST"]
    vllm_port = int(os.environ.get("VLLM_PORT", "8000"))
    listen_port = int(os.environ.get("LISTEN_PORT", "8000"))
    prefix_chars = int(os.environ.get("PREFIX_CHARS", "1024"))
    state = RouterState()

    def discover_and_poll() -> None:
        while True:
            try:
                ips = sorted(
                    {r[4][0] for r in socket.getaddrinfo(headless, vllm_port, socket.AF_INET, socket.SOCK_STREAM)}
                )
            except OSError:
                ips = []
            fresh: dict[str, dict[str, float]] = {}
            for ip in ips:
                try:
                    with urllib.request.urlopen(f"http://{ip}:{vllm_port}/metrics", timeout=1.5) as resp:
                        text = resp.read().decode("utf-8", "ignore")
                    waiting, kv = parse_vllm_metrics(text)
                    fresh[ip] = {"waiting": waiting, "kv": kv, "ts": time.time()}
                except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                    continue
            if fresh:
                state.update_pods(fresh)
            time.sleep(2.0)

    class ProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: object) -> None:
            return

        def _forward(self) -> None:
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
                return
            if self.path == "/metrics":
                payload = state.render_prometheus_metrics().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            pkey = extract_prefix_key(body, self.headers, prefix_chars=prefix_chars) if body else "get"
            target, outcome = state.pick_pod(pkey)
            if not target:
                self.send_error(503, "No healthy vLLM pods")
                return

            fwd_headers = {
                k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection", "transfer-encoding")
            }
            conn = http.client.HTTPConnection(target, vllm_port, timeout=300)
            try:
                conn.request(self.command, self.path, body=body if body else None, headers=fwd_headers)
                resp = conn.getresponse()
                self.send_response(resp.status, resp.reason)
                is_chunked = False
                for k, v in resp.getheaders():
                    kl = k.lower()
                    if kl in ("connection", "keep-alive", "transfer-encoding"):
                        if kl == "transfer-encoding" and "chunked" in v.lower():
                            is_chunked = True
                        continue
                    self.send_header(k, v)
                self.send_header("X-Routed-Pod", target)
                self.send_header("X-Router-Outcome", outcome)
                self.send_header("Connection", "close")
                self.end_headers()
                while True:
                    chunk = resp.read(4096) if not is_chunked else resp.read1(4096)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                conn.close()

        def do_GET(self) -> None:
            self._forward()

        def do_POST(self) -> None:
            self._forward()

    threading.Thread(target=discover_and_poll, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", listen_port), ProxyHandler).serve_forever()


if __name__ == "__main__":
    run_server()
