extends Node
## Lines, boxes and paths drawn over the game in world space for a set time.

const Visuals: GDScript = preload("visuals.gd")
const MAX_DRAWINGS: int = 4096


class Drawing:
	var flat: PackedVector2Array
	var solid: PackedVector3Array
	var color: Color
	var left: float
	# A drawing outlives at least one rendered frame, however short its time.
	var fresh: bool = true


var _drawings: Array[Drawing] = []
var _dirty: bool = false
var _last_usec: int = 0
var _surface: Node2D
var _mesh: ImmediateMesh
var _view: MeshInstance3D
var _visuals: Node


func setup(registry: Node) -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	# After the game's own nodes, so what they draw this frame is shown this frame.
	process_priority = 1000000
	_surface = Node2D.new()
	_surface.z_index = RenderingServer.CANVAS_ITEM_Z_MAX
	_surface.draw.connect(_draw_flat)
	add_child(_surface)
	_mesh = ImmediateMesh.new()
	_view = MeshInstance3D.new()
	_view.mesh = _mesh
	_view.material_override = Visuals.call(&"overlay_material")
	_view.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	_view.hide()
	add_child(_view)
	_visuals = Visuals.new()
	_visuals.name = "Visuals"
	add_child(_visuals)
	_visuals.call(&"setup", registry)
	_register(registry)


func _register(registry: Node) -> void:
	var seconds: Dictionary = {"type": "float", "default": 2.0, "min": 0.0, "max": 3600.0}
	for action: Dictionary in [
		{"id": "draw.line", "label": "Draw a 3D line", "args": {"x1": "float", "y1": "float", "z1": "float",
			"x2": "float", "y2": "float", "z2": "float", "seconds": seconds}, "run": _run_line},
		{"id": "draw.rect", "label": "Draw a 2D rectangle", "args": {"x": "float", "y": "float",
			"width": "float", "height": "float", "seconds": seconds}, "run": _run_rect},
		{"id": "draw.clear", "label": "Remove every drawing", "args": {}, "run": _clear},
	]:
		action["mutates"] = false
		var error: Error = registry.call(&"register", action)
		if error != OK:
			push_error("debug draw: cannot register %s (%s)" % [action["id"], error_string(error)])


func line(from: Vector3, to: Vector3, color: Color, seconds: float) -> void:
	path(PackedVector3Array([from, to]), color, seconds)


func path(points: PackedVector3Array, color: Color, seconds: float) -> void:
	var drawing: Drawing = Drawing.new()
	for index: int in range(1, points.size()):
		drawing.solid.append_array([points[index - 1], points[index]])
	_add(drawing, color, seconds)


func box(bounds: AABB, color: Color, seconds: float) -> void:
	var drawing: Drawing = Drawing.new()
	# Endpoint bits are x=4, y=2, z=1; an edge joins corners that differ in one of them.
	for corner: int in 8:
		for axis: int in [1, 2, 4]:
			if corner & axis == 0:
				drawing.solid.append_array([bounds.get_endpoint(corner), bounds.get_endpoint(corner | axis)])
	_add(drawing, color, seconds)


func line_2d(from: Vector2, to: Vector2, color: Color, seconds: float) -> void:
	path_2d(PackedVector2Array([from, to]), color, seconds)


func path_2d(points: PackedVector2Array, color: Color, seconds: float) -> void:
	var drawing: Drawing = Drawing.new()
	for index: int in range(1, points.size()):
		drawing.flat.append_array([points[index - 1], points[index]])
	_add(drawing, color, seconds)


func rect_2d(area: Rect2, color: Color, seconds: float) -> void:
	var corner: Vector2 = area.position
	path_2d(PackedVector2Array([corner, Vector2(area.end.x, corner.y), area.end,
		Vector2(corner.x, area.end.y), corner]), color, seconds)


func active() -> int:
	return _drawings.size()


func restore() -> void:
	_visuals.call(&"restore")


func _add(drawing: Drawing, color: Color, seconds: float) -> void:
	if drawing.flat.is_empty() and drawing.solid.is_empty():
		push_error("debug draw: a path needs at least two points")
		return
	drawing.color = color
	drawing.left = seconds
	_drawings.append(drawing)
	if _drawings.size() > MAX_DRAWINGS:
		_drawings.pop_front()
	_dirty = true


func _process(_delta: float) -> void:
	var now: int = Time.get_ticks_usec()
	# Time stands still while paused, so a drawing can be studied between steps.
	advance(0.0 if get_tree().paused else (now - _last_usec) / 1000000.0)
	_last_usec = now


## Ages the drawings by `seconds`, drops the expired ones and redraws after a change.
func advance(seconds: float) -> void:
	var kept: Array[Drawing] = []
	for drawing: Drawing in _drawings:
		if drawing.fresh:
			drawing.fresh = false
		else:
			drawing.left -= seconds
			if drawing.left <= 0.0:
				_dirty = true
				continue
		kept.append(drawing)
	_drawings = kept
	if _dirty:
		_dirty = false
		_surface.queue_redraw()
		_build_mesh()


func _draw_flat() -> void:
	for drawing: Drawing in _drawings:
		if not drawing.flat.is_empty():
			_surface.draw_multiline(drawing.flat, drawing.color, 2.0)


func _build_mesh() -> void:
	_mesh.clear_surfaces()
	var solid: Array[Drawing] = _drawings.filter(
		func(drawing: Drawing) -> bool: return not drawing.solid.is_empty())
	_view.visible = not solid.is_empty()
	if solid.is_empty():
		return
	_mesh.surface_begin(Mesh.PRIMITIVE_LINES)
	for drawing: Drawing in solid:
		for point: Vector3 in drawing.solid:
			_mesh.surface_set_color(drawing.color)
			_mesh.surface_add_vertex(point)
	_mesh.surface_end()


func _run_line(args: Dictionary) -> int:
	var ends: PackedFloat64Array = _numbers(args, ["x1", "y1", "z1", "x2", "y2", "z2", "seconds"])
	line(Vector3(ends[0], ends[1], ends[2]), Vector3(ends[3], ends[4], ends[5]), Color.YELLOW, ends[6])
	return active()


func _run_rect(args: Dictionary) -> int:
	var area: PackedFloat64Array = _numbers(args, ["x", "y", "width", "height", "seconds"])
	rect_2d(Rect2(area[0], area[1], area[2], area[3]), Color.YELLOW, area[4])
	return active()


func _numbers(args: Dictionary, keys: Array[String]) -> PackedFloat64Array:
	var found: PackedFloat64Array = PackedFloat64Array()
	for key: String in keys:
		var number: float = args[key]
		found.append(number)
	return found


func _clear(_args: Dictionary) -> int:
	var count: int = _drawings.size()
	_drawings.clear()
	_dirty = true
	return count
