## Gameplay changes

Check project decisions and feature contracts first. For a new mechanic or changed rule, use `gd-discuss` if available to challenge the proposal and show the design changes. Leave unresolved decisions open.

Run project commands from the repository root. Give each rule one owner. Translate input into commands, resolve costs and transitions together, then present the result. Keep file access and scene wiring outside the rules. Pass time and randomness explicitly for reproducible tests. Keep dependencies narrow and directed toward the rules. Use composition. Introduce a small interchangeable interface only for a real second implementation or test double and run both through the same contract.

A different bow cost or cooldown is data. Interruptible charging needs a tested transition in code. Keep tuning and stable IDs in one authored source, validate units, ranges, unique IDs and references on load. Keep scene-local overrides in the scene. Never mutate shared defaults for current ammo, cooldown or health. Persist instance state and stable IDs in versioned saves. Keep translated labels out of rules.

Cover changed branches, invalid input, exact boundaries, failure and recovery. Reproduce bugs before fixing them. Test that one input spends its configured cost exactly once and a blocked shot spends none. Compare against idle, check the visible cue separately and test reset with two instances. For persistent changes verify save, reload and replay. Report commands, executed test counts, coverage gaps and project thresholds. Zero tests give no evidence.

Use the matching specialist when installed. Start with the question being answered before looking for files.

- Explain economy, matchups, win rates and progression with `gd-systems`. Tune or synchronize approved values with `gd-balance`.
- Plan a player study with `gd-playtest`. Operate a build with `godot-playtest` or `godot-bot`. Capture a player's bug report with `godot-report`.
- Diagnose a slowdown or plan profiling with `godot-optimize`, including first use of an existing shader. Only after isolating the bottleneck, use `godot-render-optimize` for rendering changes or `godot-sim-optimize` for gameplay tick changes.
- Use `godot-debug` for any tester console command, cheat, performance overlay or in-game comparison of sound versions. Register game actions on the shared menu and check that public exports exclude them. Make the sounds themselves with `audio-cues` or `audio-batch`.
