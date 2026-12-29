# Where this comes from

The tables, the rows, the questions and their queries are from the insurance part of data.world's [Chat with your Data benchmark](https://github.com/datadotworld/cwd-benchmark-data), commit `0b75eb6`. License: Apache 2.0, see [LICENSE.txt](LICENSE.txt).

What I changed, all of it in `make_data.py`:

- **client.sql**: only the 13 tables that their questions use, in the words of Postgres. Columns may be empty, because some of their rows are. Links to tables that are not in the set are left out. So is `effective_date` in the key of `agreement_party_role`, which is empty in every row.
- **questions.json**: only the questions and their SQL. Two queries were written for another database and now run in Postgres. The groups are mine.
- **truth.json**: mine, put together from their ontology and their mapping.
- **more.sql**: made up by me. Nothing in it is from the set.
