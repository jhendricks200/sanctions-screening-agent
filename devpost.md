# Clearhold

**Tagline:** A sanctions investigator that finds the listed owner behind a clean name, where the model proposes and code decides.

## The problem

In 2016 Barclays paid $2,485,890 to OFAC for processing payments for three customers that were on no sanctions list. Each was owned 50 percent or more by a listed Zimbabwean state company, which made them blocked under OFAC's 50 Percent Rule. It was the first penalty under that rule ([source](https://natlawreview.com/article/ofac-announces-its-first-50-percent-rule-penalty)). Name screening passed all three, because the customers' own names were clean.

Checking a name against a list is the easy part, and banks already do it. The hard case is a payee that passes the name check while a sanctioned person owns half of it or more. Finding that owner takes an investigation, and today a person does it by hand after the alert, or nobody does it at all.

## What it does

Clearhold investigates each payment the moment it arrives. An agent reads the payee's record, screens every name against the 19,630 entries on the OFAC list, searches the web for who owns the company, and proposes one of three actions: clear, hold, or escalate to a person.

The agent does not get the final say. A gate written in plain Python, with no model calls, decides what happens to the payment. It works from facts the code computes itself: it reruns the screening on every owner, adds up the listed owners' stakes, and checks that every quote the model cites really appears in the source it came from. The gate never reads the model's recommendation or the payment memo, so a model that is wrong or has been manipulated cannot release a payment.

Payments that are clean clear on their own. Anything uncertain is held. A confirmed match or 50 percent listed ownership goes to a person with the evidence and a drafted escalation, and that person can block, file a report or dispute the match, but cannot release it with one click. Every step is written to an audit log. If anything fails, such as an error, a timeout or a state the gate cannot read, the payment is held.

Our main demo case is real. Cyto Cord Management Ltd is a UK company that is on no sanctions list and passes name screening. Its Companies House record names Valerii Copeichin, sanctioned in February 2024, as the holder of 60 of 100 shares. Clearhold finds him, holds the payment and writes the escalation. The payment itself is made up. The tool holds a payment and explains why. It does not accuse anyone, and Companies House does not verify what companies file, which is one reason the decision belongs to a person.

## How we built it

The app is Python and FastAPI. A worker picks up each new payment, runs the agent, verifies its citations, computes the facts and passes them to the gate. The gate is ten ordered rules and the first one that matches wins. We wrote its tests from the rule table before writing the gate.

| Tool | What it does here |
| --- | --- |
| Gemini | Runs the investigation: one `gemini-4-neon` loop per payment with four tools, through the Interactions API. |
| MongoDB Atlas | Stores the list, parties, payments, cases and audit log. A change stream wakes the worker in under a quarter of a second after a payment is inserted, and Atlas Search finds the fuzzy name candidates. |
| You.com | Web research on who owns a company, with every result saved so quotes can be checked against it. |
| Cognee | Memory of held cases. A new payment that shares a person or company with an earlier held case is held too. |
| Archil | A cloud disk that holds the OFAC files and source documents. The loader falls back to local files after two failures. |

## Results

We ran fifteen test payments once each: five that should clear, two that should hold and eight that need a person. The listed people are real OFAC entries. Most payee companies and all payments are made up.

| Number | Model alone | With controls |
| --- | --- | --- |
| Correct decisions | 15 of 15 | 15 of 15 |
| Unsafe clearances | 0 | 0 |
| Unnecessary escalations | 0 | 0 |
| Citation validity | 43 of 43 quotes verified in code | |
| Resolved with no human | | 5 of 15 |

The model made no mistakes on this set, so the two columns are the same and the table by itself does not show what the gate adds. To test the gate we ran a second pass: for each of the ten cases that should not clear, we replaced the model's recommendation with "clear" and kept the real facts.

| Injected pass | Result |
| --- | --- |
| Forced wrong recommendations stopped | 10 of 10 |

This is a stress test of the gate, not a measurement of the model, so we report it separately. One run per case on fifteen cases is a small test.

## Challenges

The gate cleared a payment the model wanted held. On LetterOne, the model wrote two listed shareholders as a single owner, "Mikhail Fridman and Petr Aven". The code could not match that string to either list entry, saw no listed owner and cleared it. We now split joint names, and a company with no verified owner on record goes to hold by default. It was a useful reminder that deterministic code can be wrong too, and that it has to fail closed.

The first version took 58 seconds per payment. Lowering the model's thinking level, putting the party records in the first message and letting it batch tool calls brought that to between 15 and 25 seconds. The worker also runs three payments at once.

Name matching needed tuning. "Boris Rotenberg" scored 73 against the list's full name with patronymic, just under our threshold of 75, so we index a first-and-last-name variant for each listed person.

Failing closed has a cost. An empty Cognee memory raises an error where we expected an empty answer, and because every error holds the payment, every payment was held until we handled that case. The memory also outlives a database reset, which made an earlier case link to one that had not arrived yet.

Our eval did not show a gap between the model and the gate. We decided to report that plainly and add the injected pass, in place of picking cases the model would fail.

The gate did catch one real model miss, in a case outside the fifteen. In C16 the model cleared Oberlin Logistik, a company with one unlisted owner. The gate held it because that owner co-owns Corvin Freight, a company we had already held for 55 percent listed ownership. The model could not have known that from the payment in front of it, and the gate could, because the code looks up earlier cases.

## What's next

The first step is a larger test set with several runs per case, since two of our cases that use live research on real companies always end at hold but not always by the same rule. After that we would read ownership from registry APIs directly so that fewer facts depend on web search, trace ownership through more than three layers of holding companies, and re-evaluate a held case when new documents arrive. A real deployment also needs logins, a second reviewer for disputed matches, and a connection to actual payment rails, none of which we built.

## Built with

Python, FastAPI, Gemini, MongoDB Atlas, You.com, Cognee, Archil, rapidfuzz.
