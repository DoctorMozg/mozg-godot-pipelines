extends Node
## Plays two registered versions of a cue in the running game, from bundles `audiokit preview`
## wrote. Mix mode swaps the stream of the game's own player; solo mode plays on the cue's bus.

signal started(info: Dictionary)
## reason: finished, stopped, stream_overridden, bus_mismatch, source_left or not_played.
signal ended(cue: StringName, variant: StringName, reason: String)

const Bundle := preload("audio_bundle.gd")
const ROOT := "res://debug/audio"
const MIX := &"mix"
const SOLO := &"solo"
const MAX_REPEAT := 32
## Close enough that most one-shots overlap, so a burst exercises the player's polyphony.
const BURST_GAP_MS := 120
## How long a replayed event may take to start its player.
const START_LIMIT_MS := 1000
const PLAYER_TYPES: Array[String] = [
	"AudioStreamPlayer", "AudioStreamPlayer2D", "AudioStreamPlayer3D"
]
const KEPT: Array[String] = [
	"stream", "bus", "volume_db", "pitch_scale", "max_polyphony", "position", "stream_paused"
]

var _reader := Bundle.new()
var _bundles: Dictionary[StringName, Dictionary] = {}
var _sources: Dictionary[StringName, Dictionary] = {}
var _user_buses: Dictionary[StringName, Dictionary] = {}
var _session: Bundle.Session
var _solo: AudioStreamPlayer


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	_solo = AudioStreamPlayer.new()
	_solo.name = "Solo"
	add_child(_solo)
	load_bundles()


func _exit_tree() -> void:
	stop()
	restore_buses()


## Reads every bundle again; returns how many are usable.
func load_bundles(root: String = ROOT) -> int:
	_bundles.clear()
	var usable := 0
	if not DirAccess.dir_exists_absolute(root):
		return usable
	for folder: String in DirAccess.get_directories_at(root):
		if folder.begins_with("."):
			continue
		var bundle := _reader.read_bundle(root.path_join(folder))
		_bundles[StringName(folder)] = bundle
		if bundle.error == "":
			usable += 1
		else:
			push_warning("Sound preview %s: its manifest is missing or invalid." % folder)
	return usable


## source returns the game's player; trigger replays the event that plays it. A registration
## whose objects were freed may be replaced.
func register_cue(cue: StringName, source: Callable, trigger: Callable) -> Error:
	if cue.is_empty() or not source.is_valid() or not trigger.is_valid():
		return ERR_INVALID_PARAMETER
	if _is_registered(cue):
		return ERR_ALREADY_EXISTS
	_sources[cue] = {"source": source, "trigger": trigger}
	return OK


func unregister_cue(cue: StringName) -> void:
	if _session != null and _session.mode == MIX and _session.info.cue == cue:
		stop()
	_sources.erase(cue)


## One row per bundle or registered cue, with the version ids and hashes a reviewer compares.
func list_cues() -> Array:
	var ids: Array[StringName] = _bundles.keys()
	for cue: StringName in _sources:
		if not cue in ids:
			ids.append(cue)
	ids.sort_custom(func(a: StringName, b: StringName) -> bool: return str(a) < str(b))
	return ids.map(_cue_row)


## What is playing now, with the file the last event started; empty when nothing is.
func now_playing() -> Dictionary:
	if _session == null:
		return {}
	var index := maxi(_session.fired - 1, 0) % _session.files.size()
	var file: Dictionary = _session.files[index]
	return _session.info.merged(
		{"file": index, "sha256": file.sha256, "source_path": file.source_path}
	)


## repeat 1 plays each file of the variant once, in order. A higher repeat is a burst that
## starts the files 0.12 s apart.
func play(cue: StringName, variant: StringName, mode: StringName, repeat: int = 1) -> Dictionary:
	var failed := _check(cue, variant, mode, repeat)
	if failed != "":
		return _refused(failed)
	var bundle := _bundles[cue]
	var session := Bundle.Session.new()
	session.mode = mode
	session.files = bundle.variants[str(variant)].files
	session.events = repeat * session.files.size()
	session.burst = repeat > 1
	failed = _reader.load_stream(str(bundle.folder), session)
	if failed == "" and mode == MIX:
		failed = _take_game_player(cue, StringName(str(bundle.bus)), session)
	if failed != "":
		return _refused(failed)
	session.info = _reader.describe(cue, variant, bundle)
	session.info.merge({"mode": str(mode), "events": session.events, "warnings": []})
	stop()
	return _start(session, bundle)


func stop() -> void:
	if _session != null:
		_end("stopped")


