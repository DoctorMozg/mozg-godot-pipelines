# Buffered dash and menu confirm

Illustrative specification dated 2027-01-01. Timing symbols describe proposed rules. Use the game's approved budget when measuring.

| Verb         | Trigger and eligibility                                                          | Acceptance and effect                                                                                                      | Cancel and reset                                                                                              |
| ------------ | -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| C# dash      | Rising edge while recovery is about to end. Buffer until the agreed expiry tick. | Consume once when gameplay first becomes eligible, at or before expiry. Record the actual state transition and begin dash. | Clear on expiry, death, scene reset or a focus mode that suppresses gameplay.                                 |
| Menu confirm | Confirm on the focused, enabled control.                                         | Activate that control once and display confirmation.                                                                       | Return from the menu to the initiating control if it still exists. Suppress gameplay confirm during the menu. |

Dash acceptance can use a brief silhouette change, a distinct optional sound, optional vibration and optional camera accent. With reduced motion, keep a stable outline or icon and remove the camera accent. With sound and vibration off, retain a visible acceptance cue. For menu confirm, retain an outline and explicit text or icon update instead of relying on an animation.

Use the same press and start state in both presentation settings. Queue a press whose expiry matches the first eligible tick and expect acceptance. Shift eligibility one tick past expiry and expect denial. Continue ticking after acceptance and expect no second dash. Reset before eligibility and expect no dash after restart.

Observe adapter signal and native post-draw image separately. Delay just the cue in a controlled fixture. The signal can still pass while the native image shows the old presentation. Capture the corresponding frame for an unchanged control too. Have a person identify which press was accepted without telling them which cue to watch.
