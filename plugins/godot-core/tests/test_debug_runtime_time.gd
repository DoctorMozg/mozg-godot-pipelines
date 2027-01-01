extends "res://test_debug_runtime_rig.gd"


class Game extends Node:
	var ticks: int = 0

	func _physics_process(_delta: float) -> void:
		ticks += 1


func verify() -> void:
	var clock: Game = Game.new()
	clock.process_mode = Node.PROCESS_MODE_PAUSABLE
	add_child(clock)
	check("a running game has no steps", run("time.step").error, "not_paused")
	await wait_ticks(4)
	value("time.pause")
	await wait_ticks(1)
	var held: int = clock.ticks
	await wait_ticks(3)
	check("paused", [clock.ticks, get_tree().paused], [held, true])
	value("time.step")
	await wait_ticks(5)
	check("one step is one tick", [clock.ticks, get_tree().paused], [held + 1, true])
	for index: int in 3:
		value("time.step")
	await wait_ticks(8)
	check("three requests are three ticks", clock.ticks, held + 4)
	value("time.scale", {"scale": 0.0})
	value("time.step")
	await wait_ticks(5)
	check("a zero scale still steps", clock.ticks, held + 5)
	check("negative scale", run("time.scale", {"scale": -1.0}).error, "bad_args")
	value("time.resume")
	await wait_ticks(3)
	check("resumed", clock.ticks > held + 5, true)
	value("time.pause")
	value("time.step")
	part("Time").restore()
	check("restore", [get_tree().paused, Engine.time_scale], [false, 1.0])
	await wait_ticks(4)
	check("a pending step cannot pause again", get_tree().paused, false)
	get_tree().paused = true
	value("time.scale", {"scale": 2.0})
	part("Time").restore()
	check("a pause of the game survives", [get_tree().paused, Engine.time_scale], [true, 1.0])
	get_tree().paused = false
	value("time.pause")
	value("time.step")
	value("time.resume")
	await wait_ticks(4)
	check("resume cancels a pending step", get_tree().paused, false)
	part("Time").restore()
