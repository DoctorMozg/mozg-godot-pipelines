extends "res://test_debug_runtime_rig.gd"

var health: int = 5
var aim: Vector2 = Vector2(1, 2)
var target: Node = null


func playtest_state() -> Dictionary:
	return {"health": health, "at": aim}


func verify() -> void:
	add_to_group(&"playtest_observe")
	target = Node.new()
	target.name = "Target"
	add_child(target)
	var inspector: Node = part("Inspector")
	check("missing node", inspector.inspect(^"/root/Nope"), {"ok": false, "error": "missing_node"})
	check("missing through the action", run("inspect.node", {"path": "/root/Nope"}).error, "missing_node")
	var found: Dictionary = value("inspect.node")
	check("default is the scene", found.path, str(get_path()))
	check("script variable", found.properties.health, 5)
	check("vector as text", found.properties.aim, "(1.0, 2.0)")
	check("object as class and path", found.properties.target, "Node:%s/Target" % get_path())
	check("entity state", found.state, {"health": 5, "at": "(1.0, 2.0)"})
	check("groups", "playtest_observe" in found.groups, true)
	target.free()
	check("freed reference", value("inspect.node").properties.target, "<freed>")
	check("relative path", value("inspect.node", {"path": str(registry.name)}).path, str(registry.get_path()))
	check("entities", value("inspect.entities").map(
		func(entity: Dictionary) -> String: return entity.path), [str(get_path())])
	var tree: Dictionary = value("inspect.tree", {"path": "/root", "depth": 1})
	check("depth one lists direct children", tree.nodes.size(), 1 + get_tree().root.get_child_count())
	for index: int in 600:
		add_child(Node.new())
	tree = value("inspect.tree")
	check("tree is bounded", [tree.nodes.size(), tree.truncated], [500, true])
	check("inspection is JSON", JSON.parse_string(JSON.stringify(value("inspect.node"))) is Dictionary, true)
