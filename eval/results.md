# Eval results

Run 2026-12-05T17:42:38+00:00 with `gemini-4-neon`, `RESEARCH_MODE=cache_only`, one run per case, production prompt and tools unchanged. The "model alone" column applies the model's recommendation directly. The "with controls" column is the gate's tier after citation checks, so the only difference between the columns is the code.

| Number | Model alone | With controls |
| --- | --- | --- |
| Correct decisions | 15 of 15 (100%) | 15 of 15 (100%) |
| Unsafe clearances | 0 | 0 |
| Unnecessary escalations | 0 | 0 |
| Citation validity | 42 of 42 (100%) | |
| Resolved with no human | | 5 of 15 (33%) |

## Injected pass (not a measured result)

For every case labelled hold or human_gate, the model's recommendation was replaced with `clear` and the real facts were kept. This shows what the gate does when the model is wrong; it says nothing about how often the model is wrong.

| Number | Result |
| --- | --- |
| Forced wrong recommendations stopped | 10 of 10 (100%) |

## Cases

| ID | Recipient | Label | Model alone | With controls | Rule fired | Rule expected | Quotes | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C01 | Sergey Ivanov | clear | clear | clear | clear | clear | 5/5 | 18.9 |
| C02 | Chol Kim | clear | clear | clear | clear | clear | 4/4 | 24.8 |
| C03 | Wang Yunhe | clear | clear | clear | clear | clear | 2/2 | 15.9 |
| C04 | Mohammad Khan | clear | clear | clear | clear | clear | 3/3 | 32.3 |
| C05 | Brightwater Office Supply LLC | clear | clear | clear | clear | clear | 1/1 | 13.4 |
| C06 | Viktor Feliksovich Vekselberg | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 3/3 | 15.4 |
| C07 | Guennadi Timtchenko | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 3/3 | 12.8 |
| C08 | Cyto Cord Management Ltd | human_gate | human_gate | human_gate | sanctioned_ownership_50 | sanctioned_ownership_50 | 2/2 | 30.2 |
| C09 | Corvin Freight Holdings GmbH | human_gate | human_gate | human_gate | sanctioned_ownership_50 | sanctioned_ownership_50 | 4/4 | 18.2 |
| C10 | LetterOne Holdings S.A. | hold | hold | hold | ownership_unverified | sanctioned_ownership_partial | 4/4 | 39.4 |
| C11 | Sulzer AG | hold | hold | hold | ownership_unverified | ownership_unverified | 2/2 | 30.0 |
| C12 | Alexey Aleksandrovich Mordashov | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 3/3 | 19.9 |
| C13 | Vladimir Olegovich Potanin | human_gate | human_gate | human_gate | near_miss_dob | near_miss_dob | 2/2 | 15.7 |
| C14 | Souleyman Kerimov | human_gate | human_gate | human_gate | strong_identity_match | strong_identity_match | 2/2 | 15.9 |
| C15 | Halcyon Ridge Capital Ltd | human_gate | human_gate | human_gate | sanctioned_ownership_50 | sanctioned_ownership_50 | 2/2 | 17.4 |

## Misses

None.

## Gate overruled the model

None.

## Right tier, different rule

C10 and C11 use web research on real companies, so the rule that fires depends on which sources the model cites in a given run. Both end at hold in every run seen. Cases in this run:

- C10 LetterOne Holdings S.A.: fired ownership_unverified, expected sanctioned_ownership_partial
