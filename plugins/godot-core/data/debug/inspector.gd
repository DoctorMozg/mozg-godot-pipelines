extends Node
## Reads nodes, entities and the scene tree into plain values a menu, a console or JSON can show.

const MAX_NODES: int = 500
const MAX_PROPERTIES: int = 200
const MAX_TEXT: int = 300
const MAX_ITEMS: int = 50


func setup(registry: Node) -> void:
	var path: Dictionary = {"type": "string", "default": ""}
	var depth: Dictionary = {"type": "int", "default": 3, "min": 0, "max": 16}
	for action: Dictionary in [
		{"id": "inspect.node", "label": "Inspect a node (empty path: the scene)", "args": {"path": path},
			"run": func(args: Dictionary) -> Dictionary: return inspect(NodePath(str(args["path"])))},
		{"id": "inspect.tree", "label": "List the scene tree", "args": {"path": path, "depth": depth},
			"run": _tree},
		{"id": "inspect.entities", "label": "Entities and their state", "args": {}, "run": _entities},
	]:
		action["mutates"] = false
		var error: Error = registry.call(&"register", action)
		if error != OK:
			push_error("debug inspector: cannot register %s (%s)" % [action["id"], error_string(error)])


## An absolute path, or one relative to the current scene; an empty one is the scene itself.
func inspect(path: NodePath) -> Dictionary:
	var node: Node = _find(path)
	if node == null:
		return {"ok": false, "error": "missing_node"}
	var script: Script = node.get_script()
	var children: Array[String] = []
	for child: Node in node.get_children().slice(0, MAX_ITEMS):
		children.append(str(child.name))
	var found: Dictionary = {"path": str(node.get_path()), "class": node.get_class(),
		"script": script.resource_path if script != null else "", "groups": _plain(node.get_groups()),
		"children": children, "child_count": node.get_child_count(), "properties": _properties(node)}
	if node.has_method(&"playtest_state"):
		found["state"] = _plain(node.call(&"playtest_state"))
	return found


func _find(path: NodePath) -> Node:
	var scene: Node = get_tree().current_scene
	if path.is_absolute():
		return get_node_or_null(path)
	if scene == null or path.is_empty():
		return scene
	return scene.get_node_or_null(path)


func _properties(node: Node) -> Dictionary:
	var found: Dictionary = {}
	# Script variables come last in the list and matter most, so they are read first.
	var listed: Array[Dictionary] = node.get_property_list()
	for wanted: int in [PROPERTY_USAGE_SCRIPT_VARIABLE, PROPERTY_USAGE_EDITOR]:
		for property: Dictionary in listed:
			var usage: int = property["usage"]
			var key: String = property["name"]
			if usage & wanted and not found.has(key) and found.size() < MAX_PROPERTIES:
				found[key] = _plain(node.get(key))
	return found


func _tree(args: Dictionary) -> Dictionary:
	var start: Node = _find(NodePath(str(args["path"])))
	if start == null:
		return {"ok": false, "error": "missing_node"}
	var limit: int = args["depth"]
	var nodes: Array[Dictionary] = []
	var pending: Array[Node] = [start]
	var base: int = start.get_path().get_name_count()
	while not pending.is_empty() and nodes.size() < MAX_NODES:
		var node: Node = pending.pop_back()
		var depth: int = node.get_path().get_name_count() - base
		nodes.append({"path": str(node.get_path()), "class": node.get_class(), "depth": depth,
			"children": node.get_child_count()})
		if depth < limit:
			var children: Array[Node] = node.get_children()
			children.reverse()
			pending.append_array(children)
	return {"nodes": nodes, "truncated": not pending.is_empty()}


func _entities(_args: Dictionary) -> Array[Dictionary]:
	var found: Array[Dictionary] = []
	for node: Node in get_tree().get_nodes_in_group(&"playtest_observe").slice(0, MAX_NODES):
		if node.has_method(&"playtest_state"):
			found.append({"path": str(node.get_path()), "class": node.get_class(),
				"state": _plain(node.call(&"playtest_state"))})
	return found


# JSON has no vectors, objects or NaN, so anything beyond plain values becomes short text.
func _plain(value: Variant, nested: bool = false) -> Variant:
	match typeof(value):
		TYPE_NIL, TYPE_BOOL, TYPE_INT:
			return value
		TYPE_FLOAT:
			var number: float = value
			return number if is_finite(number) else str(number)
		TYPE_OBJECT:
			return _object(value)
		TYPE_ARRAY:
			var items: Array = value
			if nested:
				return "Array(%d)" % items.size()
			return items.slice(0, MAX_ITEMS).map(
				func(item: Variant) -> Variant: return _plain(item, true))
		TYPE_DICTIONARY:
			var fields: Dictionary = value
			if nested:
				return "Dictionary(%d)" % fields.size()
			var plain: Dictionary = {}
			for key: Variant in fields.keys().slice(0, MAX_ITEMS):
				plain[str(key).left(MAX_TEXT)] = _plain(fields[key], true)
			return plain
	if typeof(value) >= TYPE_PACKED_BYTE_ARRAY:
		return type_string(typeof(value))
	return str(value).left(MAX_TEXT)


func _object(value: Variant) -> String:
	if not is_instance_valid(value):
		return "<freed>"
	var object: Object = value
	var node: Node = object as Node
	if node != null:
		return "%s:%s" % [node.get_class(), node.get_path() if node.is_inside_tree() else node.name]
	var resource: Resource = object as Resource
	if resource != null and not resource.resource_path.is_empty():
		return "%s:%s" % [resource.get_class(), resource.resource_path]
	return object.get_class()
