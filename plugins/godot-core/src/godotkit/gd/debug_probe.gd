extends Node
## godotkit debug probe, added as an autoload in the editor build or an export: waits for the
## registry, asks for each required tool and prints one GODOTKIT_DEBUG line.

const ARG_PREFIX: String = "--godotkit-debug="
const GROUP: StringName = &"godot_debug_registry"
const MAX_WAIT_FRAMES: int = 300
# The addon tells the adapter about the scene first; the adapter may register actions then.
const SETTLE_FRAMES: int = 3


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	var tree: SceneTree = get_tree()
	var waited: int = 0
	while tree.current_scene == null and waited < MAX_WAIT_FRAMES:
		await tree.process_frame
		waited += 1
	for i: int in SETTLE_FRAMES:
		await tree.process_frame
	print("GODOTKIT_DEBUG " + JSON.stringify(_inspect(tree)))
	tree.quit()


func _inspect(tree: SceneTree) -> Dictionary:
	var scene: Node = tree.current_scene
	var registry: Node = tree.get_first_node_in_group(GROUP)
	var tools: Dictionary = {}
	if registry != null:
		for id: String in _required():
			tools[id] = _status(registry, id)
	return {
		"scene": scene.scene_file_path if scene != null else "",
		"registry": registry != null,
		"tools": tools,
	}


func _status(registry: Node, id: String) -> Dictionary:
	var answer: Variant = registry.call("tool_status", id)
	if not answer is Dictionary:
		return {"available": false, "missing": "tool_status returned no dictionary", "error": ""}
	var status: Dictionary = answer
	var available: bool = status.get("available", false) == true
	var error: String = ""
	if available and not id.begins_with("tool:"):
		error = _try(registry, id)
	return {"available": available, "missing": str(status.get("missing", "")), "error": error}


# Calls only an action that declares no side effects and needs no arguments.
func _try(registry: Node, id: String) -> String:
	var catalogue: Array = registry.call("catalogue")
	for action: Dictionary in catalogue:
		if str(action.get("id", "")) != id:
			continue
		if action.get("mutates", true) != false:
			return ""
		var fields: Dictionary = action.get("args", {})
		for field: Dictionary in fields.values():
			if not field.has("default"):
				return ""
		var result: Dictionary = registry.call("run", id, {})
		return "" if result.get("ok", false) == true else str(result.get("error", "failed"))
	return "not in the catalogue"


func _required() -> PackedStringArray:
	for arg: String in OS.get_cmdline_user_args():
		if arg.begins_with(ARG_PREFIX):
			return arg.trim_prefix(ARG_PREFIX).split(",", false)
	push_error("godotkit debug probe: no %s argument" % ARG_PREFIX)
	return PackedStringArray()
