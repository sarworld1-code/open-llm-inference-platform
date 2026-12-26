# ADR-0003: Parallelism (TP vs. DP), KV-Cache Sizing, and Cold-Start Tradeoffs

## Status
Accepted

## Context
Choosing Tensor Parallelism (`TP`) vs. Data Parallelism (`DP`) and precision settings requires matching model memory footprint to GPU VRAM and interconnect topology (PCIe vs. NVLink).

### Exact GQA KV-Cache Math (`Qwen/Qwen2.5-7B-Instruct`)
`Qwen2.5-7B-Instruct` uses Grouped-Query Attention (`28` layers, `4` KV heads, `head_dim = 128`):
- **FP16/BF16 KV cache:** `2 * 28 * 4 * 128 * 2 bytes = 57,344 bytes = 56 KiB / token`
- **FP8 KV cache (L4 / Ada SM 8.9):** `28 KiB / token` (doubles concurrent context capacity)
- **Weights:** `~14.2 GiB` in BF16/FP16 (`~4.0 GiB` in AWQ 4-bit)

Use `python benchmarks/kv_capacity_planner.py` to compute exact budgets for any model/GPU combination.

## Decisions
1. **When to use `TP=4` vs. `DP=4` on 4-GPU PCIe nodes (`g4dn.12xlarge`, `g6.12xlarge`):**
   - `Qwen2.5-7B` BF16 (~14.2 GiB) fits on a **single 24 GB L4** (`TP=1`). On PCIe-connected GPUs, `TP=4` pays NCCL AllReduce latency on every transformer layer.
   - **Rule:** Prefer **`DP=4` (`4× TP=1`)** behind the KV-aware router for maximum aggregate throughput and lowest `$/1M` tokens. Use **`TP=4`** when optimizing for lowest single-stream decode latency, large `16k+` KV pools, or models that exceed single-GPU VRAM (e.g., 14B–70B).
   - Both `values-eks-multi-gpu.yaml` and `values-eks-multi-gpu-l4.yaml` exercise `TP=4` to validate NCCL + `mp` + 32 GiB `/dev/shm` + symmetric 4-GPU DCGM telemetry.
2. **Why `TORCH_COMPILE_DISABLE=1` is set in ephemeral GPU profiles:**
   - PyTorch Inductor / `torch.compile` adds ~2–3 minutes of cold-start compilation latency on every fresh GPU node unless an Inductor cache is baked into the image or mounted on shared NVMe/EFS.
   - For ephemeral benchmark and autoscaling runs, disabling `torch.compile` trades a small steady-state decode speedup for fast, deterministic readiness; always-on production clusters should mount a persistent Inductor cache and re-enable it.

## Consequences
- Capacity and parallelism choices are quantitatively reproducible via `benchmarks/kv_capacity_planner.py`.
- Avoids surprise CUDA OOMs and documents the exact latency-vs-throughput tradeoff for reviewers.
