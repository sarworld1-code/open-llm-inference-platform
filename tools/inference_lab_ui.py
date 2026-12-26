#!/usr/bin/env python3
"""Portable LLM Inference Field Guide & Live Load Runner (stdlib-only).

Combines the full 33-scenario production & bleeding-edge inference catalog (inline repo
config snippets, VS Code & GitHub links, expandable metric deep-dive playbooks, and
deep-linked Grafana/Loki/Tempo/PromQL observation checklists) with a slick light/dark
UI, live Prometheus KPI strip, Quick Chat tester, and live-streaming Load + Loki logs.
Works identically on macOS, Linux, and Windows.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from lab_catalog import build_scenarios, resolve_detail

REPO_ROOT = TOOLS_DIR.parent
BENCHMARK_SCRIPT = REPO_ROOT / "benchmarks" / "llm_load_test.py"

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://127.0.0.1:4000").rstrip("/")
GATEWAY_API_KEY = os.environ.get("GATEWAY_API_KEY", "sk-local-dev-key")
GRAFANA_URL = os.environ.get("GRAFANA_URL", "http://127.0.0.1:3000").rstrip("/")
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://127.0.0.1:9090").rstrip("/")
GRAFANA_USER = os.environ.get("GRAFANA_USER", "admin")
GRAFANA_PASS = os.environ.get("GRAFANA_PASS", "change-me-local")


def _build_catalog() -> list[dict[str, Any]]:
    scenarios = build_scenarios(REPO_ROOT, GRAFANA_URL, PROMETHEUS_URL)
    for sc in scenarios:
        for row in sc.get("look", []):
            row["detail"] = resolve_detail(row)
    return scenarios


SCENARIOS: list[dict[str, Any]] = _build_catalog()


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def detect_served_model() -> str:
    req = urllib.request.Request(
        f"{GATEWAY_URL}/v1/models",
        headers={"Authorization": f"Bearer {GATEWAY_API_KEY}"},
    )
    try:
        with _opener().open(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8")).get("data") or []
            if data and isinstance(data[0], dict) and data[0].get("id"):
                return str(data[0]["id"])
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError):
        return os.environ.get("DEFAULT_MODEL", "local-qwen-7b")
    return os.environ.get("DEFAULT_MODEL", "local-qwen-7b")


def read_config_snippet(rel_path: str, start: int, end: int) -> dict[str, Any]:
    if not rel_path:
        return {"error": "Missing path"}
    target = (REPO_ROOT / rel_path).resolve()
    try:
        target.relative_to(REPO_ROOT.resolve())
    except ValueError:
        return {"error": "Invalid path outside repository"}
    if not target.is_file():
        return {"error": f"File not found: {rel_path}"}
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    s = max(1, start)
    e = min(len(lines), max(s, end))
    numbered = "\n".join(f"{i:4d} | {lines[i - 1]}" for i in range(s, e + 1))
    return {"path": rel_path, "start": s, "end": e, "content": numbered}


def _prom_scalar(query: str) -> float | None:
    qs = urllib.parse.urlencode({"query": query})
    try:
        with _opener().open(f"{PROMETHEUS_URL}/api/v1/query?{qs}", timeout=2) as resp:
            res = json.loads(resp.read().decode("utf-8")).get("data", {}).get("result", [])
            if res:
                return float(res[0]["value"][1])
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError):
        return None
    return None


def fetch_live_metrics() -> dict[str, Any]:
    tok_s = _prom_scalar("sum(rate(vllm:generation_tokens_total[1m]))")
    running = _prom_scalar("sum(vllm:num_requests_running)")
    waiting = _prom_scalar("sum(vllm:num_requests_waiting)")
    kv_pct = _prom_scalar("(max(vllm:kv_cache_usage_perc) or max(vllm:gpu_cache_usage_perc)) * 100")
    prefix_pct = _prom_scalar(
        "((sum(rate(vllm:prefix_cache_hits_total[2m])) / clamp_min(sum(rate(vllm:prefix_cache_queries_total[2m])), 1)) or max(vllm:gpu_prefix_cache_hit_rate)) * 100"
    )
    gpus: list[dict[str, Any]] = []
    try:
        qs = urllib.parse.urlencode({"query": "(DCGM_FI_DEV_GPU_UTIL_RATIO * 100) or DCGM_FI_DEV_GPU_UTIL"})
        with _opener().open(f"{PROMETHEUS_URL}/api/v1/query?{qs}", timeout=2) as resp:
            res = json.loads(resp.read().decode("utf-8")).get("data", {}).get("result", [])
            for item in res:
                gpus.append({"gpu": item.get("metric", {}).get("gpu", "0"), "util": round(float(item["value"][1]), 1)})
            gpus.sort(key=lambda x: str(x["gpu"]))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError):
        gpus = []
    return {
        "ok": tok_s is not None or running is not None,
        "model": detect_served_model(),
        "tok_s": round(tok_s or 0.0, 1),
        "running": int(running or 0),
        "waiting": int(waiting or 0),
        "kv_pct": round(kv_pct or 0.0, 1),
        "prefix_pct": round(prefix_pct or 0.0, 1),
        "gpus": gpus,
    }


def run_quick_chat(prompt: str, max_tokens: int = 96) -> dict[str, Any]:
    model = detect_served_model()
    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max(8, min(512, max_tokens)),
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{GATEWAY_URL}/v1/chat/completions",
        data=payload,
        headers={"Authorization": f"Bearer {GATEWAY_API_KEY}", "Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with _opener().open(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        ms = round((time.perf_counter() - t0) * 1000, 1)
        reply = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        return {"ok": True, "model": model, "latency_ms": ms, "reply": reply, "usage": usage}
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError) as exc:
        return {"ok": False, "model": model, "latency_ms": round((time.perf_counter() - t0) * 1000, 1), "error": str(exc)}


def fetch_loki_logs(app: str = "all", limit: int = 80) -> dict[str, Any]:
    allowed = {"vllm", "litellm", "inference-router", "litellm-redis"}
    logql = f'{{namespace="llm", app="{app}"}}' if app in allowed else '{namespace="llm"}'
    now_ns = int(time.time() * 1_000_000_000)
    start_ns = now_ns - 600 * 1_000_000_000
    qs = urllib.parse.urlencode(
        {"query": logql, "start": str(start_ns), "end": str(now_ns), "limit": str(limit), "direction": "BACKWARD"}
    )
    url = f"{GRAFANA_URL}/api/datasources/proxy/uid/loki/loki/api/v1/query_range?{qs}"
    token = base64.b64encode(f"{GRAFANA_USER}:{GRAFANA_PASS}".encode()).decode("ascii")
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})
    try:
        with _opener().open(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        entries: list[tuple[int, str]] = []
        for stream in data.get("data", {}).get("result", []):
            labels = stream.get("stream", {})
            pod = labels.get("pod") or labels.get("app") or "llm"
            for ts_str, line in stream.get("values", []):
                ts_ns = int(ts_str)
                ts_fmt = datetime.fromtimestamp(ts_ns / 1_000_000_000, tz=timezone.utc).astimezone().strftime("%H:%M:%S")
                entries.append((ts_ns, f"[{ts_fmt}] [{pod}] {line}"))
        entries.sort(key=lambda x: x[0])
        text = "\n".join(line for _, line in entries[-limit:]) or (
            f"(no Loki pod logs in last 10m for {logql} — in Local Docker mode use the Live Load Log tab or docker compose logs)"
        )
        return {"time": time.strftime("%H:%M:%S"), "ok": True, "query": logql, "text": text}
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError, KeyError) as exc:
        return {"time": time.strftime("%H:%M:%S"), "ok": False, "query": logql, "text": f"Loki unreachable via {GRAFANA_URL} ({exc})."}


class LoadRunner:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: subprocess.Popen[str] | None = None
        self.lines: deque[str] = deque(maxlen=500)
        self.status: dict[str, Any] = {"state": "idle", "message": "Ready", "time": "", "model": ""}

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return dict(self.status)

    def log_snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "time": time.strftime("%H:%M:%S"),
                "state": self.status.get("state", "idle"),
                "text": "\n".join(self.lines)
                or "Click 'Run Load' above to stream real-time TTFT, ITL, throughput, and $/1M token benchmarks.",
            }

    def start(self, body: dict[str, Any]) -> dict[str, Any]:
        self.stop()
        model = detect_served_model()
        mode = "staged" if body.get("mode") == "staged" else "custom"
        cmd = [
            sys.executable,
            "-u",
            str(BENCHMARK_SCRIPT),
            "--url",
            f"{GATEWAY_URL}/v1/chat/completions",
            "--model",
            model,
            "--api-key",
            GATEWAY_API_KEY,
            "--prompt-chunks",
            str(max(1, min(85, int(body.get("promptChunks", 12))))),
        ]
        if mode == "staged":
            cmd += [
                "--concurrency-mult",
                f"{max(0.25, min(3.0, float(body.get('concurrencyMult', 1.0)))):.2f}",
                "--scale",
                f"{max(0.1, min(2.0, float(body.get('durationScale', 0.5)))):.2f}",
            ]
        else:
            cmd += [
                "--custom",
                "--stage-name",
                str(body.get("stageName") or "custom"),
                "--concurrency",
                str(max(1, min(120, int(body.get("concurrency", 8))))),
                "--duration",
                str(max(10, min(600, int(body.get("duration", 45))))),
                "--long-prompt-prob",
                f"{max(0.0, min(1.0, float(body.get('longPromptProb', 0.0)))):.2f}",
                "--max-tokens",
                str(max(16, min(1024, int(body.get("maxTokens", 128))))),
            ]
        if body.get("sharedPrefix"):
            cmd.append("--shared-prefix")
        if body.get("arrivalMode") == "poisson":
            cmd += ["--arrival-mode", "poisson", "--target-rps", f"{max(0.2, min(30.0, float(body.get('targetRps', 3.0)))):.1f}"]
        if body.get("maxTokensMode") == "lognormal":
            cmd += ["--max-tokens-mode", "lognormal"]
        cancel_prob = max(0.0, min(0.8, float(body.get("cancelProb", 0.0))))
        if cancel_prob > 0.0:
            cmd += ["--cancel-prob", f"{cancel_prob:.2f}"]

        with self.lock:
            self.lines.clear()
            self.lines.append(f"$ {' '.join(cmd)}")
            self.status = {
                "state": "running",
                "message": f"Streaming {body.get('stageName') or mode} -> {model}",
                "time": time.strftime("%H:%M:%S"),
                "model": model,
            }

        def _worker() -> None:
            try:
                popen_kwargs: dict[str, Any] = {
                    "cwd": str(REPO_ROOT),
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.STDOUT,
                    "text": True,
                    "bufsize": 1,
                }
                if os.name == "nt":
                    popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                p = subprocess.Popen(cmd, **popen_kwargs)
                with self.lock:
                    self.proc = p
                assert p.stdout is not None
                for raw_line in p.stdout:
                    with self.lock:
                        self.lines.append(raw_line.rstrip())
                rc = p.wait()
                with self.lock:
                    self.proc = None
                    self.status["time"] = time.strftime("%H:%M:%S")
                    if self.status["state"] == "stopped":
                        return
                    self.status["state"] = "done" if rc == 0 else "error"
                    self.status["message"] = "Completed cleanly." if rc == 0 else f"Exited with code {rc}"
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                with self.lock:
                    self.proc = None
                    self.lines.append(f"ERROR: {exc}")
                    self.status["state"] = "error"
                    self.status["message"] = str(exc)

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "model": model}

    def stop(self) -> dict[str, Any]:
        with self.lock:
            p = self.proc
            self.proc = None
            if p and p.poll() is None:
                p.terminate()
                self.lines.append("--- stopped by user ---")
                self.status["state"] = "stopped"
                self.status["message"] = "Stopped."
                self.status["time"] = time.strftime("%H:%M:%S")
        return {"ok": True}


HTML_PAGE = r"""<!doctype html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Open LLM Inference Field Guide &amp; Lab</title>
<style>
  :root {
    --font-sans: -apple-system, BlinkMacSystemFont, "Inter", ui-sans-serif, system-ui, sans-serif;
    --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    --bg: #fbfbfd;
    --surface: #ffffff;
    --surface-subtle: #f4f5f8;
    --border: #e5e7eb;
    --border-strong: #d1d5db;
    --text: #111827;
    --muted: #6b7280;
    --console-bg: #0f172a;
    --console-text: #e2e8f0;
    --shadow-sm: 0 1px 2px rgba(17,24,39,.05);
    --shadow-hover: 0 14px 30px -14px rgba(17,24,39,.16);
    --blue: #2563eb; --blue-bg: #eff6ff; --blue-bd: #bfdbfe;
    --violet: #7c3aed; --violet-bg: #f5f3ff; --violet-bd: #ddd6fe;
    --emerald: #059669; --emerald-bg: #ecfdf5; --emerald-bd: #a7f3d0;
    --amber: #d97706; --amber-bg: #fffbeb; --amber-bd: #fde68a;
    --rose: #e11d48; --rose-bg: #fff1f2; --rose-bd: #fecdd3;
    --cyan: #0891b2; --cyan-bg: #ecfeff; --cyan-bd: #a5f3fc;
  }
  html[data-theme="dark"] {
    --bg: #09090b;
    --surface: #121216;
    --surface-subtle: #18181d;
    --border: #27272a;
    --border-strong: #3f3f46;
    --text: #f4f4f5;
    --muted: #a1a1aa;
    --console-bg: #060608;
    --console-text: #e4e4e7;
    --shadow-sm: 0 1px 2px rgba(0,0,0,.4);
    --shadow-hover: 0 14px 30px -14px rgba(0,0,0,.75);
    --blue: #60a5fa; --blue-bg: rgba(59,130,246,.14); --blue-bd: rgba(59,130,246,.32);
    --violet: #a78bfa; --violet-bg: rgba(139,92,246,.14); --violet-bd: rgba(139,92,246,.32);
    --emerald: #34d399; --emerald-bg: rgba(16,185,129,.14); --emerald-bd: rgba(16,185,129,.32);
    --amber: #fbbf24; --amber-bg: rgba(245,158,11,.14); --amber-bd: rgba(245,158,11,.32);
    --rose: #fb7185; --rose-bg: rgba(244,63,94,.14); --rose-bd: rgba(244,63,94,.32);
    --cyan: #22d3ee; --cyan-bg: rgba(6,182,212,.14); --cyan-bd: rgba(6,182,212,.32);
  }
  * { box-sizing: border-box; }
  html { scroll-behavior: smooth; }
  body {
    margin: 0; font-family: var(--font-sans); background: var(--bg); color: var(--text);
    letter-spacing: -0.011em; -webkit-font-smoothing: antialiased; min-height: 100vh; font-size: 13.5px;
  }
  @keyframes streamIn { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: translateY(0); } }
  @keyframes pulseRing { 0% { box-shadow: 0 0 0 0 rgba(16,185,129,.55); } 70% { box-shadow: 0 0 0 8px rgba(16,185,129,0); } 100% { box-shadow: 0 0 0 0 rgba(16,185,129,0); } }
  .stream-block { animation: streamIn 240ms cubic-bezier(.25,.1,.25,1) both; }

  header.topbar {
    position: sticky; top: 0; z-index: 30;
    backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
    background: color-mix(in srgb, var(--bg) 84%, transparent);
    border-bottom: 1px solid var(--border);
    padding: 11px 24px; display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap;
  }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 16px; }
  .brand-mark {
    height: 30px; padding: 0 11px; border-radius: 9px;
    background: linear-gradient(135deg, #2563eb, #7c3aed, #ec4899);
    display: inline-flex; align-items: center; justify-content: center; color: #fff; font-size: 12px; font-weight: 800;
    letter-spacing: 0.05em; text-transform: uppercase;
    box-shadow: 0 4px 12px rgba(124,58,237,.35);
  }
  .nav-pills { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .pill-link, .theme-btn {
    display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border-radius: 999px;
    font-size: 12px; font-weight: 600; text-decoration: none; color: var(--text);
    background: var(--surface); border: 1px solid var(--border); cursor: pointer;
    transition: transform .16s ease, box-shadow .16s ease, border-color .16s ease;
  }
  .pill-link:hover, .theme-btn:hover { transform: translateY(-1px); border-color: var(--blue); box-shadow: var(--shadow-sm); }
  .model-pill { background: var(--violet-bg); border-color: var(--violet-bd); color: var(--violet); }

  .shell { max-width: 1440px; margin: 0 auto; padding: 18px 24px 48px; }
  .kpi-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; margin-bottom: 18px; }
  @media (max-width: 1040px) { .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .kpi-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 13px 16px;
    box-shadow: var(--shadow-sm); transition: transform .2s ease, box-shadow .2s ease;
  }
  .kpi-card:hover { transform: translateY(-2px); box-shadow: var(--shadow-hover); }
  .kpi-lbl { font-size: 11px; font-weight: 700; color: var(--muted); display: flex; align-items: center; gap: 6px; text-transform: uppercase; letter-spacing: .04em; }
  .kpi-val { font-size: 23px; font-weight: 750; margin-top: 5px; font-variant-numeric: tabular-nums; }
  .kpi-sub { font-size: 11px; color: var(--muted); margin-top: 3px; }
  .bar-track { height: 6px; background: var(--surface-subtle); border-radius: 999px; overflow: hidden; margin-top: 7px; }
  .bar-fill { height: 100%; border-radius: 999px; transition: width .35s ease; background: linear-gradient(90deg, #2563eb, #7c3aed); }
  .gpu-bars { display: flex; gap: 5px; margin-top: 7px; align-items: flex-end; height: 22px; }
  .gpu-bar-col { flex: 1; background: var(--surface-subtle); border-radius: 4px; height: 100%; display: flex; align-items: flex-end; overflow: hidden; }
  .gpu-bar-col span { width: 100%; background: linear-gradient(180deg, #10b981, #2563eb); border-radius: 4px; transition: height .35s ease; }

  .workspace { display: grid; grid-template-columns: 340px minmax(0, 1fr); gap: 18px; align-items: start; }
  @media (max-width: 980px) { .workspace { grid-template-columns: 1fr; } }

  /* Sidebar */
  aside.side-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 13px;
    box-shadow: var(--shadow-sm); position: sticky; top: 70px; max-height: calc(100vh - 88px); display: flex; flex-direction: column;
  }
  .search-input {
    width: 100%; padding: 8px 11px; border-radius: 10px; border: 1px solid var(--border);
    background: var(--surface-subtle); color: var(--text); font-family: var(--font-sans); font-size: 12.5px; margin-bottom: 8px;
  }
  .search-input:focus { outline: none; border-color: var(--blue); }
  .filter-row { display: flex; gap: 5px; flex-wrap: wrap; margin-bottom: 8px; padding-bottom: 8px; border-bottom: 1px solid var(--border); }
  .flt-btn {
    border: 1px solid var(--border); background: var(--surface-subtle); color: var(--muted);
    font-size: 11px; font-weight: 650; padding: 4px 8px; border-radius: 999px; cursor: pointer;
  }
  .flt-btn.active { background: var(--blue-bg); border-color: var(--blue-bd); color: var(--blue); }
  .side-scroll { overflow: auto; flex: 1; padding-right: 2px; }
  .group-lbl { font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 12px 6px 5px; }
  .group-lbl:first-child { margin-top: 2px; }
  .sc-btn {
    width: 100%; text-align: left; background: transparent; border: 1px solid transparent; color: var(--text);
    padding: 7px 9px; border-radius: 10px; cursor: pointer; margin-bottom: 3px; font-size: 12px; font-weight: 500;
    display: flex; align-items: center; justify-content: space-between; gap: 6px;
    transition: background .12s ease, border-color .12s ease;
  }
  .sc-btn:hover { background: var(--surface-subtle); }
  .sc-btn.active { background: var(--blue-bg); border-color: var(--blue-bd); color: var(--blue); font-weight: 650; }
  .sc-left { display: flex; align-items: center; gap: 7px; min-width: 0; }
  .sc-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .t-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
  .t-blue { background: var(--blue); } .t-violet { background: var(--violet); } .t-emerald { background: var(--emerald); }
  .t-amber { background: var(--amber); } .t-rose { background: var(--rose); } .t-cyan { background: var(--cyan); }
  .chip { font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 999px; border: 1px solid transparent; text-transform: uppercase; letter-spacing: .03em; flex-shrink: 0; }
  .chip-blue { background: var(--blue-bg); color: var(--blue); border-color: var(--blue-bd); }
  .chip-violet { background: var(--violet-bg); color: var(--violet); border-color: var(--violet-bd); }
  .chip-emerald { background: var(--emerald-bg); color: var(--emerald); border-color: var(--emerald-bd); }
  .chip-amber { background: var(--amber-bg); color: var(--amber); border-color: var(--amber-bd); }
  .chip-rose { background: var(--rose-bg); color: var(--rose); border-color: var(--rose-bd); }
  .chip-cyan { background: var(--cyan-bg); color: var(--cyan); border-color: var(--cyan-bd); }

  /* Cards */
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 18px 20px;
    margin-bottom: 16px; box-shadow: var(--shadow-sm);
  }
  .hero-card {
    background: linear-gradient(135deg, color-mix(in srgb, var(--blue-bg) 50%, var(--surface)), var(--surface) 60%, color-mix(in srgb, var(--violet-bg) 40%, var(--surface)));
  }
  .hero-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
  h2.sc-title { margin: 0; font-size: 20px; font-weight: 750; letter-spacing: -0.02em; }
  .meta-list { display: grid; gap: 7px; margin-top: 10px; font-size: 13px; line-height: 1.5; }
  .meta-row { display: flex; gap: 10px; align-items: baseline; }
  .meta-key { font-weight: 700; color: var(--muted); min-width: 78px; font-size: 11px; text-transform: uppercase; letter-spacing: .04em; }
  .note-box {
    margin-top: 12px; padding: 10px 12px; border-radius: 10px; background: var(--amber-bg);
    border: 1px solid var(--amber-bd); color: var(--text); font-size: 12.5px; line-height: 1.45;
  }
  .info-banner {
    padding: 9px 12px; border-radius: 10px; background: var(--surface-subtle);
    border: 1px solid var(--border); color: var(--muted); font-size: 12px; margin-bottom: 12px;
  }
  .section-label { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 16px 0 8px; }
  .obs-list { margin: 0 0 4px 18px; padding: 0; font-size: 13px; line-height: 1.55; }
  .obs-list li { margin-bottom: 4px; }

  /* Configs + Inline Snippet Viewer */
  .cfg-list { display: flex; flex-direction: column; gap: 7px; }
  .cfg-row {
    display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
    padding: 9px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface-subtle);
  }
  .cfg-path { font-family: var(--font-mono); font-size: 12px; font-weight: 650; }
  .cfg-note { font-size: 11.5px; color: var(--muted); margin-top: 2px; }
  .cfg-actions { display: flex; gap: 6px; align-items: center; flex-shrink: 0; }
  .snippet-box {
    margin: -2px 0 4px 0; border: 1px solid #1e293b; border-radius: 10px;
    background: var(--console-bg); color: var(--console-text); padding: 12px;
  }
  .snippet-box pre { margin: 6px 0 0; font-family: var(--font-mono); font-size: 11.5px; max-height: 280px; overflow: auto; white-space: pre; line-height: 1.45; }

  /* Where to Look rows + Metric Deep-Dive */
  .look-row { padding: 11px 0; border-bottom: 1px solid var(--border); }
  .look-row:last-child { border-bottom: none; padding-bottom: 0; }
  .look-top { display: grid; grid-template-columns: 155px minmax(0, 1fr) auto; gap: 12px; align-items: start; }
  @media (max-width: 720px) { .look-top { grid-template-columns: 1fr; } }
  .tool-name { font-weight: 700; font-size: 12.5px; }
  .where-txt { font-size: 12.5px; font-weight: 600; }
  .watch-txt { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .cmd-row { display: flex; align-items: center; gap: 6px; margin-top: 6px; flex-wrap: wrap; }
  code.cmd {
    background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 7px;
    padding: 3px 8px; font-family: var(--font-mono); font-size: 11.5px; color: var(--text); word-break: break-all;
  }
  .mini-btn {
    background: var(--surface); border: 1px solid var(--border); color: var(--text);
    border-radius: 7px; padding: 3px 9px; font-size: 11px; font-weight: 600; cursor: pointer; text-decoration: none;
  }
  .mini-btn:hover { background: var(--surface-subtle); border-color: var(--blue); color: var(--blue); }
  .detail-box {
    margin-top: 8px; padding: 10px 12px; border-radius: 10px; background: var(--blue-bg);
    border: 1px solid var(--blue-bd); font-size: 12px; line-height: 1.5; display: none;
  }
  .detail-box.open { display: block; }
  .detail-grid { display: grid; gap: 5px; }
  .detail-grid b { color: var(--blue); }

  /* Load Controls */
  .controls-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-bottom: 14px; }
  .ctrl-box { background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 11px; padding: 9px 11px; }
  .ctrl-head { display: flex; justify-content: space-between; font-size: 11.5px; color: var(--muted); font-weight: 600; margin-bottom: 5px; }
  .ctrl-head b { color: var(--text); font-family: var(--font-mono); }
  select.ctrl-sel {
    width: 100%; background: var(--surface); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 5px 7px; font-size: 12px; font-weight: 600;
  }
  input[type=range] { width: 100%; accent-color: #2563eb; cursor: pointer; }
  .action-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .btn-group { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  button.btn-primary {
    background: linear-gradient(135deg, #2563eb, #7c3aed); color: #fff; border: none; border-radius: 10px;
    padding: 9px 17px; font-weight: 650; font-size: 13px; cursor: pointer;
    box-shadow: 0 6px 16px -4px rgba(37,99,235,.45); transition: transform .15s ease, filter .15s ease;
  }
  button.btn-primary:hover { transform: translateY(-1px); filter: brightness(1.06); }
  button.btn-ghost {
    background: var(--surface); color: var(--text); border: 1px solid var(--border); border-radius: 10px;
    padding: 8px 13px; font-weight: 600; font-size: 12.5px; cursor: pointer;
  }
  button.btn-ghost:hover { border-color: var(--border-strong); background: var(--surface-subtle); }
  button.btn-ghost.active { background: var(--blue-bg); border-color: var(--blue-bd); color: var(--blue); }
  .status-pill {
    display: inline-flex; align-items: center; gap: 8px; padding: 6px 12px; border-radius: 999px;
    background: var(--surface-subtle); border: 1px solid var(--border); font-size: 12px; font-weight: 600;
  }
  .status-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--muted); }
  .status-dot.running { background: #10b981; animation: pulseRing 1.6s infinite; }
  .status-dot.error { background: #e11d48; }
  .status-dot.done { background: #2563eb; }

  /* Console & Chat */
  .tabs-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
  pre.console {
    background: var(--console-bg); color: var(--console-text); border-radius: 12px; padding: 14px 16px;
    font-family: var(--font-mono); font-size: 11.5px; line-height: 1.5; max-height: 360px; overflow: auto;
    white-space: pre-wrap; margin: 0; border: 1px solid #1e293b;
  }
  .chat-box { display: none; }
  .chat-row { display: flex; gap: 10px; margin-bottom: 12px; }
  .chat-input {
    flex: 1; padding: 9px 13px; border-radius: 10px; border: 1px solid var(--border);
    background: var(--surface-subtle); color: var(--text); font-family: var(--font-sans); font-size: 13px;
  }
  .chat-out {
    background: var(--surface-subtle); border: 1px solid var(--border); border-radius: 12px;
    padding: 13px; font-size: 13px; line-height: 1.55; min-height: 84px; white-space: pre-wrap;
  }
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <div class="brand-mark">INFERENCE</div>
    <div>
      <div>Open LLM Inference Field Guide</div>
      <div style="font-size:11px;font-weight:500;color:var(--muted);">33 Concepts · Live Config Snippets · Load Runner &amp; LGTM Telemetry</div>
    </div>
  </div>
  <div class="nav-pills">
    <span class="pill-link model-pill" id="nav-model">Model: detecting...</span>
    <a class="pill-link" href="__GRAFANA_URL__/d/llm-vllm-inference" target="_blank">vLLM Dashboard</a>
    <a class="pill-link" href="__GRAFANA_URL__/d/k8s-gpu-cpu-obs" target="_blank">GPU Dashboard</a>
    <a class="pill-link" href="__GRAFANA_URL__/explore" target="_blank">Tempo &amp; Loki</a>
    <button class="theme-btn" id="theme-toggle" onclick="toggleTheme()">Dark</button>
  </div>
</header>

<div class="shell">
  <!-- Live Telemetry KPI Strip -->
  <section class="kpi-grid stream-block">
    <div class="kpi-card">
      <div class="kpi-lbl"><span class="t-dot t-blue"></span>Decode Throughput</div>
      <div class="kpi-val" id="k-toks">0.0 <span style="font-size:12px;color:var(--muted);font-weight:600;">tok/s</span></div>
      <div class="kpi-sub">1m rolling rate</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-lbl"><span class="t-dot t-violet"></span>Active / Queued</div>
      <div class="kpi-val"><span id="k-run">0</span> <span style="font-size:15px;color:var(--muted);">/</span> <span id="k-wait">0</span></div>
      <div class="kpi-sub">Running vs waiting batch</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-lbl"><span class="t-dot t-amber"></span>KV Cache Usage</div>
      <div class="kpi-val" id="k-kv">0.0%</div>
      <div class="bar-track"><div class="bar-fill" id="k-kv-bar" style="width:0%"></div></div>
    </div>
    <div class="kpi-card">
      <div class="kpi-lbl"><span class="t-dot t-emerald"></span>Prefix Cache Hit</div>
      <div class="kpi-val" id="k-pfx">0.0%</div>
      <div class="bar-track"><div class="bar-fill" id="k-pfx-bar" style="width:0%;background:linear-gradient(90deg,#059669,#0891b2);"></div></div>
    </div>
    <div class="kpi-card">
      <div class="kpi-lbl"><span class="t-dot t-cyan"></span>GPU Ranks (DCGM)</div>
      <div class="gpu-bars" id="k-gpus">
        <div class="gpu-bar-col"><span style="height:4%"></span></div>
        <div class="gpu-bar-col"><span style="height:4%"></span></div>
        <div class="gpu-bar-col"><span style="height:4%"></span></div>
        <div class="gpu-bar-col"><span style="height:4%"></span></div>
      </div>
      <div class="kpi-sub" id="k-gpu-sub">Waiting for metrics...</div>
    </div>
  </section>

  <div class="workspace">
    <aside class="side-card">
      <input class="search-input" id="search-box" placeholder="Search 33 concepts, metrics, tools..." oninput="renderSidebar()" />
      <div class="filter-row" id="filter-row"></div>
      <div class="side-scroll" id="sidebar"></div>
    </aside>

    <main>
      <!-- Scenario Field Guide Hero -->
      <section class="card hero-card stream-block">
        <div class="hero-top">
          <h2 class="sc-title" id="title"></h2>
          <div style="display:flex;gap:6px;align-items:center;">
            <span class="chip chip-blue" id="hero-group"></span>
            <span class="chip chip-emerald" id="hero-avail"></span>
          </div>
        </div>
        <div class="meta-list">
          <div class="meta-row"><span class="meta-key">Real-Life</span><span id="real-life"></span></div>
          <div class="meta-row"><span class="meta-key">Goal</span><span id="goal"></span></div>
          <div class="meta-row"><span class="meta-key">Expected</span><span id="expect" style="color:var(--emerald);font-weight:500;"></span></div>
        </div>
        <div class="note-box" id="config-note" style="display:none;"></div>

        <div class="section-label">What You Should Observe</div>
        <ul class="obs-list" id="obs-list"></ul>

        <div class="section-label">Where This Lives in This Repo</div>
        <div class="cfg-list" id="cfg-list"></div>
      </section>

      <!-- Load Runner Card -->
      <section class="card stream-block">
        <div class="info-banner" id="params-banner" style="display:none;"></div>
        <div class="controls-grid">
          <div class="ctrl-box">
            <div class="ctrl-head"><span>Mode</span></div>
            <select class="ctrl-sel" id="f-mode" onchange="syncMode()">
              <option value="custom">Custom Stage</option>
              <option value="staged">5-Stage Curve</option>
            </select>
          </div>
          <div class="ctrl-box custom-only">
            <div class="ctrl-head"><span>Concurrency</span><b id="v-conc">4</b></div>
            <input id="f-conc" type="range" min="1" max="120" step="1" value="4" oninput="syncVals()" />
          </div>
          <div class="ctrl-box custom-only">
            <div class="ctrl-head"><span>Duration (s)</span><b id="v-dur">60s</b></div>
            <input id="f-dur" type="range" min="15" max="300" step="5" value="60" oninput="syncVals()" />
          </div>
          <div class="ctrl-box custom-only">
            <div class="ctrl-head"><span>Long Prompt %</span><b id="v-lprob">0%</b></div>
            <input id="f-lprob" type="range" min="0" max="100" step="5" value="0" oninput="syncVals()" />
          </div>
          <div class="ctrl-box">
            <div class="ctrl-head"><span>Prompt Chunks</span><b id="v-chunks">10</b></div>
            <input id="f-chunks" type="range" min="2" max="80" step="2" value="10" oninput="syncVals()" />
          </div>
          <div class="ctrl-box custom-only">
            <div class="ctrl-head"><span>Max Tokens</span><b id="v-toks">128</b></div>
            <input id="f-toks" type="range" min="32" max="512" step="16" value="128" oninput="syncVals()" />
          </div>
          <div class="ctrl-box">
            <div class="ctrl-head"><span>Arrival Mode</span></div>
            <select class="ctrl-sel" id="f-arrival" onchange="syncVals()">
              <option value="closed">Closed-Loop</option>
              <option value="poisson">Open-Loop Poisson</option>
            </select>
          </div>
          <div class="ctrl-box" id="rps-box" style="display:none;">
            <div class="ctrl-head"><span>Target RPS</span><b id="v-rps">3.0</b></div>
            <input id="f-rps" type="range" min="0.5" max="20" step="0.5" value="3.0" oninput="syncVals()" />
          </div>
          <div class="ctrl-box">
            <div class="ctrl-head"><span>Output Lengths</span></div>
            <select class="ctrl-sel" id="f-tokmode">
              <option value="fixed">Fixed Cap</option>
              <option value="lognormal">Log-Normal</option>
            </select>
          </div>
          <div class="ctrl-box">
            <div class="ctrl-head"><span>Cancel %</span><b id="v-cancel">0%</b></div>
            <input id="f-cancel" type="range" min="0" max="60" step="5" value="0" oninput="syncVals()" />
          </div>
          <div class="ctrl-box staged-only" style="display:none;">
            <div class="ctrl-head"><span>Conc Mult</span><b id="v-cmult">1.0x</b></div>
            <input id="f-cmult" type="range" min="0.25" max="2.5" step="0.25" value="1.0" oninput="syncVals()" />
          </div>
          <div class="ctrl-box staged-only" style="display:none;">
            <div class="ctrl-head"><span>Duration Scale</span><b id="v-dscale">0.5x</b></div>
            <input id="f-dscale" type="range" min="0.1" max="1.5" step="0.1" value="0.5" oninput="syncVals()" />
          </div>
        </div>
        <div class="action-bar">
          <div class="btn-group">
            <button class="btn-primary" onclick="startLoad()">Run Load</button>
            <button class="btn-ghost" onclick="stopLoad()">Stop</button>
            <label style="font-size:12.5px;font-weight:600;display:inline-flex;align-items:center;gap:6px;cursor:pointer;padding:6px 10px;border-radius:10px;background:var(--surface-subtle);border:1px solid var(--border);">
              <input id="f-prefix" type="checkbox" /> Shared Prefix
            </label>
          </div>
          <div class="status-pill"><span id="dot" class="status-dot"></span><span id="status-txt">Ready</span></div>
        </div>
      </section>

      <!-- Live Logs & Quick Chat -->
      <section class="card stream-block">
        <div class="tabs-bar">
          <div class="btn-group">
            <button class="btn-ghost active" id="tab-load" onclick="setTab('load')">Live Load Log</button>
            <button class="btn-ghost" id="tab-loki" onclick="setTab('loki')">Pod Logs (Loki)</button>
            <button class="btn-ghost" id="tab-chat" onclick="setTab('chat')">Quick Chat Test</button>
            <select id="loki-app" onchange="pollLog()" style="display:none;background:var(--surface-subtle);color:var(--text);border:1px solid var(--border);border-radius:9px;padding:7px 10px;font-size:12px;font-weight:600;">
              <option value="all">All llm pods</option>
              <option value="vllm">vllm</option>
              <option value="litellm">litellm</option>
              <option value="inference-router">inference-router</option>
              <option value="litellm-redis">litellm-redis</option>
            </select>
          </div>
          <label id="stream-wrap" style="font-size:12px;font-weight:600;color:var(--muted);display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
            <input id="auto-stream" type="checkbox" checked /> Auto-stream (1.5s)
          </label>
        </div>
        <pre class="console" id="log-pre">Click 'Run Load' above to stream live output...</pre>
        <div class="chat-box" id="chat-box">
          <div class="chat-row">
            <input class="chat-input" id="chat-prompt" value="Explain PagedAttention and why KV cache matters in two concise sentences." />
            <button class="btn-primary" onclick="sendChat()">Send Prompt</button>
          </div>
          <div class="chat-out" id="chat-out">Send a single test prompt through LiteLLM -> vLLM and measure exact latency.</div>
        </div>
      </section>

      <!-- Where to Look & Metric Deep-Dive -->
      <section class="card stream-block">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
          <div style="font-weight:700;font-size:14.5px;">Where to Look &amp; Verify</div>
          <span style="font-size:11.5px;color:var(--muted);">Click "Metric Deep-Dive" on any row for PromQL, meaning &amp; actions</span>
        </div>
        <div id="look-list"></div>
      </section>
    </main>
  </div>
</div>

<script>
let SCENARIOS = [];
let ACTIVE = null;
let FILTER = "all";
let TAB = "load";

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function applyTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  localStorage.setItem("lab-theme", t);
  document.getElementById("theme-toggle").textContent = t === "dark" ? "Light" : "Dark";
}
function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  applyTheme(cur === "dark" ? "light" : "dark");
}
applyTheme(localStorage.getItem("lab-theme") || "light");

function availChip(a) {
  if (a === "live") return { cls: "chip-emerald", lbl: "Live" };
  if (a === "config") return { cls: "chip-amber", lbl: "Config" };
  return { cls: "chip-violet", lbl: "Frontier" };
}

function syncMode() {
  const isStaged = document.getElementById("f-mode").value === "staged";
  document.querySelectorAll(".custom-only").forEach(el => el.style.display = isStaged ? "none" : "block");
  document.querySelectorAll(".staged-only").forEach(el => el.style.display = isStaged ? "block" : "none");
}

function syncVals() {
  document.getElementById("v-conc").textContent = document.getElementById("f-conc").value;
  document.getElementById("v-dur").textContent = document.getElementById("f-dur").value + "s";
  document.getElementById("v-lprob").textContent = document.getElementById("f-lprob").value + "%";
  document.getElementById("v-chunks").textContent = document.getElementById("f-chunks").value;
  document.getElementById("v-toks").textContent = document.getElementById("f-toks").value;
  document.getElementById("v-rps").textContent = parseFloat(document.getElementById("f-rps").value).toFixed(1);
  document.getElementById("v-cancel").textContent = document.getElementById("f-cancel").value + "%";
  document.getElementById("v-cmult").textContent = parseFloat(document.getElementById("f-cmult").value).toFixed(2) + "x";
  document.getElementById("v-dscale").textContent = parseFloat(document.getElementById("f-dscale").value).toFixed(1) + "x";
  document.getElementById("rps-box").style.display = document.getElementById("f-arrival").value === "poisson" ? "block" : "none";
}

function renderFilters() {
  const counts = {
    all: SCENARIOS.length,
    live: SCENARIOS.filter(s => s.availability === "live").length,
    config: SCENARIOS.filter(s => s.availability === "config").length,
    frontier: SCENARIOS.filter(s => s.availability === "frontier").length,
  };
  const labels = { all: "All", live: "Live", config: "Config", frontier: "Frontier" };
  document.getElementById("filter-row").innerHTML = Object.keys(labels).map(k =>
    `<button class="flt-btn ${FILTER === k ? 'active' : ''}" onclick="setFilter('${k}')">${labels[k]} (${counts[k]})</button>`
  ).join("");
}

function setFilter(k) {
  FILTER = k;
  renderFilters();
  renderSidebar();
}

function renderSidebar() {
  const q = (document.getElementById("search-box").value || "").trim().toLowerCase();
  const sb = document.getElementById("sidebar");
  sb.innerHTML = "";
  let lastG = "";
  const items = SCENARIOS.filter(s => {
    if (FILTER !== "all" && s.availability !== FILTER) return false;
    if (!q) return true;
    return (s.name + " " + s.goal + " " + s.group + " " + (s.badge || "")).toLowerCase().includes(q);
  });
  if (!items.length) {
    sb.innerHTML = `<div style="padding:12px;color:var(--muted);font-size:12px;">No matching concepts.</div>`;
    return;
  }
  items.forEach(s => {
    if (s.group !== lastG) {
      const g = document.createElement("div");
      g.className = "group-lbl";
      g.textContent = s.group;
      sb.appendChild(g);
      lastG = s.group;
    }
    const av = availChip(s.availability);
    const b = document.createElement("button");
    b.className = "sc-btn" + (ACTIVE && ACTIVE.id === s.id ? " active" : "");
    b.id = "sc-" + s.id;
    b.innerHTML = `<span class="sc-left"><span class="t-dot t-${s.theme || 'blue'}"></span><span class="sc-name">${esc(s.name)}</span></span><span class="chip ${av.cls}">${av.lbl}</span>`;
    b.onclick = () => selectScenario(s.id);
    sb.appendChild(b);
  });
}

async function init() {
  SCENARIOS = await (await fetch("/api/scenarios")).json();
  renderFilters();
  renderSidebar();
  if (SCENARIOS.length) selectScenario(SCENARIOS[0].id);
  setInterval(pollStatus, 2000);
  setInterval(pollMetrics, 2000);
  setInterval(() => { if (TAB !== "chat" && document.getElementById("auto-stream").checked) pollLog(); }, 1500);
  pollStatus(); pollMetrics(); pollLog();
}

function selectScenario(id) {
  ACTIVE = SCENARIOS.find(s => s.id === id);
  if (!ACTIVE) return;
  document.querySelectorAll(".sc-btn").forEach(b => b.classList.remove("active"));
  const curBtn = document.getElementById("sc-" + id);
  if (curBtn) curBtn.classList.add("active");

  document.getElementById("title").textContent = ACTIVE.name;
  const gChip = document.getElementById("hero-group");
  gChip.textContent = ACTIVE.group;
  gChip.className = "chip chip-" + (ACTIVE.theme || "blue");
  const av = availChip(ACTIVE.availability);
  const aChip = document.getElementById("hero-avail");
  aChip.textContent = av.lbl;
  aChip.className = "chip " + av.cls;

  document.getElementById("real-life").textContent = ACTIVE.real_life;
  document.getElementById("goal").textContent = ACTIVE.goal;
  document.getElementById("expect").textContent = ACTIVE.expect;

  const noteBox = document.getElementById("config-note");
  if (ACTIVE.config_note) {
    noteBox.style.display = "block";
    noteBox.textContent = ACTIVE.config_note;
  } else {
    noteBox.style.display = "none";
  }

  document.getElementById("obs-list").innerHTML = (ACTIVE.observe || []).map(x => `<li>${esc(x)}</li>`).join("");

  const cfgs = ACTIVE.configs || [];
  document.getElementById("cfg-list").innerHTML = cfgs.length ? cfgs.map((c, i) => `
    <div>
      <div class="cfg-row">
        <div style="min-width:0;">
          <div class="cfg-path">${esc(c.path)}:${c.start}-${c.end}</div>
          <div class="cfg-note">${esc(c.note)}</div>
        </div>
        <div class="cfg-actions">
          <button class="mini-btn" onclick="toggleSnippet(${i})">Preview</button>
          <a class="mini-btn" href="${esc(c.vscodeUrl)}">VS Code</a>
          <a class="mini-btn" href="${esc(c.githubUrl)}" target="_blank">GitHub</a>
        </div>
      </div>
      <div class="snippet-box" id="snip-${i}" style="display:none;">
        <div style="font-size:11px;color:#94a3b8;font-family:var(--font-mono);">${esc(c.path)} (lines ${c.start}-${c.end})</div>
        <pre id="snip-pre-${i}">Loading...</pre>
      </div>
    </div>`).join("") : `<div style="color:var(--muted);font-size:12px;">Concept-level scenario (no direct file snippet).</div>`;

  const banner = document.getElementById("params-banner");
  if (ACTIVE.params) {
    banner.style.display = "none";
    const p = ACTIVE.params;
    document.getElementById("f-mode").value = p.mode === "staged" ? "staged" : "custom";
    document.getElementById("f-conc").value = p.concurrency || 12;
    document.getElementById("f-dur").value = p.duration || 60;
    document.getElementById("f-lprob").value = Math.round((p.longPromptProb || 0) * 100);
    document.getElementById("f-chunks").value = p.promptChunks || 12;
    document.getElementById("f-toks").value = p.maxTokens || 128;
    document.getElementById("f-prefix").checked = !!p.sharedPrefix;
    document.getElementById("f-arrival").value = p.arrivalMode === "poisson" ? "poisson" : "closed";
    document.getElementById("f-rps").value = p.targetRps || 3.0;
    document.getElementById("f-tokmode").value = p.maxTokensMode === "lognormal" ? "lognormal" : "fixed";
    document.getElementById("f-cancel").value = Math.round((p.cancelProb || 0) * 100);
    document.getElementById("f-cmult").value = p.concurrencyMult || 1.0;
    document.getElementById("f-dscale").value = p.durationScale || 0.5;
    syncMode(); syncVals();
  } else {
    banner.style.display = "block";
    banner.textContent = "This scenario is a config/architecture field guide (no preset burst required) — you can still run any custom load below.";
  }

  document.getElementById("look-list").innerHTML = (ACTIVE.look || []).map((w, i) => {
    const d = w.detail || {};
    return `
      <div class="look-row">
        <div class="look-top">
          <div class="tool-name">${esc(w.tool)}</div>
          <div>
            <div class="where-txt">${esc(w.where || "")}</div>
            <div class="watch-txt">${esc(w.watch || "")}</div>
            ${w.copy ? `<div class="cmd-row"><code class="cmd">${esc(w.copy)}</code><button class="mini-btn" onclick="copyText(this, ${esc(JSON.stringify(w.copy))})">Copy</button></div>` : ""}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end;">
            <button class="mini-btn" onclick="document.getElementById('det-${i}').classList.toggle('open')">Metric Deep-Dive</button>
            ${w.url ? `<a class="mini-btn" href="${esc(w.url)}" target="_blank">${esc(w.urlLabel || "Open")}</a>` : ""}
          </div>
        </div>
        <div class="detail-box" id="det-${i}">
          <div class="detail-grid">
            <div><b>Metric / Signal:</b> ${esc(d.metric || "")}</div>
            <div><b>Query / Cmd:</b> <code class="cmd">${esc(d.query || "")}</code></div>
            <div><b>What It Measures:</b> ${esc(d.measures || "")}</div>
            <div><b>Why It Matters:</b> ${esc(d.utility || "")}</div>
            <div><b>Production Action:</b> ${esc(d.action || "")}</div>
          </div>
        </div>
      </div>`;
  }).join("");
}

async function toggleSnippet(i) {
  const box = document.getElementById("snip-" + i);
  if (!box || !ACTIVE || !ACTIVE.configs[i]) return;
  if (box.style.display === "block") { box.style.display = "none"; return; }
  box.style.display = "block";
  const c = ACTIVE.configs[i];
  const pre = document.getElementById("snip-pre-" + i);
  pre.textContent = "Loading snippet...";
  const qs = new URLSearchParams({ path: c.path, start: c.start, end: c.end });
  const d = await (await fetch("/api/snippet?" + qs.toString())).json();
  pre.textContent = d.error ? ("ERROR: " + d.error) : d.content;
}

async function copyText(btn, txt) {
  try {
    await navigator.clipboard.writeText(txt);
    const old = btn.textContent; btn.textContent = "Copied"; setTimeout(() => btn.textContent = old, 1200);
  } catch (e) {}
}

function setTab(t) {
  TAB = t;
  ["load", "loki", "chat"].forEach(k => document.getElementById("tab-" + k).classList.toggle("active", t === k));
  document.getElementById("loki-app").style.display = t === "loki" ? "inline-block" : "none";
  document.getElementById("log-pre").style.display = t === "chat" ? "none" : "block";
  document.getElementById("chat-box").style.display = t === "chat" ? "block" : "none";
  document.getElementById("stream-wrap").style.display = t === "chat" ? "none" : "inline-flex";
  if (t !== "chat") pollLog();
}

async function startLoad() {
  setTab("load");
  await fetch("/api/start", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      mode: document.getElementById("f-mode").value,
      stageName: ACTIVE ? ACTIVE.id : "custom",
      concurrency: parseInt(document.getElementById("f-conc").value, 10),
      duration: parseInt(document.getElementById("f-dur").value, 10),
      longPromptProb: parseInt(document.getElementById("f-lprob").value, 10) / 100.0,
      promptChunks: parseInt(document.getElementById("f-chunks").value, 10),
      maxTokens: parseInt(document.getElementById("f-toks").value, 10),
      sharedPrefix: document.getElementById("f-prefix").checked,
      arrivalMode: document.getElementById("f-arrival").value,
      targetRps: parseFloat(document.getElementById("f-rps").value),
      maxTokensMode: document.getElementById("f-tokmode").value,
      cancelProb: parseInt(document.getElementById("f-cancel").value, 10) / 100.0,
      concurrencyMult: parseFloat(document.getElementById("f-cmult").value),
      durationScale: parseFloat(document.getElementById("f-dscale").value),
    }),
  });
  pollStatus(); pollLog();
}

async function stopLoad() { await fetch("/api/stop", { method: "POST" }); pollStatus(); }

async function sendChat() {
  const out = document.getElementById("chat-out");
  const prompt = document.getElementById("chat-prompt").value.trim();
  if (!prompt) return;
  out.textContent = "Sending request to gateway...";
  const d = await (await fetch("/api/chat", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ prompt, maxTokens: 96 }),
  })).json();
  if (d.ok) {
    const u = d.usage || {};
    out.textContent = `[${d.model} · ${d.latency_ms}ms · prompt=${u.prompt_tokens || '?'} tok · completion=${u.completion_tokens || '?'} tok]\n\n${d.reply}`;
  } else {
    out.textContent = `Error (${d.latency_ms}ms): ${d.error}`;
  }
}

