# Running on Replit

The preview runs the latest upstream dashboard against bundled sample cases,
audit records and evaluation results, using `dev/mock_api.py`. The yellow banner
identifies it as an **interactive demo**. It does not connect to MongoDB, call
Gemini or You.com, process payments, send emails, or change sample files.
Human actions and wrong-recommendation simulations affect in-memory demo state
only. Changes reset when the server restarts. Cases appear every two seconds.

Python dependencies are listed in `requirements.txt`.

The managed **API Server** workflow starts the preview from this directory:

```sh
python dev/mock_api.py . "$PORT" --public
```

The original live application remains in `app.main:app`. Running it requires
MongoDB credentials, a populated SDN collection, and the external service
configuration described in `SPEC.md`. The demo does not replace its database.

## OFAC freshness

The dashboard checks `/api/ofac/status` every two seconds. The demo displays the
user-confirmed upload date, December 5, 2026, separately from official-source
verification, which remains unrecorded. Simulated actions do not change live data.

This branch does not change live import, worker, clearance, or release policies.
The 100-payment batch downloads its own isolated official snapshot, as described
below; downloading that snapshot does not import or certify the live database.

## Risk appetite and sample reruns

Open `/risk-appetite` from the demo payment queue. Aggressive maps to the existing
`loose` gate policy, Balanced to `standard`, and Conservative to `strict`.
Saving changes the selected demo profile only; rerunning applies the profile to
all 16 original sample cases, updates the shared queue and appends audit records.
The page asks for confirmation before clearing simulated human decisions for the
rerun. Existing audit history is retained. Selection, runs and demo mutations
survive browser reloads but reset on server restart.

The real `gate.decide` function evaluates saved top-match, citation and ownership
evidence. The public exports lack full original candidate sets and entry types,
so replay reconstructs limited inputs and infers entry types from the name format.
Existing restrictions independent of appetite are retained if the abbreviated
input cannot reproduce them. This is not a fresh OFAC lookup or AI investigation;
the original AI output is retained and labeled. No live `STRICTNESS` configuration,
payment, email, or MongoDB data changes.

Current bundled cases produce the same 5 clear, 3 hold and 8 human-gate decisions
for all three profiles. This is reported honestly; changing appetite affects
uncertain identities, not confirmed sanctions or ownership restrictions.

### 100-payment batch

Select **100-payment batch** in the Risk appetite page, then rerun. The demo
downloads SDN.CSV and ALT.CSV from the official OFAC service, validates its export
origin (including OFAC's exact government S3 publishing bucket) and builds an
isolated in-memory name index without modifying any live index or database.
All recipient, sender and declared owner names are screened, including aliases.
The snapshot records a download timestamp, entry/alias counts and a content hash;
it may be reused for up to 24 hours, then must be downloaded again. Download or
screening failure leaves the previous applied run and queue unchanged.

All 100 payments are evaluated under all three profiles. The selected profile's
results replace the demo queue, and the page compares counts, expected-tier
matches, unsafe clearances versus labels and additional holds versus labels.
Per-payment comparisons use a freshly computed Balanced baseline. Expected
labels never enter the gate decision. Switching back to the 16-case dataset
restores that dataset on rerun, without deleting earlier audit history.

This is a **rules-only fixture test**, not the original `seed.demo --batch`
end-to-end AI run. Ownership and percentages are declared fixture inputs, not
independently verified evidence. It makes no AI, ownership-research, email or
payment calls and does not discover new linked cases. The queue and OFAC banner
distinguish official name-screening data from these fixture limitations.
