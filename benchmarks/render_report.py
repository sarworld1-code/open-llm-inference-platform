#!/usr/bin/env python3
"""Render Markdown summary tables and SVG Pareto charts from benchmarks/results/*.json.

Stdlib-only: reads structured JSON artifacts written by llm_load_test.py --json-out
and produces:
  - benchmarks/charts/pareto_throughput_vs_itl.svg
  - benchmarks/charts/ttft_vs_concurrency.svg
  - Markdown summary table printed to stdout (or written with --md-out)
"""

from __future__ import annotations

import argparse
import glob
import html
import json
import os
from pathlib import Path

PALETTE = ["#2563eb", "#16a34a", "#ea580c", "#9333ea", "#0891b2", "#dc2626"]


def load_runs(results_dir: Path) -> list[dict[str, object]]:
    runs: list[dict[str, object]] = []
    for path in sorted(glob.glob(str(results_dir / "*.json"))):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and "stages" in data:
                data["_file"] = os.path.basename(path)
                runs.append(data)
        except (OSError, json.JSONDecodeError):
            continue
    return runs


def _short_label(profile: str, model: str) -> str:
    p = profile
    for prefix in (
        "eks-g6-12xlarge-4x-l4-72b-awq-",
        "eks-g6-12xlarge-4x-l4-32b-awq-",
        "eks-g6-12xlarge-4x-l4-tp4-",
        "eks-g4dn-xlarge-1x-t4-7b-awq-",
        "eks-g4dn-xlarge-1x-t4-",
        "eks-l4-72b-awq-",
        "eks-l4-32b-awq-",
        "eks-l4-tp4-",
        "eks-t4-7b-awq-",
        "eks-t4-",
    ):
        if p.startswith(prefix):
            p = p[len(prefix) :]
            break
    return f"{p} ({model})" if model else p


