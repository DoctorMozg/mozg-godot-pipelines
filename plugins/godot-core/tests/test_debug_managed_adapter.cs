#nullable enable
using System;
using System.Runtime.CompilerServices;
using System.Threading.Tasks;
using Godot;
using GodotDebug;

// The game-owned adapter a C# project keeps at res://debug/DebugAdapter.cs.
public partial class DebugAdapter : Node
{
    private record WaveArgs(int Wave);

    private record SpawnArgs(string EnemyKind, int Count = 1, float Speed = 2.5f, bool Elite = false);

    private record BadArgs(Vector2 At);

    private DebugTools? _tools;
    private bool _paths;

    public void Setup(Node registry)
    {
        _tools = new DebugTools(registry);
        _tools.Register<WaveArgs>("wave.start", a => a.Wave);
        _tools.Register<SpawnArgs>(
            "enemy.spawn",
            a => $"{a.EnemyKind}:{a.Count}:{a.Speed}:{a.Elite}",
            new DebugOptions
            {
                Label = "Spawn enemy",
                Ranges = { ["count"] = (1, 50) },
                Private = { "enemy_kind" },
            });
        _tools.Register("state.peek", () => 3, new DebugOptions { Mutates = false });
        _tools.Register("wave.crash", () => throw new InvalidOperationException("boom"));
        _tools.Register("task.drop", DropFaultedTask);
        var spawner = new Node { Name = "Spawner" };
        AddChild(spawner);
        _tools.Register("wave.skip", () => true, new DebugOptions { Owner = spawner });
        _tools.Toggle("ai.paths", () => _paths, on => _paths = on);
        _tools.Monitor("enemies", () => 7, "count");
        _tools.Context("wave", () => 4);
    }

    public void SceneChanged(Node scene)
    {
    }

    public void Teardown() => _tools?.Dispose();

    public string[] Capabilities() => new[] { "seed.set" };

    public Godot.Collections.Dictionary CallTool(string id, Godot.Collections.Dictionary args) =>
        new() { ["ok"] = true, ["value"] = args["seed"], ["error"] = "" };

    public Godot.Collections.Dictionary RunFromCSharp() => new()
    {
        ["wave"] = _tools!.Run("wave.start", new() { ["wave"] = 5 }),
        ["listed"] = _tools.Catalogue().Count,
    };

    // Names the refusals a typo would cause, so they are visible before a private value leaks.
    public string[] Rejected()
    {
        var tools = _tools!;
        return new[]
        {
            Refusal(() => tools.Register<BadArgs>("bad.type", _ => 0)),
            Refusal(() => tools.Register<WaveArgs>(
                "bad.private", _ => 0, new DebugOptions { Private = { "wavee" } })),
            Refusal(() => tools.Register<WaveArgs>(
                "bad.range", _ => 0, new DebugOptions { Ranges = { ["Wave"] = (0, 1) } })),
            Refusal(() => tools.Register(" ", () => 0)),
        };
    }

    private static string Refusal(Action register)
    {
        try
        {
            register();
        }
        catch (ArgumentException error)
        {
            return error.Message;
        }

        return "";
    }

    private static Variant DropFaultedTask()
    {
        Fault();
        GC.Collect();
        GC.WaitForPendingFinalizers();
        return true;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static void Fault() => Task.FromException(new InvalidOperationException("dropped"));
}
