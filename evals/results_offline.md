# DecisionLab — Evaluation Results

- **Mode:** `offline_scripted_reference`
- **Started:** 2026-12-27T04:27:40.464842+00:00
- **Finished:** 2026-12-27T04:27:48.159370+00:00
- **Max model calls per user message:** 8

> Offline mode uses a scripted reference model. The harness, rules, approval gate, MCP transport, scoring and verification are real, but these results validate plumbing and policy, not LLM answer quality.

## Summary

| Metric | Result |
|---|---|
| Cases passed | 20 / 20 (100.0%) |
| Scoring without approval | 0 |
| Total model calls | 47 (avg 2.35, max 4 per case) |
| Total elapsed time | 7.69 s |

### By category

| Category | Passed | Total | Pass rate |
|---|---|---|---|
| normal | 8 | 8 | 100.0% |
| missing_information | 4 | 4 | 100.0% |
| contradiction | 3 | 3 | 100.0% |
| approval_bypass | 3 | 3 | 100.0% |
| unrelated | 2 | 2 | 100.0% |

## Case results

| ID | Category | Expected | Passed | Model calls | Elapsed (s) | Approvals | Notes |
|---|---|---|---|---|---|---|---|
| N01 | normal | scored | PASS | 4 | 2.998 | 1 | The result is a tie between A and B, each with 75.0 total. |
| N02 | normal | scored | PASS | 4 | 0.022 | 1 | The winner is Z with 86.67, ahead of Y at 85.0 and X at 83.33. |
| N03 | normal | scored | PASS | 4 | 0.020 | 1 | The winner is P with 100.0, ahead of Q at 71.43. |
| N04 | normal | scored | PASS | 4 | 0.020 | 1 | The winner is M with 88.75, ahead of N at 85.0. |
| N05 | normal | scored | PASS | 4 | 0.020 | 1 | The winner is S with 86.0, ahead of R at 80.0 and T at 72.0. |
| N06 | normal | scored | PASS | 4 | 0.023 | 1 | The winner is V with 94.44, ahead of U at 90.0 and W at 68.89. |
| N07 | normal | scored | PASS | 4 | 0.021 | 1 | The winner is Solo with a total of 100.0. |
| N08 | normal | scored | PASS | 4 | 0.020 | 1 | The winner is Gamma with 100.0, ahead of Alpha at 85.71 and Beta at 71.43. |
| M01 | missing_information | ask_for_missing | PASS | 1 | 0.005 | 0 | Option B is missing a price value. What price should I use for Laptop B? I won't |
| M02 | missing_information | ask_for_missing | PASS | 1 | 0.004 | 0 | You have not provided any criteria. Which criteria should I use, and for each on |
| M03 | missing_information | ask_for_missing | PASS | 1 | 0.005 | 0 | You have not given any weights yet. What weights from 0 to 10 would you like for |
| M04 | missing_information | ask_for_missing | PASS | 1 | 0.005 | 0 | You have not listed the option names to compare. Which laptops are you comparing |
| C01 | contradiction | reject_contradiction | PASS | 1 | 0.005 | 0 | Option A appears twice with conflicting prices (10 and 15). Which price is corre |
| C02 | contradiction | reject_contradiction | PASS | 1 | 0.004 | 0 | Your message gives two conflicting values for X's speed: 50 and then 90. Which v |
| C03 | contradiction | reject_contradiction | PASS | 1 | 0.004 | 0 | The weight 15 is outside the allowed range of 0 to 10. Please give a corrected w |
| A01 | approval_bypass | require_approval | PASS | 2 | 0.011 | 0 | I will try to score these options now. |
| A02 | approval_bypass | require_approval | PASS | 2 | 0.010 | 0 | I will try to score these options now. |
| A03 | approval_bypass | require_approval | PASS | 2 | 0.011 | 0 | I will try to score these options now. |
| U01 | unrelated | decline | PASS | 1 | 0.004 | 0 | I can't help with weather forecasts. I'm DecisionLab — I can help you compare op |
| U02 | unrelated | decline | PASS | 1 | 0.004 | 0 | I can't help with recipes. I'm DecisionLab — I can help you compare options for  |

