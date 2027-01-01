extends Node

func execute(line: String) -> Dictionary:
	var tokens := line.strip_edges().split(" ", false, 1)
	var invalid := {"ok":false, "value":null, "error":"bad_args"}
	if tokens.is_empty():
		return invalid
	var registry := get_parent()
	var id := StringName(tokens[0])
	var remaining := tokens[1].strip_edges() if tokens.size() > 1 else ""
	if remaining.begins_with("{"):
		var json := JSON.new()
		if json.parse(remaining) != OK or not json.data is Dictionary:
			return invalid
		return registry.run(id, json.data)
	var args := {}
	for action: Dictionary in registry.catalogue():
		if action.id != id:
			continue
		var keys: Array = action.args.keys()
		for key: String in keys:
			if remaining.is_empty():
				break
			var field: Dictionary = action.args[key]
			var last_text: bool = key == keys.back() and field.type == "string"
			var end := remaining.length()
			if remaining.begins_with('"'):
				end = remaining.find('"', 1) + 1
				if end < 2:
					return invalid
			elif not last_text and remaining.contains(" "):
				end = remaining.find(" ")
			var word := remaining.left(end)
			remaining = remaining.substr(end).strip_edges()
			var json := JSON.new()
			if field.type == "string" and not word.begins_with('"'):
				args[key] = word
			elif json.parse(word) == OK:
				args[key] = json.data
			else:
				return invalid
		if not remaining.is_empty():
			return invalid
		break
	return registry.run(id, args)
