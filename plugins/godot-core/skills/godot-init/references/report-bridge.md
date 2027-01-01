# Optional in-game reporting

Prefer integrating into the game's existing debug menu and input routing. The bridge
works in Godot GDScript and .NET projects and writes to local user data.

```bash
godotkit report-setup --project /path/to/game --project-id game-id
godotkit report-setup --project /path/to/game --project-id game-id --apply
```

The JSON preview includes the project settings diff and files to create. Review it
with the owner before applying. Use the same stable ID when importing this game's
spool. Installation refuses to replace edited bridge scripts. Reopen Project
Settings after applying with the editor closed.

- F8 or right stick click saves a mark without opening a menu or changing pause.
  An existing debug menu can also call `GodotReport.mark()`.
- F9 or left stick click opens or closes the editor. Recent marks remain available
  after a restart. Use keyboard navigation or a controller to select a report and
  move between controls. Enter note text using a keyboard, platform text input or
  offline capture.
- Rebind the two actions in Project Settings > Input Map. Reserve their physical
  inputs in gameplay. Godot's input handling consumes routed events, but polling
  `Input` can still see physically held buttons. Always-processing gameplay handlers
  and separate native windows need integration with the game's input routing.
- The editor pauses the scene tree, releases mouse capture and restores the
  previous pause, mouse mode and focused control on close. Cancelling a draft
  leaves the original marker available. Retry failed marks from the editor. Use
  its clipboard action or retry Save for an unsaved note.
- The editor shows the absolute spool path. Import that directory with the game's
  explicitly paired project ID. Keep attachments out of Git. Saving a viewport
  screenshot is explicit, requires a renderer, and writes local PNG evidence under
  `evidence/<report-id>/`. Attach or delete the PNG deliberately. The spool import
  reads report and note records.
- Editor game runs activate the bridge. To enable a dedicated export, add the
  `godot_report` custom feature to that export preset. Leave that feature unset on
  public presets. Check that reporting stays inactive in a normal exported build.
