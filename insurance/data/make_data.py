"""Turns a public insurance benchmark into the files this playground reads.

  client.sql      the client's database: their 13 tables and 54 rows
  more.sql        made-up rows on top of those. With two policies and two claims a wrong answer can look right
  questions.json  their 44 questions, each with their own query
  truth.json      what every column means, from their mapping. Only the simulated admin and the score read it

NOTICE.md says where the set comes from and what I changed. To make the files again:

  git clone https://github.com/datadotworld/cwd-benchmark-data somewhere
  git -C somewhere checkout 0b75eb6
  uv run python insurance/data/make_data.py somewhere
"""

import csv
import json
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ---------- what every column means ----------

TABLES = {
    "claim": "claim",
    "claim_amount": "claim amount",
    "loss_payment": "loss payment",
    "loss_reserve": "loss reserve",
    "expense_payment": "expense payment",
    "expense_reserve": "expense reserve",
    "claim_coverage": "claim coverage",
    "policy_coverage_detail": "coverage",
    "policy": "policy",
    "policy_amount": "policy amount",
    "agreement_party_role": "party role",
    "premium": "premium",
    "catastrophe": "catastrophe",
}
KINDS_OF_CLAIM_AMOUNT = ("loss_payment", "loss_reserve", "expense_payment", "expense_reserve")
LINKS = {
    "claim.catastrophe_identifier": "catastrophe.catastrophe_identifier",
    "claim_amount.claim_identifier": "claim.claim_identifier",
    **{f"{t}.claim_amount_identifier": "claim_amount.claim_amount_identifier" for t in KINDS_OF_CLAIM_AMOUNT},
    "claim_coverage.claim_identifier": "claim.claim_identifier",
    "claim_coverage.policy_coverage_detail_identifier": "policy_coverage_detail.policy_coverage_detail_identifier",
    "policy_coverage_detail.policy_identifier": "policy.policy_identifier",
    "policy_amount.policy_identifier": "policy.policy_identifier",
    "policy_amount.policy_coverage_detail_identifier": "policy_coverage_detail.policy_coverage_detail_identifier",
    "agreement_party_role.agreement_identifier": "policy.policy_identifier",
    "premium.policy_amount_identifier": "policy_amount.policy_amount_identifier",
}
# Amounts and coverages have no number or name of their own. Only the row number tells two equal ones apart.
COLUMNS = dict.fromkeys(LINKS, "link") | {
    "claim.claim_identifier": "row",
    "claim.company_claim_number": "claim.number",
    "claim.claim_open_date": "claim.open date",
    "claim.claim_close_date": "claim.close date",
    "claim_amount.claim_amount_identifier": "claim amount.row number",
    "claim_amount.claim_amount": "claim amount.amount",
    "policy_coverage_detail.policy_coverage_detail_identifier": "coverage.row number",
    "policy_coverage_detail.effective_date": "coverage.term.start",
    "policy_coverage_detail.expiration_date": "coverage.term.end",
    "policy.policy_identifier": "row",
    "policy.policy_number": "policy.number",
    "policy.effective_date": "policy.term.start",
    "policy.expiration_date": "policy.term.end",
    "policy_amount.policy_amount_identifier": "policy amount.row number",
    "policy_amount.policy_amount": "policy amount.amount",
    "policy_amount.amount_type_code": "policy amount.premium period",
    "agreement_party_role.party_identifier": "party role.party id",
    "agreement_party_role.party_role_code": "party role.role",
    "catastrophe.catastrophe_identifier": "row",
    "catastrophe.catastrophe_name": "catastrophe.name",
}
TYPES = {
    "claim.number": ["string"],
    "claim.open date": ["date"],
    "claim.close date": ["date"],
    "claim amount.row number": ["string"],
    "claim amount.amount": ["money"],
    "coverage.row number": ["string"],
    "coverage.term": ["period", "date"],  # one period, or two dates with a word each
    "policy.number": ["string"],
    "policy.term": ["period", "date"],
    "policy amount.row number": ["string"],
    "policy amount.amount": ["money"],
    "policy amount.premium period": ["string", "enum"],
    "party role.party id": ["string"],
    "party role.role": ["enum"],
    "catastrophe.name": ["string", "enum"],
}
UNIQUE = {
    "claim": [["claim.number"]],
    "claim amount": [["claim amount.row number"]],
    **{TABLES[t]: [["claim amount"]] for t in KINDS_OF_CLAIM_AMOUNT},
    "claim coverage": [["claim", "coverage"]],
    "coverage": [["coverage.row number"]],
    "policy": [["policy.number"]],
    "policy amount": [["policy amount.row number"]],
    "party role": [["policy", "party role.party id", "party role.role"]],
    "premium": [["policy amount"]],
    "catastrophe": [["catastrophe.name"]],
}
ROLES = {"AG": ["agent"], "PH": ["policy holder", "policyholder", "holder"]}

