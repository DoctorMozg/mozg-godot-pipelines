extends CanvasLayer

const MINT := Color("75eed0")
const MUTED := Color("adbed0")
var registry: Node
var _search := LineEdit.new()
var _list := ItemList.new()
var _title := Label.new()
var _form := VBoxContainer.new()
var _execute := Button.new()
var _output := TextEdit.new()
var _command := LineEdit.new()
var _selected := ""
var _inputs: Dictionary = {}
var _focus: Control
var _mouse: Input.MouseMode
var _paused := false
var _panel := PanelContainer.new()
var _dock := HBoxContainer.new()
var _tabs := TabContainer.new()


func setup(source: Node) -> void:
	registry = source
	process_mode = Node.PROCESS_MODE_ALWAYS
	layer = 110
	hide()
	var panel := _panel
	panel.name = "Tools"
	_dock.name = "Dock"
	add_child(_dock)
	_dock.set_anchors_and_offsets_preset(Control.PRESET_TOP_RIGHT)
	_dock.grow_horizontal = Control.GROW_DIRECTION_BEGIN
	_dock.hide()
	_button(_dock, "Tools   F3", _expand)
	_button(_dock, "Step", _step)
	_button(_dock, "Reset   Esc", dismiss)
	add_child(panel)
	panel.set_anchors_preset(Control.PRESET_FULL_RECT)
	panel.mouse_filter = Control.MOUSE_FILTER_STOP
	var style := StyleBoxFlat.new()
	style.bg_color = Color("101922ed")
	style.set_content_margin_all(14)
	panel.add_theme_stylebox_override("panel", style)
	var box := VBoxContainer.new()
	panel.add_child(box)
	var head := HBoxContainer.new()
	box.add_child(head)
	var heading := _label("DEBUG   /   " + str(ProjectSettings.get_setting("application/config/name", "Playtest")), MINT)
	heading.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	heading.clip_text = true
	head.add_child(heading)
	_button(head, "Compact", _compact)
	var close := Button.new()
	close.text = "Close   Esc"
	close.pressed.connect(dismiss)
	head.add_child(close)
	_tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL
	box.add_child(_tabs)
	var tools := HBoxContainer.new()
	tools.name = "Commands"
	_tabs.add_child(tools)
	var browse := VBoxContainer.new()
	browse.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	tools.add_child(browse)
	_search.placeholder_text = "Filter by command or label"
	_search.text_changed.connect(_refresh)
	browse.add_child(_search)
	_list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_list.item_selected.connect(_pick)
	browse.add_child(_list)
	var detail := VBoxContainer.new()
	detail.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	detail.size_flags_stretch_ratio = 1.6
	tools.add_child(detail)
	_title.add_theme_color_override("font_color", MINT)
	_title.clip_text = true
	detail.add_child(_title)
	var scroll := ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	detail.add_child(scroll)
	_form.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(_form)
	_execute.name = "Execute"
	_execute.text = "Run command"
	_execute.pressed.connect(_apply)
	detail.add_child(_execute)
	_output.editable = false
	_output.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	_output.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_output.placeholder_text = "Results appear here"
	detail.add_child(_output)
	_command.placeholder_text = "Console    ·    command  arguments    or    command  {…}"
	_command.text_submitted.connect(_submit)
	box.add_child(_command)
	registry.changed.connect(_reload)
	var audio := registry.get_node_or_null("AudioPreview")
	if audio and ResourceLoader.exists("res://addons/godot_debug/runtime/listen.gd"):
		var listen: Control = load("res://addons/godot_debug/runtime/listen.gd").new()
		listen.name = "Sound preview"
		_tabs.add_child(listen)
		listen.call("setup", audio)
	_reload()


func _button(box: Control, title: String, callback: Callable) -> void:
	var button := Button.new()
	button.name = title
	button.text = title
	button.pressed.connect(callback)
	box.add_child(button)


func _step() -> void:
	if not get_tree().paused:
		registry.run("time.pause", {})
	registry.run("time.step", {})


func _compact() -> void:
	_panel.hide()
	_dock.show()
	Input.mouse_mode = _mouse


func _expand() -> void:
	_dock.hide()
	_panel.show()
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE


