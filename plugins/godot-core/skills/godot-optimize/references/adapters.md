# Game adapter walkthrough

## Run the starter

Use a fresh directory with godotkit on PATH. This is the Outpost test workload from 2026-12-31, using the installed .NET 8 SDK. These sizes and policies are examples, not product targets.

```bash
godotkit new-core Outpost
cd Outpost
godotkit test --full
dll=tests/bin/Release/net8.0/Checks.dll
godotkit profile --adapter "$dll" --scenario early-game --size 100 --steps 500 \
  --out .godotkit/benchmarks/main.json
godotkit allocations --adapter "$dll" --scenario early-game --size 100 --steps 500
godotkit invariants --adapter "$dll" --scenario early-game --invariant charge_bounds \
  --invariant save_load --seed 48 --seeds 4 --steps 100 --out checks.json
godotkit soak --adapter "$dll" --scenario early-game --days 200 --invariant save_load
```

Keep the control file. After rebuilding the candidate use a fresh output path. Running the same code twice is a useful noise control. An inconclusive comparison returns a nonzero status.

```bash
godotkit profile --adapter "$dll" --scenario early-game --size 100 --steps 500 --out next.json
godotkit perf-diff --before .godotkit/benchmarks/main.json --after next.json --metric tick_p95_ms
godotkit benchmark --baseline main --adapter "$dll" --scenario early-game \
  --size 100 --steps 500 --metric allocated_bytes --note "Same build control"
godotkit optimizations control
```

The baseline can be a profile JSON, a name under `.godotkit/benchmarks/`, or a DLL from another build. A name does not check out a Git branch. A live baseline alternates order with the candidate. Both managed builds use the requested project directory as their working directory. Keep scenario input files identical. Record input data revisions separately.

The comparison rule in `benchmark.py` on 2026-12-31 requires at least three runs per side with equal counts, identical settings and outcomes, and nonoverlapping metric ranges separated by more than `--tolerance` in metric units. Use `--higher` for throughput. Only an improvement exits successfully. Check every other budget too. Notes and outcomes, including rejected runs, are searchable in `.godotkit/optimization-history.jsonl`. Keep that directory out of Git.

## Managed measurements

Only run trusted adapters. The kit launches `dotnet DLL` for each run, writes one JSON request to stdin, then closes input. Return one JSON object on stdout. Send logs to stderr. The sample uses the fields in `data/starter/tests/Measurements.cs` on 2026-12-31.

```json
{"op":"profile","scenario":"early-game","size":100,"steps":500,"seed":0}
```

Return positive integer `workload` and `steps`, a nonempty deterministic `outcome` digest and a `metrics` object of nonnegative finite measurements. Include `context` with `runtime` and `configuration`. Measure active work throughout the sample. Digest the logical history, excluding clocks, memory and display state. Verify meaningful outcomes independently of the digest.

Use `tick_ms` for mean tick duration and `allocated_bytes` for allocations. The starter measures managed allocations on the simulation thread around each batch of battles. GC counts and pause duration cover the process. Its throughput includes state hashing. First and repeat save/load timings cover in-memory JSON round trips. Supply game-specific counters for queued ticks, completed orders, path searches and real file I/O. The host load value, where available, is a system load average, not a percentage.

## Native profiles

Use a prepared, imported Git checkout. Build C# scenes with the matching Godot .NET binary first. Configure `perf` in `godotkit.json` with the scene, size property, warmup, budgets and a workload monitor. The selected scene reads `GODOTKIT_SCENARIO` and `GODOTKIT_SEED` from the environment. Choose the requested fixture or reject it explicitly.

Register a workload monitor such as `game/active` and a separate `game/outcome` monitor. Remove both on scene exit. The latter returns a finite numeric fingerprint of the actual game state every frame. Stay within exact integer precision of a double. Include positions, completed work and resources as appropriate. A constant marker cannot verify behavior. Add monitors such as `game/backlog`, `game/bytes_per_frame` and `game/routes` for project-specific costs.

