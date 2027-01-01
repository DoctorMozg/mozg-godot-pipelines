extends "res://test_debug_runtime_rig.gd"


func verify() -> void:
	_expiry()
	_overrides()
	_collision()
	await wait_frames(2)
	if DisplayServer.get_name() != "headless":
		await _pixels()
	else:
		check("no renderer", run("render.mode", {"mode": "unshaded"}).error, "unavailable")


func _expiry() -> void:
	var draw: Node = part("Draw")
	draw.set_process(false)
	draw.rect_2d(Rect2(0, 0, 10, 10), Color.RED, 1.0)
	draw.path(PackedVector3Array([Vector3.ZERO, Vector3.ONE, Vector3.UP]), Color.GREEN, 1.0)
	draw.advance(0.5)
	draw.advance(0.6)
	check("hitbox and path are drawn", draw.active(), 2)
	draw.advance(0.5)
	check("both expired", draw.active(), 0)
	draw.line(Vector3.ZERO, Vector3.ONE, Color.RED, 0.0)
	draw.advance(0.1)
	check("zero seconds lives one frame", draw.active(), 1)
	draw.advance(0.0)
	check("and then goes, paused or not", draw.active(), 0)
	value("draw.line", {"x1": 0, "y1": 0, "z1": 0, "x2": 1, "y2": 1, "z2": 1})
	value("draw.rect", {"x": 0, "y": 0, "width": 5, "height": 5})
	check("clear reports the count", value("draw.clear"), 2)
	for index: int in 5000:
		draw.line_2d(Vector2.ZERO, Vector2.ONE, Color.RED, 9.0)
	check("drawings are bounded", draw.active(), 4096)
	value("draw.clear")
	draw.set_process(true)


func _overrides() -> void:
	var lamp: OmniLight3D = OmniLight3D.new()
	lamp.shadow_enabled = true
	var plain: OmniLight3D = OmniLight3D.new()
	var sparks: CPUParticles2D = CPUParticles2D.new()
	var hidden: GPUParticles3D = GPUParticles3D.new()
	hidden.visible = false
	for node: Node in [lamp, plain, sparks, hidden]:
		add_child(node)
	value("render.shadows", {"enabled": false})
	value("render.particles", {"enabled": false})
	value("ai.navigation", {"enabled": true})
	value("ai.paths", {"enabled": true})
	var late: OmniLight3D = OmniLight3D.new()
	late.shadow_enabled = true
	add_child(late)
	check("shadows off", [lamp.shadow_enabled, late.shadow_enabled], [false, false])
	check("particles hidden", sparks.visible, false)
	check("navigation shown", NavigationServer2D.get_debug_enabled(), true)
	value("render.shadows", {"enabled": true})
	check("original shadows return", [lamp.shadow_enabled, plain.shadow_enabled], [true, false])
	value("render.shadows", {"enabled": false})
	late.free()
	part("Draw").restore()
	check("restore shadows", [lamp.shadow_enabled, plain.shadow_enabled], [true, false])
	check("restore particles", [sparks.visible, hidden.visible], [true, false])
	check("restore navigation", NavigationServer2D.get_debug_enabled(), false)
	check("restore AI paths", game.paths, false)
	check("unknown mode", run("render.mode", {"mode": "x-ray"}).error, "bad_args")
	check("physics stats", value("physics.stats").has("collision_pairs_2d"), true)


func _collision() -> void:
	var visuals: Node = part("Draw").get_node("Visuals")
	_shape_2d(Vector2(100, 100))
	var shape: CollisionShape3D = CollisionShape3D.new()
	shape.shape = BoxShape3D.new()
	var body: StaticBody3D = StaticBody3D.new()
	body.add_child(shape)
	add_child(body)
	check("existing shapes are shown", value("physics.collision", {"enabled": true}), {"enabled": true, "affected": 2})
	_shape_2d(Vector2(200, 100))
	check("a later shape joins", visuals.collision_count(), 3)
	body.free()
	check("a freed shape leaves", visuals.collision_count(), 2)
	visuals.restore()
	check("restore hides shapes", visuals.collision_count(), 0)


func _shape_2d(at: Vector2) -> void:
	var shape: CollisionShape2D = CollisionShape2D.new()
	shape.shape = RectangleShape2D.new()
	(shape.shape as RectangleShape2D).size = Vector2(40, 40)
	var body: StaticBody2D = StaticBody2D.new()
	body.position = at
	body.add_child(shape)
	add_child(body)


func _pixels() -> void:
	var camera: Camera3D = Camera3D.new()
	camera.position = Vector3(0, 0, 3)
	add_child(camera)
	var box: CollisionShape3D = CollisionShape3D.new()
	box.shape = BoxShape3D.new()
	var body: StaticBody3D = StaticBody3D.new()
	body.add_child(box)
	add_child(body)
	await wait_frames(3)
	var before: Image = get_viewport().get_texture().get_image()
	value("physics.collision", {"enabled": true})
	await wait_frames(3)
	var shown: Image = get_viewport().get_texture().get_image()
	check("2D collision is visible", shown.get_pixel(100, 100) != before.get_pixel(100, 100), true)
	check("3D collision is visible", _changed(before, shown, Rect2i(250, 60, 660, 520)) > 20, true)
	part("Draw").restore()
	await wait_frames(3)
	check("restore clears the picture", _changed(before, get_viewport().get_texture().get_image(),
		Rect2i(0, 0, 1152, 648)), 0)
	part("Draw").rect_2d(Rect2(20, 20, 50, 50), Color.RED, 5.0)
	part("Draw").line(Vector3(-1, 0, 0), Vector3(1, 0, 0), Color.GREEN, 5.0)
	await wait_frames(3)
	var drawn: Image = get_viewport().get_texture().get_image()
	check("2D hitbox colour", drawn.get_pixel(20, 45).r > 0.9, true)
	check("3D line is drawn", _changed(before, drawn, Rect2i(300, 200, 500, 300)) > 50, true)
	value("draw.clear")
	value("hud.toggle")
	await wait_frames(20)
	check("HUD is drawn", _changed(before, get_viewport().get_texture().get_image(),
		Rect2i(700, 0, 452, 648)) > 1000, true)
	var folder: String = OS.get_environment("DEBUG_RUNTIME_SHOTS")
	if not folder.is_empty():
		get_viewport().get_texture().get_image().save_png(folder.path_join("hud.png"))
		shown.save_png(folder.path_join("collision.png"))
	value("hud.toggle")
	value("render.mode", {"mode": "overdraw"})
	check("mode is set", get_viewport().debug_draw, Viewport.DEBUG_DRAW_OVERDRAW)
	part("Draw").restore()
	check("mode is restored", get_viewport().debug_draw, Viewport.DEBUG_DRAW_DISABLED)


func _changed(before: Image, after: Image, area: Rect2i) -> int:
	var count: int = 0
	for y: int in range(area.position.y, area.end.y):
		for x: int in range(area.position.x, area.end.x):
			if not before.get_pixel(x, y).is_equal_approx(after.get_pixel(x, y)):
				count += 1
	return count
