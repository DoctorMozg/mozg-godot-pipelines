extends SceneTree
# Godot 4.7.2 fixture, 2026-12-31. Each world unit spans 32 pixels.
var checks := 0
var failures := 0
var view := SubViewport.new()


func _initialize() -> void:
	_run.call_deferred()


func _material(shader: Shader) -> ShaderMaterial:
	var material := ShaderMaterial.new()
	material.shader = shader
	return material


func _expect(image: Image, x: int, y: int, expected: Color) -> void:
	checks += 1
	var actual := image.get_pixel(x, y)
	var delta := actual - expected
	var diff := Vector4(delta.r, delta.g, delta.b, delta.a)
	if diff.length() > 0.05:
		failures += 1
		printerr("Pixel (%d,%d) expected %s, got %s" % [x, y, expected, actual])


func _run() -> void:
	view.size = Vector2i(96, 64)
	view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	view.transparent_bg = true
	root.add_child(view)
	var image := Image.create(1, 1, false, Image.FORMAT_RGBA8)
	image.fill(Color.RED)
	var texture := ImageTexture.create_from_image(image)
	var shared := _material(preload("flash.gdshader"))
	var sprites: Array[Sprite2D] = []
	for i in 3:
		var sprite := Sprite2D.new()
		sprite.texture = texture
		sprite.scale = Vector2(32, 32)
		sprite.position = Vector2(16 + i * 32, 16)
		sprite.material = shared
		view.add_child(sprite)
		sprites.append(sprite)

	var overlay := ColorRect.new()
	overlay.position = Vector2(64, 0)
	overlay.size = Vector2(32, 32)
	overlay.material = _material(preload("invert.gdshader"))
	view.add_child(overlay)

	var camera := Camera3D.new()
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = 2.0
	camera.position.z = 2.0
	view.add_child(camera)
	var blade := MeshInstance3D.new()
	var quad := QuadMesh.new()
	quad.size = Vector2(0.5, 1.0)
	blade.mesh = quad
	blade.position.y = -0.5
	var wind := _material(preload("wind.gdshader"))
	blade.material_override = wind
	view.add_child(blade)

	await RenderingServer.frame_post_draw
	var before := view.get_texture().get_image()
	_expect(before, 16, 16, Color.RED)
	_expect(before, 48, 40, Color.GREEN)
	sprites[0].set_instance_shader_parameter(&"flash", 1.0)
	wind.set_shader_parameter(&"phase", PI / 2.0)
	await RenderingServer.frame_post_draw
	var after := view.get_texture().get_image()
	_expect(after, 16, 16, Color.WHITE)
	_expect(after, 48, 16, Color.RED)
	_expect(after, 80, 16, Color.CYAN)
	_expect(after, 48, 40, Color(0, 0, 0, 0))
	_expect(after, 60, 40, Color.GREEN)
	_expect(after, 44, 60, Color.GREEN)
	print("%d checks, %d failures" % [checks, failures])
	quit()
