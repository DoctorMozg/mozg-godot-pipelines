#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using Godot;

namespace GodotDebug;

public sealed class DebugOptions
{
    public bool Mutates { get; init; } = true;
    public string? Label { get; init; }

    // The registry drops the action when this node leaves the tree.
    public Node? Owner { get; init; }

    // Keys of Ranges and Private are argument names: the record parameter in snake_case.
    public Dictionary<string, (double Min, double Max)> Ranges { get; } = new();
    public HashSet<string> Private { get; } = new();
}

// C# binding of the GDScript debug registry. Create one in the adapter's Setup and dispose it in
// Teardown.
public sealed class DebugTools : IDisposable
{
    private const int MaxExceptions = 50;
    private const int MaxExceptionLength = 500;

    private record ToggleArgs(bool Enabled);

    private readonly Node _registry;
    private readonly Queue<string> _exceptions = new();
    private readonly HashSet<string> _failedReads = new();
    private long _allocated = GC.GetTotalAllocatedBytes();
    private ulong _allocationFrame = ulong.MaxValue;
    private double _allocationKb;

    public DebugTools(Node registry)
    {
        ArgumentNullException.ThrowIfNull(registry);
        if (!registry.HasMethod("register"))
        {
            throw new ArgumentException(
                $"{registry.Name} is not a debug registry: it has no register()", nameof(registry));
        }

        _registry = registry;
        TaskScheduler.UnobservedTaskException += OnUnobservedTaskException;
        Monitor("managed.heap", () => GC.GetTotalMemory(false) / 1048576.0, "MB");
        Monitor("managed.allocated", AllocatedSinceLastFrame, "KB");
        Monitor("managed.collections", () => GC.CollectionCount(0), "count");
        Context("managed_exceptions", Exceptions);
    }

    // TArgs is a record whose constructor parameters are int, float, bool or string.
    public Error Register<TArgs>(string id, Func<TArgs, Variant> run, DebugOptions? options = null)
    {
        ArgumentNullException.ThrowIfNull(run);
        var constructors = typeof(TArgs).GetConstructors();
        if (constructors.Length != 1)
        {
            throw new ArgumentException(
                $"{typeof(TArgs).Name} needs exactly one public constructor");
        }

        var constructor = constructors[0];
        var parameters = constructor.GetParameters();
        var names = parameters.Select(p => p.Name!.ToSnakeCase()).ToArray();
        options ??= new DebugOptions();
        return Add(id, Schema(parameters, names, options), options, args =>
        {
            var values = parameters.Select((p, i) => Bind(p, names[i], args)).ToArray();
            return run((TArgs)constructor.Invoke(values));
        });
    }

    public Error Register(string id, Func<Variant> run, DebugOptions? options = null)
    {
        ArgumentNullException.ThrowIfNull(run);
        return Add(id, new Godot.Collections.Dictionary(), options ?? new DebugOptions(), _ => run());
    }

    public Error Toggle(string id, Func<bool> get, Action<bool> set, DebugOptions? options = null)
    {
        ArgumentNullException.ThrowIfNull(get);
        ArgumentNullException.ThrowIfNull(set);
        return Register<ToggleArgs>(
            id,
            args =>
            {
                set(args.Enabled);
                return get();
            },
            options);
    }

    public Error Monitor(string id, Func<double> read, string unit)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(id);
        ArgumentNullException.ThrowIfNull(read);
        ArgumentNullException.ThrowIfNull(unit);
        var metrics = _registry.GetNodeOrNull("Metrics");
        if (metrics == null)
        {
            GD.PushWarning($"debug metric {id} skipped: the registry has no Metrics child");
            return Error.Unavailable;
        }

        var guarded = Callable.From(() => Read(id, () => read()));
        var result = metrics.Call("add_metric", new StringName(id), guarded, unit).As<Error>();
        if (result != Error.Ok)
        {
            GD.PushWarning($"debug metric {id} was not added: {result}");
        }

