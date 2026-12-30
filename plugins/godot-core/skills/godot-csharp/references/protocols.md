# C# gameplay checks and simulation adapters

## Try the complete loop

Use a scratch directory and put the kits from godot-core and game-design on PATH. The example uses the Outpost fixture shipped in `data/starter`, checked with .NET SDK 8.0.134 on 2026-12-31. Its game numbers, sample size and target illustrate the commands.

```bash
godotkit new-core Outpost
cd Outpost
godotkit arch --core Core/Core.csproj
godotkit test --affected --changed Core/Battle.cs --list
godotkit dev --once --host
godotkit test --full
dll=tests/bin/Release/net8.0/Checks.dll
godotkit scenario run combat/boss --adapter "$dll"
godotkit scenario resume before-boss --verify --adapter "$dll"
designkit simulate --adapter "$dll" --scenario early-game --seeds 64 --jobs 4 --out results.jsonl
designkit sweep --adapter "$dll" --scenario early-game --seeds 64 --jobs 4 \
  --parameter soldier_damage --range 8:16 --metric win --target 0.5
```

For a failure exercise, change the last expected HP in the scratch scenario. Run it again, then run `godotkit scenario replay --last-failure --adapter "$dll"`. A reproduced failure still exits unsuccessfully and reports `reproduced: true`. Restore the expectation and rerun from the start.

## Map existing tests

Adapt this `godotkit.dev.json` example to the project's paths and actual harness output. It illustrates three different runners. The starter ships its own console-only map.

```json
{
  "groups": {
    "supply": {
      "kind": "sdk",
      "target": "Tests/Game.Tests.csproj",
      "paths": ["Core/Supply/**", "Tests/Supply/**", "game/data/**"],
      "filter": "FullyQualifiedName~SupplyTests"
    },
    "combat": {
      "kind": "console",
      "target": "checks/tests/Checks.csproj",
      "paths": ["Core/Combat/**", "checks/tests/**", "game/data/**"],
      "filter": "--suite=combat",
      "check": "^ok  ",
      "summary": "^all passed$"
    },
    "arena": {
      "kind": "scene",
      "target": "game/Game.csproj",
      "paths": ["game/**", "Core/Combat/**"],
      "scene": "res://tests/ArenaTest.tscn",
      "summary": "^(?P<checks>\\d+) checks, (?P<failures>\\d+) failures$",
      "native": true
    }
  }
}
```

Use forward slashes relative to the map. A single star matches within a path segment. A double star as a segment spans any depth. A console filter is one argument. The unfiltered command must run the entire suite. Keep an explicit final success line distinct from every check.

SDK and console targets build in Release. Scenes build in Debug and import once per game per batch. The scene path starts at the folder containing both the game project file and `project.godot`. A native entry needs a reachable display. A plain marker must mean success on its own. For counted summaries use the named captures above.

## Save and verify a scenario

Use the generated `playtest/scenarios/combat/boss.json` and `tests/Program.cs` as the reference pair. Each step has a command object, optional checkpoint label and optional expected state fields. At least one step needs an expectation. A checkpoint stores the state after its command.

The runner starts `dotnet DLL` at the project root. Read one JSON request on stdin to EOF. Write one JSON response on stdout and diagnostics on stderr. The scenario protocol in `godotkit/checkpoint.py` on 2026-12-31 uses these fields.

```json
{"version":1,"scenario":"combat/boss","seed":48,"snapshot":null,"commands":[{"action":"approach"}]}
```

Return `{"version":1,"frames":[...]}`. Include the initial or restored frame, then one frame per command. Each frame contains an increasing integer `tick`, a complete `state` object and optionally a `screenshot` reference supplied by the adapter. Preserve random state, queued effects and timers. Keep wall time and volatile identifiers out of the state.

A mismatch saves the command prefix, expected and actual state, seed and tick in `.godotkit/scenarios/last-failure.json`. Resume checks the restored history. Adding `--verify` also checks a fresh run. Changes to the scenario or adjacent assemblies invalidate the record. Recreate it after changing external data too. The tool cannot discover all game inputs.

## Compare balance on unseen seeds

A simulation request instead carries `scenario`, a batch of integer `seeds` and a `parameters` object. An empty object selects current tuning. Run every policy for every requested seed. Output one JSON line per finished pair with the same finite numeric metrics throughout. This example uses the format in `designkit/lab.py` on 2026-12-31.

```json
{"seed":7,"policy":"reserve","completed":true,"metrics":{"win":0,"ticks":11}}
```

Keep losses. Report binary `win` for the all-policies-lost list. The optional time per tick includes launch and parallel execution. Use a fresh output path for each run. Compare saved pairs with `designkit compare --baseline main --after results.jsonl --metric win` if `design/baselines/main.jsonl` contains matching observations.

A sweep scores each integer in the inclusive range by mean absolute error across policy means. It tests the winner and current tuning on the next equally sized seed block. A tie on holdout fails. Sweep output rows are the winner's holdout observations. Use `simulate --seed` with the reported `holdout_start` and the same seed count for the matching baseline. Review regressions per policy before changing any game data.

## Interpret timings

Local measurements on 2026-12-31 with Linux and SDK 8.0.134 used the Outpost starter, `godotkit dev --host` and a timer from each file write to the next JSON verdict. In `Core/Battle.cs`, replace the damage constant with an undefined name, then an incorrect value, then restore it. Verify a compiler diagnostic, a failed check and a pass in order. Across two runs these edits took 2.1 to 7.0 seconds each.

A separate dispatch experiment used a tiny console checker and a changed library dependency. Five warm paired invocations after an initial warm-up took a median of 3.2 ms in the host and 27.7 ms with a fresh `dotnet DLL` process. The median incremental build alone took 965 ms. Measure the project's own build and test costs before opting into shared process state.
