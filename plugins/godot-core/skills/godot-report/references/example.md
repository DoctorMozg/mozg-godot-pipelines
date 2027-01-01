# Exit locked after loading

Illustrative local session, 2027-01-01. Substitute real IDs from command output. The player marks a blocked exit before restarting and adds an explanation later.

```bash
godotkit report import "$spool" --project . --project-id arena
godotkit report note "$mark" "After loading the unlocked gate" --project . \
  --expected "Cross the exit" --actual "Gate closed" --impact blocker \
  --subsystem exit --category bug --symptom "Unlock lost"
godotkit report add "Exit locked again after reload" --project . --source chat
godotkit report summary --project .
```

Confirm these are separate occurrences. Reimporting the spool should leave two observations. With one recorded session and one unknown, only one affected session is known. Exposure remains unknown.

Check whether crossing requires an active key. If the design is unsettled, ask for a ruling. Otherwise save after the real unlock, reload, try crossing and verify arrival in the next scene. Compare a locked save that must remain blocked. Trace the saved flag, restored collision state and displayed prompt separately.

If both observations share the same lost flag, propose grouping them. On approval use `godotkit report group "$chat" "$mark" --reason "Lost unlock after load" --project .`. Plan the regression first. Recheck the original save and a fresh run. Keep the findings open until the owner requests a status change.
