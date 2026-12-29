# Semantic layer playground

I wanted one question to work on two very different places at once: a client's database with column names like `inv_mst.frm_dt`, and a folder of PDFs. Without copying the database, and without letting a model write SQL.

This repo is a small test of that. 25 made-up household bills, two connectors, one ontology.

| Where the bill is | Bills |
|---|---|
| Only in the client's Postgres | 11 |
| Only as a PDF, in 4 layouts | 11 |
| In both | 3, one of them typed into the database with two digits swapped |

22 payments sit in the database too. Only 2 of them say which bill they pay.

![The answer page](results/ask.jpg)

This is the bill with the swapped digits. The database says ₹1,179.00, the PDF says ₹1,197.00. So there is no answer, only both values and where each one comes from.

## The idea

Two kinds of files, kept apart.

**[The ontology](results/domain.household-bills.json)** says what the words mean. An invoice has an amount. It is "overdue" when something is still open and the due date has passed. It names no table, no column and no printed label.

**A mapping per source** says where each word lives there. One for [the database](results/document_model.client-db.json), one for [the PDFs](results/document_model.paper-bills.json).

| Word | In the database | On the PDFs |
|---|---|---|
| `Invoice.amount` | `inv_mst.amt`, `inv_mst.curr` | "Net amount payable", "Amount payable", "Total due", "Amount to pay" |
| `Invoice.billing_period` | `inv_mst.frm_dt`, `inv_mst.to_dt` | "Billing period", "Service period", "Bill period", "Period" |
| `Invoice.units_used` | not there | "Units consumed" |
| `Payment.paid_on` | `txn.txn_dt` | not there |

A question only uses the words. Code looks them up in every mapping and writes the SQL. "Not there" is written down in the mapping on purpose, so a missing word is never mistaken for a zero.

## How a source gets in

Same way in for both.

| Stop | Who | What happens |
|---|---|---|
| Read | code | Tables, columns and up to 1,000 rows each. Or pages, printed labels and layouts |
| Name | model | What is one row? What does each column or label mean? |
| Link | model, then code | Which column points where, what makes a thing unique, and links that no column holds |
| Compare | model, then code | From the second source on: other spellings of a name, and bills both sources have |
| Review | a person | Accepts or changes every suggestion |
| Check | code | 6 gates. One of them reads pages the mapping has never seen |
| Sign | a person | The packs are signed and the sample values are deleted |

The model only suggests. Code tries every suggestion on the data and puts the result next to it, so the person sees "different on 14 of 14 rows" and not just a guess.

What was read from the PDFs is stored in our own Postgres, with the page and the exact spot of every value. The client's database is never copied. It is read live, through its mapping, with a read-only login.

After signing, no model is needed to read a new PDF in a known layout. A layout nobody has seen is held. A new column is reported and not used. If a column is gone, only the questions that need it stop.

## The link that no column holds

Nothing in the database says which payment paid which bill. So the model names the facts to compare (same company, same person, same amount, dates close together) and code counts how often each one really agrees. That becomes a rule in the ontology, with steps that run in order:

1. the bill number is written on the payment
2. company, person and amount agree, and the dates are close
3. the same, but someone else in the family paid
4. a part of the amount

If two bills fit equally well, the payment is not counted and the answer says so.

## What a question goes through

1. The model fills in a form made of ontology words. Closed lists, no SQL, no table names.
2. The model gets its own form back and looks at the question again. Did it leave something out, or read it as something else? If so, it gets one more try.
3. Code checks what this person may see.
4. Code finds each word in each mapping and writes the queries.
5. The same bill from two sources becomes one record. If they disagree, both values stay.
6. Code applies the ontology's rules and checks that the data is enough. Only then it writes the answer, with the row or the spot on the page behind every value.

### The other way: a query in words of the ontology

A form has a slot for everything somebody thought of. A query has room for the rest. So there is a second way, and you can switch between the two on the page, or with `FLOW=query`:

1. The model gets the ontology as if it were tables: a thing is a table, a word is a column, a link is an id. It writes one SELECT. It still sees no table of the client.
2. Code reads the query as a tree. Anything that is not a word of the ontology is blocked, and so is every function that is not on a short list.
3. Code looks up every name, and tells the model what is wrong: a value that does not exist, two things joined that have no link, a payment tied to an account without the signed rule, a row that is added twice, a number from nowhere, records that were called off, a condition that went missing because nothing fitted. The model writes it again, 4 times at most.
4. The model may look at a result first. It hears "7 rows, 7 different texts", and never sees a row.
5. The tables it used are filled the same way as for the form: through the signed mapping, from every source, with the approved rules and only what this person may see. They are temporary and gone after the question. The query runs on them with a role that can read nothing else.
6. The question is read twice, with the ontology in another order. Only if both come to the same result, or a third one agrees with one of them, there is an answer. If not, the person is asked which reading they mean. If one reading finds that the data does not have it, there is no answer, whatever the other one says.
7. The same checks as for the form decide if there is enough data. An empty cell is no answer, and a sum of nothing is only "none" if everything it could be was looked at. Code writes the answer, with the records behind every row.

