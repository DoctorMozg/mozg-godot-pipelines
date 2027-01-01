# Outpost comparison

Commands use the generated Outpost starter after its Release build. Example scenario, workload and seed come from the local scratch rehearsal on 2027-01-01. Check the adapter and build paths before running.

```bash
dll=tests/bin/Release/net8.0/Checks.dll
godotkit profile --adapter "$dll" --scenario early-game --size 1500 --steps 500 --seed 48 --out before.json
godotkit allocations --adapter "$dll" --scenario early-game --size 1500 --steps 500 --seed 48
```

Rebuild once for a single change. Keep baseline files outside the working build output. Compare using the same adapter arguments.

```bash
godotkit benchmark --baseline before.json --adapter "$dll" --scenario early-game --size 1500 --steps 500 --seed 48 --metric tick_p95_ms --note "Test query layout"
```

For an index, generate fixed points at zero, just below zero, on seams and at the exact radius. Add a dense cell, coincident units and an empty area. For each query compare the ordered IDs against a full scan with the same distance and tie rules. Repeat after movement and removal. Include index maintenance in the timing.

A changed damage rule is a negative control. Require `behavior_changed` and verify an engine replay against the unchanged recording identifies the first different state. Restore the rule before testing performance. Identical outcomes with overlapping timing ranges are inconclusive.
