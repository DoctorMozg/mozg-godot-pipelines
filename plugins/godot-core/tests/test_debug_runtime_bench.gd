extends "res://test_debug_runtime_rig.gd"
## Frame intervals of one seeded workload without sampling, with sampling, and with the HUD.

const WARMUP: int = 60
const FRAMES: int = 240
const ROUNDS: int = 3

var movers: Array[Sprite2D] = []


func verify() -> void:
	DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	Engine.max_fps = 0
	seed(7)
	var picture: GradientTexture2D = GradientTexture2D.new()
	picture.gradient = Gradient.new()
	for index: int in 1500:
		var sprite: Sprite2D = Sprite2D.new()
		sprite.texture = picture
		sprite.position = Vector2(randf() * 1152.0, randf() * 648.0)
		add_child(sprite)
		movers.append(sprite)
	var times: Dictionary = {"off": [], "sampling": [], "hud": []}
	var calls: Dictionary = {}
	for round_index: int in ROUNDS:
		for mode: String in times:
			part("Metrics").set_process(mode != "off")
			if mode == "hud":
				value("hud.toggle")
			await wait_frames(WARMUP)
			var last: int = Time.get_ticks_usec()
			for index: int in FRAMES:
				await get_tree().process_frame
				var now: int = Time.get_ticks_usec()
				times[mode].append((now - last) / 1000.0)
				last = now
			calls[mode] = int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME))
			if mode == "hud":
				value("hud.toggle")
	var report: Dictionary = {"renderer": RenderingServer.get_current_rendering_method()}
	for mode: String in times:
		var sorted: Array = times[mode]
		sorted.sort()
		report[mode] = {"median_ms": snappedf(sorted[sorted.size() / 2], 0.001),
			"p95_ms": snappedf(sorted[int(sorted.size() * 0.95)], 0.001), "draw_calls": calls[mode]}
	print("DEBUG_HUD_COST " + JSON.stringify(report))
	check("the HUD is drawn", calls.hud > calls.off, true)


func _process(_delta: float) -> void:
	for mover: Sprite2D in movers:
		mover.rotation += 0.01
