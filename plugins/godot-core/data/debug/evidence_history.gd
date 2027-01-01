extends RefCounted
## The replayable session since launch or the last checkpoint: input changes and state commands
## on game ticks counted from 1.

const MAX_FRAMES := 36000
const MAX_ROWS := 5000
const MAX_CHECKPOINT := 262144
const TOOL_ACTIONS := ["godot_report_", "godot_debug_"]

var _anchor := "launch"
var _checkpoint := ""
var _scene := ""
var _seed: Variant = null
var _frames := 0
var _rows: Array[Dictionary] = []
var _truncated := false
var _warnings: Dictionary[String, bool] = {}
var _held: Dictionary[StringName, float] = {}
# Actions pressed while typing stay out until their key is released.
var _muted: Dictionary[StringName, bool] = {}


func warn(what: String) -> void:
	_warnings[what] = true


func warned(what: String) -> bool:
	return _warnings.has(what)


func anchor_at(data: String, scene: String) -> void:
	if data.to_utf8_buffer().size() > MAX_CHECKPOINT:
		warn("checkpoint_too_large")
		_truncate()
		return
	_anchor = "checkpoint"
	_checkpoint = data
	_scene = scene
	_frames = 0
	_rows = []
	_truncated = false
	_warnings.clear()
	# Input held here becomes a press on frame 1.
	_held.clear()


func tick(scene: String, typing: bool) -> void:
	if _truncated:
		return
	if _frames == 0 and _scene.is_empty():
		_scene = scene
	if _frames >= MAX_FRAMES:
		_truncate()
		return
	_frames += 1
	for action: StringName in InputMap.get_actions():
		if not TOOL_ACTIONS.any(func(prefix: String) -> bool: return action.begins_with(prefix)):
			_sample(action, typing)


func command(id: String, args: Dictionary) -> void:
	if id == "seed.set" and _anchor == "launch" and _frames == 0 and _rows.is_empty():
		_seed = args.get("seed")
		return
	_add({"f": _frames + 1, "do": id, "args": args})


func snapshot() -> Dictionary:
	if _anchor == "launch" and _seed == null:
		warn("unknown_seed")
	var result := {"anchor": _anchor, "scene": _scene if not _scene.is_empty() else null,
		"seed": _seed, "frames": _frames, "rows": _rows.duplicate(), "truncated": _truncated,
		"warnings": _warnings.keys()}
	if _anchor == "checkpoint":
		result["checkpoint"] = _checkpoint
	return result


func _sample(action: StringName, typing: bool) -> void:
	var strength := Input.get_action_raw_strength(action) if Input.is_action_pressed(action) else 0.0
	if typing and strength > 0.0 and not _held.has(action):
		_muted[action] = true
	if _muted.has(action):
		if strength == 0.0:
			_muted.erase(action)
		return
	if is_equal_approx(strength, _held.get(action, 0.0)):
		return
	if strength > 0.0:
		_held[action] = strength
	else:
		_held.erase(action)
	_add({"f": _frames, "action": str(action), "pressed": strength > 0.0, "strength": strength})


func _add(row: Dictionary) -> void:
	if _truncated:
		return
	if _rows.size() >= MAX_ROWS:
		_truncate()
		return
	_rows.append(row)


func _truncate() -> void:
	_truncated = true
	_rows = []
