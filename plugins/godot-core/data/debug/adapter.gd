extends Node
## Base a game's debug adapter may extend. Override what the game supports and leave the rest.


## The standard IDs this game provides, such as "seed.set" or "checkpoint.save".
func capabilities() -> PackedStringArray:
	return PackedStringArray()


## Answers one of those IDs with ok(value) or fail(code).
func call_tool(_id: StringName, _args: Dictionary) -> Dictionary:
	return fail("not_provided")


## Runs once. Actions and metrics of the game itself are registered here.
func setup(_registry: Node) -> void:
	pass


func scene_changed(_scene: Node) -> void:
	pass


func teardown() -> void:
	pass


static func ok(value: Variant = null) -> Dictionary:
	return {"ok": true, "value": value, "error": ""}


static func fail(error: String) -> Dictionary:
	return {"ok": false, "value": null, "error": error}