func list_buses() -> Array:
	return range(AudioServer.bus_count).map(
		func(index: int) -> Dictionary:
			return {
				"name": AudioServer.get_bus_name(index),
				"mute": AudioServer.is_bus_mute(index),
				"solo": AudioServer.is_bus_solo(index),
				"volume_db": AudioServer.get_bus_volume_db(index),
				"send": str(AudioServer.get_bus_send(index)),
				"peak_db": AudioServer.get_bus_peak_volume_left_db(index, 0),
			}
	)


func set_bus_mute(bus: StringName, on: bool) -> Dictionary:
	return _set_bus(bus, "mute", on)


func set_bus_solo(bus: StringName, on: bool) -> Dictionary:
	# Solo mode owns the solo flags while it plays, and would put the old ones back later.
	if _session != null and _session.mode == SOLO:
		stop()
	return _set_bus(bus, "solo", on)


## Undoes every set_bus_mute and set_bus_solo.
func restore_buses() -> void:
	for bus: StringName in _user_buses:
		var index := AudioServer.get_bus_index(bus)
		var flags := _user_buses[bus]
		if index >= 0:
			AudioServer.set_bus_mute(index, flags.get("mute", AudioServer.is_bus_mute(index)))
			AudioServer.set_bus_solo(index, flags.get("solo", AudioServer.is_bus_solo(index)))
	_user_buses.clear()


## Every player that is sounding. A player with several overlapping voices is one row.
func list_voices() -> Array:
	var rows := []
	for type: String in PLAYER_TYPES:
		for player: Node in get_tree().root.find_children("*", type, true, false):
			if not player.get("playing"):
				continue
			var stream: AudioStream = player.get("stream")
			(
				rows
				. append(
					{
						"name": str(player.name),
						"path": str(player.get_path()),
						"type": type,
						"bus": str(player.get("bus")),
						"stream": stream.resource_path if stream != null else "",
						"position_s": player.call("get_playback_position"),
						"volume_db": player.get("volume_db"),
						"paused": player.get("stream_paused"),
					}
				)
			)
	return rows


func _process(_delta: float) -> void:
	if _session == null:
		return
	var session := _session
	var now := Time.get_ticks_msec()
	var held := session.mode == MIX and not session.player.can_process()
	# Real time, so the game's time scale does not stretch a burst; a paused game holds it.
	if not held:
		session.since_ms += now - session.last_ms
	session.last_ms = now
	var changed := _changed(session)
	if changed != "":
		_end(changed)
		return
	if held:
		return
	var playing: bool = session.player.get("playing")
	session.heard = session.heard or playing
	if not session.heard and session.since_ms > START_LIMIT_MS:
		_end("not_played")
	elif session.fired < session.events:
		if session.since_ms >= BURST_GAP_MS if session.burst else session.heard and not playing:
			_fire(session)
	elif session.heard and not playing:
		_end("finished")


func _check(cue: StringName, variant: StringName, mode: StringName, repeat: int) -> String:
	if not variant in [&"A", &"B"] or not mode in [MIX, SOLO]:
		return "bad_args"
	if repeat < 1 or repeat > MAX_REPEAT:
		return "bad_args"
	if not _bundles.has(cue):
		return "not_provided"
	var bundle := _bundles[cue]
	if bundle.error == "" and AudioServer.get_bus_index(StringName(str(bundle.bus))) < 0:
		return "missing_bus"
	return bundle.error


func _start(session: Bundle.Session, bundle: Dictionary) -> Dictionary:
	var bus := StringName(str(bundle.bus))
	if session.mode == MIX:
		if session.player.get("playing"):
			session.resume_at = session.player.call("get_playback_position")
		for key: String in KEPT:
			if key in session.player:
				session.kept[key] = session.player.get(key)
		session.player.tree_exiting.connect(_end.bind("source_left"))
		session.info.warnings = _silenced(bus)
	else:
		# Godot plays a soloed bus even when it is muted, so nothing can silence this mode.
		session.player = _solo
		_solo.bus = bus
		_solo.volume_db = bundle.gain_db
		_solo.max_polyphony = mini(session.events, MAX_REPEAT)
		for index: int in AudioServer.bus_count:
			var bus_name := StringName(AudioServer.get_bus_name(index))
			session.solo_before[bus_name] = AudioServer.is_bus_solo(index)
			AudioServer.set_bus_solo(index, bus_name == bus)
	session.player.connect(&"finished", _on_finished)
	session.player.set("stream", session.stream)
	session.last_ms = Time.get_ticks_msec()
	_session = session
	_fire(session)
	if _session != session:
		return _refused("source_left")
	var changed := _changed(session)
	if changed != "":
		_end(changed)
		return _refused(changed)
	session.announced = true
	var playing := now_playing()
	started.emit(playing)
	return {"ok": true, "value": playing, "error": ""}


