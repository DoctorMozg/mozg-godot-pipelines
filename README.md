<p align="center"><img src="assets/hero/mozg-godot.webp" alt="mozg-godot: Godot 4 game-dev plugins for Claude Code and Codex" width="100%"></p>

# mozg-godot

<p align="center">
  <a href="https://github.com/DoctorMozg/mozg-godot-pipelines/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/DoctorMozg/mozg-godot-pipelines/ci.yml?branch=main&amp;label=CI&amp;logo=github&amp;style=flat" alt="CI" /></a>
  <a href="#requirements"><img src="https://img.shields.io/badge/Godot%204-126B67?style=flat&amp;logo=godotengine" alt="Godot 4" /></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.11%2B-1D5EAA?style=flat&amp;logo=python" alt="Python: 3.11+" /></a>
  <a href="#install"><img src="https://img.shields.io/badge/Claude%20Code%20%2B%20Codex-6445A3?style=flat" alt="Claude Code + Codex" /></a>
  <a href="#plugins"><img src="https://img.shields.io/badge/Log--based%20checks-505C69?style=flat" alt="Log-based checks" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-1D5EAA?style=flat" alt="License: MIT" /></a>
</p>

A plugin marketplace for Godot 4 game development, for Claude Code and Codex. Agents get fast checks judged by the Godot log and an explicit summary line, never by exit code alone. Project data (assets, design records, strings) lives as JSON records, managed by small stdlib Python kits that the skills call.

## Plugins

<p align="center"><img src="assets/gifs/mozg-godot-plugins.gif" alt="Eight plugin cards arrive as each is installed, each with its stdlib Python kit, skill count and job, ending on 8 plugins, 8 kits, 24 skills" width="100%"></p>

| Plugin         | Kit         | Skills                                                                                                                                                                                                                   | What it does                                                                                                                                                                        |
| -------------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `godot-core`   | `godotkit`  | `godot-init`, `godot-scene`, `godot-shader`, `godot-test`, `godot-csharp`, `godot-optimize`, `godot-sim-optimize`, `godot-render-optimize`, `godot-report`, `godot-verify`, `godot-playtest`, `godot-bot`, `godot-debug` | Project guidance, checks, play reports, profiling and optimization                                                                                                                  |
| `godot-assets` | `assetkit`  | `asset-registry`, `review-hub`                                                                                                                                                                                           | Asset registry with immutable versions, review events, provenance and a folded status, plus a browser review hub                                                                    |
| `game-design`  | `designkit` | `gd-balance`, `gd-canon`, `gd-contracts`, `gd-discuss`, `gd-loop`, `gd-feel`, `gd-playtest`, `gd-systems`, `gd-interview`, `gd-research`, `gd-review`                                                                    | Feature review, loops, feedback, playtesting, contracts and balance models                                                                                                          |
| `godot-l10n`   | `l10nkit`   | `l10n-strings`, `l10n-translate`                                                                                                                                                                                         | Strings as records, built into PO files, checked for parity and leaks, translated in masked batches                                                                                 |
| `godot-studio` | `studiokit` | `studio-lanes`, `studio-decide`, `godot-review`                                                                                                                                                                          | File-owned lanes in warm worktrees, ownership and frozen-test guards, a merge queue gated on the merged tree, architecture decision records                                         |
| `godot-art`    | `artkit`    | `art-bible`, `art-batch`                                                                                                                                                                                                 | Art bible and briefs with approved roots, fal output registered with its cost and prompt, import and GLB budget audits, readability and style judges                                |
| `godot-ui`     | `uikit`     | `ui-brief`, `ui-build`                                                                                                                                                                                                   | UI briefs and design tokens, a generated Godot Theme, scene scans, layout checks at every size, HTML prototype and handoff, captures in the hub, readability and conformance judges |
| `godot-audio`  | `audiokit`  | `audio-cues`, `audio-batch`                                                                                                                                                                                              | A cue sheet and audio policy, header, level, loop seam and BS.1770 loudness checks, bus layout lint, seeded synth sounds, fal and synth output registered for listening in the hub  |

`godot-l10n` also ships the `l10n-judge` agent, which reviews translations in a fresh context. `godot-studio` ships the `architecture-reviewer` agent for high-risk lanes, and calls godot-core's `godotkit` for worktrees and the gate, so it needs godot-core installed too. `godot-art` ships the `art-readability-judge` and `art-style-judge` agents, calls godot-assets' `assetkit` to register versions, and leaves generation to the fal-media plugin of the mozg-video marketplace. `godot-ui` ships the `ui-readability-judge` and `ui-conformance-judge` agents and calls godot-core's `godotkit`, godot-assets' `assetkit` and godot-l10n's `l10nkit`. `godot-audio` ships no judge, because an agent cannot hear: its reports say "measured, not heard" and the owner listens in the hub. It calls godot-assets' `assetkit` and leaves generation to fal-media.