func _label(value: String, color: Color) -> Label:
	var label := Label.new()
	label.text = value
	label.add_theme_color_override("font_color", color)
	return label


func _reload() -> void:
	_refresh(_search.text)


func _refresh(query: String) -> void:
	_list.clear()
	var index := 0
	for item: Dictionary in registry.catalogue():
		if not (item.id + " " + item.label).to_lower().contains(query.to_lower()):
			continue
		var row := _list.add_item(item.id)
		_list.set_item_tooltip(row, item.label)
		if item.id == _selected:
			index = row
	for id: String in registry.standard_ids:
		if not registry.has_action(id) and id.contains(query.to_lower()):
			var unavailable := _list.add_item(id)
			_list.set_item_custom_fg_color(unavailable, MUTED)
			_list.set_item_tooltip(unavailable, "Not provided by this game")
	if _list.item_count > 0:
		_list.select(index)
		_pick(index)
	else:
		select_action("")


func _pick(index: int) -> void:
	select_action(_list.get_item_text(index))


func select_action(id: String) -> void:
	_selected = id
	_execute.disabled = not registry.has_action(id)
	_title.text = "No matching commands" if id.is_empty() else id + "   ·   Not provided"
	_inputs.clear()
	for node: Node in _form.get_children():
		_form.remove_child(node)
		node.queue_free()
	for item: Dictionary in registry.catalogue():
		if item.id != id:
			continue
		_title.text = item.label + ("   ·   changes state" if item.mutates else "")
		for key: String in item.args:
			var field: Dictionary = item.args[key]
			_form.add_child(_label(key + "   /   " + str(field.type), MUTED))
			var input := LineEdit.new()
			input.name = key
			input.secret = field.get("private", false)
			input.text = str(field.get("default",""))
			_form.add_child(input)
			_inputs[key] = input
		return


func _apply() -> void:
	var args := {}
	for key: String in _inputs:
		var value: String = _inputs[key].text
		var json := JSON.new()
		var spec: Dictionary = {}
		for item: Dictionary in registry.catalogue():
			if item.id == _selected:
				spec = item.args[key]
		if spec.type == "string":
			args[key] = value
		elif json.parse(value) == OK:
			args[key] = json.data
		else:
			_output.text = "Invalid " + key
			return
	_show_result(registry.run(_selected, args))


func _show_result(result: Dictionary) -> void:
	_output.text = JSON.stringify(result, "  ").left(16384)


func _submit(line: String) -> void:
	_command.clear()
	_tabs.current_tab = 0
	_show_result(registry.get_node("Console").execute(line))


func _input(event: InputEvent) -> void:
	if not event is InputEventKey or not event.pressed or event.echo:
		return
	var key: Key = event.keycode if event.keycode else event.physical_keycode
	var report := get_node_or_null("/root/GodotReport")
	if report and report.has_method("is_open") and report.call("is_open"):
		return
	if key == KEY_F9 and visible:
		dismiss()
		return
	if key != KEY_F3 and key != KEY_QUOTELEFT and not (visible and key == KEY_ESCAPE):
		return
	get_viewport().set_input_as_handled()
	if visible and _dock.visible and key != KEY_ESCAPE:
		_expand()
		if key == KEY_QUOTELEFT:
			_command.grab_focus()
		return
	if visible and (key != KEY_QUOTELEFT or _command.has_focus()):
		dismiss()
		return
	if not visible:
		_mouse = Input.mouse_mode
		_paused = get_tree().paused
		_focus = get_viewport().gui_get_focus_owner()
		_expand()
		show()
		_reload()
	if key == KEY_QUOTELEFT:
		_command.grab_focus()
	else:
		_search.grab_focus()


func dismiss() -> void:
	if not visible:
		return
	hide()
	_command.clear()
	for node: Node in registry.get_children():
		if node.has_method("restore"):
			node.call("restore")
	var audio := registry.get_node_or_null("AudioPreview")
	if audio:
		audio.call("stop")
		audio.call("restore_buses")
	Input.mouse_mode = _mouse
	get_tree().paused = _paused
	if is_instance_valid(_focus) and _focus.is_visible_in_tree():
		_focus.grab_focus()
