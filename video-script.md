# Clearhold: three-minute video script

The script follows the six steps of `seed/demo.py`. Narration is about 430 words, which fits three minutes at a normal speaking pace.

## Before recording

Start the page with `.venv/bin/uvicorn app.main:app --port 8000`, then run `.venv/bin/python -m seed.demo` in a terminal beside the browser. Step 6 needs the page running. Web search is served from disk, but Gemini, MongoDB and Cognee still need a connection.

Each decision takes 15 to 28 seconds, and the demo waits about 12 more before step 5 while the previous case is stored in memory. Record the whole run, then cut the waits in the edit. Have the Companies House page for company 09314228 open in a second tab for step 3.

## Script

| Time | On screen | Narration |
| --- | --- | --- |
| 0:00 to 0:20 | Title card, then the headline of the Barclays penalty. | In 2016 Barclays paid OFAC two and a half million dollars. Its name screening had worked: none of the three customers was on a sanctions list. But each was owned at least half by a company that was. Under the 50 Percent Rule that made them blocked, and name screening cannot see it. |
| 0:20 to 0:35 | The empty payment queue beside the terminal. | Clearhold investigates every payment the moment it arrives. A Gemini agent does the research and proposes an action. A gate in plain Python decides what happens, from facts the code checks itself. Here are six steps, live. |
| 0:35 to 0:50 | Step 1. Press Enter. C-0001 appears and turns to cleared. | First, a payment to Sergey Ivanov. Four listed men share that name. None was born in 1991, and our payee was. The agent clears it in about twenty seconds, and nobody has to look at it. |
| 0:50 to 1:08 | Step 2. C-0006 appears as held. Open the case and point at the buttons. | Next, Viktor Vekselberg. Exact name, exact date of birth. The payment is held for a person. Look at the buttons: block, file a report, or dispute the match. Release is not offered, because a confirmed match is not a one-click override. |
| 1:08 to 1:50 | Step 3. C-0008 appears as held. Show the ownership chart and the quotes, then switch to the Companies House tab, then back to the drafted escalation. | This is the hard case. Cyto Cord Management is a real UK company. It is on no sanctions list, and it passes name screening. The agent reads its ownership record and finds Valerii Copeichin holding 60 of 100 shares. He was sanctioned in February 2024. Every claim on screen carries a quote, and the code has checked each quote against the source text. Here is the real Companies House page. Sixty percent is over the line, so the gate holds the payment under the 50 Percent Rule and drafts the escalation. It accuses nobody. Companies House does not verify filings, so a person decides. |
| 1:50 to 2:05 | Step 4. C-0009 appears as held. Show the chart with two listed owners. | Ownership can be split. This company has two listed owners, at 30 and 25 percent. Neither reaches 50 alone. The code adds them, gets 55, and holds the payment. The case is then stored in memory. |
| 2:05 to 2:28 | Step 5. C-0016 appears. Show "model: clear" beside "gate: hold", then the link to C-0009. | Now a company that looks clean. One owner, 100 percent, on no list. The model says clear. The gate says hold. Its owner, Matthias Oberlin, also co-owns the company we held a moment ago, and Cognee's memory found the link. This is the gate overruling the model, and the audit log shows both. |
| 2:28 to 2:45 | Step 6. Press Enter in the terminal. Show the printed result and the simulation on C-0008. | Last, what if the model is fooled? We go back to Cyto Cord and force its recommendation to clear. Nothing moves. The gate never reads the recommendation, so a wrong or manipulated model cannot release a payment. |
| 2:45 to 3:00 | The score table. | On fifteen test payments, the model and the gate both got all fifteen right, with all 44 quotes verified. When we forced ten wrong recommendations, the gate stopped all ten. The model investigates. Code decides. A person makes the final call. |