# Their ontology: 18 facts and 10 links, each with the columns that their mapping reads it from.
AMOUNT, PREMIUM = "claim_amount.claim_amount", ["policy_amount.policy_amount", "premium.policy_amount_identifier"]
WHO = ["agreement_party_role.party_identifier", "agreement_party_role.party_role_code"]
THEIRS = {
    "claimNumber": ["claim.company_claim_number"],
    "claimOpenDate": ["claim.claim_open_date"],
    "claimCloseDate": ["claim.claim_close_date"],
    "catastropheName": ["catastrophe.catastrophe_name"],
    "policyNumber": ["policy.policy_number"],
    "policyEffectiveDate": ["policy.effective_date"],
    "policyExpirationDate": ["policy.expiration_date"],
    "policyCoverageEffectiveDate": ["policy_coverage_detail.effective_date"],
    "policyCoverageExpirationDate": ["policy_coverage_detail.expiration_date"],
    "agentId": WHO,
    "policyHolderId": WHO,
    "lossPaymentAmount": [AMOUNT, "loss_payment.claim_amount_identifier"],
    "lossReserveAmount": [AMOUNT, "loss_reserve.claim_amount_identifier"],
    "expensePaymentAmount": [AMOUNT, "expense_payment.claim_amount_identifier"],
    "expenseReserveAmount": [AMOUNT, "expense_reserve.claim_amount_identifier"],
    "premiumAmount": PREMIUM,
    "premiumPeriod": ["policy_amount.amount_type_code", "premium.policy_amount_identifier"],
    "premiumAmountMonthly": [],  # a twelfth of the yearly amount. No column holds it
    "against": ["claim_coverage.claim_identifier", "claim_coverage.policy_coverage_detail_identifier"],
    "hasCatastrophe": ["claim.catastrophe_identifier"],
    "hasLossPayment": ["claim_amount.claim_identifier", "loss_payment.claim_amount_identifier"],
    "hasLossReserve": ["claim_amount.claim_identifier", "loss_reserve.claim_amount_identifier"],
    "hasExpensePayment": ["claim_amount.claim_identifier", "expense_payment.claim_amount_identifier"],
    "hasExpenseReserve": ["claim_amount.claim_identifier", "expense_reserve.claim_amount_identifier"],
    "hasPolicy": ["policy_coverage_detail.policy_identifier"],
    "hasPremiumAmount": ["policy_amount.policy_coverage_detail_identifier", "premium.policy_amount_identifier"],
    "hasPolicyHolder": ["agreement_party_role.agreement_identifier", *WHO],
    "soldByAgent": ["agreement_party_role.agreement_identifier", *WHO],
}

# ---------- their questions ----------

ON_THE_PAGE = {
    "Return all the claims by claim number that were closed in 2019": "",
    "Return all the policies and the agents that sold them": "",
    "What is the premium amount of all policies by policy number?": "",
    "Return agents and the policy they have sold that have had a claim and the corresponding catastrophe": "needs several things in one row",
    "How many policies have agents sold": "needs a number for each agent",
    "What is the average time to settle": "needs an average",
}


