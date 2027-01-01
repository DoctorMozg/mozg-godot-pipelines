extends Node
## Switches for rendering, collision shapes and AI navigation; restore() undoes all of them.

const SHAPE_COLOR: Color = Color(0.2, 0.8, 1.0, 0.4)
const SHAPE_CLASSES: Array[String] = [
	"CollisionShape2D", "CollisionPolygon2D", "CollisionShape3D"]
const MODES: Dictionary[String, Viewport.DebugDraw] = {
	"normal": Viewport.DEBUG_DRAW_DISABLED,
	"unshaded": Viewport.DEBUG_DRAW_UNSHADED,
	"lighting": Viewport.DEBUG_DRAW_LIGHTING,
	"overdraw": Viewport.DEBUG_DRAW_OVERDRAW,
	"normal_buffer": Viewport.DEBUG_DRAW_NORMAL_BUFFER,
}


## One property forced on every node of some classes, with the nodes it changed.
class Override:
	var classes: Array[String]
	var property: StringName
	var forced: bool
	var active: bool = false
	var changed: Dictionary[int, bool] = {}

	func _init(names: Array[String], target: StringName, value: bool) -> void:
		classes = names
		property = target
		forced = value

	func apply(node: Node) -> void:
		if node.get(property) != forced and classes.any(node.is_class):
			node.set(property, forced)
			changed[node.get_instance_id()] = true

	func undo() -> void:
		for id: int in changed:
			var node: Node = instance_from_id(id) as Node
			if node != null:
				node.set(property, not forced)
		changed.clear()
		active = false


var _registry: Node
var _root: Window
var _shadows: Override = Override.new(["Light2D", "Light3D"], &"shadow_enabled", false)
var _particles: Override = Override.new(
	["GPUParticles2D", "GPUParticles3D", "CPUParticles2D", "CPUParticles3D"], &"visible", false)
var _agents: Override = Override.new(
	["NavigationAgent2D", "NavigationAgent3D"], &"debug_enabled", true)
var _shapes_on: bool = false
var _flat: Array[Node2D] = []
# The mesh that outlines each 3D shape, by the instance ID of the shape.
var _solid: Dictionary[int, MeshInstance3D] = {}
var _surface: Node2D
var _material: StandardMaterial3D
var _had_mode: Variant = null
var _had_navigation: Variant = null
var _paths_on: bool = false


static func overlay_material() -> StandardMaterial3D:
	var material: StandardMaterial3D = StandardMaterial3D.new()
	material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	material.vertex_color_use_as_albedo = true
	material.no_depth_test = true
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	material.cull_mode = BaseMaterial3D.CULL_DISABLED
	return material


func setup(registry: Node) -> void:
	_registry = registry
	_root = get_tree().root
	process_mode = Node.PROCESS_MODE_ALWAYS
	process_priority = 1000000
	set_process(false)
	_surface = Node2D.new()
	_surface.z_index = RenderingServer.CANVAS_ITEM_Z_MAX
	_surface.draw.connect(_draw_shapes)
	add_child(_surface)
	_material = overlay_material()
	_material.vertex_color_use_as_albedo = false
	_material.albedo_color = Color(SHAPE_COLOR, 0.2)
	get_tree().node_added.connect(_on_node_added)
	registry.connect(&"ran", _on_ran)
	var enabled: Dictionary = {"enabled": "bool"}
	for action: Dictionary in [
		{"id": "render.shadows", "label": "Shadows", "args": enabled, "run": _run_hide.bind(_shadows)},
		{"id": "render.particles", "label": "Particles", "args": enabled, "run": _run_hide.bind(_particles)},
		{"id": "render.mode", "label": "View: " + ", ".join(PackedStringArray(MODES.keys())),
			"args": {"mode": {"type": "string", "default": "normal"}}, "run": _run_mode},
		{"id": "physics.collision", "label": "Show collision shapes", "args": enabled, "run": _run_shapes},
		{"id": "physics.stats", "label": "Active bodies, pairs and islands", "args": {}, "run": _stats},
		{"id": "ai.navigation", "label": "Show navigation meshes and agent paths", "args": enabled,
			"run": _run_navigation},
	]:
		action["mutates"] = false
		var error: Error = registry.call(&"register", action)
		if error != OK:
			push_error("debug visuals: cannot register %s (%s)" % [action["id"], error_string(error)])


func restore() -> void:
	for override: Override in [_shadows, _particles, _agents]:
		override.undo()
	_show_shapes(false)
	if _had_mode != null:
		_root.debug_draw = _had_mode
		_had_mode = null
	_restore_navigation()
	if _paths_on:
		_registry.call(&"run", &"ai.paths", {"enabled": false})


func collision_count() -> int:
	_drop_freed()
	return _flat.size() + _solid.size()


func _exit_tree() -> void:
	# The adapter may be gone at exit, and its own overlay goes with it.
	_paths_on = false
	if _root != null:
		restore()


func _process(_delta: float) -> void:
	_drop_freed()
	_surface.queue_redraw()
	for id: int in _solid:
		var view: MeshInstance3D = _solid[id]
		var shape: CollisionShape3D = instance_from_id(id) as CollisionShape3D
		view.visible = shape.shape != null and not shape.disabled and shape.is_visible_in_tree()
		if view.visible:
			view.global_transform = shape.global_transform
			view.mesh = shape.shape.get_debug_mesh()


