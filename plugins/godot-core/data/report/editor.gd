extends PanelContainer

var _bridge: CanvasLayer
var _reports := OptionButton.new()
var _note := TextEdit.new()
var _expected := LineEdit.new()
var _actual := LineEdit.new()
var _category := LineEdit.new()
var _impact := LineEdit.new()
var _feedback := Label.new()
var _previous_focus: WeakRef
var _previous_pause := false
var _previous_mouse := Input.MOUSE_MODE_VISIBLE


func _init(bridge: CanvasLayer) -> void:
	_bridge = bridge
	hide()
	var form := VBoxContainer.new()
	add_child(form)
	form.add_child(_reports)
	_note.custom_minimum_size = Vector2(350, 75)
	_note.placeholder_text = "Observation"
	form.add_child(_note)
	for field: LineEdit in [_expected, _actual, _category, _impact]:
		form.add_child(field)
	_expected.placeholder_text = "Expected"
	_actual.placeholder_text = "Actual"
	_category.placeholder_text = "Category"
	_impact.placeholder_text = "Impact"
	_button(form, "Save note", _save_note)
	_button(form, "Save viewport screenshot", _screenshot)
	_button(form, "Retry unsaved reports", _retry)
	_button(form, "Copy unsaved text", _copy_pending)
	_button(form, "Close", close)
	form.add_child(_feedback)
	var path := LineEdit.new()
	path.editable = false
	path.text = ProjectSettings.globalize_path(_bridge._spool)
	path.tooltip_text = path.text
	form.add_child(path)
	set_anchors_and_offsets_preset(Control.PRESET_CENTER, Control.PRESET_MODE_MINSIZE)


func _button(form: VBoxContainer, title: String, action: Callable) -> void:
	var button := Button.new()
	button.text = title
	button.pressed.connect(action)
	form.add_child(button)


func open() -> void:
	if visible:
		return
	# Listeners see the game before this window covers and pauses it.
	_bridge.editor_opened.emit()
	_previous_focus = weakref(get_viewport().gui_get_focus_owner())
	_previous_pause = get_tree().paused
	_previous_mouse = Input.mouse_mode
	get_tree().paused = true
	Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
	_refresh()
	show()
	_reports.grab_focus()


func close() -> void:
	if not visible:
		return
	hide()
	get_tree().paused = _previous_pause
	Input.mouse_mode = _previous_mouse
	var prior := _previous_focus.get_ref() as Control if _previous_focus else null
	if is_instance_valid(prior) and prior.is_visible_in_tree():
		prior.grab_focus()
	for field: Control in [_note, _expected, _actual, _category, _impact]:
		field.clear()


func _refresh() -> void:
	_reports.clear()
	var entries: Array[Dictionary] = []
	var folder: String = _bridge._spool
	# The first mark creates the folder; listing it earlier logs an engine error.
	var saved := DirAccess.get_files_at(folder) if DirAccess.dir_exists_absolute(folder) else PackedStringArray()
	for filename in saved:
		if filename.get_extension() == "json":
			entries.append({"name": filename, "modified": FileAccess.get_modified_time(folder.path_join(filename))})
	entries.sort_custom(func(a: Dictionary, b: Dictionary) -> bool: return a.modified > b.modified)
	for entry in entries.slice(0, 20):
		var id := str(entry.name).get_basename()
		_reports.add_item(id)
	_feedback.text = "No saved reports. Use the quick mark action first." if entries.is_empty() else ""


func _save_note() -> void:
	var text := _note.text.strip_edges()
	if _reports.selected < 0 or text.is_empty():
		_feedback.text = "Select a saved report and enter an observation."
		return
	var fields := {"text": _note.text}
	for key: String in ["expected", "actual", "category", "impact"]:
		var value := str(get("_" + key).text)
		if not value.strip_edges().is_empty():
			fields[key] = value
	var result: Error = _bridge.note(_reports.get_item_text(_reports.selected), fields)
	if result != OK:
		_feedback.text = "Note unsaved (%s). Retry Save or copy the text." % error_string(result)
		return
	_feedback.text = "Note saved."
	for field: Control in [_note, _expected, _actual, _category, _impact]:
		field.clear()


func _copy_pending() -> void:
	if DisplayServer.get_name() == "headless":
		_feedback.text = "Clipboard unavailable."
		return
	var lines := PackedStringArray([_note.text, _expected.text, _actual.text, _category.text, _impact.text])
	for record: Dictionary in _bridge._pending:
		lines.append(JSON.stringify(record))
	DisplayServer.clipboard_set("\n".join(lines))
	_feedback.text = "Unsaved text copied."


func _retry() -> void:
	var remaining: Array[Dictionary] = []
	for record: Dictionary in _bridge._pending:
		if _bridge._publish(_bridge._spool, record) != OK:
			remaining.append(record)
	_bridge._pending = remaining
	_refresh()
	_feedback.text = "Pending unsaved reports: %d" % remaining.size()


func _screenshot() -> void:
	if _reports.selected < 0 or DisplayServer.get_name() == "headless":
		_feedback.text = "Viewport screenshot unavailable."
		return
	var id := _reports.get_item_text(_reports.selected)
	var path: String = _bridge._spool.path_join("evidence").path_join(id)
	var result := DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(path))
	if result != OK:
		_feedback.text = "Screenshot folder unavailable (%s)." % error_string(result)
		return
	var destination := path.path_join(str(_bridge._new_id()) + ".png")
	var focus := get_viewport().gui_get_focus_owner()
	_bridge.hide()
	await RenderingServer.frame_post_draw
	_bridge.show()
	if is_instance_valid(focus):
		focus.grab_focus()
	var image := get_viewport().get_texture().get_image()
	if image == null or image.is_empty():
		_feedback.text = "Viewport screenshot unavailable."
		return
	result = image.save_png(destination)
	_feedback.text = "Screenshot saved · " + destination if result == OK else (
		"Screenshot unsaved (%s)." % error_string(result)
	)


func _unhandled_input(event: InputEvent) -> void:
	if visible:
		get_viewport().set_input_as_handled()
		if event.is_action_pressed("ui_cancel"):
			close()
