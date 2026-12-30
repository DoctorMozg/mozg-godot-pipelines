using System.Text.Json;
using Outpost;

var format = new JsonSerializerOptions(JsonSerializerDefaults.Web);
void Write(object data) => Console.WriteLine(JsonSerializer.Serialize(data, format));

if (args.Length != 0 && args is not ["--checks"])
    throw new ArgumentException("Expected --checks or a request on stdin");
var input = args.Length == 0 && Console.IsInputRedirected ? Console.In.ReadToEnd() : "";
if (string.IsNullOrWhiteSpace(input))
{
    var ready = Battle.Start(48).Step("approach");
    var empty = ready.Step("fire").Step("fire");
    if (empty.Charge != 0 || empty.Boss != 22)
        throw new InvalidOperationException("Unexpected damage or charge");
    Console.WriteLine("ok  two shots consume both charges");
    var restored = JsonSerializer.Deserialize<Battle>(JsonSerializer.Serialize(empty));
    if (restored?.Step("reload") != empty.Step("reload"))
        throw new InvalidOperationException("Restored battle diverged");
    Console.WriteLine("ok  restoring keeps the next counterattack deterministic");
    Console.WriteLine("all passed");
    return;
}

using var doc = JsonDocument.Parse(input);
var request = doc.RootElement;
if (request.TryGetProperty("op", out var op) && op.GetString() == "profile")
{
    Write(Measurements.Run(request));
    return;
}
if (op.ValueKind == JsonValueKind.String && op.GetString() == "exercise")
{
    Write(Exercise.Run(request));
    return;
}
switch (request.GetProperty("scenario").GetString())
{
    case "combat/boss":
        if (request.GetProperty("version").GetInt32() != 1)
            throw new ArgumentException("Unsupported snapshot protocol");
        var state = request.GetProperty("snapshot").Deserialize<Battle>(format)
            ?? Battle.Start(request.GetProperty("seed").GetInt32());
        var frames = new List<object> { new { state.Tick, state } };
        foreach (var command in request.GetProperty("commands").EnumerateArray())
        {
            state = state.Step(command.GetProperty("action").GetString());
            frames.Add(new { state.Tick, state });
        }
        Write(new { version = 1, frames });
        break;

    case "early-game":
        var damage = Battle.DefaultDamage;
        foreach (var parameter in request.GetProperty("parameters").EnumerateObject())
        {
            if (parameter.Name != "soldier_damage")
                throw new ArgumentException($"Unknown parameter {parameter.Name}");
            damage = parameter.Value.GetInt32();
        }
        foreach (var value in request.GetProperty("seeds").EnumerateArray())
        foreach (var policy in new[] { "burst", "reserve" })
        {
            var seed = value.GetInt32();
            var fight = Battle.Start(seed).Step("approach");
            int decision = fight.Tick, previous = 0, spike = 0, starved = 0;
            while (!fight.Over)
            {
                if (fight.Charge == 0) starved++;
                var fire = fight.Charge > (policy == "reserve" ? 1 : 0);
                var next = fight.Step(fire ? "fire" : "reload", damage);
                int hit = fight.Hp - next.Hp;
                if (previous > 0) spike = Math.Max(spike, hit - previous);
                previous = hit;
                fight = next;
            }
            var metrics = new {
                win = fight.Boss == 0 ? 1 : 0, starvation_turns = starved,
                first_decision_tick = decision, damage_spike = spike, ticks = fight.Tick
            };
            Write(new { seed, policy, completed = true, metrics });
        }
        break;

    default:
        throw new ArgumentException("Unknown scenario");
}