func _on_node_added(node: Node) -> void:
	for override: Override in [_shadows, _particles, _agents]:
		if override.active:
			override.apply(node)
	if _shapes_on:
		_add_shape(node)


# The adapter owns these paths, so closing the tools has to ask it to hide them.
func _on_ran(id: StringName, args: Dictionary, result: Dictionary) -> void:
	if id == &"ai.paths" and result.get("ok", false):
		_paths_on = args.get("enabled", false)


func _run_hide(args: Dictionary, override: Override) -> Dictionary:
	var hidden: bool = not args["enabled"]
	_switch(override, hidden)
	return {"enabled": not hidden, "affected": override.changed.size()}


func _switch(override: Override, active: bool) -> void:
	if not active:
		override.undo()
		return
	override.active = true
	for type: String in override.classes:
		for node: Node in _root.find_children("*", type, true, false):
			override.apply(node)


func _run_mode(args: Dictionary) -> Dictionary:
	var mode: String = args["mode"]
	if not MODES.has(mode):
		return {"ok": false, "error": "bad_args"}
	var simple: bool = RenderingServer.get_current_rendering_method() == "gl_compatibility"
	if DisplayServer.get_name() == "headless" or (simple and mode == "normal_buffer"):
		return {"ok": false, "error": "unavailable"}
	if _had_mode == null:
		_had_mode = _root.debug_draw
	_root.debug_draw = MODES[mode]
	return {"mode": mode}


func _run_navigation(args: Dictionary) -> Dictionary:
	# Release templates are built without the engine's navigation drawing.
	if not OS.is_debug_build():
		return {"ok": false, "error": "unavailable"}
	var enabled: bool = args["enabled"]
	if not enabled:
		_agents.undo()
		_restore_navigation()
		return {"enabled": false, "affected": 0}
	if _had_navigation == null:
		_had_navigation = [NavigationServer2D.get_debug_enabled(), NavigationServer3D.get_debug_enabled()]
	NavigationServer2D.set_debug_enabled(true)
	NavigationServer3D.set_debug_enabled(true)
	_switch(_agents, true)
	return {"enabled": true, "affected": _agents.changed.size()}


func _restore_navigation() -> void:
	if _had_navigation == null:
		return
	var had: Array = _had_navigation
	var flat: bool = had[0]
	var solid: bool = had[1]
	NavigationServer2D.set_debug_enabled(flat)
	NavigationServer3D.set_debug_enabled(solid)
	_had_navigation = null


func _stats(_args: Dictionary) -> Dictionary:
	var found: Dictionary = {}
	var monitors: Dictionary[String, Performance.Monitor] = {
		"active_2d": Performance.PHYSICS_2D_ACTIVE_OBJECTS,
		"collision_pairs_2d": Performance.PHYSICS_2D_COLLISION_PAIRS,
		"islands_2d": Performance.PHYSICS_2D_ISLAND_COUNT,
		"active_3d": Performance.PHYSICS_3D_ACTIVE_OBJECTS,
		"collision_pairs_3d": Performance.PHYSICS_3D_COLLISION_PAIRS,
		"islands_3d": Performance.PHYSICS_3D_ISLAND_COUNT,
	}
	for id: String in monitors:
		found[id] = int(Performance.get_monitor(monitors[id]))
	return found


func _run_shapes(args: Dictionary) -> Dictionary:
	var enabled: bool = args["enabled"]
	_show_shapes(enabled)
	return {"enabled": _shapes_on, "affected": collision_count()}


# Drawn here, not by the engine's collision hint, which release templates leave out.
func _show_shapes(enabled: bool) -> void:
	if enabled == _shapes_on:
		return
	_shapes_on = enabled
	set_process(enabled)
	if enabled:
		for type: String in SHAPE_CLASSES:
			for node: Node in _root.find_children("*", type, true, false):
				_add_shape(node)
		return
	_flat.clear()
	for view: MeshInstance3D in _solid.values():
		view.queue_free()
	_solid.clear()
	_surface.queue_redraw()


func _add_shape(node: Node) -> void:
	if node is CollisionShape2D or node is CollisionPolygon2D:
		_flat.append(node as Node2D)
	elif node is CollisionShape3D:
		var view: MeshInstance3D = MeshInstance3D.new()
		view.material_override = _material
		view.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		add_child(view)
		_solid[node.get_instance_id()] = view


func _drop_freed() -> void:
	_flat = _flat.filter(func(shape: Variant) -> bool: return is_instance_valid(shape))
	for id: int in _solid.keys():
		if not is_instance_id_valid(id):
			_solid[id].queue_free()
			_solid.erase(id)


func _draw_shapes() -> void:
	for node: Node2D in _flat:
		# Shapes on another canvas, such as a SubViewport, have coordinates of their own.
		if not is_instance_valid(node) or not node.is_visible_in_tree() or node.get_canvas() != _surface.get_canvas():
			continue
		_surface.draw_set_transform_matrix(node.global_transform)
		var shape: CollisionShape2D = node as CollisionShape2D
		var polygon: CollisionPolygon2D = node as CollisionPolygon2D
		if shape != null and shape.shape != null and not shape.disabled:
			shape.shape.draw(_surface.get_canvas_item(), SHAPE_COLOR)
		elif polygon != null and not polygon.disabled and polygon.polygon.size() > 1:
			_surface.draw_polyline(polygon.polygon + PackedVector2Array([polygon.polygon[0]]), SHAPE_COLOR, 2.0)
	_surface.draw_set_transform_matrix(Transform2D.IDENTITY)