def render_svg_scatter(
    title: str,
    x_label: str,
    y_label: str,
    series: list[tuple[str, list[tuple[float, float, str]]]],
    slo_y: float | None = None,
    slo_label: str = "",
) -> str:
    cols = 2
    legend_rows = max(1, (len(series) + cols - 1) // cols)
    w = 820
    pad_l, pad_r, pad_t = 76, 36, 52
    ph = 290
    x_axis_gap = 46
    legend_row_h = 22
    h = pad_t + ph + x_axis_gap + legend_rows * legend_row_h + 18
    pw = w - pad_l - pad_r

    all_x = [pt[0] for _, pts in series for pt in pts]
    all_y = [pt[1] for _, pts in series for pt in pts]
    if slo_y is not None:
        all_y.append(slo_y)
    max_x = max(all_x) * 1.12 if all_x and max(all_x) > 0 else 100.0
    max_y = max(all_y) * 1.15 if all_y and max(all_y) > 0 else 100.0

    def sx(val: float) -> float:
        return pad_l + (val / max_x) * pw

    def sy(val: float) -> float:
        return pad_t + ph - (val / max_y) * ph

    elems = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" style="font-family:system-ui,-apple-system,sans-serif;background:#0f172a;border-radius:10px">',
        f'<text x="{w / 2}" y="28" fill="#f8fafc" font-size="15" font-weight="600" text-anchor="middle">{html.escape(title)}</text>',
    ]
    for i in range(5):
        gy = pad_t + (ph * i / 4)
        yv = max_y * (1 - i / 4)
        elems.append(f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{w - pad_r}" y2="{gy:.1f}" stroke="#1e293b" stroke-width="1"/>')
        elems.append(f'<text x="{pad_l - 8}" y="{gy + 4:.1f}" fill="#94a3b8" font-size="11" text-anchor="end">{yv:.0f}</text>')
    for i in range(5):
        gx = pad_l + (pw * i / 4)
        xv = max_x * (i / 4)
        elems.append(f'<line x1="{gx:.1f}" y1="{pad_t}" x2="{gx:.1f}" y2="{pad_t + ph}" stroke="#1e293b" stroke-width="1"/>')
        elems.append(f'<text x="{gx:.1f}" y="{pad_t + ph + 18}" fill="#94a3b8" font-size="11" text-anchor="middle">{xv:.0f}</text>')

    elems.append(f'<line x1="{pad_l}" y1="{pad_t + ph}" x2="{w - pad_r}" y2="{pad_t + ph}" stroke="#475569" stroke-width="1.5"/>')
    elems.append(f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{pad_t + ph}" stroke="#475569" stroke-width="1.5"/>')
    elems.append(f'<text x="{pad_l + pw / 2}" y="{pad_t + ph + 38}" fill="#cbd5e1" font-size="12" text-anchor="middle">{html.escape(x_label)}</text>')
    elems.append(f'<text x="18" y="{pad_t + ph / 2}" fill="#cbd5e1" font-size="12" text-anchor="middle" transform="rotate(-90 18 {pad_t + ph / 2})">{html.escape(y_label)}</text>')

    if slo_y is not None:
        yy = sy(slo_y)
        elems.append(f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{w - pad_r}" y2="{yy:.1f}" stroke="#ef4444" stroke-dasharray="6,4" stroke-width="1.5"/>')
        elems.append(f'<text x="{w - pad_r - 6}" y="{yy - 6:.1f}" fill="#f87171" font-size="11" text-anchor="end">{html.escape(slo_label)}</text>')

    legend_top = pad_t + ph + x_axis_gap + 16
    col_w = pw / cols
    for idx, (label, pts) in enumerate(series):
        color = PALETTE[idx % len(PALETTE)]
        ordered = sorted(pts, key=lambda p: p[0])
        if len(ordered) >= 2:
            poly = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y, _ in ordered)
            elems.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.2" points="{poly}"/>')
        for x, y, tag in ordered:
            elems.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="4.5" fill="{color}" stroke="#0f172a" stroke-width="1.2"><title>{html.escape(label)} {html.escape(tag)}: ({x:.1f}, {y:.1f})</title></circle>')
        lx = pad_l + (idx % cols) * col_w
        ly = legend_top + (idx // cols) * legend_row_h
        elems.append(f'<rect x="{lx:.1f}" y="{ly - 9:.1f}" width="10" height="10" rx="2" fill="{color}"/>')
        elems.append(f'<text x="{lx + 16:.1f}" y="{ly:.1f}" fill="#e2e8f0" font-size="11.5">{html.escape(label)}</text>')

    elems.append("</svg>")
    return "\n".join(elems) + "\n"


def render_markdown_table(runs: list[dict[str, object]]) -> str:
    if not runs:
        return "_No JSON benchmark artifacts found in `benchmarks/results/` yet._\n"
    lines = [
        "| Profile | Model | Peak Out tok/s | Goodput (SLO) | TTFT p95 (ms) | ITL p95 (ms) | $/1M @100% | $/1M @30% | Artifact |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for run in runs:
        stages = run.get("stages") or []
        total = run.get("total") or {}
        if not isinstance(stages, list) or not isinstance(total, dict):
            continue
        peak_tok = max((float(s.get("output_tok_s", 0.0)) for s in stages if isinstance(s, dict)), default=0.0)
        lines.append(
            f"| `{run.get('profile', 'unknown')}` | `{run.get('model', 'unknown')}` "
            f"| {peak_tok:.1f} | {float(total.get('goodput_pct', 0.0)):.1f}% "
            f"| {float(total.get('ttft_p95_ms', 0.0)):.0f} | {float(total.get('itl_p95_ms', 0.0)):.1f} "
            f"| ${float(total.get('usd_per_1m_at_100pct', 0.0)):.2f} | ${float(total.get('usd_per_1m_at_30pct', 0.0)):.2f} "
            f"| `{run.get('_file', '')}` |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate benchmark tables & SVG Pareto charts")
    parser.add_argument("--results-dir", default="benchmarks/results")
    parser.add_argument("--charts-dir", default="benchmarks/charts")
    parser.add_argument("--md-out", default="")
    args = parser.parse_args()

    results_dir = Path(args.results_dir)
    charts_dir = Path(args.charts_dir)
    charts_dir.mkdir(parents=True, exist_ok=True)
    runs = load_runs(results_dir)

    pareto_series: list[tuple[str, list[tuple[float, float, str]]]] = []
    ttft_series: list[tuple[str, list[tuple[float, float, str]]]] = []
    for run in runs:
        label = _short_label(str(run.get("profile", "run")), str(run.get("model", "")))
        p_pts: list[tuple[float, float, str]] = []
        t_pts: list[tuple[float, float, str]] = []
        for s in run.get("stages", []):
            if not isinstance(s, dict):
                continue
            p_pts.append((float(s.get("output_tok_s", 0.0)), float(s.get("itl_p95_ms", 0.0)), str(s.get("stage", ""))))
            t_pts.append((float(s.get("concurrency", 0)), float(s.get("ttft_p95_ms", 0.0)), str(s.get("stage", ""))))
        if p_pts:
            pareto_series.append((label, p_pts))
        if t_pts:
            ttft_series.append((label, t_pts))

    if pareto_series:
        (charts_dir / "pareto_throughput_vs_itl.svg").write_text(
            render_svg_scatter(
                "Inference Pareto Frontier: Throughput vs Decode Latency (ITL p95)",
                "Output Throughput (tok/s)",
                "ITL p95 (ms)",
                pareto_series,
                slo_y=50.0,
                slo_label="ITL SLO (50 ms)",
            ),
            encoding="utf-8",
        )
        (charts_dir / "ttft_vs_concurrency.svg").write_text(
            render_svg_scatter(
                "Prefill Scaling: TTFT p95 vs Concurrency",
                "Concurrency (in-flight requests)",
                "TTFT p95 (ms)",
                ttft_series,
                slo_y=500.0,
                slo_label="TTFT SLO (500 ms)",
            ),
            encoding="utf-8",
        )

    md = render_markdown_table(runs)
    if args.md_out:
        Path(args.md_out).write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
