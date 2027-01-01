extends Node
## Named bookmarks, balance comparison and a stress ramp, built on the game's adapter actions.

const BOOKMARKS: String = "user://godot-debug/bookmarks"
const BALANCE: String = "user://godot-debug/balance"
const MAX_CHECKPOINT: int = 262144
const MAX_COMMANDS: int = 256
# Tools that do not belong to a recorded route; their own calls are recorded one by one.
const UNRECORDED: Array[String] = ["bookmark.", "time.", "stress.", "report."]


class Ramp:
	var step: int
	var limit: int
	var budget_ms: float
	var frames: int
	var warmup: int
	var count: int
	var skip: int
	var prior: int
	var last_ok: Variant = null
	var levels: Array[Dictionary] = []
	var window: PackedFloat64Array = PackedFloat64Array()
	var vsync: DisplayServer.VSyncMode = DisplayServer.window_get_vsync_mode()
	var max_fps: int = Engine.max_fps

	func _init(args: Dictionary) -> void:
		step = args["step"]
		limit = args["limit"]
		budget_ms = args["budget_ms"]
		frames = args["frames"]
		warmup = args["warmup"]
		count = args["start"]
		skip = warmup


var _registry: Node
var _name: RegEx = RegEx.create_from_string("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
# The bookmark being recorded; empty when none is.
var _recording: Dictionary = {}
# The latest values the game listed, and the originals of the keys changed since.
var _listed: Dictionary = {}
var _originals: Dictionary = {}
var _relist: bool = true
var _ramp: Ramp = null
var _ramp_result: Dictionary = {"running": false}
var _last_usec: int = 0


func setup(registry: Node) -> void:
	_registry = registry
	process_mode = Node.PROCESS_MODE_ALWAYS
	# Before the probes, so the first listing precedes any change they make.
	process_physics_priority = -1000002
	registry.connect(&"ran", _on_ran)
	get_tree().scene_changed.connect(func() -> void: _relist = true)
	var bookmark: Dictionary = {"name": "string"}
	var whole: Dictionary = {"type": "int", "min": 1, "default": 1}
	_register("bookmark.save", "Save a bookmark", bookmark, _save)
	_register("bookmark.record", "Bookmark now and record commands", bookmark, _record)
	_register("bookmark.stop", "Finish the recorded bookmark", {}, _stop)
	_register("bookmark.load", "Restore a bookmark", bookmark, _load)
	_register("bookmark.delete", "Delete a bookmark", bookmark, _delete)
	_register("bookmark.list", "List bookmarks", {}, _list, false)
	_register("balance.compare", "Changed balance values", {}, _compare, false)
	_register("balance.export", "Save the changes as a patch to review",
		{"name": {"type": "string", "default": ""}}, _export, false)
	_register("balance.revert", "Undo the balance changes", {}, _revert)
	# The stress.set calls of a ramp are commands themselves, so a replay needs only those.
	_register("stress.ramp", "Raise the load until it misses the budget",
		{"limit": {"type": "int", "min": 1}, "start": whole, "step": whole,
		"budget_ms": {"type": "float", "min": 0.1, "default": 20.0},
		"frames": {"type": "int", "min": 1, "max": 3600, "default": 60},
		"warmup": {"type": "int", "min": 0, "max": 3600, "default": 10}}, _start_ramp, false)
	_register("stress.cancel", "Stop the ramp", {}, _cancel, false)
	_register("stress.status", "State of the ramp", {}, _status, false)


func _register(id: String, label: String, args: Dictionary, run: Callable, mutates: bool = true) -> void:
	var error: Error = _registry.call(&"register",
		{"id": id, "label": label, "args": args, "mutates": mutates, "run": run})
	if error != OK:
		push_error("debug simulation: cannot register %s (%s)" % [id, error_string(error)])


func _physics_process(_delta: float) -> void:
	if _relist:
		_relist = false
		if _registry.call(&"has_action", &"balance.list"):
			_call(&"balance.list")


func _process(_delta: float) -> void:
	var now: int = Time.get_ticks_usec()
	if _ramp != null:
		sample((now - _last_usec) / 1000.0)
	_last_usec = now


func _exit_tree() -> void:
	if _ramp != null:
		_finish("cancelled")


func _call(id: StringName, args: Dictionary = {}) -> Dictionary:
	if not _registry.call(&"has_action", id):
		return _fail("not_provided")
	return _registry.call(&"run", id, args)


func _fail(error: String) -> Dictionary:
	return {"ok": false, "value": null, "error": error}


func _on_ran(id: StringName, args: Dictionary, result: Dictionary) -> void:
	if not result.get("ok", false):
		return
	if id == &"balance.list" and result["value"] is Dictionary:
		var values: Dictionary = result["value"]
		_listed = values.duplicate()
	elif id == &"balance.set" and not _originals.has(args["key"]):
		_originals[args["key"]] = _listed.get(args["key"])
	if not _recording.is_empty():
		_record_command(str(id), args)


func _record_command(id: String, args: Dictionary) -> void:
	if UNRECORDED.any(func(tool: String) -> bool: return id.begins_with(tool)):
		return
	var commands: Array = _recording["commands"]
	for action: Dictionary in _registry.call(&"catalogue"):
		if action["id"] != id or not action["mutates"]:
			continue
		var fields: Dictionary = action["args"]
		var private: bool = fields.values().any(
			func(field: Dictionary) -> bool: return field.get("private", false))
		if private or commands.size() >= MAX_COMMANDS:
			var skipped: Array = _recording["skipped"]
			skipped.append(id)
		else:
			commands.append({"id": id, "args": args.duplicate()})


func _save(args: Dictionary) -> Dictionary:
	var bookmark: Dictionary = _checkpoint(str(args["name"]))
	return bookmark if bookmark.has("error") else _store(bookmark)


func _record(args: Dictionary) -> Dictionary:
	if not _recording.is_empty():
		return _fail("recording")
	var bookmark: Dictionary = _checkpoint(str(args["name"]))
	if bookmark.has("error"):
		return bookmark
	_recording = bookmark
	return {"name": bookmark["name"]}


func _stop(_args: Dictionary) -> Dictionary:
	if _recording.is_empty():
		return _fail("not_recording")
	var bookmark: Dictionary = _recording
	_recording = {}
	bookmark["state_hash"] = _state_hash()
	return _store(bookmark)


func _checkpoint(title: String) -> Dictionary:
	if _name.search(title) == null:
		return _fail("bad_args")
	var result: Dictionary = _call(&"checkpoint.save")
	if not result["ok"]:
		return result
	var saved: Dictionary = result["value"] if result["value"] is Dictionary else {}
	if not saved.get("data") is String:
		return _fail("bad_checkpoint")
	var data: String = saved["data"]
	if data.to_utf8_buffer().size() > MAX_CHECKPOINT:
		return _fail("checkpoint_too_large")
	return {"version": 1, "name": title, "data": data, "state_hash": _state_hash(), "commands": [],
		"skipped": []}


func _store(bookmark: Dictionary) -> Dictionary:
	var error: Error = _write(BOOKMARKS, str(bookmark["name"]), bookmark)
	if error != OK:
		return _fail("not_saved: " + error_string(error))
	var commands: Array = bookmark["commands"]
	return {"name": bookmark["name"], "state_hash": bookmark["state_hash"],
		"commands": commands.size(), "skipped": bookmark["skipped"]}


func _load(args: Dictionary) -> Dictionary:
	if not _recording.is_empty():
		return _fail("recording")
	var title: String = args["name"]
	var path: String = BOOKMARKS.path_join(title + ".json")
	if _name.search(title) == null:
		return _fail("bad_args")
	if not FileAccess.file_exists(path):
		return _fail("unknown_bookmark")
	var json: JSON = JSON.new()
	if json.parse(FileAccess.get_file_as_string(path)) != OK or not _valid(json.data):
		return _fail("damaged_bookmark")
	var bookmark: Dictionary = json.data
	var result: Dictionary = _call(&"checkpoint.load", {"data": bookmark["data"]})
	if not result["ok"]:
		return result
	for command: Dictionary in bookmark["commands"]:
		var inputs: Dictionary = command["args"]
		result = _call(StringName(str(command["id"])), inputs)
		if not result["ok"]:
			return _fail("command_failed: %s (%s)" % [command["id"], result["error"]])
	var now: Variant = _state_hash()
	var hashed: bool = now != null and bookmark["state_hash"] != null
	return {"name": title, "state_hash": now, "matches": now == bookmark["state_hash"] if hashed else null}


func _valid(data: Variant) -> bool:
	if not data is Dictionary:
		return false
	var bookmark: Dictionary = data
	if bookmark.get("version") != 1.0 or not bookmark.get("data") is String or not bookmark.has("state_hash"):
		return false
	if not bookmark.get("commands") is Array:
		return false
	for row: Variant in bookmark["commands"]:
		var command: Dictionary = row if row is Dictionary else {}
		if not command.get("id") is String or not command.get("args") is Dictionary:
			return false
	return true


func _delete(args: Dictionary) -> Dictionary:
	var title: String = args["name"]
	if not title in _list({}):
		return _fail("unknown_bookmark")
	var error: Error = DirAccess.remove_absolute(BOOKMARKS.path_join(title + ".json"))
	return {"name": title} if error == OK else _fail("not_deleted: " + error_string(error))


func _list(_args: Dictionary) -> Array[String]:
	var names: Array[String] = []
	if DirAccess.dir_exists_absolute(BOOKMARKS):
		for file: String in DirAccess.get_files_at(BOOKMARKS):
			if file.get_extension() == "json":
				names.append(file.get_basename())
	return names


func _state_hash() -> Variant:
	var holder: Node = get_tree().get_first_node_in_group(&"playtest_state")
	return str(holder.call(&"state_hash")) if holder != null and holder.has_method(&"state_hash") else null


func _write(folder: String, title: String, data: Dictionary) -> Error:
	var error: Error = DirAccess.make_dir_recursive_absolute(folder)
	if error != OK:
		return error
	var path: String = folder.path_join(title + ".json")
	var file: FileAccess = FileAccess.open(path + ".tmp", FileAccess.WRITE)
	if file == null:
		return FileAccess.get_open_error()
	file.store_string(JSON.stringify(data, "  ") + "\n")
	error = file.get_error()
	file.close()
	return error if error != OK else DirAccess.rename_absolute(path + ".tmp", path)


func _compare(_args: Dictionary) -> Dictionary:
	var result: Dictionary = _call(&"balance.list")
	if not result["ok"]:
		return result
	var changes: Dictionary = {}
	for key: String in _originals:
		if _listed.get(key) != _originals[key]:
			changes[key] = {"from": _originals[key], "to": _listed.get(key)}
	return changes


func _export(args: Dictionary) -> Dictionary:
	var title: String = args["name"]
	if title.is_empty():
		title = Time.get_datetime_string_from_system(true).replace(":", "-")
	if _name.search(title) == null:
		return _fail("bad_args")
	var changes: Dictionary = _compare({})
	if changes.get("ok") is bool:
		return changes
	if changes.is_empty():
		return _fail("no_changes")
	var error: Error = _write(BALANCE, title, {"version": 1, "changes": changes})
	if error != OK:
		return _fail("not_saved: " + error_string(error))
	return {"path": BALANCE.path_join(title + ".json"), "changes": changes}


func _revert(_args: Dictionary) -> Dictionary:
	var reverted: Array[String] = []
	for key: String in _originals.keys():
		if _originals[key] == null:
			return _fail("unknown_original: " + key)
		var result: Dictionary = _call(&"balance.set", {"key": key, "value": _originals[key]})
		if not result["ok"]:
			return result
		_originals.erase(key)
		reverted.append(key)
	return {"reverted": reverted}


func _start_ramp(args: Dictionary) -> Dictionary:
	if _ramp != null:
		return _fail("busy")
	if args["start"] > args["limit"]:
		return _fail("bad_args")
	var result: Dictionary = _call(&"stress.set", {"count": args["start"]})
	if not result["ok"]:
		return result
	if not (result["value"] is int or result["value"] is float):
		_call(&"stress.set", {"count": 0})
		return _fail("bad_adapter: stress.set must return the count before the change")
	_ramp = Ramp.new(args)
	_ramp.prior = result["value"]
	# A frame cap would hide how much of the budget is left.
	DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	Engine.max_fps = 0
	return _status({})


## Feeds the ramp one frame interval; each level is judged by the median of its frames.
func sample(interval_ms: float) -> void:
	if _ramp == null or get_tree().paused:
		return
	if _ramp.skip > 0:
		_ramp.skip -= 1
		return
	_ramp.window.append(interval_ms)
	if _ramp.window.size() < _ramp.frames:
		return
	_ramp.window.sort()
	var middle: float = _ramp.window[floori(_ramp.frames / 2.0)]
	_ramp.levels.append({"count": _ramp.count, "median_ms": middle})
	if middle > _ramp.budget_ms:
		_finish("budget")
		return
	_ramp.last_ok = _ramp.count
	if _ramp.count >= _ramp.limit:
		_finish("limit")
		return
	_ramp.count = mini(_ramp.count + _ramp.step, _ramp.limit)
	_ramp.window.clear()
	_ramp.skip = _ramp.warmup
	var result: Dictionary = _call(&"stress.set", {"count": _ramp.count})
	if not result["ok"]:
		_finish("failed: " + str(result["error"]))


func _finish(reason: String) -> void:
	var ramp: Ramp = _ramp
	_ramp = null
	DisplayServer.window_set_vsync_mode(ramp.vsync)
	Engine.max_fps = ramp.max_fps
	var result: Dictionary = _call(&"stress.set", {"count": ramp.prior})
	if not result["ok"]:
		push_error("debug simulation: the load stays at %s (%s)" % [ramp.count, result["error"]])
	_ramp_result = {"running": false, "reason": reason, "stopped_at": ramp.count,
		"last_ok": ramp.last_ok, "levels": ramp.levels, "restored": result["ok"]}


func _cancel(_args: Dictionary) -> Dictionary:
	if _ramp != null:
		_finish("cancelled")
	return _ramp_result


func _status(_args: Dictionary) -> Dictionary:
	if _ramp == null:
		return _ramp_result
	return {"running": true, "count": _ramp.count, "levels": _ramp.levels}
