extends Node
## Saves what the game knew when a player marked or annotated a report.

const History := preload("evidence_history.gd")
const ErrorLog := preload("evidence_log.gd")
const MAX_CONTEXT := 1048576
const MAX_FRAME := 8388608
const MAX_WIDTH := 1920
const MAX_COMMANDS := 200
const MAX_METRICS := 120
const MAX_DEPTH := 12
const REDACTED := "<redacted>"
# Calls a replay must not repeat: reports, and tools that run other recorded commands.
const TOOLS := ["report.", "bookmark.", "balance.revert"]
const FEATURES := ["editor", "debug", "release", "template", "godot_debug", "godot_report", "dotnet",
	"linux", "windows", "macos", "web", "android", "ios"]

var _registry: Node
var _history := History.new()
var _errors := ErrorLog.new()
var _commands: Array[Dictionary] = []
var _draft: Dictionary = {}
var _quiet := false
var _time_held := false
# Ticks run since the last step or pause; below zero while requested steps are still due.
var _ran_ticks := 0
var _token := RegEx.create_from_string("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


func setup(registry: Node) -> void:
	_registry = registry
	process_mode = Node.PROCESS_MODE_ALWAYS
	# After the time controls and the probes, before the game: input is sampled as the game sees it.
	process_physics_priority = -999999
	OS.add_logger(_errors)
	registry.connect("ran", _on_ran)
	_register("report.mark", "Mark a report", {"text": {"type": "string", "default": ""}}, true, _mark)
	_register("report.open", "Edit reports", {}, true, _open)
	_register("report.history", "Session history", {}, false, _session)
	# The report autoload may load after this one.
	_bridge.call_deferred()


func capture(report_id: String, note_id: String = "") -> Error:
	if not _token.search(report_id) or not (note_id.is_empty() or _token.search(note_id)):
		return ERR_INVALID_PARAMETER
	var bridge := _bridge()
	if bridge == null:
		return ERR_UNAVAILABLE
	var drafted: bool = not note_id.is_empty() and not _draft.is_empty() and bridge.call("is_open")
	var moment := _draft if drafted else _moment()
	var context: Dictionary = moment.context
	context.report_id = report_id
	context.note_id = note_id
	var folder: String = bridge.call("spool_path").path_join("evidence").path_join(report_id)
	if not note_id.is_empty():
		folder = folder.path_join("notes").path_join(note_id)
	var result := _write(folder, "context.json", _fit(context))
	var frame: PackedByteArray = moment.frame
	if result == OK and not frame.is_empty():
		result = _write(folder, "frame.png", frame)
	return result


func _exit_tree() -> void:
	OS.remove_logger(_errors)


func _physics_process(_delta: float) -> void:
	if get_tree().paused:
		_ran_ticks = mini(_ran_ticks, 0)
		if _paused_by_tools():
			return
	else:
		_ran_ticks += 1
		# Closing the menu resumes without a command, so a running game ends the hold.
		if _ran_ticks > 2:
			_time_held = false
	_history.tick(_scene_path(), _typing())


func _input(event: InputEvent) -> void:
	if event is InputEventAction or _paused_by_tools() or _menu_open():
		return
	if event is InputEventMouse or event is InputEventScreenTouch or event is InputEventScreenDrag:
		_history.warn("pointer_input")
	elif not (event is InputEventKey or event is InputEventJoypadButton) or not event.is_pressed():
		return
	elif _typing():
		_history.warn("typed_text")
	elif not _history.warned("unmapped_input") and not _mapped(event):
		_history.warn("unmapped_input")


func _mapped(event: InputEvent) -> bool:
	return InputMap.get_actions().any(
		func(action: StringName) -> bool: return InputMap.event_is_action(event, action))


func _typing() -> bool:
	var focus := get_viewport().gui_get_focus_owner()
	var window := Window.get_focused_window()
	if focus == null and window != null:
		focus = window.gui_get_focus_owner()
	return focus is LineEdit or focus is TextEdit


func _menu_open() -> bool:
	var menu := _registry.get_node_or_null("Menu")
	return menu != null and menu.get("visible") == true


func _paused_by_tools() -> bool:
	var bridge := get_node_or_null("/root/GodotReport")
	return _time_held or (bridge != null and bridge.has_method("is_open") and bridge.call("is_open"))


func _scene_path() -> String:
	var scene := get_tree().current_scene
	return scene.scene_file_path if is_instance_valid(scene) else ""


# Null without the bridge, or with one from before it announced its marks.
func _bridge() -> Node:
	var bridge := get_node_or_null("/root/GodotReport")
	if bridge == null or bridge.is_queued_for_deletion() or not bridge.has_signal("marked"):
		return null
	if not bridge.is_connected("marked", _on_marked):
		bridge.connect("marked", _on_marked)
		bridge.connect("noted", _on_noted)
		bridge.connect("editor_opened", func() -> void: _draft = _moment())
	return bridge


func _on_marked(report_id: String) -> void:
	_on_noted(report_id, "")


func _on_noted(report_id: String, note_id: String) -> void:
	var result := capture(report_id, note_id)
	if result != OK:
		push_warning("Evidence of report %s was not saved: %s" % [report_id, error_string(result)])


func _register(id: String, label: String, args: Dictionary, mutates: bool, run: Callable) -> void:
	var result: Error = _registry.call("register", {"id": id, "label": label, "args": args,
		"mutates": mutates, "run": run, "owner": self})
	if result != OK:
		push_error("Cannot register %s: %s" % [id, error_string(result)])


func _mark(args: Dictionary) -> Dictionary:
	var bridge := _bridge()
	if bridge == null:
		return {"ok": false, "error": "not_provided"}
	var id: String = bridge.call("mark")
	if id.is_empty():
		return {"ok": false, "error": "not_saved"}
	var text: String = args.text
	if not text.strip_edges().is_empty() and bridge.call("note", id, {"text": text}) != OK:
		return {"ok": false, "error": "note_not_saved"}
	return {"ok": true, "value": id}


func _open(_args: Dictionary) -> Dictionary:
	var bridge := _bridge()
	if bridge == null:
		return {"ok": false, "error": "not_provided"}
	bridge.call("open_editor")
	return {"ok": true, "value": true}


func _session(_args: Dictionary) -> Dictionary:
	var history := _history.snapshot()
	history.erase("checkpoint")
	return {"ok": true, "value": {"commands": _commands.duplicate(), "history": history}}


func _on_ran(id: StringName, args: Dictionary, result: Dictionary) -> void:
	if _quiet:
		return
	var key := str(id)
	var entry := {}
	for action: Dictionary in _registry.call("catalogue"):
		if str(action.id) == key:
			entry = action
	var mutates: bool = entry.get("mutates", true)
	var safe := _public_args(args, entry)
	_log_command({"at_ms": Time.get_ticks_msec(), "id": key, "args": _clip(safe), "mutates": mutates,
		"ok": result.ok, "error": ErrorLog.redact(str(result.error)).left(ErrorLog.MAX_TEXT)})
	if not result.ok:
		return
	match key:
		"time.pause", "time.step":
			_time_held = true
			_ran_ticks = mini(_ran_ticks, 0) - 1 if key == "time.step" else 0
		"time.resume":
			_time_held = false
		"checkpoint.load":
			_history.anchor_at(ErrorLog.redact(str(args.get("data", ""))), _scene_path())
		"checkpoint.save":
			var saved: Variant = result.value
			if saved is Dictionary and saved.get("data") is String:
				_history.anchor_at(ErrorLog.redact(saved.data), _scene_path())
		_:
			if mutates and not TOOLS.any(func(tool: String) -> bool: return key.begins_with(tool)):
				_history.command(key, safe)


func _log_command(command: Dictionary) -> void:
	_commands.append(command)
	if _commands.size() > MAX_COMMANDS:
		# A report lists the commands that changed the game, so the others go first.
		var oldest := _commands.find_custom(func(item: Dictionary) -> bool: return not item.mutates)
		_commands.remove_at(maxi(0, oldest))


# An action that unregistered itself has no schema left, so all its arguments count as private.
func _public_args(args: Dictionary, entry: Dictionary) -> Dictionary:
	var schema: Dictionary = entry.get("args", {})
	var safe := {}
	for key: String in args:
		var spec: Variant = schema.get(key, {"private": true})
		var hidden: bool = spec is Dictionary and spec.get("private", false)
		safe[key] = REDACTED if hidden else _clean(args[key])
	return safe


func _clip(args: Dictionary) -> Dictionary:
	var short := args.duplicate()
	for key: String in short:
		if short[key] is String:
			short[key] = short[key].left(ErrorLog.MAX_TEXT)
	return short


# The last drawn frame and the state beside it, before a report window covers the game.
func _moment() -> Dictionary:
	var engine: String = Engine.get_version_info().string
	var metrics := _registry.get_node_or_null("Metrics")
	var measured: Dictionary = metrics.call("snapshot") if metrics != null else {}
	var frames: Array = measured.get("frames", [])
	var spikes: Variant = _ask("spikes.list")
	var extra: Dictionary = _registry.call("context") if _registry.has_method("context") else {}
	var managed: Variant = extra.get("managed_exceptions")
	extra.erase("managed_exceptions")
	var holder := get_tree().get_first_node_in_group(&"playtest_state")
	var hashed := holder != null and holder.has_method("state_hash")
	var context := {
		"version": 1, "report_id": "", "note_id": "",
		"build": {"id": str(ProjectSettings.get_setting("application/config/version", "")),
			"engine": engine, "debug": OS.is_debug_build()},
		"features": FEATURES.filter(func(tag: String) -> bool: return OS.has_feature(tag)),
		"metrics": _clean(frames.slice(-MAX_METRICS)),
		"spikes": _clean(spikes) if spikes is Array else [],
		"errors": _known_errors(managed if managed is Array else []),
		"commands": _commands.duplicate(),
		"state": _clean({"snapshot": _ask("state.snapshot"), "context": extra}),
		"state_hash": str(holder.call("state_hash")) if hashed else null,
		"history": _history.snapshot(),
	}
	return {"context": context, "frame": _frame()}


func _ask(id: String) -> Variant:
	if not _registry.call("has_action", id):
		return null
	_quiet = true
	var result: Dictionary = _registry.call("run", StringName(id), {})
	_quiet = false
	return result.value if result.ok else null


# Managed exceptions carry no order; engine errors stay last because the latest names the report.
func _known_errors(managed: Array) -> Array:
	var errors := []
	for text: Variant in managed:
		errors.append({"kind": "managed_exception", "location": "", "script": "", "count": 1,
			"message": ErrorLog.redact(str(text)).left(ErrorLog.MAX_TEXT)})
	errors.append_array(_errors.latest())
	return errors.slice(-ErrorLog.MAX_ERRORS)


func _frame() -> PackedByteArray:
	if DisplayServer.get_name() == "headless":
		return PackedByteArray()
	var image := get_tree().root.get_texture().get_image()
	if image == null or image.is_empty():
		return PackedByteArray()
	if image.get_width() > MAX_WIDTH:
		image.resize(MAX_WIDTH, maxi(1, image.get_height() * MAX_WIDTH / image.get_width()))
	var data := image.save_png_to_buffer()
	while data.size() > MAX_FRAME:
		image.shrink_x2()
		data = image.save_png_to_buffer()
	return data


# Drops the older half of the largest measurement list until the rest fits.
func _fit(context: Dictionary) -> PackedByteArray:
	var data := _json(context)
	while data.size() > MAX_CONTEXT:
		var largest := ""
		var size := 2
		for key: String in ["metrics", "spikes", "errors"]:
			var length := JSON.stringify(context[key]).length()
			if length > size:
				largest = key
				size = length
		if largest.is_empty():
			break
		var rest: Array = context[largest]
		context[largest] = rest.slice((rest.size() + 1) / 2)
		data = _json(context)
	if data.size() > MAX_CONTEXT:
		context.state = null
		data = _json(context)
	if data.size() > MAX_CONTEXT:
		context.history = context.history.duplicate()
		context.history.merge({"rows": [], "truncated": true}, true)
		data = _json(context)
	return data


func _json(context: Dictionary) -> PackedByteArray:
	return (JSON.stringify(context) + "\n").to_utf8_buffer()


# JSON has no NaN, objects or vectors, and home paths stay on the player's machine.
func _clean(value: Variant, depth: int = 0) -> Variant:
	if value == null or value is bool or value is int:
		return value
	if value is float:
		return value if is_finite(value) else null
	if depth >= MAX_DEPTH or value is Object:
		return "<object>"
	if value is Dictionary:
		var fields := {}
		for key: Variant in value:
			fields[ErrorLog.redact(str(key))] = _clean(value[key], depth + 1)
		return fields
	if value is Array:
		return value.map(func(item: Variant) -> Variant: return _clean(item, depth + 1))
	return ErrorLog.redact(str(value))


func _write(folder: String, filename: String, data: PackedByteArray) -> Error:
	var absolute := ProjectSettings.globalize_path(folder)
	var result := DirAccess.make_dir_recursive_absolute(absolute)
	if result != OK:
		return result
	var destination := absolute.path_join(filename)
	var partial := destination + ".tmp"
	var file := FileAccess.open(partial, FileAccess.WRITE)
	if file == null:
		return FileAccess.get_open_error()
	file.store_buffer(data)
	file.flush()
	result = file.get_error()
	file.close()
	if result == OK:
		result = DirAccess.rename_absolute(partial, destination)
	if result != OK:
		DirAccess.remove_absolute(partial)
	return result