## Why the game's mix would not be heard: its bus is muted, or only other buses are soloed.
func _silenced(bus: StringName) -> Array[String]:
	var own := AudioServer.get_bus_index(bus)
	if range(AudioServer.bus_count).any(AudioServer.is_bus_solo):
		var silenced: Array[String] = ["other_bus_solo"]
		return [] as Array[String] if AudioServer.is_bus_solo(own) else silenced
	return ["bus_muted"] if AudioServer.is_bus_mute(own) else []


func _fire(session: Bundle.Session) -> void:
	session.fired += 1
	session.heard = false
	session.since_ms = 0
	if session.mode == SOLO:
		_solo.play()
	else:
		session.trigger.call()


func _on_finished() -> void:
	if _session != null:
		_session.heard = true


func _changed(session: Bundle.Session) -> String:
	if session.player.get("stream") != session.stream:
		return "stream_overridden"
	if str(session.player.get("bus")) != str(session.info.bus):
		return "bus_mismatch"
	return ""


func _end(reason: String) -> void:
	var session := _session
	_session = null
	session.player.disconnect(&"finished", _on_finished)
	if session.mode == SOLO:
		_solo.stop()
		_solo.stream = null
		for bus: StringName in session.solo_before:
			var index := AudioServer.get_bus_index(bus)
			if index >= 0:
				AudioServer.set_bus_solo(index, session.solo_before[bus])
	else:
		session.player.tree_exiting.disconnect(_end)
		for key: String in session.kept:
			session.player.set(key, session.kept[key])
		if session.resume_at >= 0.0 and reason != "source_left":
			session.player.call("play", session.resume_at)
			session.player.set("stream_paused", session.kept.stream_paused)
	# A refused play was never announced, so it has no end either.
	if session.announced:
		ended.emit(StringName(str(session.info.cue)), StringName(str(session.info.variant)), reason)


func _take_game_player(cue: StringName, bus: StringName, session: Bundle.Session) -> String:
	if not _is_registered(cue):
		return "not_provided"
	var source: Callable = _sources[cue].source
	var player: Variant = source.call()
	if not is_instance_valid(player) or not player is Node:
		return "not_provided"
	var node: Node = player
	if not PLAYER_TYPES.any(node.is_class) or not node.is_inside_tree():
		return "not_provided"
	# A missing bus reads back as Master, so this also catches a player that lost its bus.
	if str(node.get("bus")) != str(bus):
		return "bus_mismatch"
	if not node.can_process():
		return "paused"
	session.player = node
	session.trigger = _sources[cue].trigger
	return ""


func _is_registered(cue: StringName) -> bool:
	if not _sources.has(cue):
		return false
	var source: Callable = _sources[cue].source
	var trigger: Callable = _sources[cue].trigger
	return source.is_valid() and trigger.is_valid()


func _cue_row(cue: StringName) -> Dictionary:
	var registered := _is_registered(cue)
	var bundle: Dictionary = _bundles.get(cue, {"error": "not_provided"})
	var row := {"cue": str(cue), "registered": registered, "error": bundle.error}
	if bundle.error != "":
		return row.merged({"modes": [], "variants": {}})
	for key: String in ["asset", "bus", "gain_db", "loop", "current_version"]:
		row[key] = bundle.get(key)
	row.modes = [str(MIX), str(SOLO)] if registered else [str(SOLO)]
	row.variants = {"A": _reader.describe(cue, &"A", bundle), "B": _reader.describe(cue, &"B", bundle)}
	return row


func _set_bus(bus: StringName, flag: String, on: bool) -> Dictionary:
	var index := AudioServer.get_bus_index(bus)
	if index < 0:
		return _refused("missing_bus")
	var before := (
		AudioServer.is_bus_mute(index) if flag == "mute" else AudioServer.is_bus_solo(index)
	)
	var flags: Dictionary = _user_buses.get_or_add(bus, {})
	flags.get_or_add(flag, before)
	if flag == "mute":
		AudioServer.set_bus_mute(index, on)
	else:
		AudioServer.set_bus_solo(index, on)
	return {"ok": true, "value": on, "error": ""}


func _refused(error: String) -> Dictionary:
	return {"ok": false, "value": null, "error": error}
