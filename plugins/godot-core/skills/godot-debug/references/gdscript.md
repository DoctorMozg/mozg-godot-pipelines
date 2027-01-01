# GDScript adapter

Save as `res://debug/debug_adapter.gd`. No `class_name`, and no shipped scene or script refers to it. The addon creates it once per process.

```gdscript
extends Node

var _registry: Node
var _scene: Node


func setup(registry: Node) -> void:
	_registry = registry


func scene_changed(scene: Node) -> void:
	_scene = scene
	if not scene.has_method("start_wave"):
		return
	# The registry drops the action when its owner leaves the tree.
	var error: Error = _registry.call("register", {
		"id": &"wave.start",
		"label": "Start wave",
		"args": {"wave": {"type": "int", "min": 1, "max": 50}},
		"run": _start_wave,
		"owner": scene,
	})
	if error != OK:
		push_warning("wave.start not registered: %s" % error_string(error))


func teardown() -> void:
	_registry = null
	_scene = null


func capabilities() -> PackedStringArray:
	return PackedStringArray(["seed.set", "state.snapshot"])


func call_tool(id: StringName, args: Dictionary) -> Dictionary:
	match id:
		&"seed.set":
			var value: int = args["seed"]
			seed(value)
			return {"ok": true, "value": value, "error": ""}
		&"state.snapshot":
			return {"ok": true, "value": _scene.scene_file_path, "error": ""}
	return {"ok": false, "value": null, "error": "not_provided"}


func _start_wave(args: Dictionary) -> Variant:
	var wave: int = args["wave"]
	if not _scene.call("start_wave", wave):
		return {"ok": false, "error": "bad_args"}
	return wave
```

The shipped base `adapter.gd` may be extended instead of `Node`. `call_tool` returns `{ok, value, error}`. A custom action's `run` returns a plain value, or `{ok: false, error}` to fail.

## Arguments

Types are `int`, `float`, `bool` and `string`; `"int"` is short for `{"type": "int"}`. Optional keys are `default`, `min`, `max` and `private`. A `private` value is redacted from reports. An integral float passes as `int`, because JSON parsing yields floats.

## Reads

Set `"mutates": false` on an action that changes nothing. The default is true, and replays record every mutating call.

## Metrics, context and sound cues

Helpers are named children of the registry. Skip one that is absent.

```gdscript
func setup(registry: Node) -> void:
	_registry = registry
	var metrics := registry.get_node_or_null("Metrics")
	if metrics:
		metrics.call("add_metric", &"enemies", _count_enemies, "count")
	registry.call("add_context", &"wave", _current_wave)
	var audio := registry.get_node_or_null("AudioPreview")
	if audio:
		audio.call("register_cue", &"door_open", _door_player, _open_door)
```

The cue's source callable returns the game's own audio player; the trigger callable replays the game event. The preview swaps only the stream.

## Registry calls from game-side debug code

Find the registry through its group, never through a static reference:

```gdscript
var registry := get_tree().get_first_node_in_group("godot_debug_registry")
if registry:
	registry.call("run", &"wave.start", {"wave": 2})
```
