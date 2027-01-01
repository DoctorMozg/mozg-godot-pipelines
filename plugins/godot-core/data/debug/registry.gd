extends Node

signal ran(id: StringName, args: Dictionary, result: Dictionary)
signal changed

const NEEDS := {
	"menu": ["Menu"], "console": ["Console"], "hud": ["Metrics"], "spikes": ["Metrics"],
	"inspector": ["Inspector"], "draw": ["Draw"], "rendering": ["Draw/Visuals"],
	"time": ["Time"], "state": ["state.snapshot"], "balance": ["balance.list", "balance.set"],
	"stress": ["stress.set"], "reports": ["Evidence"], "audio": ["AudioPreview"]
}
var standard_ids: Array = []
var _actions: Dictionary = {}
var _context: Dictionary = {}


func _enter_tree() -> void:
	add_to_group(&"godot_debug_registry")


func register(action: Dictionary) -> Error:
	var id := str(action.get("id", ""))
	if id.is_empty() or id.begins_with("__") or not id.replace(".", "_").is_valid_identifier():
		return ERR_INVALID_PARAMETER
	if _actions.has(id):
		return ERR_ALREADY_EXISTS
	if not action.get("run") is Callable or not action.run.is_valid():
		return ERR_INVALID_PARAMETER
	var schema: Variant = action.get("args", {})
	if not schema is Dictionary or not action.get("mutates", true) is bool:
		return ERR_INVALID_PARAMETER
	var fields := {}
	for key: Variant in schema:
		var spec: Variant = schema[key]
		if spec is String or spec is StringName:
			spec = {"type":str(spec)}
		if not spec is Dictionary or spec.get("type") not in ["int","float","bool","string"]:
			return ERR_INVALID_PARAMETER
		if not str(key).is_valid_identifier():
			return ERR_INVALID_PARAMETER
		for bound: String in ["min","max"]:
			if spec.has(bound) and not (spec[bound] is int or spec[bound] is float):
				return ERR_INVALID_PARAMETER
		if spec.get("min", -INF) > spec.get("max", INF):
			return ERR_INVALID_PARAMETER
		if spec.has("default") and _convert(spec, spec.default) == null:
			return ERR_INVALID_PARAMETER
		fields[str(key)] = spec.duplicate()
	var target: Variant = action.get("owner")
	if target != null:
		if not target is Node or not is_instance_valid(target):
			return ERR_INVALID_PARAMETER
		if not target.tree_exiting.is_connected(_remove_owned):
			target.tree_exiting.connect(_remove_owned.bind(target), CONNECT_ONE_SHOT)
	_actions[id] = {"id":id, "label":str(action.get("label", id)), "args":fields,
		"mutates":action.get("mutates", true), "run":action.run, "owner":target}
	changed.emit()
	return OK


func _remove_owned(target: Node) -> void:
	for id: String in _actions.keys():
		if _actions[id].owner == target:
			unregister(id)


func unregister(id: StringName) -> void:
	if _actions.erase(id):
		changed.emit()


func has_action(id: StringName) -> bool:
	return _actions.has(id) and _actions[id].run.is_valid()


func catalogue() -> Array[Dictionary]:
	var result: Array[Dictionary] = []
	for item: Dictionary in _actions.values():
		var public := item.duplicate(true)
		public.erase("owner")
		public.erase("run")
		result.append(public)
	return result


func _convert(spec: Dictionary, value: Variant) -> Variant:
	match spec.type:
		"bool":
			return value if value is bool else null
		"string":
			return str(value) if value is String or value is StringName else null
	if not (value is float or value is int) or not is_finite(float(value)):
		return null
	if value < spec.get("min", -INF) or value > spec.get("max", INF):
		return null
	if spec.type == "int":
		return int(value) if value == int(value) else null
	return float(value)


func _failure(code: String) -> Dictionary:
	return {"ok":false, "value":null, "error":code}


func run(id: StringName, args: Dictionary) -> Dictionary:
	if not _actions.has(id):
		return _failure("not_provided" if id in standard_ids else "unknown_action")
	if not has_action(id):
		return _failure("stale_action")
	var action: Dictionary = _actions[id]
	if not action.args.has_all(args.keys()):
		return _failure("bad_args")
	var inputs := {}
	for key: String in action.args:
		var spec: Dictionary = action.args[key]
		var value: Variant = _convert(spec, args.get(key, spec.get("default")))
		if value == null:
			return _failure("bad_args")
		inputs[key] = value
	var output: Variant = action.run.call(inputs.duplicate(true))
	var result := {"ok":true, "error":"", "value":output}
	if output is Dictionary and output.get("ok") is bool:
		if not output.ok:
			result = _failure(str(output.get("error","failed")))
		else:
			result.value = output.get("value", output)
	ran.emit(id, inputs, result)
	return result


func tool_status(id: String) -> Dictionary:
	var missing: Array[String] = []
	if id.begins_with("tool:"):
		for requirement: String in NEEDS.get(id.trim_prefix("tool:"), [id]):
			if not has_action(requirement) and not has_node(NodePath(requirement)):
				missing.append(requirement)
		if id == "tool:reports":
			var bridge := get_node_or_null("/root/GodotReport")
			if not bridge or not bridge.has_signal("marked"):
				missing.append("run report-setup")
	elif not has_action(id):
		missing.append(id)
	return {"available":missing.is_empty(), "missing":", ".join(missing)}


func add_context(key: StringName, read: Callable) -> Error:
	_context[key] = read
	return OK


func context() -> Dictionary:
	var result := {}
	for key: StringName in _context:
		if _context[key].is_valid():
			result[key] = _context[key].call()
	return result
