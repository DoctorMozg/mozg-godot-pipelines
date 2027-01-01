# Population, healing and progression

Sources for the RTS cap: repository baseline `b97d1c3`, read 2027-01-01, `testbeds/rts/design/economy.json` and `testbeds/rts/playtest/scenarios/match.json`. The design army cap is 250. In a cap-focused test, arrange a population at cap, request a spawn, and observe no extra unit. Remove a unit and test whether the eligible team can fill the vacancy. Match starting population, pending work and timing.

## Shared scrap

Synthetic ledger dated 2027-01-01. Start with 6 scrap, healing costs 4, an upgrade costs 6, and the next successful encounter grants 3.

| Policy  | Start | Purchase        | After encounter if successful |
| ------- | ----: | --------------- | ----------------------------: |
| Heal    |     6 | Pay 4, retain 2 |                             5 |
| Upgrade |     6 | Pay 6, retain 0 |                             3 |

Both purchases consume the same stock. Upgrade may improve later output but can leave a hurt player unable to survive and earn the next reward. Healing may protect the run while delaying capacity. Compare an open arena where armor is effective with a cover or high-mobility encounter where avoiding contact can reverse the armor matchup. Treat the reversal as a hypothesis until measured.

## Milestone and policy checks

Synthetic comparison dated 2027-01-01. Of 8 baseline entrants, 4 win. A revision has 3 wins among 8 entrants, and 4 of the losers never reach the upgrade milestone. Reporting only the revision's 4 milestone arrivals gives 3/4 and appears better than 4/8. Compare entrant outcomes as 3/8 versus 4/8 and show milestone outcomes separately. Require equivalent exposures before attributing differences to the rule.

For adaptive policies, use the existing Outpost starter adapter as documented in `gd-balance`. Match policy and seed between original and candidate. Keep failed runs with known loss as completed outcomes. Inspect each protected policy on the held-out seed block before passing a candidate along.

Candidate lever: reserve a recovery opportunity before the upgrade commitment. Candidate test: improve survival for hurt entrants without handing the healthy upgrade policy a universal advantage. Reject if the held-out recovery outcome fails or a protected policy worsens.
