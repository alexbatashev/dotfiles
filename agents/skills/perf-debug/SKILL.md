---
name: perf-debug
description: "Use when debugging a performance issue or a regression"
---

# Debugging Performance Issues

## Core Rules

1. **Every change starts from a measurement that names the bottleneck.** A flat hotspot list, a self-time table, or a count of iterations does not name a bottleneck.
2. **Never chase assembly-level hotspots.** Do not run `objdump` / `--disassemble` / `perf annotate` / `assembly_address_stats` to hunt hot instructions. Sampled instruction hotspots suffer from skid, out-of-order retirement, and window smearing — they trick you into useless local micro-tweaks.
3. **Top-down numbers come from `mperf`.** Read them from `mperf report` or `mperf stat --topdown`. Never hand-roll TMA formulas over raw counters.
4. **Fix compute and memory bottlenecks through data structures and algorithms, not local micro-tweaks.** Before editing code, inspect the data structures owned and traversed by the hot subsystem. Ask what layout makes access cache-friendly, branch-predictable, and vectorizable — or eliminates the work altogether.
5. **Verify against the same tree.** After every change, measure again and run `mperf report --compare <before> <after>`. The targeted bottleneck category and total cycles/time must move together. If nothing moved (or moved less than measurement spread), revert.
6. **If sampling is unavailable, stop.** Do not fall back to guessing from source code or hand-timing. See "When sampling is unavailable" below.

## The Four-Step Methodology

Follow these steps in order. Write down each reading before advancing.

### Step 1: System-level bottleneck (`snapshot`)

First establish whether the workload is actually CPU-bound or blocked on I/O, network, memory capacity/paging, off-CPU waiting, or host throttling.

```sh
mperf record -s snapshot -o prof/snap -- <workload>
mperf report prof/snap
```

Read the **Validity** header, **System Findings (USE)**, and unavailable collectors:
- **Host clocked below ceiling / throttling:** Fix machine state first; timing comparisons are invalid.
- **Off-CPU / waiting** (low busy cores relative to active threads, high run-queue latency, block I/O, network retransmits, or paging): CPU sampling only sees on-CPU time. Investigate the wait (`strace -c -f`, `perf sched`, disk/network findings) instead of optimizing CPU code.
- **CPU-bound** (high busy cores / high on-CPU % on active threads): Proceed to Step 2.

### Step 2: CPU pipeline bottleneck (`tma`)

Identify *which part of the CPU pipeline* bottlenecks the workload most: **code size (frontend)**, **memory (backend memory)**, or **compute / speculation (retiring, backend core, bad speculation)**.

```sh
mperf record -s tma -o prof/base -- <workload>
mperf report prof/base
```

Before trusting any number, check the Validity header:
- `retained_samples` should be at least a few thousand (use `-F 2000` or run longer if low).
- `l1_validity` must be `valid` (L1 sum near 100%).
- `truncated_stack_pct` > 20%: re-record with `--stack-size 64k` so inclusive shares are accurate.
- `unknown_frame_pct` > 20%: rebuild with debug info (`-O2 -g`, or `CARGO_PROFILE_RELEASE_DEBUG=true cargo build --release`).
- For microbenchmarks or harnesses with setup/warmup phases (Criterion, etc.), gate capture around the hot region with `--delay -1 --control fifo:<ctl>,<ack>` so setup noise does not dominate TMA.
- If `attribution` is `window_smeared` (e.g. AMD Zen), rely on the whole-run **TMA Hierarchy** + **Inclusive Subsystems**, not per-function TMA ratios.

Read the **TMA Hierarchy** (`L1 -> L2`) and **Top Inclusive Subsystems** (outer symbols, NOT leaf functions). Use `--subtree` and `--callers` to find the **owning architectural subsystem**:

```sh
mperf report prof/base --subtree <subsystem_fn>
mperf report prof/base --callers malloc
mperf report prof/base --callers memcpy
```

### Step 3: Structural Diagnosis & Data-Structure Design

Branch strictly from the dominant TMA category. **Stop and design before editing code.**