async function pollStatus() {
  try {
    const s = await (await fetch("/api/status")).json();
    document.getElementById("dot").className = "status-dot " + (s.state || "");
    document.getElementById("status-txt").textContent = s.message + (s.time ? ` (${s.time})` : "");
  } catch (e) {}
}

async function pollMetrics() {
  try {
    const m = await (await fetch("/api/metrics")).json();
    document.getElementById("nav-model").textContent = "Model: " + (m.model || "unknown");
    document.getElementById("k-toks").innerHTML = `${m.tok_s} <span style="font-size:12px;color:var(--muted);font-weight:600;">tok/s</span>`;
    document.getElementById("k-run").textContent = m.running;
    document.getElementById("k-wait").textContent = m.waiting;
    document.getElementById("k-kv").textContent = m.kv_pct + "%";
    document.getElementById("k-kv-bar").style.width = Math.min(100, m.kv_pct) + "%";
    document.getElementById("k-pfx").textContent = m.prefix_pct + "%";
    document.getElementById("k-pfx-bar").style.width = Math.min(100, m.prefix_pct) + "%";
    if (m.gpus && m.gpus.length) {
      document.getElementById("k-gpus").innerHTML = m.gpus.map(g =>
        `<div class="gpu-bar-col" title="GPU ${g.gpu}: ${g.util}%"><span style="height:${Math.max(6, Math.min(100, g.util))}%"></span></div>`
      ).join("");
      document.getElementById("k-gpu-sub").textContent = m.gpus.map(g => `G${g.gpu}:${Math.round(g.util)}%`).join(" · ");
    } else {
      document.getElementById("k-gpu-sub").textContent = m.ok ? "No DCGM series yet" : "Prometheus offline";
    }
  } catch (e) {}
}

