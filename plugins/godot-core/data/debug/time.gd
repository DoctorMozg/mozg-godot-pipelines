extends Node
## Pause, single ticks and time scale, with the state before the first change kept for restore.

const MAX_SCALE: float = 16.0

var _tree: SceneTree
var _pending: int = 0
var _stepping: bool = false
# What the game had before these controls, and what they set last.
var _had_pause: Variant = null
var _set_pause: bool = false
var _had_scale: Variant = null
var _set_scale: float = 1.0


func setup(registry: Node) -> void:
	_tree = get_tree()
	process_mode = Node.PROCESS_MODE_ALWAYS
	# Before the play and replay probes, so a step asked for on one tick runs on the next.
	process_physics_priority = -1000001
	var scale: Dictionary = {"type": "float", "min": 0.0, "max": MAX_SCALE}
	for action: Dictionary in [
		{"id": "time.pause", "label": "Pause the game", "args": {}, "run": _pause},
		{"id": "time.resume", "label": "Resume the game", "args": {}, "run": _resume},
		{"id": "time.step", "label": "Run one game tick", "args": {}, "run": _step},
		{"id": "time.scale", "label": "Set the time scale", "args": {"scale": scale}, "run": _scale},
	]:
		var error: Error = registry.call(&"register", action)
		if error != OK:
			push_error("debug time: cannot register %s (%s)" % [action["id"], error_string(error)])


func _physics_process(_delta: float) -> void:
	if _pending > 0:
		_pending -= 1
		_stepping = true
		_tree.paused = false
	elif _stepping:
		_stepping = false
		_tree.paused = true


func restore() -> void:
	_pending = 0
	_stepping = false
	# A value the game changed after the tool did is the game's own, so it stays.
	if _had_pause != null and _tree.paused == _set_pause:
		_tree.paused = _had_pause
	if _had_scale != null and is_equal_approx(Engine.time_scale, _set_scale):
		Engine.time_scale = _had_scale
	_had_pause = null
	_had_scale = null


func _exit_tree() -> void:
	if _tree != null:
		restore()


func _pause(_args: Dictionary) -> Dictionary:
	_set_paused(true)
	return _status()


func _resume(_args: Dictionary) -> Dictionary:
	_set_paused(false)
	return _status()


func _set_paused(paused: bool) -> void:
	_pending = 0
	_stepping = false
	if _had_pause == null:
		_had_pause = _tree.paused
	_set_pause = paused
	_tree.paused = paused


func _step(_args: Dictionary) -> Dictionary:
	if not _tree.paused and not _stepping and _pending == 0:
		return {"ok": false, "error": "not_paused"}
	if _had_pause == null:
		_had_pause = _tree.paused
	_set_pause = true
	_pending += 1
	return _status()


func _scale(args: Dictionary) -> Dictionary:
	if _had_scale == null:
		_had_scale = Engine.time_scale
	_set_scale = args["scale"]
	Engine.time_scale = _set_scale
	return _status()


func _status() -> Dictionary:
	return {"paused": _tree.paused, "scale": Engine.time_scale, "pending_steps": _pending}
