extends Logger
## Keeps the latest engine and script errors; any thread may log one.

const MAX_ERRORS := 50
const MAX_TEXT := 500
const HOME := "<home>"

static var _homes := RegEx.create_from_string("(?:/home/|/Users/|[A-Za-z]:[\\\\/]+Users[\\\\/]+)[^/\\\\\\s\"':]+")

var _errors: Array[Dictionary] = []
var _lock := Mutex.new()


static func redact(text: String) -> String:
	for variable: String in ["HOME", "USERPROFILE"]:
		var home := OS.get_environment(variable)
		if home.length() > 3:
			text = text.replace(home, HOME)
	return _homes.sub(text, HOME, true)


func _log_error(_function: String, file: String, line: int, code: String, rationale: String,
		_editor_notify: bool, error_type: int, script_backtraces: Array[ScriptBacktrace]) -> void:
	if error_type == ERROR_TYPE_WARNING:
		return
	var script := ""
	for trace: ScriptBacktrace in script_backtraces:
		if trace.get_frame_count() > 0:
			script = "%s:%d" % [trace.get_frame_file(0), trace.get_frame_line(0)]
			break
	var kind := "error"
	if error_type == ERROR_TYPE_SCRIPT:
		kind = "script_error"
	elif error_type == ERROR_TYPE_SHADER:
		kind = "shader_error"
	var text := rationale if not rationale.is_empty() else code
	# The log prints a message's first line beside ERROR, and a replay is compared with that.
	var error := {"kind": kind, "message": text.get_slice("\n", 0).left(MAX_TEXT * 2),
		"location": "%s:%d" % [file, line], "script": script, "count": 1}
	_lock.lock()
	if not _errors.is_empty() and _same(_errors.back(), error):
		_errors.back().count += 1
	else:
		_errors.append(error)
		if _errors.size() > MAX_ERRORS:
			_errors.pop_front()
	_lock.unlock()


func latest() -> Array[Dictionary]:
	_lock.lock()
	var errors := _errors.duplicate(true)
	_lock.unlock()
	for error: Dictionary in errors:
		for key: String in ["message", "location", "script"]:
			error[key] = redact(error[key]).left(MAX_TEXT)
	return errors


func _same(a: Dictionary, b: Dictionary) -> bool:
	return a.message == b.message and a.location == b.location and a.script == b.script
