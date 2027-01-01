extends Node
## Base of the runtime probes: boots a registry with a fake game adapter and compares values.

const RUNTIME: String = "res://addons/godot_debug/runtime/"

var registry: Node
var game: Dictionary[String, Variant] = {
	"seed": 0, "x": 0.0, "spawned": 0, "damage": 3.0, "stress": 4, "paths": false, "stress_calls": [],
}
var checks: int = 0
var failures: int = 0


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	add_to_group(&"playtest_state")
	registry = (load(RUNTIME + "registry.gd") as GDScript).new()
	registry.name = "Registry"
	add_child(registry)
	for part: String in ["Metrics", "Inspector", "Draw", "Time", "Simulation"]:
		if registry.has_node(part):
			continue
		var node: Node = (load(RUNTIME + part.to_lower() + ".gd") as GDScript).new()
		node.name = part
		registry.add_child(node)
		node.call(&"setup", registry)
	_adapter()
	_start.call_deferred()


func _start() -> void:
	await verify()
	print("DEBUG_RUNTIME checks=%d failures=%d" % [checks, failures])
	get_tree().quit()


func verify() -> void:
	pass


func state_hash() -> String:
	return "%s/%s/%s/%s" % [game.seed, game.x, game.spawned, game.damage]


func part(part_name: String) -> Node:
	return registry.get_node(part_name)


func run(id: String, args: Dictionary = {}) -> Dictionary:
	return registry.call(&"run", StringName(id), args)


func value(id: String, args: Dictionary = {}) -> Variant:
	var result: Dictionary = run(id, args)
	check(id + " succeeds", result.get("error", ""), "")
	return result.get("value")


func check(label: String, got: Variant, want: Variant) -> void:
	checks += 1
	if typeof(got) != typeof(want) or got != want:
		failures += 1
		print("DEBUG_RUNTIME_FAIL %s: got %s, want %s" % [label, got, want])


func wait_frames(count: int) -> void:
	for index: int in count:
		await get_tree().process_frame


func wait_ticks(count: int) -> void:
	for index: int in count:
		await get_tree().physics_frame


func _adapter() -> void:
	_standard("seed.set", {"seed": "int"}, func(a: Dictionary) -> int: game.seed = a.seed; return a.seed)
	_standard("player.teleport", {"x": "float", "y": "float", "z": {"type": "float", "default": 0.0}},
		func(a: Dictionary) -> bool: game.x = a.x; return true)
	_standard("entity.spawn", {"kind": "string", "count": "int"},
		func(a: Dictionary) -> int: game.spawned += a.count; return game.spawned)
	_standard("checkpoint.save", {}, func(_a: Dictionary) -> Dictionary:
		return {"data": JSON.stringify([game.seed, game.x, game.spawned])}, false)
	_standard("checkpoint.load", {"data": {"type": "string", "private": true}}, _load_checkpoint)
	_standard("ai.paths", {"enabled": "bool"},
		func(a: Dictionary) -> bool: game.paths = a.enabled; return a.enabled)
	_standard("balance.list", {}, func(_a: Dictionary) -> Dictionary: return {"damage": game.damage}, false)
	_standard("balance.set", {"key": "string", "value": "float"}, _set_balance)
	_standard("stress.set", {"count": "int"}, _set_stress)
	_standard("login", {"token": {"type": "string", "private": true}},
		func(_a: Dictionary) -> bool: return true)


func _standard(id: String, args: Dictionary, call_back: Callable, mutates: bool = true) -> void:
	var error: Error = registry.call(&"register",
		{"id": id, "label": id, "args": args, "mutates": mutates, "run": call_back})
	check("register " + id, error, OK)


func _load_checkpoint(args: Dictionary) -> bool:
	var saved: Array = JSON.parse_string(args.data)
	game.seed = int(saved[0])
	game.x = saved[1]
	game.spawned = int(saved[2])
	return true


func _set_balance(args: Dictionary) -> Variant:
	if args.key != "damage" or args.value > 10.0:
		return {"ok": false, "error": "bad_args"}
	game.damage = args.value
	return args.value


func _set_stress(args: Dictionary) -> int:
	var prior: int = game.stress
	game.stress = args.count
	game.stress_calls.append(args.count)
	return prior
