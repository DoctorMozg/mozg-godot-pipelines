extends Node

var registry: Node


func setup(source: Node) -> void:
	registry = source
	registry.register({"id": "wave.start", "args": {"wave": "int"}, "run": _wave})
	registry.register({"id": "login", "args": {"token": {"type": "string", "private": true}},
		"run": func(_args: Dictionary) -> bool: return true})
	registry.register({"id": "break", "args": {}, "run": _break})


func capabilities() -> PackedStringArray:
	return PackedStringArray(["seed.set", "checkpoint.save", "checkpoint.load", "state.snapshot"])


func call_tool(id: StringName, args: Dictionary) -> Dictionary:
	var game: Node = get_tree().get_first_node_in_group(&"playtest_state")
	if id == &"seed.set":
		game.rng.seed = args.seed
	elif id == &"checkpoint.load":
		game.restore(args.data)
	elif id == &"checkpoint.save":
		return {"ok": true, "value": {"data": game.save()}}
	return {"ok": true, "value": {"x": game.x, "bad": NAN, "at": Vector2.ONE,
		"file": "/home/someone/save"}}


func _wave(args: Dictionary) -> int:
	get_tree().get_first_node_in_group(&"playtest_state").wave += args.wave
	return args.wave


func _break(_args: Dictionary) -> bool:
	push_error("door %d is lost in /home/someone/map" % Time.get_ticks_usec())
	return true
