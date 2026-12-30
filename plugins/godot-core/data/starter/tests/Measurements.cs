using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using Outpost;

internal static class Measurements
{
    internal static object Run(JsonElement request)
    {
        if (request.GetProperty("scenario").GetString() != "early-game")
            throw new ArgumentException("Expected the early-game profile");
        int seed = request.GetProperty("seed").GetInt32();
        int size = request.GetProperty("size").GetInt32();
        int steps = request.GetProperty("steps").GetInt32();
        // Outpost fixture limits on simultaneous battles and recorded ticks, 2026-12-31.
        if (size is < 1 or > 1_000_000 || steps is < 1 or > 1_000_000)
            throw new ArgumentException($"Invalid profile size {size} or steps {steps}");

        // Run through combat and restart before sampling a fresh world (Outpost, 2026-12-31).
        Battle[] warm = [Battle.Start(seed)];
        for (int i = 0; i < 32; i++) Advance(warm);
        var battles = Enumerable.Range(0, size).Select(i => Battle.Start(unchecked(seed + i))).ToArray();
        var times = new double[steps];
        var states = new int[size * 5];
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        int gen0 = GC.CollectionCount(0), gen1 = GC.CollectionCount(1), gen2 = GC.CollectionCount(2);
        var pause = GC.GetTotalPauseDuration();
        long measuredStart = Stopwatch.GetTimestamp();
        long allocated = 0;
        for (int i = 0; i < steps; i++)
        {
            long before = GC.GetAllocatedBytesForCurrentThread();
            long start = Stopwatch.GetTimestamp();
            Advance(battles);
            times[i] = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
            allocated += GC.GetAllocatedBytesForCurrentThread() - before;

            // Include every intermediate state so a reset cannot conceal a different fight.
            int offset = 0;
            foreach (var (tick, hp, boss, charge, rng) in battles)
            {
                states[offset++] = tick;
                states[offset++] = hp;
                states[offset++] = boss;
                states[offset++] = charge;
                states[offset++] = unchecked((int)rng);
            }
            digest.AppendData(MemoryMarshal.AsBytes(states.AsSpan()));
        }
        double elapsed = Stopwatch.GetElapsedTime(measuredStart).TotalSeconds;
        double pauses = (GC.GetTotalPauseDuration() - pause).TotalMilliseconds;
        int gc0 = GC.CollectionCount(0) - gen0, gc1 = GC.CollectionCount(1) - gen1;
        int gc2 = GC.CollectionCount(2) - gen2;
        Array.Sort(times);
        double Percentile(double p) => times[(int)Math.Ceiling(times.Length * p) - 1];
        var cold = RoundTrip(battles);
        var warmSave = RoundTrip(battles);
        return new {
            context = new {
                runtime = RuntimeInformation.FrameworkDescription,
#if DEBUG
                configuration = "Debug"
#else
                configuration = "Release"
#endif
            },
            workload = battles.Length, steps = times.Length, outcome = Convert.ToHexString(digest.GetHashAndReset()),
            metrics = new {
                gc_pause_ms = pauses, simulation_tps = steps / elapsed,
                tick_ms = times.Average(), tick_p50_ms = Percentile(.50), tick_p95_ms = Percentile(.95),
                tick_p99_ms = Percentile(.99), tick_max_ms = times[^1], allocated_bytes = allocated,
                bytes_per_tick = (double)allocated / times.Length, gc0, gc1, gc2,
                first_save_ms = cold.Save, first_load_ms = cold.Load, save_ms = warmSave.Save, load_ms = warmSave.Load
            }
        };
    }

    private static void Advance(Battle[] battles)
    {
        for (int i = 0; i < battles.Length; i++)
        {
            var b = battles[i];
            if (b.Over) b = Battle.Start(unchecked((int)b.Rng));
            battles[i] = b.Step(b.Tick == 0 ? "approach" : b.Charge > 0 ? "fire" : "reload");
        }
    }

    private static (double Save, double Load) RoundTrip(Battle[] battles)
    {
        long start = Stopwatch.GetTimestamp();
        var bytes = JsonSerializer.SerializeToUtf8Bytes(battles);
        long saved = Stopwatch.GetTimestamp();
        var restored = JsonSerializer.Deserialize<Battle[]>(bytes);
        long loaded = Stopwatch.GetTimestamp();
        if (restored is null || !restored.SequenceEqual(battles)) throw new InvalidOperationException("Save drift");
        return (Stopwatch.GetElapsedTime(start, saved).TotalMilliseconds,
            Stopwatch.GetElapsedTime(saved, loaded).TotalMilliseconds);
    }
}
