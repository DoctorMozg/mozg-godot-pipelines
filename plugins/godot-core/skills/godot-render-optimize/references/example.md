# Near, far and hidden controls

Scratch fixture settings from a Godot 4.7.2 Forward+ Linux rehearsal on 2027-01-01. These are example values for this fixture only.

```json
{"perf":{"property":"count","sizes":[1],"warmup":30,"frames":120,"workload":"game/active","budget":{"frame_ms":50,"game/missing_subject":0.5}}}
```

Use a Git-backed project with a real target. Register the active population, a deterministic per-frame `game/outcome` and a separate visibility failure counter. The example reads `GODOTKIT_SCENARIO` to select a view. Only the hidden control removes the subject.

```bash
GODOTKIT_SCENARIO=near godotkit perf --native --project .
godotkit profile --native --project . --scenario near --seed 0 --size 1 --steps 120 --out near-before.json
```

Repeat after one change with a fresh output path. Keep receipts outside the measured project when they would affect build identity. Compare like views with `godotkit perf-diff --before near-before.json --after near-after.json`. Repeat separately for far and hidden.

In the rehearsal, near and far showed a red center pixel. The hidden control showed black despite identical active workload and logic digest. The missing-subject budget failed. This test proves only the fixture's simple visibility promise. An actual telegraph needs an observation at the right event, position, contrast and duration.