```bash
godotkit profile --native --scenario crowd --seed 7 --size 100 --steps 300 --out crowd.json
godotkit benchmark --native --scenario crowd --seed 7 --size 100 --steps 300 \
  --baseline ../control --metric frame_p99_ms
```

Use a directory path for a live native control. The native profile uses fixed simulation time and measures elapsed frame intervals. It checks every workload sample and digests the ordered outcome sequence. Root viewport GPU times appear when positive samples are available. They exclude separate viewports. A virtual display is a separate environment. Run `godotkit perf --native` for the absolute budget verdict even after a relative improvement.

## Invariants and soak tests

The `exercise` request in `data/starter/tests/Exercise.cs` on 2026-12-31 is shown below. A replay supplies an additional `commands` array of exact nonempty action strings. Use canonical strings for actions with parameters.

```json
{"op":"exercise","scenario":"early-game","seed":48,"unit":"steps","limit":100,"invariants":["charge_bounds","save_load"]}
```

Generate legal actions with a seeded policy. Check every requested invariant and report each check count. On success return `status` equal to `ok`, exact `progress`, total `ticks`, a `checks` map, and an `outcome` digest. Return `ended` for early termination, `stalled` for a stuck simulation or `invalid` for an illegal replay. Invariant runs repeat each successful seed from scratch. Soak runs count days. Outpost defines a day as one completed battle and a step as one action.

For `--max-idle` supply the largest gap in ticks between advances as `idleTicks`. For `--max-growth` supply `managedStart` and `managedEnd` in bytes at comparable points. A growth alert warrants investigation. It does not establish a leak. Use `--timeout` to bound each adapter invocation.

On a broken rule return `status` equal to `failed`, the invariant name as `failure`, an outcome digest and `commands` up to the failure. The kit preserves the original prefix, tries bounded chunk deletions and rechecks the best trace twice. `--attempts` limits deletion trials separately from verification runs. Incomplete reduction or a different failure cannot certify a shorter trace.

Run `godotkit reproduce --adapter "$dll" --report checks.json` on a failure report before rebuilding. A reproduced defect still returns failure with `reproduced` true. Turn the action sequence into a regression test, fix the game, then repeat the seed with the new build.

## Optional diagnostics

Use `godotkit diagnostics counters --pid "$PID" --seconds 15 --out runtime.csv` or `godotkit diagnostics trace --pid "$PID" --seconds 15 --out cpu.nettrace` on a running managed game. These example durations are local choices from 2026-12-31. The tools must already be on PATH. Captures are bounded and use a new file. The collector stops after the requested duration. A CSV with only a header fails the capture.

The standalone .NET 8 starter exposes `System.Runtime`. The Godot 4.7.2 .NET host tested on 2026-12-31 did not. For a game with a named meter, select it with `godotkit diagnostics counters --provider Crowd --pid "$PID" --seconds 15 --out crowd.csv`. Match the name in the scene. For example, keep this meter alive while the scene runs and dispose it on exit.

```csharp
private readonly System.Diagnostics.Metrics.Meter meter = new("Crowd");

public override void _Ready() =>
    meter.CreateObservableGauge("gc_heap_bytes", () => System.GC.GetTotalMemory(false));

public override void _ExitTree() => meter.Dispose();
```

Verify the trace with `dotnet-trace report cpu.nettrace topN --inclusive`. Check for methods from the workload before interpreting CPU costs.

See [dotnet-counters](https://learn.microsoft.com/en-us/dotnet/core/diagnostics/dotnet-counters), [dotnet-trace](https://learn.microsoft.com/en-us/dotnet/core/diagnostics/dotnet-trace), [Godot thread safety](https://docs.godotengine.org/en/stable/tutorials/performance/thread_safe_apis.html) and [signal lifetimes](https://docs.godotengine.org/en/stable/tutorials/scripting/c_sharp/c_sharp_signals.html).