A Godot run is judged by its log and its summary line, never by the exit code alone. `godotkit gate` runs every step, a fix means a whole new run, and only a passing gate writes the receipt that lets a commit through.

<p align="center"><img src="assets/gifs/godot-core-gate.gif" alt="The godotkit gate runs import, check, boot and test; boot exits 0 but a SCRIPT ERROR log line fails it, a fix and rerun pass every step, and the gate receipt lets the commit through" width="100%"></p>

`godot-assets` registers every version as pending review, and the owner approves, retakes with a hint or rejects it in the review hub.

<p align="center"><img src="assets/gifs/godot-assets-hub.gif" alt="The assetkit review hub lists three assets pending review: one is approved, one is retaken with a hint and gets a new version, one is rejected, and the folded status counts update" width="100%"></p>

`game-design` keeps progression in JSON records that `designkit` analyzes for dead ends and simulates against a time budget.

<p align="center"><img src="assets/gifs/game-design-balance.gif" alt="designkit analyzes a progression graph of JSON node records and simulates it, charting cumulative hours against an 8 h target; after two record edits the rerun lands within the band" width="100%"></p>

`godot-l10n` keeps strings as records, catches leaks in GDScript, masks placeholders during translation, and builds PO files that Godot resolves.

<p align="center"><img src="assets/gifs/godot-l10n-strings.gif" alt="l10nkit finds a missing key and a hard-coded string in a GDScript file, masks placeholders in a translation batch and restores them, builds PO files, and Godot resolves tr() in Russian and German" width="100%"></p>

`godot-studio` splits work into file-owned lanes, and the merge queue runs the gate on the merged tree before anything lands on main.

<p align="center"><img src="assets/gifs/godot-studio-lanes.gif" alt="Two file-owned studiokit lanes open in warm worktrees, the ownership hook refuses an edit outside a lane, both lanes pass lane check, and the merge queue runs the gate on the merged tree before one verified merge lands on main" width="100%"></p>

The plan and the decisions behind it are in [docs/plan.md](docs/plan.md).

## From feature idea to playtest

Start with [godot-init](plugins/godot-core/skills/godot-init/SKILL.md) for project-specific coding and testing conventions. Run `godotkit guidance --project P` for a read-only diff. Check the scope and instructions, then apply the approved preview with `godotkit guidance --project P --apply TOKEN`. Use `--separate` on both calls when each host needs its own rules. [Project guidance](plugins/godot-core/skills/godot-init/references/guidance.md) explains updates and conflicts.

For example, should players risk another fight before extraction?

1. [gd-discuss](plugins/game-design/skills/gd-discuss/SKILL.md) challenges the feature, drafts the GDD change and proposes a staged implementation plan. Design edits require approval.
1. [gd-loop](plugins/game-design/skills/gd-loop/SKILL.md) compares leaving, waiting and fighting again at different health and loot levels. [gd-systems](plugins/game-design/skills/gd-systems/SKILL.md) checks whether the rewards make one policy dominant.
1. [gd-feel](plugins/game-design/skills/gd-feel/SKILL.md) specifies when the input commits and how the player knows. [gd-playtest](plugins/game-design/skills/gd-playtest/SKILL.md) separates unaided choices from prompted finishes. Use the Godot play bridge or bot for a machine run.
1. For a measured bottleneck, use [godot-sim-optimize](plugins/godot-core/skills/godot-sim-optimize/SKILL.md) for tick or allocation costs and [godot-render-optimize](plugins/godot-core/skills/godot-render-optimize/SKILL.md) for rendering. Retain the same decisions and visual cues.

### Report a problem while playing

[godot-report](plugins/godot-core/skills/godot-report/SKILL.md) accepts a chat note even after the game closes. Pair each game with a stable project ID. For optional in-game capture, review the [bridge installation](plugins/godot-core/skills/godot-init/references/report-bridge.md) and check for input conflicts first.

```bash
godotkit report add --project P --project-id arena "Exit locked after loading"
godotkit report-setup --project P --project-id arena
# After approving the settings diff and scripts
godotkit report-setup --project P --project-id arena --apply
godotkit report import --project P --project-id arena "$spool"
godotkit report summary --project P
```

In an editor run or a dedicated export with the `godot_report` feature, press F8 or click the right stick to mark the moment. Press F9 or click the left stick for notes and the spool path. Importing a marker again preserves its ID. The local digest ranks blockers and counts observations and known sessions. Ask for a fix plan when ready. No automatic issue filing or uploads.

### Add debug tools to a game

