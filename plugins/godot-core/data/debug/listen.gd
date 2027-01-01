extends VBoxContainer

var _audio: Node
var _cues := OptionButton.new()
var _mode := OptionButton.new()
var _count := SpinBox.new()
var _details := Label.new()
var _takes := HBoxContainer.new()
var _status := Label.new()
var _mix := HBoxContainer.new()
var _voices := Label.new()
var _refresh_in := 0.0


func setup(audio: Node) -> void:
	_audio = audio
	var toolbar := HBoxContainer.new()
	add_child(toolbar)
	_cues.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_cues.item_selected.connect(_select)
	toolbar.add_child(_cues)
	_mode.name = "Mode"
	_mode.add_item("Solo")
	_mode.add_item("Game mix")
	toolbar.add_child(_mode)
	_count.prefix = "Plays"
	_count.min_value = 1
	_count.max_value = 10
	toolbar.add_child(_count)
	_button(toolbar, "Reload", _refresh)
	_button(toolbar, "Stop", _stop)
	_details.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	add_child(_details)
	_takes.size_flags_vertical = Control.SIZE_EXPAND_FILL
	add_child(_takes)
	_status.clip_text = true
	_status.add_theme_color_override("font_color", Color("75eed0"))
	add_child(_status)
	var scroll := ScrollContainer.new()
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_AUTO
	scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.custom_minimum_size.y = 60
	scroll.add_child(_mix)
	add_child(scroll)
	_voices.clip_text = true
	add_child(_voices)
	visibility_changed.connect(_visibility)
	_refresh()


func _button(box: Control, title: String, action: Callable) -> Button:
	var button := Button.new()
	button.name = title
	button.text = title
	button.pressed.connect(action)
	box.add_child(button)
	return button


func _clear(box: Control) -> void:
	for node: Node in box.get_children():
		box.remove_child(node)
		node.queue_free()


func _visibility() -> void:
	if is_visible_in_tree():
		_refresh()
	else:
		_stop()
		_audio.restore_buses()


func _refresh() -> void:
	_audio.stop()
	_audio.load_bundles()
	var previous := _cues.text
	_cues.clear()
	var selected := 0
	for entry: Dictionary in _audio.list_cues():
		if entry.cue == previous:
			selected = _cues.item_count
		_cues.add_item(entry.cue)
		_cues.set_item_metadata(_cues.item_count - 1, entry)
	_clear(_mix)
	for bus: Dictionary in _audio.list_buses():
		var label := Label.new()
		label.text = "%s   %+.1f dB" % [bus.name, bus.volume_db]
		_mix.add_child(label)
		for flag: String in ["mute", "solo"]:
			var toggle := CheckButton.new()
			toggle.text = flag.capitalize()
			toggle.button_pressed = bus[flag]
			toggle.toggled.connect(_set_bus.bind(bus.name, flag))
			_mix.add_child(toggle)
		_mix.add_child(VSeparator.new())
	if _cues.item_count:
		_cues.select(selected)
	_select(selected)


func _set_bus(on: bool, bus: StringName, flag: String) -> void:
	_stop()
	var result: Dictionary = _audio.set_bus_mute(bus, on) if flag == "mute" else _audio.set_bus_solo(bus, on)
	if not result.ok:
		_status.text = result.error


func _select(index: int) -> void:
	_stop()
	_clear(_takes)
	_mode.select(0)
	_mode.set_item_disabled(1, true)
	if not _cues.item_count:
		_details.text = "No sounds ready. Use audiokit preview to compare two registered takes."
		return
	var entry: Dictionary = _cues.get_item_metadata(index)
	if entry.error != "":
		_details.text = entry.cue + "   /   " + entry.error
		return
	_mode.set_item_disabled(1, not entry.registered)
	_details.text = "%s   /   %s   /   %+.1f dB   /   Loop %s" % [
		entry.asset, entry.bus, entry.gain_db, entry.loop.mode]
	if not entry.registered:
		_details.text += "   ·   Register the game event to enable Game mix."
	for variant: String in ["A", "B"]:
		var data: Dictionary = entry.variants[variant]
		var column := VBoxContainer.new()
		column.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		_takes.add_child(column)
		var play := _button(column, variant, _play.bind(variant))
		play.text = "Play  " + variant + ("   ·   Current" if data.current else "")
		play.custom_minimum_size.y = 44
		var hashes := PackedStringArray()
		for file: Dictionary in data.files:
			hashes.append(file.sha256)
		var identity := "%s\n%s\n%s" % [entry.asset, data.version_id, "\n".join(hashes)]
		var info := TextEdit.new()
		info.editable = false
		info.text = identity
		info.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
		info.size_flags_vertical = Control.SIZE_EXPAND_FILL
		column.add_child(info)
		_button(column, "Copy version and hashes", DisplayServer.clipboard_set.bind(identity))


func _play(variant: String) -> void:
	var mode := "mix" if _mode.selected == 1 else "solo"
	var result: Dictionary = _audio.play(_cues.text, variant, mode, int(_count.value))
	if not result.ok:
		_status.text = "Cannot play " + variant + "   /   " + str(result.error)
		return
	var warnings := PackedStringArray(result.value.get("warnings", []))
	_status.text = "Last take   " + variant + "   /   " + mode + "   " + ", ".join(warnings)


func _stop() -> void:
	_audio.stop()
	_status.text = "Ready   ·   Review decisions stay in the hub."


func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return
	_refresh_in -= delta
	if _refresh_in > 0:
		return
	_refresh_in = 0.25
	var voices := PackedStringArray()
	for voice: Dictionary in _audio.list_voices():
		voices.append("%s (%s)" % [voice.name, voice.bus])
	_voices.text = "Active voices   %d    %s" % [voices.size(), ", ".join(voices)]
