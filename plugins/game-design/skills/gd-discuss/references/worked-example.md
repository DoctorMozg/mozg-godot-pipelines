# Paid revival after extraction failure

Synthetic example dated 2027-01-01. The project names and rules below are hypothetical.

**Verdict: prototype first.** A recovery option may keep a mistake from ending a promising run. The strongest objection is that a well-stocked player can ignore the retreat decision if revival preserves everything.

| Alternative                                   | Expected choice                                                   |
| --------------------------------------------- | ----------------------------------------------------------------- |
| Current defeat forfeits carried loot          | Players protect valuable loads by leaving earlier.                |
| Revive at checkpoint and forfeit carried loot | Players keep the run alive but still have reason to leave early.  |
| Scrap revive with full retention              | Healthy scrap reserves may make another fight the safest default. |

Use matched low-stock and high-stock starts with the same checkpoint and opponents. Ask players to choose a route and explain the loss before taking it. Revise or drop the proposal if reviving dominates both starts or if unsuccessful payment strands the player.

## Proposed GDD change

Proposed owner `design/gdd.md`, heading **Defeat and recovery**. Current illustrative rule: defeat forfeits carried loot and ends the run.

> At an eligible extraction defeat, offer revival at the last valid checkpoint. A successful payment consumes the once-per-run offer and forfeits carried loot. A declined offer ends the run. Eligible defeats, price, insufficient-funds handling and the reset point are OPEN pending owner approval.

Link the economy entry as the price owner and surface remaining eligibility in the HUD. Mark inventory and save requirements in the contract. Any approved departure from the standing defeat decision requires a superseding record.

## Staged plan

1. Settle payment and eligibility with the owner. Verify the handoff refuses readiness while fields are OPEN.
1. Prototype the defeat transition and inventory transaction together. Verify exact funds, insufficient funds, repeat input and load after successful payment. Check that accepting or declining reaches its expected state.
1. Expose the offer and checkpoint consequence. Verify unaided players can predict the loss before confirming and can exit the offer by controller.
1. Compare matched starts with the original defeat transition. If the prototype fails, remove the offer and restore the original defeat path. Decide how to handle any prototype saves before retaining them.
