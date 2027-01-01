extends "res://test_debug_runtime_rig.gd"


func verify() -> void:
	await wait_ticks(2)
	_adapter_base()
	_bookmarks()
	_recording()
	_balance()
	await _stress()


func _adapter_base() -> void:
	var base: Node = (load(RUNTIME + "adapter.gd") as GDScript).new()
	check("no capabilities", base.capabilities().size(), 0)
	check("nothing provided", base.call_tool(&"seed.set", {"seed": 1}).error, "not_provided")
	check("value helper", base.ok(3), {"ok": true, "value": 3, "error": ""})
	base.free()


func _bookmarks() -> void:
	value("seed.set", {"seed": 9})
	value("player.teleport", {"x": 4.0, "y": 0.0})
	value("entity.spawn", {"kind": "orc", "count": 2})
	var saved: String = state_hash()
	check("save", value("bookmark.save", {"name": "boss"}).state_hash, saved)
	value("seed.set", {"seed": 1})
	value("entity.spawn", {"kind": "orc", "count": 5})
	var loaded: Dictionary = value("bookmark.load", {"name": "boss"})
	check("the same state returns", [state_hash(), loaded.matches], [saved, true])
	check("listed", value("bookmark.list"), ["boss"])
	for bad: String in ["../boss", "", "a/b", ".hidden", "a".repeat(65)]:
		check("unsafe name %s" % bad, run("bookmark.save", {"name": bad}).error, "bad_args")
	check("unknown", run("bookmark.load", {"name": "nope"}).error, "unknown_bookmark")
	var broken: FileAccess = FileAccess.open("user://godot-debug/bookmarks/bad.json", FileAccess.WRITE)
	broken.store_string("{\"version\": 1}")
	broken.close()
	check("damaged", run("bookmark.load", {"name": "bad"}).error, "damaged_bookmark")
	value("bookmark.delete", {"name": "bad"})
	check("deleted", value("bookmark.list"), ["boss"])


func _recording() -> void:
	check("stop without a start", run("bookmark.stop").error, "not_recording")
	value("bookmark.record", {"name": "route"})
	check("one recording at a time", run("bookmark.record", {"name": "other"}).error, "recording")
	value("entity.spawn", {"kind": "orc", "count": 1})
	value("player.teleport", {"x": 8.0, "y": 0.0})
	value("login", {"token": "secret"})
	value("balance.list")
	check("a failed command is not kept", run("entity.spawn", {"kind": "orc"}).error, "bad_args")
	var stopped: Dictionary = value("bookmark.stop")
	check("two commands kept, one private", [stopped.commands, stopped.skipped], [2, ["login"]])
	var text: String = FileAccess.get_file_as_string("user://godot-debug/bookmarks/route.json")
	check("no private value on disk", text.contains("secret"), false)
	var want: String = state_hash()
	value("seed.set", {"seed": 77})
	value("player.teleport", {"x": 0.0, "y": 0.0})
	check("checkpoint then commands", value("bookmark.load", {"name": "route"}).matches, true)
	check("the recorded state returns", state_hash(), want)


func _balance() -> void:
	check("nothing changed", value("balance.compare"), {})
	check("nothing to export", run("balance.export").error, "no_changes")
	check("out of range", run("balance.set", {"key": "damage", "value": 99.0}).error, "bad_args")
	value("balance.set", {"key": "damage", "value": 4.0})
	value("balance.set", {"key": "damage", "value": 5.0})
	var delta: Dictionary = {"damage": {"from": 3.0, "to": 5.0}}
	check("compare", value("balance.compare"), delta)
	var exported: Dictionary = value("balance.export")
	var patch: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(exported.path))
	check("exported delta", patch.changes, delta)
	value("balance.revert")
	check("reverted", [game.damage, value("balance.compare")], [3.0, {}])


func _stress() -> void:
	var simulation: Node = part("Simulation")
	simulation.set_process(false)
	var ramp: Dictionary = {"start": 1, "step": 1, "limit": 5, "budget_ms": 20.0, "frames": 1, "warmup": 0}
	check("start above limit", run("stress.ramp", {"start": 9, "limit": 2}).error, "bad_args")
	game.stress_calls.clear()
	value("stress.ramp", ramp)
	check("one ramp at a time", run("stress.ramp", ramp).error, "busy")
	simulation.sample(10.0)
	simulation.sample(21.0)
	simulation.sample(30.0)
	var result: Dictionary = value("stress.status")
	check("stops at the budget", [result.reason, result.stopped_at, result.last_ok], ["budget", 2, 1])
	check("counts tried, then restored", game.stress_calls, [1, 2, 4])
	value("stress.ramp", ramp)
	check("cancel", value("stress.cancel").reason, "cancelled")
	check("cancel restores", game.stress, 4)
	check("nothing left to cancel", value("stress.cancel").running, false)
	ramp.limit = 2
	value("stress.ramp", ramp)
	simulation.sample(1.0)
	get_tree().paused = true
	simulation.sample(99.0)
	get_tree().paused = false
	simulation.sample(1.0)
	result = value("stress.status")
	check("stops at the limit", [result.reason, result.last_ok, game.stress], ["limit", 2, 4])
	simulation.set_process(true)
	value("stress.ramp", {"start": 1, "limit": 3, "budget_ms": 1000.0, "frames": 3, "warmup": 1})
	await wait_frames(20)
	check("a live ramp ends by itself", value("stress.status").reason, "limit")
	value("stress.ramp", ramp)
	registry.remove_child(simulation)
	check("leaving the tree restores", game.stress, 4)
	simulation.free()
