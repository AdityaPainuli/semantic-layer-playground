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

This is the bill with the swapped digits. The database says ₹1,179.00, the PDF says ₹1,197.00. So it shows both and adds up neither.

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
2. Code checks what this person may see.
3. Code finds each word in each mapping and writes the queries.
4. The same bill from two sources becomes one record. If they disagree, both values stay.
5. Code applies the ontology's rules and writes the answer, with the row or the spot on the page behind every value.

## What came out

| | |
|---|---|
| Suggestions for the database | 45 of 45 right |
| Suggestions for the PDFs | 42 of 43 right. It left out "Units consumed", the reviewer made it a word |
| Values on 4 pages the mapping had never seen | 39 of 39 right |
| Payments that found their bill | 11 of 22 with the database alone, 19 of 22 once the PDFs were in. The other 3 went to a shop that sends no bills |
| 18 questions in 2 wordings each | 36 of 36 right |
| The same 18 in a new wording, asked once | 18 of 18 right |
| 14 other questions, asked once | 11 of 14 right |

The last line is the honest one. I improved the prompts on this data and on the first 36, so those had to work. None of the 3 misses gave a wrong amount. Two found nothing, because the model wrote the month into the invoice number. I added one check for that (a name has to be written in the question, or the model tries again) and both work now. The third finds the right number, 32.1 SCM of gas, but gives no total because the electricity bills print no gas.

The 3 bills that are in both places count once. All questions and answers are in [results/answers.md](results/answers.md).

A question takes about 6 seconds with a Qwen4 35B, nearly all of it the model.

## What I learned

- **Let code count.** I asked the model how many days lie between a payment and a due date. It said 0. Now it only names the two dates and code measures the gap.
- **A closed list needs the right choice in it.** There was a word for "overdue" and none for "unpaid". So "what do I still have to pay" came back as overdue bills only.
- **The second source corrects the first.** In the database a bill is known by its number. 4 of the 14 PDFs print no number. Now it is the account plus the billing period.
- **Not readable is not zero.** With the database down every bill looked unpaid, because no payment could be found. Now there is no number at all, only the reason.
- **New questions, not new wordings.** 54 of 54 looked finished. 14 questions I had never tried found a hole right away.

## What is not here

- The reviewer in the recorded run is simulated. It reads the answer key, so it never gets tired and never gets it wrong.
- I only tried bills. A test checks that the code mentions none of them. That is not the same as trying another topic.
- The database goes in first, then the PDFs.
- PDFs need a text layer. Scans are held, not read.
- It lists, counts and adds up. No "per company" or "per month" yet.
- It can go from a bill to its payments, not from a payment to its bill.

## Run it

You need Docker and [uv](https://docs.astral.sh/uv/). No model needed: every reply is recorded in `recordings/` and gets replayed.

```bash
docker compose up -d --wait
uv run semlayer run
uv run semlayer web
```

`run` onboards both sources and asks all questions. `web` opens http://127.0.0.1:8060, where you can click "Start over" and do the review yourself.

The recording only knows the questions listed on the page and the answers the simulated reviewer gave. For your own, copy `.env.example` to `.env` and point it at a model. Then:

```bash
uv run semlayer ask "How much is still due to Skylark Mobile?"
uv run semlayer ask "How much is still due on my bills?" --as "Leela Rao"
```

Tests: `uv run pytest`. They replay too, on databases of their own.

## Where things are

| Folder | What |
|---|---|
| `semlayer/connectors` | the two connectors |
| `semlayer/onboarding` | the stops above, and the simulated admin |
| `semlayer/packs` | the ontology, the mappings, signing |
| `semlayer/readers` | reads a PDF page with its mapping, no model |
| `semlayer/context` | from a question to an answer |
| `semlayer/governance` | who may read what |
| `data/make_data.py` | makes the bills, the client's database and the answer key |
