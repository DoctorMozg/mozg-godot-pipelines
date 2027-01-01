# C# adapter

Save as `res://debug/DebugAdapter.cs`, with no GDScript adapter beside it.

```csharp
using Godot;
using GodotDebug;

public partial class DebugAdapter : Node
{
    private record WaveArgs(int Wave);

    private DebugTools _tools;
    private Node _scene;

    public void Setup(Node registry)
    {
        _tools = new DebugTools(registry);
        _tools.Register(
            "wave.start",
            (WaveArgs a) => StartWave(a.Wave),
            new DebugOptions { Label = "Start wave", Ranges = { ["wave"] = (1, 50) } });
        _tools.Monitor("enemies", () => CountEnemies(), "count");
        _tools.Context("scene", () => _scene?.SceneFilePath ?? "");
    }

    public void SceneChanged(Node scene) => _scene = scene;

    public void Teardown() => _tools?.Dispose();

    public string[] Capabilities() => new[] { "seed.set" };

    public Godot.Collections.Dictionary CallTool(string id, Godot.Collections.Dictionary args)
    {
        if (id != "seed.set")
        {
            return new() { ["ok"] = false, ["error"] = "not_provided" };
        }

        var seed = args["seed"].AsInt32();
        GD.Seed((ulong)seed);
        return new() { ["ok"] = true, ["value"] = seed, ["error"] = "" };
    }

    // Replace both with calls into the game's own rules.
    private Variant StartWave(int wave) => wave;

    private int CountEnemies() => _scene?.GetTree().GetNodesInGroup("enemies").Count ?? 0;
}
```

The adapter needs no `#if`: public builds drop `debug/**/*.cs` from compilation.

## Registration

`DebugTools` is an instance in the `GodotDebug` namespace. Create it in `Setup` and dispose it in `Teardown`.

- `Register` takes its argument type from the lambda parameter: a record whose constructor parameters are int, float, bool or string. A `Func<Variant>` overload covers no arguments.
- Argument names are the record parameters in snake_case: `EnemyKind` is `enemy_kind`. `Ranges` and `Private` use those names, and a defaulted parameter is optional.
- `DebugOptions.Mutates` defaults to true. Set it to false for a read. `Owner` removes the action with its node.
- `Toggle` registers an on and off action, `Monitor` a metric and `Context` a value for reports.
- A thrown exception becomes `ok: false` and is kept for the report context.

## Audition a cue in the game mix

For a scene with an `AudioStreamPlayer` named `Hit`, add this registration inside `Setup`. Resolve the current scene's player when playback starts, since scenes can change during a session.

```csharp
var audio = registry.GetNode("AudioPreview");
audio.Call("register_cue", "hit", Callable.From(HitPlayer), Callable.From(PlayHit));
```

Add these methods to the adapter. For a positional sound, use the actual 2D or 3D player type. Replace the direct play call with the game's event when it has one. The event must leave the audition stream in place.

```csharp
private AudioStreamPlayer HitPlayer() => (AudioStreamPlayer)_scene.GetNode("Hit");
private void PlayHit() => HitPlayer().Play();
```

## Build property

Setup adds one marked block to the game's `.csproj`. `GodotDebugTools` defaults to true only for `Debug`, which is the editor. When true it defines `GODOT_DEBUG_TOOLS`; otherwise it removes `addons/godot_debug/**/*.cs` and `debug/**/*.cs` from `Compile`.

```bash
GodotDebugTools=true godot --headless --export-release Playtest build/game.x86_64
godot --headless --export-release Linux build/game-public.x86_64
```

Set the variable on one command, not in the shell. Unset means public.

## Game code outside `debug/`

Anything that names `DebugTools` sits inside the symbol, so public builds compile:

```csharp
#if GODOT_DEBUG_TOOLS
public void AddDebugReads(GodotDebug.DebugTools tools) => tools.Context("boss_phase", () => _phase);
#endif
```
