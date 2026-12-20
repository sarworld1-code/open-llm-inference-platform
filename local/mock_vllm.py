#!/usr/bin/env python3
"""Lightweight OpenAI-compatible vLLM simulator for Tier 0 ($0) local learning.

Simulates prefill (TTFT), streaming decode (ITL), prefix-cache hits, KV cache pressure,
max_model_len=4096 validation (HTTP 400), and exports real vLLM + 4-GPU DCGM Prometheus metrics.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from collections import OrderedDict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_ID = os.environ.get("MOCK_MODEL_ID", "Qwen/Qwen2.5-7B-Instruct")
MAX_MODEL_LEN = int(os.environ.get("MOCK_MAX_MODEL_LEN", "4096"))
MAX_CONCURRENT = int(os.environ.get("MOCK_MAX_CONCURRENT", "16"))
TP_SIZE = int(os.environ.get("MOCK_TP_SIZE", "4"))
PORT = int(os.environ.get("PORT", "8000"))

TTFT_BUCKETS = [0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0]
ITL_BUCKETS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0]
E2E_BUCKETS = [0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0]


class Histogram:
    def __init__(self, buckets: list[float]) -> None:
        self.buckets = buckets
        self.counts = [0] * (len(buckets) + 1)
        self.sum = 0.0
        self.total = 0

    def observe(self, val: float) -> None:
        self.sum += val
        self.total += 1
        for i, b in enumerate(self.buckets):
            if val <= b:
                self.counts[i] += 1
        self.counts[-1] += 1

    def render(self, name: str, labels: str) -> list[str]:
        out = [f"# TYPE {name} histogram"]
        for i, b in enumerate(self.buckets):
            out.append(f'{name}_bucket{{{labels},le="{b}"}} {self.counts[i]}')
        out.append(f'{name}_bucket{{{labels},le="+Inf"}} {self.counts[-1]}')
        out.append(f"{name}_sum{{{labels}}} {self.sum:.6f}")
        out.append(f"{name}_count{{{labels}}} {self.total}")
        return out


class EngineState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.sem = threading.Semaphore(MAX_CONCURRENT)
        self.running = 0
        self.waiting = 0
        self.prompt_tokens = 0
        self.gen_tokens = 0
        self.prefix_hits = 0
        self.prefix_total = 0
        self.prefix_cache: OrderedDict[str, float] = OrderedDict()
        self.ttft = Histogram(TTFT_BUCKETS)
        self.itl = Histogram(ITL_BUCKETS)
        self.e2e = Histogram(E2E_BUCKETS)

    def check_prefix(self, text: str) -> bool:
        key = hashlib.sha256(text[:160].encode("utf-8", errors="ignore")).hexdigest()
        with self.lock:
            self.prefix_total += 1
            hit = key in self.prefix_cache
            if hit:
                self.prefix_hits += 1
                self.prefix_cache.move_to_end(key)
            else:
                self.prefix_cache[key] = time.time()
                if len(self.prefix_cache) > 128:
                    self.prefix_cache.popitem(last=False)
            return hit

    def render_metrics(self) -> str:
        with self.lock:
            lbl = f'model_name="{MODEL_ID}"'
            kv_perc = min(0.98, (self.running * 0.055) + (self.waiting * 0.02))
            hit_rate = (self.prefix_hits / self.prefix_total) if self.prefix_total else 0.0
            gpu_util = min(99.0, self.running * 14.0 + (20.0 if self.waiting else 0.0))
            mem_bw = min(98.0, self.running * 18.0)
            lines = [
                "# TYPE vllm:num_requests_running gauge",
                f"vllm:num_requests_running{{{lbl}}} {self.running}",
                "# TYPE vllm:num_requests_waiting gauge",
                f"vllm:num_requests_waiting{{{lbl}}} {self.waiting}",
                "# TYPE vllm:num_requests_swapped gauge",
                f"vllm:num_requests_swapped{{{lbl}}} 0",
                "# TYPE vllm:num_preemptions_total counter",
                f"vllm:num_preemptions_total{{{lbl}}} 0",
                "# TYPE vllm:request_success_total counter",
                f'vllm:request_success_total{{{lbl},finished_reason="stop"}} {self.e2e.total}',
                "# TYPE vllm:gpu_cache_usage_perc gauge",
                f"vllm:gpu_cache_usage_perc{{{lbl}}} {kv_perc:.4f}",
                "# TYPE vllm:gpu_prefix_cache_hit_rate gauge",
                f"vllm:gpu_prefix_cache_hit_rate{{{lbl}}} {hit_rate:.4f}",
                "# TYPE vllm:prompt_tokens_total counter",
                f"vllm:prompt_tokens_total{{{lbl}}} {self.prompt_tokens}",
                "# TYPE vllm:generation_tokens_total counter",
                f"vllm:generation_tokens_total{{{lbl}}} {self.gen_tokens}",
            ]
            lines += self.ttft.render("vllm:time_to_first_token_seconds", lbl)
            lines += self.itl.render("vllm:time_per_output_token_seconds", lbl)
            lines += self.e2e.render("vllm:e2e_request_latency_seconds", lbl)
            lines += ["# TYPE DCGM_FI_DEV_GPU_UTIL gauge"]
            for g in range(TP_SIZE):
                lines.append(f'DCGM_FI_DEV_GPU_UTIL{{gpu="{g}",modelName="Simulated-T4-TP{TP_SIZE}",pod="mock-vllm"}} {gpu_util:.1f}')
            lines += ["# TYPE DCGM_FI_DEV_MEM_COPY_UTIL gauge"]
            for g in range(TP_SIZE):
                lines.append(f'DCGM_FI_DEV_MEM_COPY_UTIL{{gpu="{g}",modelName="Simulated-T4-TP{TP_SIZE}",pod="mock-vllm"}} {mem_bw:.1f}')
            lines += ["# TYPE DCGM_FI_DEV_FB_USED gauge"]
            for g in range(TP_SIZE):
                lines.append(f'DCGM_FI_DEV_FB_USED{{gpu="{g}",modelName="Simulated-T4-TP{TP_SIZE}",pod="mock-vllm"}} 13250')
            return "\n".join(lines) + "\n"


STATE = EngineState()
SAMPLE_WORDS = [
    "PagedAttention", "manages", "KV", "cache", "blocks", "cleanly", "across",
    "continuous", "batches", "while", "chunked", "prefill", "protects",
    "streaming", "decode", "latency", "on", "every", "GPU", "rank.",
]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[mock-vllm] {self.address_string()} - {fmt % args}", flush=True)

    def _send_json(self, obj: dict, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json({"status": "ok"})
        elif self.path == "/metrics":
            raw = STATE.render_metrics().encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif self.path == "/v1/models":
            self._send_json({"object": "list", "data": [{"id": MODEL_ID, "object": "model"}]})
        else:
            self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if self.path != "/v1/chat/completions":
            self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        messages = body.get("messages") or []
        prompt_text = " ".join(str(m.get("content", "")) for m in messages)
        prompt_toks = max(8, len(prompt_text) // 4)
        max_tokens = max(1, min(1024, int(body.get("max_tokens", 64))))
        stream = bool(body.get("stream", False))

        if prompt_toks + max_tokens > MAX_MODEL_LEN:
            self._send_json(
                {
                    "error": {
                        "message": f"This model's maximum context length is {MAX_MODEL_LEN} tokens. However, you requested {prompt_toks + max_tokens} tokens.",
                        "type": "invalid_request_error",
                    }
                },
                HTTPStatus.BAD_REQUEST,
            )
            return

        t0 = time.perf_counter()
        with STATE.lock:
            STATE.waiting += 1
        STATE.sem.acquire()
        with STATE.lock:
            STATE.waiting -= 1
            STATE.running += 1
            STATE.prompt_tokens += prompt_toks

        try:
            prefix_hit = STATE.check_prefix(prompt_text)
            prefill_s = (0.04 + prompt_toks * 0.00018) * (0.25 if prefix_hit else 1.0)
            time.sleep(min(2.5, prefill_s))
            ttft_s = time.perf_counter() - t0
            with STATE.lock:
                STATE.ttft.observe(ttft_s)

            req_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
            out_tokens = [SAMPLE_WORDS[i % len(SAMPLE_WORDS)] + " " for i in range(max_tokens)]
            created = int(time.time())

            if stream:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                for tok in out_tokens:
                    t_step = time.perf_counter()
                    itl_s = 0.014 + (STATE.running * 0.0012)
                    time.sleep(min(0.15, itl_s))
                    chunk = {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": created,
                        "model": MODEL_ID,
                        "choices": [{"index": 0, "delta": {"content": tok}, "finish_reason": None}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                    with STATE.lock:
                        STATE.gen_tokens += 1
                        STATE.itl.observe(time.perf_counter() - t_step)
                done_chunk = {
                    "id": req_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": MODEL_ID,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": prompt_toks,
                        "completion_tokens": len(out_tokens),
                        "total_tokens": prompt_toks + len(out_tokens),
                    },
                }
                self.wfile.write(f"data: {json.dumps(done_chunk)}\n\ndata: [DONE]\n\n".encode())
                self.wfile.flush()
            else:
                time.sleep(min(2.0, len(out_tokens) * 0.012))
                with STATE.lock:
                    STATE.gen_tokens += len(out_tokens)
                self._send_json(
                    {
                        "id": req_id,
                        "object": "chat.completion",
                        "created": created,
                        "model": MODEL_ID,
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "".join(out_tokens).strip()},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {
                            "prompt_tokens": prompt_toks,
                            "completion_tokens": len(out_tokens),
                            "total_tokens": prompt_toks + len(out_tokens),
                        },
                    }
                )
            with STATE.lock:
                STATE.e2e.observe(time.perf_counter() - t0)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with STATE.lock:
                STATE.running -= 1
            STATE.sem.release()


if __name__ == "__main__":
    print(f"[mock-vllm] Serving {MODEL_ID} (max_model_len={MAX_MODEL_LEN}, TP={TP_SIZE}) on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
