using System.Security.Cryptography;
using System.Text.Json;
using Outpost;

internal static class Exercise
{
    internal static object Run(JsonElement request)
    {
        string? unit = request.GetProperty("unit").GetString();
        if (request.GetProperty("scenario").GetString() != "early-game" || unit is not ("steps" or "days"))
            throw new ArgumentException("Expected early-game in steps or days");
        int seed = request.GetProperty("seed").GetInt32();
        int limit = request.GetProperty("limit").GetInt32();
        var checks = new Dictionary<string, int>();
        foreach (var name in request.GetProperty("invariants").EnumerateArray())
        {
            string? rule = name.GetString();
            if (rule is not ("charge_bounds" or "save_load") || !checks.TryAdd(rule, 0))
                throw new ArgumentException($"Unknown or repeated invariant {rule}");
        }
        if (checks.Count == 0) throw new ArgumentException("Specify at least one invariant");
        bool replay = request.TryGetProperty("commands", out var input);
        if (!replay && limit <= 0) throw new ArgumentOutOfRangeException(nameof(limit));
        var state = Battle.Start(seed);
        var rng = new Random(seed);
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        int ticks = 0, progress = 0, last = 0, idleTicks = 0;
        string status = "ok";
        string? failure = null;
        // Prime serializer metadata before measuring retained managed memory.
        var initial = JsonSerializer.SerializeToUtf8Bytes(state);
        if (checks.ContainsKey("save_load")) _ = JsonSerializer.Deserialize<Battle>(initial);
        long managedStart = GC.GetTotalMemory(true);
        while (replay ? ticks < input.GetArrayLength() : progress < limit)
        {
            if (state.Over) state = Battle.Start(unchecked((int)state.Rng));
            var action = replay ? input[ticks].GetString() : Choose(state, rng);
            if (state.Tick == 0 ? action != "approach" :
                action != "reload" && !(action == "fire" && state.Charge > 0))
            {
                status = "invalid";
                break;
            }
            state = state.Step(action);
            ticks++;
            idleTicks = Math.Max(idleTicks, ticks - last);
            // Outpost exercise protocol, 2026-12-31. One action is a step and one finished battle is a day.
            if (unit == "steps" || state.Over)
            {
                progress++;
                last = ticks;
            }
            var bytes = JsonSerializer.SerializeToUtf8Bytes(state);
            digest.AppendData(bytes);
            foreach (string rule in checks.Keys)
            {
                checks[rule]++;
                // Battle.Step refills a battery to three charges (Outpost fixture, 2026-12-31).
                bool valid = rule == "charge_bounds" ? state.Charge is >= 0 and <= 3
                    : JsonSerializer.Deserialize<Battle>(bytes) == state;
                if (!valid) failure ??= rule;
            }
            if (failure is not null)
            {
                status = "failed";
                break;
            }
        }
        long managedEnd = GC.GetTotalMemory(true);
        // Reconstruct only the failed prefix so successful soaks retain no command history.
        var commands = failure is null ? null : replay
            ? input.EnumerateArray().Take(ticks).Select(x => x.GetString()).ToArray()
            : Generate(seed).Take(ticks).ToArray();
        return new { status, progress, ticks, checks, outcome = Convert.ToHexString(digest.GetHashAndReset()),
            idleTicks, managedStart, managedEnd, failure, commands };
    }

    private static IEnumerable<string> Generate(int seed)
    {
        var state = Battle.Start(seed);
        var rng = new Random(seed);
        while (true)
        {
            if (state.Over) state = Battle.Start(unchecked((int)state.Rng));
            string action = Choose(state, rng);
            yield return action;
            state = state.Step(action);
        }
    }

    // Outpost stress policy, 2026-12-31. Sometimes reload early even with charge remaining.
    private static string Choose(Battle state, Random rng) =>
        state.Tick == 0 ? "approach" : state.Charge == 0 || rng.Next(4) == 0 ? "reload" : "fire";
}
