extends CanvasLayer

signal marked(report_id: String)
signal editor_opened
signal noted(report_id: String, note_id: String)

const Editor := preload("res://addons/godot_report/editor.gd")
const MARK := &"godot_report_mark"
const OPEN := &"godot_report_open"

var _spool := ""
var _session := ""
var _status: Label
var _timer: Timer
var _editor: PanelContainer
var _pending: Array[Dictionary] = []


func _ready() -> void:
	if Engine.is_editor_hint() or not (OS.has_feature("editor") or OS.has_feature("godot_report")):
		queue_free()
		return
	var project_id := str(ProjectSettings.get_setting("godot_report/project_id", ""))
	var token := RegEx.create_from_string("^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
	if not token.search(project_id):
		push_error("Report project ID is invalid.")
		queue_free()
		return
	_spool = "user://godot-reports/" + project_id
	_session = _new_id()
	process_mode = Node.PROCESS_MODE_ALWAYS
	layer = 120
	_status = Label.new()
	_timer = Timer.new()
	_status.position = Vector2(16, 16)
	_status.add_theme_color_override("font_shadow_color", Color.BLACK)
	_status.add_theme_constant_override("shadow_offset_x", 2)
	_status.add_theme_constant_override("shadow_offset_y", 2)
	_status.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_status)
	_timer.one_shot = true
	_timer.timeout.connect(_status.hide)
	add_child(_timer)
	_editor = Editor.new(self)
	add_child(_editor)


func _input(event: InputEvent) -> void:
	if event.is_action(MARK):
		get_viewport().set_input_as_handled()
		if event.is_action_pressed(MARK) and not _editor.visible:
			mark()

	if event.is_action(OPEN):
		get_viewport().set_input_as_handled()
		if event.is_action_pressed(OPEN):
			if _editor.visible:
				_editor.close()
			else:
				_editor.open()


func is_open() -> bool:
	return is_instance_valid(_editor) and _editor.visible


func open_editor() -> void:
	_editor.open()


func spool_path() -> String:
	return _spool


func mark() -> String:
	var scene := get_tree().current_scene
	var record := {
		"version": 1,
		"id": _new_id(),
		"project_id": _spool.get_file(),
		"captured_at": _utc(),
		"source": "game",
		"marker": true,
		"session": _session,
		"platform": OS.get_name(),
	}
	if is_instance_valid(scene) and not scene.scene_file_path.is_empty():
		record["scene"] = scene.scene_file_path
	var result := _publish(_spool, record)
	if result != OK:
		_pending.append(record)
		_message("Report unsaved (%s)" % error_string(result))
		return ""
	_message("Report saved · " + str(record["id"]))
	marked.emit(str(record["id"]))
	return str(record["id"])


func note(report_id: String, fields: Dictionary) -> Error:
	var data := {
		"version": 1,
		"id": _new_id(),
		"project_id": _spool.get_file(),
		"report_id": report_id,
		"created_at": _utc(),
		"kind": "note",
	}
	data.merge(fields)
	var result := _publish(_spool.path_join("events"), data)
	if result == OK:
		noted.emit(report_id, str(data["id"]))
	return result


func _message(text: String) -> void:
	_status.text = text
	_status.show()
	_timer.start(4.0)


func _publish(folder: String, data: Dictionary) -> Error:
	var absolute := ProjectSettings.globalize_path(folder)
	var result := DirAccess.make_dir_recursive_absolute(absolute)
	if result != OK:
		return result
	var destination := absolute.path_join(str(data["id"]) + ".json")
	var partial := destination + ".tmp"
	if FileAccess.file_exists(destination):
		return ERR_ALREADY_EXISTS
	var file := FileAccess.open(partial, FileAccess.WRITE)
	if file == null:
		return FileAccess.get_open_error()
	file.store_string(JSON.stringify(data) + "\n")
	file.flush()
	result = file.get_error()
	file.close()
	if result == OK:
		result = DirAccess.rename_absolute(partial, destination)
	if result != OK:
		DirAccess.remove_absolute(partial)
	return result


func _new_id() -> String:
	return Crypto.new().generate_random_bytes(16).hex_encode()


func _utc() -> String:
	return Time.get_datetime_string_from_system(true) + "Z"