        return result;
    }

    public void Context(string key, Func<Variant> read)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(key);
        ArgumentNullException.ThrowIfNull(read);
        if (!_registry.HasMethod("add_context"))
        {
            GD.PushWarning($"debug context {key} skipped: the registry has no add_context()");
            return;
        }

        var guarded = Callable.From(() => Read(key, read));
        _registry.Call("add_context", new StringName(key), guarded);
    }

    public Godot.Collections.Dictionary Run(
        string id, Godot.Collections.Dictionary? args = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(id);
        return _registry
            .Call("run", new StringName(id), args ?? new Godot.Collections.Dictionary())
            .AsGodotDictionary();
    }

    public Godot.Collections.Array<Godot.Collections.Dictionary> Catalogue() =>
        _registry.Call("catalogue").AsGodotArray<Godot.Collections.Dictionary>();

    public void Dispose() =>
        TaskScheduler.UnobservedTaskException -= OnUnobservedTaskException;

    private Error Add(
        string id,
        Godot.Collections.Dictionary schema,
        DebugOptions options,
        Func<Godot.Collections.Dictionary, Variant> run)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(id);
        var action = new Godot.Collections.Dictionary
        {
            ["id"] = id,
            ["label"] = options.Label ?? id,
            ["args"] = schema,
            ["mutates"] = options.Mutates,
            // Godot would log a thrown exception and hand the registry null, which reads as success.
            ["run"] = Callable.From<Godot.Collections.Dictionary, Variant>(args =>
            {
                try
                {
                    return run(args);
                }
                catch (Exception error)
                {
                    var cause = error is TargetInvocationException ? error.InnerException! : error;
                    var message = $"{cause.GetType().Name}: {cause.Message}";
                    Record($"{id}: {cause}");
                    GD.PushError($"debug action {id} failed: {message}");
                    return new Godot.Collections.Dictionary { ["ok"] = false, ["error"] = message };
                }
            }),
        };
        if (options.Owner != null)
        {
            action["owner"] = options.Owner;
        }

        var result = _registry.Call("register", action).As<Error>();
        if (result != Error.Ok)
        {
            GD.PushWarning($"debug action {id} was not registered: {result}");
        }

        return result;
    }

    private static Godot.Collections.Dictionary Schema(
        ParameterInfo[] parameters, string[] names, DebugOptions options)
    {
        var unknown = options.Private.Concat(options.Ranges.Keys).Except(names).ToArray();
        if (unknown.Length > 0)
        {
            throw new ArgumentException(
                $"no argument named {string.Join(", ", unknown)}; has {string.Join(", ", names)}");
        }

        var schema = new Godot.Collections.Dictionary();
        for (var i = 0; i < parameters.Length; i++)
        {
            var parameter = parameters[i];
            var type = TypeName(parameter);
            var arg = new Godot.Collections.Dictionary { ["type"] = type };
            if (parameter.HasDefaultValue && parameter.DefaultValue != null)
            {
                arg["default"] = ToVariant(parameter.DefaultValue);
            }

            if (options.Ranges.TryGetValue(names[i], out var range))
            {
                arg["min"] = range.Min;
                arg["max"] = range.Max;
            }

            if (options.Private.Contains(names[i]))
            {
                arg["private"] = true;
            }

            schema[names[i]] = arg;
        }

        return schema;
    }

    private static string TypeName(ParameterInfo parameter) =>
        Type.GetTypeCode(parameter.ParameterType) switch
        {
            _ when parameter.ParameterType.IsEnum => throw Unsupported(parameter),
            TypeCode.Int32 or TypeCode.Int64 => "int",
            TypeCode.Single or TypeCode.Double => "float",
            TypeCode.Boolean => "bool",
            TypeCode.String => "string",
            _ => throw Unsupported(parameter),
        };

    private static ArgumentException Unsupported(ParameterInfo parameter) =>
        new($"argument {parameter.Name} has unsupported type {parameter.ParameterType.Name}");

    private static Variant ToVariant(object value) => value switch
    {
        int number => number,
        long number => number,
        float number => number,
        double number => number,
        bool flag => flag,
        _ => (string)value,
    };

    private static object? Bind(
        ParameterInfo parameter, string name, Godot.Collections.Dictionary args)
    {
        if (!args.TryGetValue(name, out var value))
        {
            return parameter.HasDefaultValue
                ? parameter.DefaultValue
                : throw new ArgumentException($"missing argument {name}");
        }

        return Type.GetTypeCode(parameter.ParameterType) switch
        {
            TypeCode.Int32 => checked((int)value.AsInt64()),
            TypeCode.Int64 => value.AsInt64(),
            TypeCode.Single => value.AsSingle(),
            TypeCode.Double => value.AsDouble(),
            TypeCode.Boolean => value.AsBool(),
            _ => value.AsString(),
        };
    }

    private Variant Read(string name, Func<Variant> read)
    {
        try
        {
            return read();
        }
        catch (Exception error)
        {
            // Metrics are read every frame, so one broken reader is reported once.
            if (_failedReads.Add(name))
            {
                Record($"{name}: {error}");
                GD.PushError($"debug reader {name} failed: {error.Message}");
            }

            return default;
        }
    }

    private double AllocatedSinceLastFrame()
    {
        var frame = Engine.GetProcessFrames();
        if (frame != _allocationFrame)
        {
            var total = GC.GetTotalAllocatedBytes();
            _allocationKb = (total - _allocated) / 1024.0;
            _allocated = total;
            _allocationFrame = frame;
        }

        return _allocationKb;
    }

    private Variant Exceptions()
    {
        lock (_exceptions)
        {
            return new Godot.Collections.Array<string>(_exceptions);
        }
    }

    private void Record(string text)
    {
        lock (_exceptions)
        {
            _exceptions.Enqueue(text.Length > MaxExceptionLength ? text[..MaxExceptionLength] : text);
            while (_exceptions.Count > MaxExceptions)
            {
                _exceptions.Dequeue();
            }
        }
    }

    private void OnUnobservedTaskException(object? sender, UnobservedTaskExceptionEventArgs args) =>
        Record($"unobserved task: {args.Exception.GetBaseException()}");
}