def group(sql):
    """What it takes to answer a question, going by its query. "fits" is what the playground can do today."""
    sql, start = sql.lower(), {}
    if re.search(r"avg\(|/|date_diff", sql):
        return "worked out"  # an average, a ratio or a number of days
    if "group by" in sql or "+" in sql:
        return "per thing"  # a number for each policy, agent, holder or claim
    for link, to in LINKS.items():
        start.setdefault(link.split(".")[0], set()).add(to.split(".")[0])
    reaches = lambda t: {t}.union(*map(reaches, start.get(t, ())))  # noqa: E731
    used = re.findall(r"(?:from|join)\s+(\w+)", sql)
    once = len(used) == len(set(used))
    return "fits" if once and any(set(used) <= reaches(t) for t in TABLES) else "in one row"


def questions(text):
    """Their questions with their own queries, from the file that describes the benchmark."""
    said = r'"((?:[^"\\]|\\.)*)"'
    plain = lambda s: json.loads('"' + s.replace("\\'", "'") + '"')  # noqa: E731
    parts = dict(re.findall(r"(?ms)^(dwt:[\w-]+)\s+(.*?)\s\.\s*$", text))
    queries = {k: plain(re.search(rf"QandA:queryText\s+{said}", p)[1]) for k, p in parts.items() if "QandA:SQL" in p}
    out = {"fits": [], "in one row": [], "per thing": [], "worked out": []}
    for part in parts.values():
        if "QandA:Inquiry" not in part:
            continue
        ask = " ".join(plain(re.search(rf"QandA:prompt\s+{said}", part)[1]).split())
        sql = next(queries[k] for k in re.findall(r"dwt:query-[\w-]+", part) if k in queries)
        shown = [{"main": True, "about": why} for begins, why in ON_THE_PAGE.items() if ask.startswith(begins)]
        out[group(sql)].append({"ask": ask, "sql": for_postgres(sql), **(shown[0] if shown else {})})
    assert [len(some) for some in out.values()] == [14, 11, 13, 6]
    return {name: sorted(some, key=lambda q: q["ask"]) for name, some in out.items()}


def for_postgres(sql):
    """Two of their queries are written for another database. This says the same."""
    sql = re.sub(r"(?m)^\s*#.*$", "", sql)
    return " ".join(re.sub(r'DATE_DIFF\((\w+), (\w+), "day"\)', r"(\2::date - \1::date)", sql).split())


# ---------- the client's database ----------


def definitions(text):
    """Their tables as {name: (columns, key, links)}, in the words of Postgres."""
    out = {}
    for name, body in re.findall(
        r"CREATE TABLE (\w+)\s*\n\(\s*\n(.*?)\n\)", text.lower().replace("create table", "CREATE TABLE"), re.S
    ):
        lines = [" ".join(line.split()).rstrip(", ") for line in re.split(r",\s*\n", body)]
        key = next(line for line in lines if line.startswith("primary key"))
        columns = [line.split(" ")[:2] for line in lines if not line.startswith(("primary key", "foreign key"))]
        out[name] = (
            {c: kind.replace("datetime", "timestamp") for c, kind in columns},
            re.findall(r"\w+", key.replace(" asc", "").split("(")[1]),
            [line for line in lines if line.startswith("foreign key")],
        )
    return out


