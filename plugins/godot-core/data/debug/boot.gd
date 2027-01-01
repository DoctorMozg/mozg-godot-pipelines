extends Node

const ROOT := "res://addons/godot_debug/runtime/"

func _ready() -> void:
	if Engine.is_editor_hint() or not (OS.has_feature("editor") or OS.has_feature("godot_debug")):
		queue_free()
		return
	process_mode = Node.PROCESS_MODE_ALWAYS
	var script_path := ROOT.path_join("runtime.gd")
	if not ResourceLoader.exists(script_path):
		push_error("GodotDebug runtime missing. Check the playtest preset.")
		return
	var runtime: Node = load(script_path).new()
	add_child(runtime)
