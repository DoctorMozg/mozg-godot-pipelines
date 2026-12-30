namespace Outpost;

// Original outpost combat fixture, 2026-12-31. Seed 48 reaches victory with five HP.
// The player can reload early for cover or empty the battery for maximum damage.
public sealed record Battle(int Tick, int Hp, int Boss, int Charge, uint Rng)
{
    public const int DefaultDamage = 8;
    public bool Over => Boss == 0 || Hp == 0;

    public static Battle Start(int seed)
    {
        var rng = unchecked((uint)seed);
        return new Battle(0, 24, 35 + (int)(rng * 13 % 27), 2, rng);
    }

    public Battle Step(string? action, int damage = DefaultDamage)
    {
        if (damage < 1) throw new ArgumentOutOfRangeException(nameof(damage));
        if (Tick == 0 && action == "approach")
            return this with { Tick = 1 + (int)(Rng % 3) };
        if (Tick == 0 || Over) throw new InvalidOperationException($"No fight at tick {Tick}");
        var (charge, boss, cover) = action switch
        {
            "fire" when Charge > 0 => (Charge - 1, Math.Max(0, Boss - damage), 0),
            "reload" => (3, Boss, 3),
            _ => throw new InvalidOperationException($"Cannot {action} with {Charge} charges")
        };

        // Numerical Recipes LCG. Saving this word preserves the next enemy roll.
        uint next = unchecked(Rng * 1664525 + 1013904223);
        int hit = boss == 0 ? 0 : 4 + (int)((next >> 16) % 5) - cover;
        return new Battle(Tick + 1, Math.Max(0, Hp - hit), boss, charge, next);
    }
}
