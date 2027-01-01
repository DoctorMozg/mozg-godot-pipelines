extends Node
## Frame history, custom metrics, captures of slow frames and the HUD that graphs them.

const HISTORY: int = 120
## Frames kept on each side of a slow one.
const CONTEXT: int = 10
const MAX_SPIKES: int = 20
const MAX_SPIKE_FRAMES: int = 120
const MIB: float = 1048576.0
const UNAVAILABLE: String = "n/a"


class Metric:
	var read: Callable
	var unit: String

	func _init(reader: Callable, unit_name: String) -> void:
		read = reader
		unit = unit_name


var budget_ms: float = 1000.0 / 60.0
var threshold_ms: float = 2000.0 / 60.0
var _metrics: Dictionary[StringName, Metric] = {}
var _history: Array[Dictionary] = []
var _spikes: Array[Dictionary] = []
# The spike still collecting frames, one of _spikes; empty when none is.
var _open: Dictionary = {}
var _quiet: int = 0
# Slow without a break since a capture filled up; a new one waits for a normal frame.
var _saturated: bool = false
var _interval_ms: float = 0.0
var _last_usec: int = 0
var _layer: CanvasLayer
var _hud: Hud


func setup(registry: Node) -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	if Engine.max_fps > 0:
		budget_ms = 1000.0 / Engine.max_fps
		threshold_ms = budget_ms * 2.0
	_layer = CanvasLayer.new()
	_layer.layer = 109
	_layer.hide()
	_hud = Hud.new()
	_hud.metrics = self
	_hud.set_process(false)
	_layer.add_child(_hud)
	add_child(_layer)
	_add_builtins()
	var limit: Dictionary = {"type": "float", "min": 0.1, "max": 10000.0}
	for action: Dictionary in [
		{"id": "hud.toggle", "label": "Show or hide the performance HUD", "args": {}, "run": _toggle},
		{"id": "hud.budget", "label": "Set the frame budget", "args": {"ms": limit}, "run": _set_budget},
		{"id": "metrics.snapshot", "label": "Metrics and recent frames", "args": {},
			"run": func(_args: Dictionary) -> Dictionary: return snapshot()},
		{"id": "spikes.list", "label": "Captured slow frames", "args": {},
			"run": func(_args: Dictionary) -> Array: return _spikes.duplicate(true)},
		{"id": "spikes.threshold", "label": "Set when a frame counts as slow", "args": {"ms": limit},
			"run": _set_threshold},
		{"id": "spikes.clear", "label": "Forget the captured slow frames", "args": {}, "run": _clear},
	]:
		action["mutates"] = false
		var error: Error = registry.call(&"register", action)
		if error != OK:
			push_error("debug metrics: cannot register %s (%s)" % [action["id"], error_string(error)])


## Adds a number read once per frame. An ID can be reused only after its callable died.
func add_metric(id: StringName, read: Callable, unit: String) -> Error:
	if id.is_empty() or not read.is_valid():
		return ERR_INVALID_PARAMETER
	if _metrics.has(id) and _metrics[id].read.is_valid():
		return ERR_ALREADY_EXISTS
	_set_metric(id, read, unit)
	return OK


func snapshot() -> Dictionary:
	var latest: Dictionary = _latest()
	var values: Dictionary = {}
	var units: Dictionary = {}
	for id: StringName in _metrics:
		values[str(id)] = latest.get(str(id), UNAVAILABLE)
		units[str(id)] = _metrics[id].unit
	return {"values": values, "units": units, "frames": _history.duplicate(), "budget_ms": budget_ms,
		"threshold_ms": threshold_ms, "spikes": _spikes.size(), "hud": _layer.visible}


func reading(id: StringName) -> String:
	var got: Variant = _latest().get(str(id))
	if got == null or not _metrics.has(id):
		return UNAVAILABLE
	var number: float = got
	var text: String = str(got) if got is int else "%.1f" % number
	return (text + " " + _metrics[id].unit).strip_edges()