#### A. Code size / Frontend-bound (`fe_bound`: fetch latency or fetch bandwidth)
- **What it means:** Hot code is too large or scattered for L1i / op-cache / iTLB (common with heavy monomorphization, aggressive inlining, generated code, or cold paths mixed into hot loops).
- **What to inspect:** The hot inclusive subsystems and call graph (`mperf report --subtree`). Look for monomorphization explosion, oversized functions, cold error/logging/formatting paths inlined into hot loops, and megamorphic indirect dispatch.
- **Fixes:** Outline cold paths (`#[cold]`, `#[inline(never)]`), deduplicate/type-erase cold generic bodies, shrink hot dispatch tables/state machines, batch work by kind so one compact kernel runs at a time, or apply PGO/LTO.

#### B. Memory-bound (`be_bound.memory_bound`)
- **What it means:** Execution stalls waiting on L2/L3/DRAM loads, DTLB walks, bandwidth, or cache-line contention.
- **Follow-up measurements when you need data-structure evidence:**
  - Attribute L3/DRAM/HITM misses to specific heap allocations (data structures):
    ```sh
    mperf record -s tma --allocations sampled -o prof/base-alloc -- <workload>
    mperf report prof/base-alloc
    ```
  - Measure working-set vs L1/L2/L3 miss-ratio curve, **64B cache-line spatial utilization**, and **access strides** (sequential vs pointer chasing) on a smaller representative input (~20× slowdown under binary instrumentation):
    ```sh
    mperf record -s mem -o prof/mem -- <workload-small>
    mperf report prof/mem
    ```
- **Mandatory data-structure audit (inspect the actual types in the hot subsystem):**
  1. **Low spatial utilization (<50% of 64B line used):** Structs carry cold fields alongside hot fields (AoS bloat). Split hot/cold fields or switch to SoA (Structure of Arrays).
  2. **Far/irregular strides or high DRAM misses on pointer-heavy sites:** Pointer chasing (`Box`, `Arc`, linked trees, `HashMap` of heap objects, `Vec<Vec<T>>`). Replace with flat contiguous arrays, dense integer indices, arenas, or open-addressed/flat hash tables.
  3. **Working set spills L1/L2/L3:** Shrink element representation (narrower indices, bitpacking, compact encodings) or tile/block the traversal so the active working set fits in cache.
  4. **Cross-thread `cacheline_contention` (HITM):** Pad/align per-thread state to 64B cache lines or aggregate thread-locally.

#### C. Compute or Speculation (`retiring`, `be_bound.core_bound`, `bad_speculation`)
- **What it means:**
  - High `retiring` + high IPC: the CPU is executing efficiently, so the program is simply doing **too much work** (or doing it scalar instead of SIMD).
  - High `be_bound.core_bound`: execution ports or long dependency chains are saturated.
  - High `bad_speculation`: unpredictable data-dependent branches.
- **Follow-up measurements:**
  - Check whether hot loops are scalar or vectorized and whether they are compute- or bandwidth-limited:
    ```sh
    mperf record -s roofline -o prof/roofline -- <workload-small>
    mperf report prof/roofline
    ```
  - Check `--callers` on allocator/copy/hashing/sorting sinks to spot representation-driven wasted work.
- **Mandatory data-structure & algorithm audit:**
  1. **Don't do it:** Cut redundant conversions, clones, re-hashing, allocations, or unused work revealed by `--subtree` / `--callers`.
  2. **Enable vectorization through data layout:** If `roofline` shows low `vector_%`, look at *why* the compiler emitted scalar code — usually AoS layout, pointer indirection, variable-length/tagged items, or loop-carried dependencies. Switch to contiguous SoA / fixed-width columnar slices so the algorithm vectorizes cleanly.
  3. **Eliminate unpredictable branches (`bad_speculation`):** Sort, partition, or group data by kind/tag (SoA-by-kind) so hot loops process homogeneous slices branchlessly instead of branching per element.
  4. **Better algorithm:** Once data is laid out densely and contiguously, replace $O(N^2)$ / per-element lookups with batched, streaming, or SIMD-friendly passes.