def client(root, tables):
    rows = {name: read(root / "data", name) for name in tables}
    lines = [
        "-- The client's database: the insurance set of data.world, see NOTICE.md. Made by make_data.py.",
        f"drop table if exists {', '.join(tables)} cascade;",
    ]
    for name, (columns, key, _) in tables.items():
        key = [c for c in key if all(r[c] for r in rows[name])]  # a part that is empty in their rows cannot be in a key
        listed = [f"  {c} {kind}" for c, kind in columns.items()] + [f"  primary key ({', '.join(key)})"]
        lines += ["", f"create table {name} (", ",\n".join(listed) + ");", insert(name, columns, rows[name])]
    lines += ["", "-- The links they declare. Links to tables that are not in the set are left out."]
    for name, (_, _, links) in tables.items():
        for link in links:
            to = re.search(r"references (\w+)", link)[1]
            if to in tables and to != name:
                lines.append(f"alter table {name} add {link};")
    lines += [
        "",
        "grant usage on schema public to client_reader;",
        "grant select on all tables in schema public to client_reader;",
    ]
    return "\n".join(lines) + "\n"


def read(folder, name):
    path = next(p for p in folder.glob("*.csv") if p.stem.lower() == name)
    with path.open(newline="") as file:
        return [{c.lower(): v or None for c, v in r.items()} for r in csv.DictReader(file)]


def insert(table, columns, rows):
    """Only the columns that hold something."""
    used = [c for c in columns if any(r.get(c) is not None for r in rows)]
    lines = [f"  ({', '.join(quoted(r.get(c)) for c in used)})" for r in rows]
    return f"insert into {table} ({', '.join(used)}) values\n" + ",\n".join(lines) + ";"


def quoted(value):
    return "null" if value is None else "'" + str(value).replace("'", "''") + "'"


# ---------- more of the same, made up ----------

AGENTS, HOLDERS = [2, 4, 5, 6], [1, 4, *range(7, 20)]  # party 4 sells policies and holds some
LAST = date(2020, 6, 30)


def more():
    """38 more policies. Every claim has one amount of each kind, a coverage and a catastrophe, and every coverage has one
    premium. Their queries only hold for data like that."""
    rnd, out = random.Random(7), {name: [] for name in TABLES if name != "catastrophe"}
    add = lambda table, **row: out[table].append(row)  # noqa: E731
    coverage, amount, claim, claim_amount = 7, 13, 3, 9
    for policy in range(3, 41):
        first, years = rnd.randint(2015, 2019), rnd.randint(1, 4)
        ends = date(first + years - 1, 12, 31)
        add(
            "policy",
            policy_identifier=policy,
            policy_number=31003000335 + policy,
            effective_date=date(first, 1, 1),
            expiration_date=ends,
        )
        for party, role in ((rnd.choice(HOLDERS), "PH"), (rnd.choice(AGENTS), "AG")):
            add("agreement_party_role", agreement_identifier=policy, party_identifier=party, party_role_code=role)
        for year in range(first, first + years):
            start = date(year, 1, 1)
            add(
                "policy_coverage_detail",
                effective_date=start,
                policy_coverage_detail_identifier=coverage,
                policy_identifier=policy,
                expiration_date=date(year, 12, 31),
            )
            same = {"policy_identifier": policy, "effective_date": start, "policy_coverage_detail_identifier": coverage}
            limit, premium = rnd.randint(3, 20) * 100_000, rnd.randint(10, 30) * 500  # two years often cost the same
            add("policy_amount", policy_amount_identifier=amount, **same, amount_type_code=None, policy_amount=limit)
            add("policy_amount", policy_amount_identifier=amount + 1, **same, amount_type_code="Year", policy_amount=premium)
            add("premium", policy_amount_identifier=amount + 1)
            amount += 2
            for _ in range(rnd.choice([0, 0, 1, 1, 2]) if start < LAST else 0):
                opened = min(start + timedelta(days=rnd.randint(0, 340)), LAST - timedelta(days=130))
                closed = opened + timedelta(days=rnd.randint(5, 120))
                number, why = 12312700 + claim, rnd.randint(1, 4)
                add(
                    "claim",
                    claim_identifier=claim,
                    catastrophe_identifier=why,
                    company_claim_number=number,
                    claim_open_date=opened,
                    claim_close_date=closed,
                )
                add("claim_coverage", claim_identifier=claim, effective_date=start, policy_coverage_detail_identifier=coverage)
                for kind in KINDS_OF_CLAIM_AMOUNT:
                    row = {"claim_amount_identifier": claim_amount}
                    add("claim_amount", **row, claim_identifier=claim, claim_amount=rnd.randint(2, 20) * 100)
                    add(kind, **row)
                    claim_amount += 1
                claim += 1
            coverage += 1
    check(out)
    order = ["policy", "agreement_party_role", "policy_coverage_detail", "policy_amount", "premium", "claim", "claim_coverage"]
    lines = ["-- Made-up rows on top of client.sql, in the same shape. Nothing here is from the set. Made by make_data.py."]
    lines += [insert(name, list(out[name][0]), out[name]) for name in (*order, "claim_amount", *KINDS_OF_CLAIM_AMOUNT)]
    return "\n".join(lines) + "\n"


