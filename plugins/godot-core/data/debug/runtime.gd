extends Node

const COMPONENTS := ["Console", "Metrics", "Inspector", "Draw", "Time", "Simulation",
	"AudioPreview", "Evidence", "Menu"]
const SCHEMAS := {
	"seed.set":{"seed":"int"}, "player.teleport":{"x":"float","y":"float","z":{"type":"float","default":0}},
	"entity.spawn":{"kind":"string","count":{"type":"int","min":1}},
	"checkpoint.save":{}, "checkpoint.load":{"data":{"type":"string","private":true}},
	"ai.paths":{"enabled":"bool"}, "balance.list":{}, "balance.set":{"key":"string","value":"float"},
	"stress.set":{"count":{"type":"int","min":0}}, "state.snapshot":{}
}
const GD := "res://debug/debug_adapter.gd"
const CS := "res://debug/DebugAdapter.cs"
var registry: Node
var adapter: Node
var _managed := false
var _scene: Node


func _ready() -> void:
	registry = preload("registry.gd").new()
	registry.name = "Registry"
	registry.standard_ids = SCHEMAS.keys()
	add_child(registry)
	var folder: String = get_script().resource_path.get_base_dir()
	for component: String in COMPONENTS:
		var path := folder.path_join(component.to_snake_case() + ".gd")
		if not ResourceLoader.exists(path):
			continue
		var script := load(path) as Script
		if script == null or not script.can_instantiate():
			push_error("debug component unavailable: " + component)
			continue
		var node: Node = script.new()
		node.name = component
		registry.add_child(node)
	for node: Node in registry.get_children():
		if node.has_method("setup"):
			node.call("setup", registry)
	_load_adapter()
	get_tree().scene_changed.connect(_notify_scene)
	_notify_scene.call_deferred()


func _load_adapter() -> void:
	_managed = ResourceLoader.exists(CS)
	if _managed and ResourceLoader.exists(GD):
		push_error("duplicate_adapter")
		return
	if not _managed and not ResourceLoader.exists(GD):
		return
	var script := load(CS if _managed else GD) as Script
	if not script or not script.can_instantiate():
		push_error("adapter_failed")
		return
	var instance: Variant = script.new()
	if not instance is Node or not instance.has_method(_method("setup")):
		if instance is Node:
			instance.free()
		push_error("adapter_failed: expected a Node with setup")
		return
	adapter = instance
	add_child(adapter)
	adapter.call(_method("setup"), registry)
	if not adapter.has_method(_method("capabilities")) or not adapter.has_method(_method("call_tool")):
		return
	for id: String in adapter.call(_method("capabilities")):
		if not SCHEMAS.has(id):
			push_error("Unknown debug capability: " + id)
			continue
		var result: int = registry.register({"id":id, "label":id, "args":SCHEMAS[id],
			"mutates":id not in ["state.snapshot","balance.list"], "owner":adapter,
			"run":_tool.bind(id)})
		if result != OK:
			push_error("Cannot register %s: %s" % [id, error_string(result)])


func _method(id: String) -> StringName:
	return StringName(id.to_pascal_case() if _managed else id)


func _tool(args: Dictionary, id: String) -> Variant:
	return adapter.call(_method("call_tool"), id, args)


func _notify_scene() -> void:
	var scene := get_tree().current_scene
	if scene and scene != _scene:
		_scene = scene
		if is_instance_valid(adapter) and adapter.has_method(_method("scene_changed")):
			adapter.call(_method("scene_changed"), scene)


func _exit_tree() -> void:
	if is_instance_valid(adapter) and adapter.has_method(_method("teardown")):
		adapter.call(_method("teardown"))