Before editing code, write down:
- The dominant TMA category and owning subsystem (% of run).
- The specific data structures / memory layout causing it.
- The structural redesign and which TMA category / metric it should reduce.

### Step 4: Verify (`mperf report --compare`)

Rebuild with the same flags, run the workload in the same environment, record into a new directory, and compare:

```sh
mperf record -s tma -o prof/after -- <workload>
mperf report --compare prof/base prof/after
```

Also re-run `mperf stat` (or wall-time benchmark) 5 times to confirm the gain exceeds run-to-run spread.
- Both **total cycles / wall time** AND the **targeted TMA category** (or `mem` spatial/miss-ratio, or `roofline` `vector_%`) should improve.
- If shares changed without total cycles shrinking, or wall time shifted without the targeted category moving, your explanation was wrong — investigate why before keeping the change.

## Tool Reference

### Environment & readiness
- Run workloads in their native environment (do not artificially restrict cores if production uses the whole machine; keep baseline and after runs identical).
- Build optimized with debug info (`-O2 -g` for C/C++, `CARGO_PROFILE_RELEASE_DEBUG=true cargo build --release` for Rust).
- Check readiness with `mperf doctor` (or `mperf doctor -s tma`).

#### When sampling is unavailable
Sampling is unavailable when `mperf doctor` reports a blocker on `perf_event_paranoid` or hardware counters, or `mperf record` fails to open counters.
Check `sudo -n true`:
- If passwordless sudo works, run `sudo -n sysctl -w kernel.perf_event_paranoid=-1 kernel.kptr_restrict=0`, re-run `mperf doctor`, and report the change.
- Otherwise, stop and ask the user to enable sampling with that exact command. Do not guess without measurements.

A `degraded` row (e.g. non-root `bpftrace` in `snapshot`) is not a blocker — continue and note what evidence is absent unless the question depends on it.

### Key commands

```sh
# Quick whole-run counters & top-down (user-space :u + wall/user/sys times)
mperf stat -- <workload>
mperf stat --topdown -l 2 -- <workload>
mperf stat -e cycles,instructions,<event> -- <workload>
mperf list | grep -i <topic>

# Recording (defaults omit slow objdump disassembly; keep each run in a fresh dir)
mperf record -s snapshot -o prof/snap -- <workload>
mperf record -s snapshot -p <pid> --duration 30s -o prof/snap
mperf record -s tma -o prof/tma -- <workload>
mperf record -s tma --allocations sampled -o prof/tma-alloc -- <workload>
mperf record -s tma -F 2000 --delay -1 --control fifo:ctl.fifo,ack.fifo -o prof/tma -- <bench>
mperf record -s mem -o prof/mem -- <workload-small>
mperf record -s roofline -o prof/roofline -- <workload-small>

# Reading & comparing (primary interface — supports -f json)
mperf report prof/tma
mperf report prof/tma --subtree <fn>
mperf report prof/tma --callers <fn>
mperf report --compare prof/base prof/after
mperf report -f json prof/tma
```

### Custom SQL escape hatch (`mperf query`)
Use `mperf report` first. Reach for `mperf query DIR 'SQL'` (with `-f json` for scripts, `--max-rows N` up to 10000) only for questions `mperf report` does not answer (e.g., `tma_intervals` phase timelines):

```sh
# Phase timeline across 1-second buckets
mperf query prof/tma "PIVOT (SELECT start_ns, metric, value FROM tma_intervals WHERE metric NOT LIKE '%.%') ON metric USING first(value) ORDER BY start_ns"

# Discover tables and columns
mperf query help
mperf query prof/tma "SELECT view_name AS name FROM duckdb_views() WHERE NOT internal ORDER BY name"
```

Note: When joining `pmu_counters` to `proc_map` manually, always join on `(pmu_counters.process_id = proc_map.pid AND pmu_counters.ip = proc_map.ip)` and group by `outer_func_name`.
