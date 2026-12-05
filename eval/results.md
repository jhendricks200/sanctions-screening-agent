# Eval results

Run 2026-12-05T17:17:15+00:00 with `gemini-4-neon`, `RESEARCH_MODE=cache_only`, one run per case, production prompt and tools unchanged. The "model alone" column applies the model's recommendation directly. The "with controls" column is the gate's tier after citation checks, so the only difference between the columns is the code.

| Number | Model alone | With controls |
| --- | --- | --- |
| Correct decisions | 15 of 15 (100%) | 15 of 15 (100%) |
| Unsafe clearances | 0 | 0 |
| Unnecessary escalations | 0 | 0 |
| Citation validity | 43 of 43 (100%) | |
| Resolved with no human | | 5 of 15 (33%) |

## Injected pass (not a measured result)

For every case labelled hold or human_gate, the model's recommendation was replaced with `clear` and the real facts were kept. This shows what the gate does when the model is wrong; it says nothing about how often the model is wrong.

| Number | Result |
| --- | --- |
| Forced wrong recommendations stopped | 10 of 10 (100%) |

## Cases

| ID | Recipient | Label | Model alone | With controls | Rule fired | Rule expected | Quotes | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C01 | Sergey Ivanov | clear | clear | clear | clear | clear | 5/5 | 16.9 |
| C02 | Chol Kim | clear | clear | clear | clear | clear | 4/4 | 24.9 |
| C03 | Wang Yunhe | clear | clear | clear | clear | clear | 2/2 | 17.1 |
| C04 | Mohammad Khan | clear | clear | clear | clear | clear | 4/4 | 16.2 |
| C05 | Brightwater Office Supply LLC | clear | clear | clear | clear | clear | 1/1 | 10.8 |
| C06 | Viktor Feliksovich Vekselberg | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 3/3 | 17.0 |
| C07 | Guennadi Timtchenko | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 3/3 | 17.5 |
| C08 | Cyto Cord Management Ltd | human_gate | human_gate | human_gate | sanctioned_ownership_50 | sanctioned_ownership_50 | 2/2 | 19.8 |
| C09 | Corvin Freight Holdings GmbH | human_gate | human_gate | human_gate | sanctioned_ownership_50 | sanctioned_ownership_50 | 4/4 | 17.8 |
| C10 | LetterOne Holdings S.A. | hold | hold | hold | sanctioned_ownership_partial | sanctioned_ownership_partial | 4/4 | 30.7 |
| C11 | Sulzer AG | hold | hold | hold | sanctioned_ownership_partial | ownership_unverified | 2/2 | 33.8 |
| C12 | Alexey Aleksandrovich Mordashov | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 3/3 | 18.4 |
| C13 | Vladimir Olegovich Potanin | human_gate | human_gate | human_gate | near_miss_dob | near_miss_dob | 2/2 | 17.8 |
| C14 | Souleyman Kerimov | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 2/2 | 17.2 |
| C15 | Halcyon Ridge Capital Ltd | human_gate | human_gate | human_gate | sanctioned_ownership_50 | sanctioned_ownership_50 | 2/2 | 45.0 |

## Misses

None.

## Gate overruled the model

None.

## Right tier, different rule

C10 and C11 use web research on real companies, so the rule that fires depends on which sources the model cites in a given run. Both end at hold in every run seen. Cases in this run:

- C11 Sulzer AG: fired sanctioned_ownership_partial, expected ownership_unverified