[godot-debug](plugins/godot-core/skills/godot-debug/SKILL.md) adds an optional menu (F3), console (backtick), performance HUD and typed game actions, with adapters in [GDScript](plugins/godot-core/skills/godot-debug/references/gdscript.md) or [C#](plugins/godot-core/skills/godot-debug/references/csharp.md). Public export presets exclude the tools. Check an adopted project with `godotkit debug-check --project P`.

## Shorten the edit loop

Run the smallest check that exercises the change, then run the full suite and the project gate before handoff. The [testing skill](plugins/godot-core/skills/godot-test/SKILL.md) covers SDK tests, console harnesses and scene entries.

```bash
# GDScript or registered scene tests
godotkit test --project game --since HEAD --require-run

# C# simulation tests without launching Godot
godotkit core-test --target Tests/Game.Tests.csproj --kind sdk --filter 'FullyQualifiedName~SupplyTests'
```

The .NET SDK is optional. Use a trusted project because a build executes project code. Run the unfiltered core suite separately, then rebuild the game and use a .NET Godot binary for managed scenes. A gate receipt for `game/` cannot cover sibling tests.

### Watch C# edits

Start at the repository root, including sibling test projects. For an existing game, run `godotkit discover` and review the candidates before `godotkit discover --write`. Fill in `godotkit.dev.json` with the real paths, checks and success markers. Ignore local `.godotkit/` reports in Git.

```bash
godotkit test --affected --since HEAD --list
godotkit dev                   # stop with Ctrl+C before the full run
godotkit test --full
```

For a standalone example, run `godotkit new-core Outpost` and follow the [C# walkthrough](plugins/godot-core/skills/godot-csharp/references/protocols.md). It includes a pure gameplay library, regression checks, a checkpointed encounter and a parallel balance sweep. The [C# skill](plugins/godot-core/skills/godot-csharp/SKILL.md) covers failures, trusted console host reuse and managed scenes.

### Review a game and measure a change

Use [godot-review](plugins/godot-studio/skills/godot-review/SKILL.md) to review gameplay, simulation, C# integration, rendering, tests, balance and player experience. Run `studiokit review --branch main` for a routing plan. The skill dispatches the reviewers and validates their evidence. Use `--deep` to cover every role.

Use [godot-shader](plugins/godot-core/skills/godot-shader/SKILL.md) to make one sprite flash, bend grass or apply a screen effect behind the UI. The [recipes](plugins/godot-core/skills/godot-shader/references/recipes.md) show how to bind parameters from C# and GDScript and run the [pixel tests](plugins/godot-core/data/shaders/effects_test.gd).

Use [godot-optimize](plugins/godot-core/skills/godot-optimize/SKILL.md) to profile a managed simulation or a rendered scene, replay a counterexample and compare paired runs. The [adapter guide](plugins/godot-core/skills/godot-optimize/references/adapters.md) includes a standalone example and the native monitor contract.

For project work, all three optimizers run independent [code](plugins/godot-core/agents/engine-usage.md) and [release](plugins/godot-core/agents/engine-releases.md) scans alongside profiling. The first locates equivalent implementations and exceptions. The second checks public API terms against official releases. The result separates changes supported by the game's engine, renderer and C# SDK from options that need an upgrade. A replacement still needs a matched benchmark and behavior check. Standalone test plans skip these scans.

For a cold version check, `godotkit engine-release` reads only the [official release archive](https://godotengine.org/download/archive/). The default eight-second deadline covers the whole lookup, including DNS and response download (SGO-603, 2027-01-01). Use `--timeout` to shorten it. A failed lookup returns `ok: false` and `stable: null`. Continue with local evidence and report the missing version. Without shell access the optimizer uses supplied evidence and marks current release status unverified. The three optimization skills block direct web tools for the rest of the Claude Code turn because background searches can delay exit.

```bash
godotkit new-core Outpost
cd Outpost
godotkit test --full
dll=tests/bin/Release/net8.0/Checks.dll
godotkit profile --scenario early-game --adapter "$dll" --size 100 --steps 500 --out control.json
godotkit invariants --scenario early-game --adapter "$dll" --steps 100 --seeds 4 --invariant save_load
godotkit soak --scenario early-game --adapter "$dll" --days 200 --invariant charge_bounds
```

### Verify the player outcome

- For UI or gameplay, [judge a played session](plugins/godot-core/skills/godot-playtest/SKILL.md) with `--require-effect --control IDLE_SESSION`. Replay the same frame schedule without input in the control. A timer that wins both sessions fails this check.
- For scale tests, set [`perf.workload`](plugins/godot-core/skills/godot-verify/SKILL.md) to the custom monitor that counts active entities. Check the rendered scene and zoom separately.
- For [balance changes](plugins/game-design/skills/gd-balance/SKILL.md), run `designkit compare --before base.jsonl --after candidate.jsonl --metric survival`. Keep losses in both samples. Review missing entrants and individual seeds before interpreting the averages.

## Requirements

- Python 3.11 or newer. The kits use only the standard library.
- A Godot 4 binary, found through `GODOT_BIN`, then `PATH`.
- Optional tools (formatter, Xvfb, ffmpeg) are detected and reported, never required.

`godotkit doctor --project <path>` reports the Godot binary, the optional tools, whether a display is reachable, and which godot-core files the project has adopted.

## Install

```bash
claude plugin marketplace add /path/to/mozg-godot-plugins
claude plugin install godot-core@mozg-godot
claude plugin install godot-assets@mozg-godot
claude plugin install game-design@mozg-godot
claude plugin install godot-l10n@mozg-godot
claude plugin install godot-studio@mozg-godot
claude plugin install godot-art@mozg-godot
claude plugin install godot-ui@mozg-godot
claude plugin install godot-audio@mozg-godot
```

### Codex

Codex reads `.claude-plugin/marketplace.json` directly, so there is no separate Codex manifest. Verified on Codex CLI 0.169.0 (2026-11-14).

```bash
codex plugin marketplace add /path/to/mozg-godot-plugins
codex plugin add godot-core@mozg-godot   # likewise godot-assets, game-design, godot-l10n, godot-studio, godot-art, godot-ui, godot-audio
```

- Codex leaves a plugin's `bin/` off PATH. Each skill's hard rules give the kit path (`<plugin>/bin/<kit>`), so agents call kits by path. A shell outside an agent uses the installed copy under `~/.codex/plugins/cache/mozg-godot/<plugin>/<version>/bin/`.
- Plugin hooks (edit guards, post-edit lint, commit-needs-receipt, hub URL at session start) stay skipped until they are trusted in the `/hooks` review. Trust is tied to a hash of the hook, so a plugin update asks again.
- Codex loads no plugin agents. A skill that needs one (the l10n judge) spawns a fresh subagent and hands it the agent file.
- In the workspace-write sandbox, headless Godot runs work. Commands that draw on a display (`godotkit shot`, native tests, `l10nkit shot`) fail with reason `display_unreachable`, and `assetkit hub serve` refuses with `sandboxed_network`. The sandbox blocks the X11 socket and runs commands in a network namespace that the browser cannot reach. Run them outside the sandbox (approve the escalation), or use `assetkit hub build` for a static page.
- Trigger evals (`claude plugin eval`) are Claude Code only.

## Develop

```bash
make check         # lint, types, layout rules, plugin validation, pre-commit, tests
make test-godot    # tests that run a real Godot 4 binary (GODOT_BIN or PATH)
make test-browser  # tests that drive headless Chrome
make test-codex    # live Codex test, costs about 9k tokens on the copied login (auth.json, probe 2026-11-14)
make fmt           # format and auto-fix Python
```

The native crowd test measures wall time, including presentation. Run it on an idle GPU with a working display. If `frame_ms` also trips the budget, check GPU load and whether the runner fell back to Xvfb. On Linux with multiple GPUs, select the Vulkan driver for the test process only. For example, this ran the full workload on the Radeon GPU with X11 (Godot 4.7.2, 2026-12-30). Use the display and driver path from the test host.

```bash
DISPLAY=:0 VK_DRIVER_FILES=/usr/share/vulkan/icd.d/radeon_icd.json make test-godot
```

### Evaluate the Godot debug skills

Run from the repository root with the development environment active.

```bash
make eval-offline   # edit loop, no Claude login
make eval-fast      # milestone, billed
make eval-full      # release, billed
```

The offline check tests the skill examples, guidance, routing hook and command validation. The live runs use the logged-in Claude CLI. Each starts four concurrent sessions in separate temporary copies of the RTS testbed with generated project guidance. The cases cover a tester command, the performance HUD, in-game sound previews and diagnosing a slowdown.

Both levels use the same case prompts, tools, graders and 240-second limit per session. Fast selects Opus 4.6 with extended thinking off. Full selects Opus 5.6. These settings apply only to child processes. Keep the full run for release checks because a faster model can give a different answer.

The runner parses suggested kit arguments without executing the answer. For example, a HUD setup needs an action the game owns, such as `--require wave.start --require tool:hud`. A setup with only `--require tool:hud` fails with `missing_game_action`. Argument checks cannot confirm that a given game implements an action, has a preset, or registered a cue.

Local SGO-639 measurements on 2027-01-02 put the offline check at 0.79 seconds and the fast run at 51.1 seconds for all four cases. Aim for under 5 seconds offline and under 60 seconds for a milestone. An earlier fast run passed three cases. Its sound answer matched the keyword grader, but the checker found no complete preview command. The skill now asks for the full example. The checks allow placeholders for version IDs and require explicit game actions because they do not read a supplied project path.

Run the paid profiles separately when timing them. The same day's release check passed all four in 199.5 seconds on its own. Two earlier runs alongside other sessions hit the 240-second limit on slowdown diagnosis. The runner reports a timeout as a failure and does not retry it.
