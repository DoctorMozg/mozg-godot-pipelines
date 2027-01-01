extends RefCounted
## Validate preview manifests and decode the files selected for one listening session.

const SCHEMA := "audio-preview/1"

var _file_name := RegEx.create_from_string("^[AB]/[1-9][0-9]*\\.audio$")


class Session:
	extends RefCounted
	var info: Dictionary
	var files: Array
	var mode: StringName
	var player: Node
	var stream: AudioStream
	var trigger: Callable
	var kept: Dictionary = {}
	var resume_at: float = -1.0
	var solo_before: Dictionary[StringName, bool] = {}
	var events: int = 1
	var fired: int = 0
	var burst: bool = false
	var heard: bool = false
	var since_ms: int = 0
	var last_ms: int = 0
	var announced: bool = false


## Checks each file against its recorded hash, then loads it; returns the error, if any.
func load_stream(folder: String, session: Session) -> String:
	var streams: Array[AudioStream] = []
	for file: Dictionary in session.files:
		var data := FileAccess.get_file_as_bytes(folder.path_join(str(file.file)))
		var digest := HashingContext.new()
		digest.start(HashingContext.HASH_SHA256)
		if data.is_empty() or digest.update(data) != OK:
			return "hash_mismatch"
		if digest.finish().hex_encode() != file.sha256:
			return "hash_mismatch"
		var stream := _decode(data, str(file.format), file.import)
		if stream == null or stream.get_length() <= 0.0:
			return "unsupported_format"
		streams.append(stream)
	session.stream = streams[0]
	if streams.size() > 1:
		# One stream that steps through the files: swapping per event would cut its voices.
		var sequence := AudioStreamRandomizer.new()
		sequence.playback_mode = AudioStreamRandomizer.PLAYBACK_SEQUENTIAL
		for index: int in streams.size():
			sequence.add_stream(index, streams[index])
		session.stream = sequence
	return ""


func _decode(data: PackedByteArray, format: String, settings: Dictionary) -> AudioStream:
	match format:
		"wav":
			return AudioStreamWAV.load_from_buffer(data, settings)
		"ogg":
			var ogg := AudioStreamOggVorbis.load_from_buffer(data)
			if ogg != null:
				ogg.loop = settings.loop
				ogg.loop_offset = settings.loop_offset
			return ogg
		"mp3":
			var mp3 := AudioStreamMP3.load_from_buffer(data)
			if mp3 != null:
				mp3.loop = settings.loop
				mp3.loop_offset = settings.loop_offset
			return mp3
	return null


func read_bundle(folder: String) -> Dictionary:
	var parser := JSON.new()
	var text := FileAccess.get_file_as_string(folder.path_join("manifest.json"))
	if parser.parse(text) != OK or not parser.data is Dictionary:
		return {"error": "bad_manifest"}
	var bundle: Dictionary = parser.data
	if not _is_bundle(bundle, folder.get_file()):
		return {"error": "bad_manifest"}
	bundle.merge({"error": "", "folder": folder})
	return bundle


func _is_bundle(bundle: Dictionary, cue: String) -> bool:
	if bundle.get("schema") != SCHEMA or bundle.get("cue") != cue:
		return false
	for key: String in ["asset", "bus", "current_version"]:
		if not bundle.get(key) is String:
			return false
	var loop: Variant = bundle.get("loop")
	if not loop is Dictionary or not loop.get("mode") is String:
		return false
	var variants: Variant = bundle.get("variants")
	if not bundle.get("gain_db") is float or not variants is Dictionary:
		return false
	return ["A", "B"].all(func(name: String) -> bool: return _is_variant(variants.get(name)))


func _is_variant(variant: Variant) -> bool:
	if not variant is Dictionary or not variant.get("version_id") is String:
		return false
	var files: Variant = variant.get("files")
	return files is Array and not files.is_empty() and files.all(_is_file)


func _is_file(file: Variant) -> bool:
	if not file is Dictionary or not file.get("import") is Dictionary:
		return false
	for key: String in ["file", "format", "sha256", "source_path"]:
		if not file.get(key) is String:
			return false
	if file.format != "wav" and not file.import.has_all(["loop", "loop_offset"]):
		return false
	# Nothing outside the bundle is ever opened.
	return _file_name.search(str(file.file)) != null


func describe(cue: StringName, variant: StringName, bundle: Dictionary) -> Dictionary:
	var chosen: Dictionary = bundle.variants[str(variant)]
	return {
		"cue": str(cue),
		"variant": str(variant),
		"asset": bundle.asset,
		"bus": bundle.bus,
		"version_id": chosen.version_id,
		"current": chosen.version_id == bundle.current_version,
		"files": chosen.files.duplicate(true),
	}
