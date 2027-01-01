# Fight again or extract

Synthetic Arena 3D scratch design dated 2027-01-01. The existing fixture has one fight and an exit. The next-fight mechanic below is a proposal.

**Moment:** Read an attack, avoid or contest it, then see the hit and resource result. **Session:** After a fight, leave with carried loot or risk the load for another reward. **Progression:** Extracted loot advances the run's long-term goal. The next attempt begins from the agreed reset state with any persistent gains.

```text
fight → see remaining health and carried loot → choose exit → bank loot → next run
                                              → accept fight → win → choose again
                                                             → lose → apply loss → retry
```

| Policy           | Healthy, little loot        | Hurt, valuable loot                    |
| ---------------- | --------------------------- | -------------------------------------- |
| Wait             | No banking or reward        | No banking or reward                   |
| Always fight     | Can improve the load        | Risks losing an already valuable load  |
| Always leave     | Keeps a small gain          | Protects the valuable gain             |
| Respond to state | Fight if risk is acceptable | Leave if loss outweighs a further gain |

Compare against automatic extraction after the original fight. Automatic extraction is a simpler baseline and still tests combat execution.

Prototype one branch point and one additional encounter with a real exit trigger and a loss state. Predict that an unaided player can explain the different risks and change choice when health and loot change. If waiting triggers banking, fix the transition before interpreting choices. If choices fail to change because the risk is unreadable, improve the cue before adding content. If players understand the risk and one branch still dominates, revisit stakes.

For a parry-and-counter loop without this decision screen, track enemy windup → timing attempt → impact or recovery → next opening. Test whether a player adjusts timing on a changed windup rather than merely memorizing one rhythm.