## The recorded values of one metric, oldest first, with NAN where it had none.
func series(id: StringName) -> PackedFloat32Array:
	var key: String = str(id)
	var found: PackedFloat32Array = PackedFloat32Array()
	for frame: Dictionary in _history:
		var values: Dictionary = frame["values"]
		var value: float = values.get(key, NAN)
		found.append(value)
	return found


func _process(_delta: float) -> void:
	# The clock, because `delta` is smoothed and follows the time scale.
	var now: int = Time.get_ticks_usec()
	if _last_usec > 0:
		sample((now - _last_usec) / 1000.0)
	_last_usec = now


## Records one frame that took `interval_ms` since the one before.
func sample(interval_ms: float) -> void:
	_interval_ms = interval_ms
	var values: Dictionary = {}
	for id: StringName in _metrics:
		var read: Callable = _metrics[id].read
		if not read.is_valid():
			continue
		var got: Variant = read.call()
		if got is int:
			values[str(id)] = got
		elif got is float:
			var number: float = got
			if is_finite(number):
				values[str(id)] = number
	var frame: Dictionary = {"f": Engine.get_process_frames(), "values": values}
	_capture(frame)
	_history.append(frame)
	if _history.size() > HISTORY:
		_history.pop_front()


func _capture(frame: Dictionary) -> void:
	var slow: bool = _interval_ms > threshold_ms
	if not slow:
		_saturated = false
	if _open.is_empty():
		if slow and not _saturated:
			_open = {"threshold_ms": threshold_ms, "peak_ms": _interval_ms, "frames":
				_history.slice(maxi(0, _history.size() - CONTEXT)) + [frame]}
			_quiet = 0
			_spikes.append(_open)
			if _spikes.size() > MAX_SPIKES:
				_spikes.pop_front()
		return
	var frames: Array = _open["frames"]
	frames.append(frame)
	var peak: float = _open["peak_ms"]
	_open["peak_ms"] = maxf(peak, _interval_ms)
	_quiet = 0 if slow else _quiet + 1
	if _quiet >= CONTEXT or frames.size() >= MAX_SPIKE_FRAMES:
		_saturated = slow
		_open = {}


func _latest() -> Dictionary:
	return {} if _history.is_empty() else _history[-1]["values"]


func _toggle(_args: Dictionary) -> bool:
	_layer.visible = not _layer.visible
	_hud.set_process(_layer.visible)
	return _layer.visible


func _set_budget(args: Dictionary) -> float:
	budget_ms = args["ms"]
	return budget_ms


func _set_threshold(args: Dictionary) -> float:
	threshold_ms = args["ms"]
	return threshold_ms


func _clear(_args: Dictionary) -> int:
	var count: int = _spikes.size()
	_spikes.clear()
	_open = {}
	_saturated = false
	return count


func _add_builtins() -> void:
	var viewport: RID = get_tree().root.get_viewport_rid()
	RenderingServer.viewport_set_measure_render_time(viewport, true)
	_set_metric(&"frame", func() -> float: return _interval_ms, "ms")
	_set_metric(&"budget", func() -> float: return _interval_ms / budget_ms * 100.0, "%")
	_set_metric(&"fps", Engine.get_frames_per_second, "")
	_set_metric(&"cpu", _monitor.bind(Performance.TIME_PROCESS, 0.001), "ms")
	_set_metric(&"physics", _monitor.bind(Performance.TIME_PHYSICS_PROCESS, 0.001), "ms")
	_set_metric(&"gpu", _gpu.bind(viewport), "ms")
	_set_metric(&"draw_calls", _count.bind(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME), "")
	_set_metric(&"nodes", _count.bind(Performance.OBJECT_NODE_COUNT), "")
	_set_metric(&"memory", _memory, "MiB")
	# Filled by DebugTools.cs; a game without C# has nothing to read here.
	_set_metric(&"managed.allocated", Callable(), "")


func _set_metric(id: StringName, read: Callable, unit: String) -> void:
	if not _metrics.has(id):
		_hud.add_graph(id)
	_metrics[id] = Metric.new(read, unit)


func _monitor(monitor: Performance.Monitor, unit: float) -> float:
	return Performance.get_monitor(monitor) / unit


func _count(monitor: Performance.Monitor) -> Variant:
	if monitor == Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME and DisplayServer.get_name() == "headless":
		return null
	return int(Performance.get_monitor(monitor))