def check(rows):
    """What has to be in there, or a wrong answer could still look right."""
    claims, premiums = (
        rows["claim"],
        [(r["policy_identifier"], r["policy_amount"]) for r in rows["policy_amount"] if r["amount_type_code"]],
    )
    amounts = [(r["claim_identifier"], r["claim_amount"]) for r in rows["claim_amount"]]
    years = {(c["claim_open_date"].year, c["claim_close_date"].year) for c in claims}
    roles = {
        r["party_role_code"]: {
            x["party_identifier"] for x in rows["agreement_party_role"] if x["party_role_code"] == r["party_role_code"]
        }
        for r in rows["agreement_party_role"]
    }
    assert {(2018, 2019), (2019, 2020), (2019, 2019)} <= years  # opened in one year, closed in the next
    assert len(set(premiums)) < len(premiums) and len(set(amounts)) < len(amounts)  # equal amounts that are two things
    assert roles["AG"] & roles["PH"]  # someone is both


# ---------- write it all ----------


def truth(tables, root):
    """The answer key, checked against their files, so a slip of mine cannot turn into a wrong score."""
    every = {f"{t}.{c}" for t, (columns, _, _) in tables.items() for c in columns}
    assert set(COLUMNS) <= every and {t for link in LINKS.items() for t in link} <= every
    ontology, mapping = (
        (root / p).read_text().lower() for p in ("ontology/insurance.ttl", "data/data.world_P&C_Insurance_Ontology_V1.r2rml")
    )
    defined = set(re.findall(r"(?m)^in:(\w+) rdf:type owl:(?:object|datatype)property", ontology))
    assert defined == {word.lower() for word in THEIRS}
    entries = [e for e in re.split(r"\brr:triplesmap\b", mapping) if "rr:predicate" in e]
    for word, columns in THEIRS.items():
        entry = " ".join(e for e in entries if f"/insurance/{word.lower()}>" in e)
        assert entry and all(c.split(".")[1] in entry for c in columns), word
    return {
        "today": "2020-06-30",
        "questions": [],
        "new_questions": [],
        "tables": TABLES,
        "columns": {c: COLUMNS.get(c, "skip") for c in sorted(every)},
        "types": TYPES,
        "links": LINKS,
        "codes": {"agreement_party_role.party_role_code": ROLES},
        "unique": UNIQUE,
        "access": "everyone sees everything",
        "theirs": THEIRS,
    }


def main(folder):
    root = Path(folder) / "ACME_Insurance"
    tables = definitions((root / "DDL" / "ACME_small.ddl").read_text())
    write = lambda name, text: (HERE / name).write_text(text)  # noqa: E731
    dump = lambda x: json.dumps(x, indent=1, ensure_ascii=False) + "\n"  # noqa: E731
    write("client.sql", client(root, tables))
    write("more.sql", more())
    write("questions.json", dump(questions((root / "investigation" / "acme-benchmark.ttl").read_text())))
    write("truth.json", dump(truth(tables, root)))
    print(f"{len(tables)} tables, 44 questions, {len(THEIRS)} words and links of theirs to compare with")


if __name__ == "__main__":
    main(sys.argv[1])
