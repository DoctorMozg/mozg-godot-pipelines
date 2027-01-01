extends "res://test_debug_runtime_rig.gd"


func verify() -> void:
	await wait_frames(3)
	var metrics: Node = part("Metrics")
	var live: Dictionary = metrics.snapshot()
	check("live frames are measured", live.frames.size() > 0, true)
	check("frame interval is positive", live.values.frame > 0.0, true)
	check("nodes are counted", live.values.nodes > 1, true)
	check("no managed runtime", live.values["managed.allocated"], "n/a")
	metrics.set_process(false)
	_spikes(metrics)
	_custom(metrics)
	_hud(metrics)
	metrics.set_process(true)
	value("spikes.threshold", {"ms": 150.0})
	value("spikes.clear")
	await wait_frames(3)
	OS.delay_msec(300)
	await wait_frames(4)
	check("one forced slow frame is one capture", value("spikes.list").size(), 1)


func _spikes(metrics: Node) -> void:
	value("spikes.threshold", {"ms": 20.0})
	value("spikes.clear")
	for interval: float in [10.0, 25.0, 26.0, 10.0]:
		metrics.sample(interval)
	var spikes: Array = value("spikes.list")
	check("neighbouring slow frames are one spike", spikes.size(), 1)
	var seen: Array = spikes[0].frames.map(func(frame: Dictionary) -> float: return frame.values.frame)
	check("both neighbours are kept", seen.slice(-4), [10.0, 25.0, 26.0, 10.0])
	check("peak", spikes[0].peak_ms, 26.0)
	for index: int in 12:
		metrics.sample(10.0)
	metrics.sample(20.0)
	check("the threshold itself is not slow", value("spikes.list").size(), 1)
	metrics.sample(30.0)
	check("a later slow frame is a new spike", value("spikes.list").size(), 2)
	value("spikes.clear")
	for index: int in 400:
		metrics.sample(50.0)
	spikes = value("spikes.list")
	check("constant slowness stays one capture", spikes.size(), 1)
	check("a capture is bounded", spikes[0].frames.size() <= 120, true)
	for round_index: int in 30:
		metrics.sample(50.0)
		for index: int in 11:
			metrics.sample(5.0)
	check("captures are bounded", value("spikes.list").size(), 20)
	check("history is bounded", metrics.snapshot().frames.size(), 120)


func _custom(metrics: Node) -> void:
	var owner_node: Node = Node.new()
	check("custom metric", metrics.add_metric(&"enemies", func() -> int: return 7, "count"), OK)
	check("duplicate", metrics.add_metric(&"enemies", func() -> int: return 8, ""), ERR_ALREADY_EXISTS)
	check("duplicate built-in", metrics.add_metric(&"fps", func() -> int: return 8, ""), ERR_ALREADY_EXISTS)
	check("empty id", metrics.add_metric(&"", func() -> int: return 8, ""), ERR_INVALID_PARAMETER)
	check("invalid callable", metrics.add_metric(&"none", Callable(), ""), ERR_INVALID_PARAMETER)
	check("text", metrics.add_metric(&"text", func() -> String: return "7", ""), OK)
	check("nan", metrics.add_metric(&"nan", func() -> float: return NAN, ""), OK)
	check("owned", metrics.add_metric(&"owned", owner_node.get_child_count, ""), OK)
	metrics.sample(10.0)
	var values: Dictionary = value("metrics.snapshot").values
	check("enemy count", values.enemies, 7)
	check("owned value", values.owned, 0)
	check("text is unavailable", values.text, "n/a")
	check("nan is unavailable", values.nan, "n/a")
	owner_node.free()
	metrics.sample(10.0)
	check("freed owner is unavailable", metrics.snapshot().values.owned, "n/a")
	check("a dead metric can be replaced", metrics.add_metric(&"owned", func() -> int: return 2, ""), OK)
	check("managed fills its placeholder",
		metrics.add_metric(&"managed.allocated", func() -> int: return 9, "bytes"), OK)
	check("snapshot is JSON", JSON.parse_string(JSON.stringify(metrics.snapshot())) is Dictionary, true)


func _hud(metrics: Node) -> void:
	check("hud starts hidden", metrics.snapshot().hud, false)
	check("toggle shows", value("hud.toggle"), true)
	check("enemy count is displayed", metrics.reading(&"enemies"), "7 count")
	check("unavailable is displayed", metrics.reading(&"nan"), "n/a")
	value("hud.budget", {"ms": 20.0})
	metrics.sample(10.0)
	check("budget share", metrics.snapshot().values.budget, 50.0)
	check("toggle hides", value("hud.toggle"), false)