# Release templates do not count static memory and report 0.
func _memory() -> Variant:
	var bytes: int = OS.get_static_memory_usage()
	return bytes / MIB if bytes > 0 else null


func _gpu(viewport: RID) -> Variant:
	var spent: float = RenderingServer.viewport_get_measured_render_time_gpu(viewport)
	return spent if spent > 0.0 else null


class Hud extends Control:
	const COLUMN: Vector2 = Vector2(240, 38)
	const MARGIN: float = 8.0
	# One graph is redrawn at a time, so the cost is spread instead of landing on one frame.
	const REDRAW_MS: int = 10

	var metrics: Node
	var _graphs: Array[Graph] = []
	var _next: int = 0
	var _last_ms: int = 0

	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_preset(Control.PRESET_FULL_RECT)
		resized.connect(_arrange)

	func add_graph(id: StringName) -> void:
		var graph: Graph = Graph.new()
		graph.metrics = metrics
		graph.id = id
		graph.size = COLUMN
		graph.mouse_filter = Control.MOUSE_FILTER_IGNORE
		_graphs.append(graph)
		add_child(graph)
		_arrange()

	func _arrange() -> void:
		var rows: int = maxi(1, int((size.y - MARGIN * 2.0) / COLUMN.y))
		for index: int in _graphs.size():
			var column: int = floori(float(index) / rows)
			_graphs[index].position = Vector2(size.x - MARGIN - COLUMN.x * (1 + column),
				MARGIN + COLUMN.y * (index % rows))

	func _process(_delta: float) -> void:
		var now: int = Time.get_ticks_msec()
		if now - _last_ms >= REDRAW_MS and not _graphs.is_empty():
			_last_ms = now
			_next = (_next + 1) % _graphs.size()
			_graphs[_next].queue_redraw()


class Graph extends Control:
	const TEXT: int = 12
	const INK: Color = Color(0.88, 0.94, 0.92)
	const TRACE: Color = Color(0.46, 0.93, 0.82)
	const OVER: Color = Color(1.0, 0.45, 0.35)

	var metrics: Node
	var id: StringName

	func _draw() -> void:
		draw_rect(Rect2(Vector2.ZERO, size), Color(0.05, 0.08, 0.11, 0.82))
		var font: Font = ThemeDB.fallback_font
		var text: String = metrics.call(&"reading", id)
		draw_string(font, Vector2(4, 13), str(id), HORIZONTAL_ALIGNMENT_LEFT, size.x * 0.55, TEXT, INK)
		draw_string(font, Vector2(4, 13), text, HORIZONTAL_ALIGNMENT_RIGHT, size.x - 8, TEXT, INK)
		var series: PackedFloat32Array = metrics.call(&"series", id)
		var timed: bool = id == &"frame"
		var budget: float = metrics.get(&"budget_ms")
		var top: float = budget * 2.0 if timed else 0.001
		for value: float in series:
			if value > top:
				top = value
		var plot: Rect2 = Rect2(4, 17, size.x - 8, size.y - 20)
		var step: float = plot.size.x / (HISTORY - 1)
		var x: float = plot.end.x - step * (series.size() - 1)
		var line: PackedVector2Array = PackedVector2Array()
		for value: float in series:
			if not is_nan(value):
				line.append(Vector2(x, plot.end.y - plot.size.y * maxf(value, 0.0) / top))
			x += step
		if timed:
			_mark_slow(series, plot, step)
			var level: float = plot.end.y - plot.size.y * budget / top
			draw_line(Vector2(plot.position.x, level), Vector2(plot.end.x, level), Color(OVER, 0.6))
		if line.size() > 1:
			draw_polyline(line, TRACE)

	func _mark_slow(series: PackedFloat32Array, plot: Rect2, step: float) -> void:
		var slow: float = metrics.get(&"threshold_ms")
		for index: int in series.size():
			if series[index] > slow:
				var x: float = plot.end.x - step * (series.size() - 1 - index)
				draw_line(Vector2(x, plot.position.y), Vector2(x, plot.end.y), OVER)