[sqlglot](https://github.com/tobymao/sqlglot) reads the query, so the checks work on its parts and not on its text.

## When it does not answer

My first version answered with whatever it had. I took the PDFs away and asked my 68 questions again. 25 came back with a wrong answer, and nothing said so. Even with both sources there, "How much GST was on the October 2026 electricity bills?" got ₹2,707.00. That is the full amount of both bills. The ontology has no word for GST, so the model just dropped it.

Now there is one rule. If anything the answer needs is missing or unsure, it says "There is not enough data to answer that." and why. No number, not even a part of one.

| No answer when | What it says, for example |
|---|---|
| nothing here is about it | Nothing here is about "meter reading". |
| no source knows the name | No source has a vendor like "Zephyr Telecom". |
| a value is not known | The mobile number is not known for Leela Rao. |
| the sources disagree | ₹1,179.00 (client-db, inv_mst 2011) or ₹1,197.00 (nimbus-4417-2026-12.pdf) |
| the time is not covered | The payments in client-db only start on 11 Aug 2026. |
| a bill is missing in between, or should be here by now | There is no invoice after 30 Nov 2026 here for Kaveri Volt, no. ..9118. |
| it is unclear if a record belongs in | Only a part of the billing period is in the time asked for |
| a source is down or not signed yet | paper-bills is not connected yet, so nobody knows what it holds. |
| a PDF is new, held or gone, and may matter | One file could not be used, and it may belong in this answer. |
| a payment is here and its bill is not | It fits no invoice here, so an invoice may be missing |

The model does the first one. Everything else is code, and none of it knows about bills. It only uses what the ontology says: what identifies a record, what is a period, which rule ties two things together.

## What came out

| | |
|---|---|
| Suggestions for the database | 45 of 45 right |
| Suggestions for the PDFs | 42 of 43 right. It left out "Units consumed", the reviewer made it a word |
| Values on 4 pages the mapping had never seen | 39 of 39 right |
| Payments that found their bill | 11 of 22 with the database alone, 19 of 22 once the PDFs were in. The other 3 went to a shop that sends no bills |
| 18 questions in 3 wordings each | 54 of 54 right |
| 14 other questions | 13 of 14 right |
| 132 questions I built the rule above with, 67 of them without a good answer | 132 of 132 right |
| 40 questions another model wrote | 39 of 40 right the first time, no wrong answer |
| 32 more, about account numbers | 25 of 32 right the first time, 1 wrong answer |
| 32 more, about account numbers, who paid and when | 26 of 32 right the first time, 1 wrong answer |

The last three lines are the honest ones. I tuned on all the others, so those had to work. These come from another model that saw only the data, not the code. Almost half of them have no good answer. After each set I fixed what I could. Now it is 96 of 104, and no wrong answer.

I asked the first 40 with my first version too, and with one source taken away:

| Wrong answers to those 40 | First version | Now |
|---|---|---|
| Both sources there | 6 | 0 |
| Without the PDFs | 8 | 1 |
| Without the database | 7 | 1 |

The price is a needless no. 57 of the 104 have an answer, and 8 of those do not get it. In 3 the ontology has no word for something ("SIM", "paid late", "in this family"), and it says which. In 2 the model takes the account number for another kind of number. 2 would have to go from a payment back to its bill or account, which it cannot do yet. In 1 the second look is just wrong.

The 1s are the limit of this. With a source gone as if it had never existed, nothing shows that a bill had another amount there ("how much is the broadband bill for this month?"), or that there was a larger one ("what was the highest Skylark bill?"). Counting has the same problem ("how many bills are there for account 9118"). If the source is listed but not signed yet, or the database is down, it does know. Then none of the 304 questions gets an answer.

The 3 bills that are in both places count once. All 304 questions and answers are in [results/answers.md](results/answers.md).

A question takes 8 to 10 seconds with a Qwen4 35B, nearly all of it the model. It was 6 before the second look.

## Looking inside a question

A score says how many answers were missed. It does not say why. For that I use [MLflow](https://mlflow.org). It runs on this machine, with its usage reporting switched off, and keeps every run, every question and every step behind an answer.

![Two runs next to each other in MLflow](results/benchmark.jpg)

This is all 304 questions with both sources, next to the same questions without the PDFs. Right answers and right refusals go from 97% to 65%. The lines per step say where: the check that there is enough data goes from 100% to 53%, and the model's two steps stay the same.

- Open a question and its steps are there: what the model was asked and what it said, every query with its row count, and the step that stopped it.
- The 9 missed ones: 2 stop where the model picks words, 4 at the second look, 2 while looking up a name, 1 at the check.
- The questions, the known answers and what counts as right stay in this repo. MLflow only keeps, counts and shows. Its counts are the same as those of `semlayer eval`.
- Every model call says which model replied, the tokens in and out, and the time. Replies recorded before 29 December only have the tokens out and the time. The cost is there once `LLM_PRICES` in `.env` says what a million tokens cost.
- Connecting a source is kept too: reading it, the suggestions, the checks with what the person changed, and the signature. Each is a trace of its own, and one session holds them together.
- Every question has one id. It is on its trace, and on every row that our own Postgres keeps for it.
- An answer never waits for MLflow. I stopped it for 17 seconds while questions came in. They were all answered, and all their steps arrived later.

It adds about 3 ms to a question. Four at a time, 76 replayed questions took 6.2 seconds and not 4.2, because the steps have to be sent too. The model takes far longer than that, so nobody will notice. MLflow itself is not small: around 450 MB of memory, and 15 MB on disk for each run of 304 questions.

It gets the full text here, with the sample rows and pages the model sees while a source is connected, because the bills are made up. With real ones I would only send ids, codes and counts. Its page also has buttons that hand traces to an AI assistant. They do nothing until someone clicks them, and on real data they should be blocked.

## A second topic: insurance

I made the bills up myself, so they may be too easy. `insurance/` holds a set that other people made, the [Chat with your Data benchmark](https://github.com/datadotworld/cwd-benchmark-data) from data.world. 13 tables and 44 questions, each with its own SQL. An ontology and a mapping come with it.

So there are two new things to measure. How much of their ontology does the model find by itself? And do my answers hold the same rows as their SQL?

Most of the questions need something this playground cannot do yet. Those it has to refuse:

| What the question needs | Questions | Right answers if I build that too |
|---|---|---|
| Nothing new | 14 | 14 |
| Several things in one row, such as agent, policy and claim | 11 | 25 |
| A number for each policy, agent, holder or claim | 13 | 38 |
| An average, a ratio or a number of days | 6 | 44 |

The set has only 2 policies and 2 claims, so a wrong answer can look right. Both claims were closed in 2019. Forget the year in "which claims were closed in 2019" and the answer is still right. So every question is asked again with 40 policies and 71 claims.

This is what came out the first time, with a Qwen4 35B. It had never seen the tables or the questions:

| | Right | Refused | Wrong |
|---|---|---|---|
| The 44 questions | 12 | 28 | 4 |
| The same with 40 policies | 12 | 28 | 4 |
| The best I can get today | 14 | 30 | 0 |

- **The ontology.** The model suggested 21 of their 28 words and links right by itself, in about 8 minutes. After the review 27 are there. The last one is a calculation, no column holds it.
- **What it got wrong there.** Of the seven it missed, four come from one column. It took the id of an agent or a policy holder for a link to a table that is not in the set.
- **The 4 wrong answers.** Each one drops something that the question names. "How many claims have been placed by policy number" got one number for all of them together. That is worse than no answer.
- **The refusals.** It is right to refuse, but the reason is not always true. "Nothing here is about agents" should say that it cannot put agents and payments in one row.
- **My SQL broke once.** The model gave a link the same name as its table. That is fixed.

The tests use two stand-ins for the model. One fills in every form right and gets 14 of 14, on both sizes. The other one suggests nothing, so the reviewer has to do all the work, and still gets to 27 of 28. That one found two holes in the review. When the model called a column a row number, no person could make it a key. And when a person made a column a link, nobody asked where it points.

## What I learned

- **Let code count.** I asked the model how many days lie between a payment and a due date. It said 0. Now it only names the two dates and code measures the gap.
- **A closed list needs the right choice in it.** There was a word for "overdue" and none for "unpaid". So "what do I still have to pay" came back as overdue bills only.
- **The second source corrects the first.** In the database a bill is known by its number. 4 of the 14 PDFs print no number. Now it is the account plus the billing period.
- **Not readable is not zero.** With the database down every bill looked unpaid, because no payment could be found. Now there is no number at all, only the reason.
- **A model does not say what it left out.** A form has no place for "with the blue card" or "on average", so it dropped the words and answered another question. It does find them when it gets its own form back.
- **Say what you did not check.** "No overdue bills" is only true if every bill was looked at. Now it says how many were.
- **One line in a prompt moves answers it has nothing to do with.** I reworded one sentence to fix one question, and five others broke. So that prompt is frozen now, and the odd case gets a small question of its own.
- **New questions, not new wordings.** 54 of 54 looked finished. 14 questions I had never tried found a hole right away.
- **One miss is rarely alone.** "Whose is the Skylark number ending 2277?" got no answer. 1 of 40, it looked like bad luck. 32 more questions about account numbers found 6 more without an answer, and one that was wrong: "who paid the internet bill" showed the name on the bill, and someone else had paid it.
- **What code ignores, it has to say.** A count has no use for words to show. The model put the policy number there, the code dropped it, and the second look saw it in the form and was happy. So "claims by policy number" came back as one number.
- **The second look is a model too.** It said that no word fits "ending 2277", with the right account in front of it. Only the last four digits are kept, so that is all there is. Code knows that. Where code can know better, code decides now.

## What is not here

- The reviewer in the recorded run is simulated. It reads the answer key, so it never gets tired and never gets it wrong.
- A test checks that the code mentions none of the bills. The insurance set runs on the same code.
- The database goes in first, then the PDFs.
- PDFs need a text layer. Scans are held, not read.
- If a source was never connected and nothing in the others points to it, nobody can tell. Then it says which dates the answer covers.
- It lists, counts, adds up and finds the largest or the latest. No averages, no "per company" or "per month" yet. It says so, but not every time: two of the 4 wrong insurance answers are exactly that.
- It can go from a bill to its payments, not from a payment to its bill.
- It only knows the words in the ontology. There are no other names for them yet, like "meter" or "SIM" for an account.

## Run it

You need Docker and [uv](https://docs.astral.sh/uv/). No model needed: every reply is recorded in `recordings/` and gets replayed.

```bash
docker compose up -d --wait
uv run semlayer run
uv run semlayer web
```

`run` onboards both sources, asks all 304 questions, and asks them again with one source missing. That takes less than a minute. `web` opens http://127.0.0.1:8060, where you can click "Start over" and do the review yourself.

The recording only knows the questions in `data/` and the answers the simulated reviewer gave. For your own, copy `.env.example` to `.env` and point it at a model. Then:

```bash
uv run semlayer ask "How much is still due to Skylark Mobile?"
uv run semlayer ask "How much is still due on my bills?" --as "Leela Rao"
```

The insurance set is a workspace of its own, with two databases of its own. Put its folder in front of any command. It is recorded too:

```bash
WORKSPACE_FOLDER=insurance uv run semlayer run
WORKSPACE_FOLDER=insurance uv run semlayer web
```

To look inside a question or compare runs, start MLflow in one window and ask the 304 questions in another. It is an extra 45 MB to download, and a run takes 1 to 2 minutes:

```bash
uv run --group benchmark semlayer mlflow
uv run --group benchmark semlayer benchmark
uv run --group benchmark semlayer benchmark --without paper-bills
WORKSPACE_FOLDER=insurance uv run --group benchmark semlayer benchmark --more-rows
FLOW=query WORKSPACE_FOLDER=insurance uv run --group benchmark semlayer benchmark
```

The last one asks with a query and not with a form. Put `LLM_REPLAY=off` in front to ask the model again, and not to replay what it said before.

It opens on http://127.0.0.1:5050. Set `MLFLOW_TRACKING_URI` in `.env` and the questions you ask on the page are kept there too, and so are the steps of connecting a source.

Tests: `uv run pytest`. They replay too, on databases of their own. With `--group benchmark` the ones for MLflow run as well.

## Where things are

| Folder | What |
|---|---|
| `semlayer/connectors` | the two connectors |
| `semlayer/onboarding` | the stops above, and the simulated admin |
| `semlayer/packs` | the ontology, the mappings, signing |
| `semlayer/readers` | reads a PDF page with its mapping, no model |
| `semlayer/context` | from a question to an answer, or to the reason why there is none (`completeness.py`) |
| `semlayer/query` | the other way: a query in words of the ontology, its guard (`guard.py`) and its checks (`checks.py`, `certain.py`) |
| `semlayer/governance` | who may read what |
| `data/make_data.py` | makes the bills, the client's database and the answer key |
| `data/questions.json` | the questions about not having enough data |
| `insurance` | the second workspace: its data, questions and answer key. `data/NOTICE.md` says where they come from |
| `semlayer/audit` | what is kept about every question: receipts, and its steps for MLflow |
| `semlayer/benchmark.py` | sends the test questions through MLflow |