async function pollLog() {
  const pre = document.getElementById("log-pre");
  const nearBottom = (pre.scrollHeight - pre.scrollTop - pre.clientHeight) < 60;
  try {
    if (TAB === "load") {
      const d = await (await fetch("/api/log")).json();
      pre.textContent = `[${d.time} | state=${d.state}]\n\n${d.text}`;
    } else {
      const app = document.getElementById("loki-app").value;
      const d = await (await fetch("/api/loki-logs?app=" + encodeURIComponent(app))).json();
      pre.textContent = `[${d.time} | Loki ${d.query}]\n\n${d.text}`;
    }
    if (nearBottom) pre.scrollTop = pre.scrollHeight;
  } catch (e) {}
}

init();
</script>
</body>
</html>
""".replace("__GRAFANA_URL__", GRAFANA_URL)


def make_handler(runner: LoadRunner) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _json(self, obj: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            elif parsed.path == "/api/scenarios":
                self._json(SCENARIOS)
            elif parsed.path == "/api/snippet":
                qs = urllib.parse.parse_qs(parsed.query)
                rel = qs.get("path", [""])[0]
                s = int(qs.get("start", ["1"])[0] or "1")
                e = int(qs.get("end", ["40"])[0] or "40")
                self._json(read_config_snippet(rel, s, e))
            elif parsed.path == "/api/status":
                self._json(runner.snapshot())
            elif parsed.path == "/api/metrics":
                self._json(fetch_live_metrics())
            elif parsed.path == "/api/log":
                self._json(runner.log_snapshot())
            elif parsed.path == "/api/loki-logs":
                qs = urllib.parse.parse_qs(parsed.query)
                self._json(fetch_loki_logs(app=qs.get("app", ["all"])[0]))
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            if path == "/api/start":
                self._json(runner.start(body))
            elif path == "/api/stop":
                self._json(runner.stop())
            elif path == "/api/chat":
                self._json(run_quick_chat(str(body.get("prompt", "")), int(body.get("maxTokens", 96))))
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Open LLM Inference Field Guide & Learning Workbench")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(LoadRunner()))
    print(
        f"Open LLM Inference Field Guide listening at http://{args.host}:{args.port} "
        f"({len(SCENARIOS)} scenarios, gateway={GATEWAY_URL})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
