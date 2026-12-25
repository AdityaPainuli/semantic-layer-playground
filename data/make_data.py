"""Makes the test data from one list of 25 made-up bills.

  documents/   14 PDF bills: 11 that exist only on paper, and 3 that are also in the database
  client.sql   the client's database: 11 bills that exist only there, and the same 3
  truth.json   what is really true. Only the simulated admin and the score read it.

Everyone and everything here is invented. Run: uv run python data/make_data.py
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from fpdf import FPDF

HERE = Path(__file__).resolve().parent
TODAY = date(2026, 12, 24)

PEOPLE = {1: "Anita Rao", 2: "Vikram Rao", 3: "Leela Rao"}
VENDORS = {
    1: ("Kaveri Volt", "E"),
    2: ("Skylark Mobile", "M"),
    3: ("Nimbus Fibernet", "N"),
    4: ("Sahya Water", "W"),
    5: ("Corner Grocer", "O"),
    6: ("Tulsi Gas", "G"),
}
# account: vendor, holder, number, row in the client's table (None: the database has never heard of it)
ACCOUNTS = {
    "KA": (1, 1, "4417229118", 1),
    "KL": (1, 3, "4417230562", 2),
    "SA": (2, 1, "9100881907", 3),
    "NV": (3, 2, "NF204417", 4),
    "WA": (4, 1, "RR0078213", 5),
    "SV": (2, 2, "9100442277", None),
    "GL": (6, 3, "70031882", None),
}


def d(text):
    return date.fromisoformat(text)


# account, first day, last day, due, amount, bill number, where it is stored
BILLS = [
    ("KA", "2026-07-01", "2026-07-31", "2026-08-15", "1642.00", "KV-2607-9118", "db"),
    ("KA", "2026-08-01", "2026-08-31", "2026-09-15", "1718.00", "KV-2608-9118", "db"),
    ("KA", "2026-09-01", "2026-09-30", "2026-10-15", "1595.00", "KV-2609-9118", "db"),
    ("KA", "2026-10-01", "2026-10-31", "2026-11-15", "1759.00", "KV-2610-9118", "both"),
    ("KA", "2026-11-01", "2026-11-30", "2026-12-15", "1888.00", "KV-2611-9118", "doc"),
    ("KL", "2026-09-01", "2026-09-30", "2026-10-15", "912.00", "KV-2609-0562", "db"),
    ("KL", "2026-10-01", "2026-10-31", "2026-11-15", "948.00", "KV-2610-0562", "doc"),
    ("KL", "2026-11-01", "2026-11-30", "2026-12-15", "1460.00", "KV-2611-0562", "doc"),
    ("SA", "2026-08-07", "2026-09-06", "2026-09-26", "589.00", "SM-1907-0926", "db"),
    ("SA", "2026-09-07", "2026-10-06", "2026-10-26", "589.00", "SM-1907-1026", "db"),
    ("SA", "2026-10-07", "2026-11-06", "2026-11-26", "731.60", "SM-1907-1126", "db"),
    ("SA", "2026-11-07", "2026-12-06", "2026-12-26", "589.00", "SM-1907-1226", "both"),
    ("SV", "2026-09-07", "2026-10-06", "2026-10-26", "399.00", None, "doc"),
    ("SV", "2026-10-07", "2026-11-06", "2026-11-26", "399.00", None, "doc"),
    ("SV", "2026-11-07", "2026-12-06", "2026-12-26", "452.50", None, "doc"),
    ("NV", "2026-09-01", "2026-09-30", "2026-09-28", "1179.00", "NF/26/09/4417", "db"),
    ("NV", "2026-10-01", "2026-10-31", "2026-10-28", "1179.00", "NF/26/10/4417", "doc"),
    ("NV", "2026-11-01", "2026-11-30", "2026-11-28", "1179.00", "NF/26/11/4417", "doc"),
    ("NV", "2026-12-01", "2026-12-31", "2026-12-28", "1197.00", "NF/26/12/4417", "both"),
    ("WA", "2026-06-16", "2026-08-15", "2026-09-05", "640.00", "SW-0815-8213", "db"),
    ("WA", "2026-08-16", "2026-10-15", "2026-11-05", "655.00", "SW-1015-8213", "db"),
    ("WA", "2026-10-16", "2026-12-15", "2027-01-05", "668.00", "SW-1215-8213", "db"),
    ("GL", "2026-09-01", "2026-09-30", "2026-10-18", "512.00", "TG-2609-1882", "doc"),
    ("GL", "2026-10-01", "2026-10-31", "2026-11-18", "498.00", "TG-2610-1882", "doc"),
    ("GL", "2026-11-01", "2026-11-30", "2026-12-18", "540.00", "TG-2611-1882", "doc"),
]
# Someone typed this bill into the database with two digits swapped.
TYPED_WRONG = {"NF/26/12/4417": "1179.00"}
UNITS = {"KV-2610-9118": 214, "KV-2611-9118": 231, "KV-2610-0562": 118, "KV-2611-0562": 182}
GAS = {"TG-2609-1882": "10.6", "TG-2610-1882": "10.3", "TG-2611-1882": "11.2"}

# date, amount, vendor, person who paid, how, bill number if they noted it
PAYMENTS = [
    ("2026-08-11", "1642.00", 1, 1, "upi", None),
    ("2026-09-03", "640.00", 4, 1, "upi", None),
    ("2026-09-09", "1718.00", 1, 1, "upi", None),
    ("2026-09-20", "589.00", 2, 1, "card", None),
    ("2026-09-22", "1310.00", 5, 1, "card", None),
    ("2026-09-25", "1179.00", 3, 2, "card", None),
    ("2026-10-10", "912.00", 1, 1, "upi", None),
    ("2026-10-14", "1595.00", 1, 2, "upi", None),
    ("2026-10-15", "512.00", 6, 1, "upi", None),
    ("2026-10-21", "589.00", 2, 1, "card", None),
    ("2026-10-21", "399.00", 2, 2, "card", None),
    ("2026-10-27", "1179.00", 3, 2, "card", None),
    ("2026-10-30", "872.00", 5, 2, "card", None),
    ("2026-11-04", "655.00", 4, 2, "upi", None),
    ("2026-11-12", "1759.00", 1, 1, "upi", "KV-2610-9118"),
    ("2026-11-12", "948.00", 1, 1, "upi", "KV-2610-0562"),
    ("2026-11-17", "498.00", 6, 3, "cash", None),
    ("2026-11-24", "399.00", 2, 2, "card", None),
    ("2026-11-25", "731.60", 2, 1, "card", None),
    ("2026-11-26", "1179.00", 3, 1, "card", None),
    ("2026-12-14", "1000.00", 1, 3, "cash", None),
    ("2026-12-19", "1455.00", 5, 1, "card", None),
]


# ---------- the PDFs, four layouts ----------


class Page(FPDF):
    def __init__(self):
        super().__init__(format="A4")
        self.set_creation_date(datetime(TODAY.year, TODAY.month, TODAY.day, tzinfo=UTC))  # the same file every time
        self.set_margins(18, 18)
        self.add_page()

    def text_at(self, x, y, text, size=11, bold=False):
        self.set_font("Helvetica", "B" if bold else "", size)
        self.text(x, y, text)

    def footer(self):
        self.set_font("Helvetica", "", 8)
        self.text(18, 285, "Sample for testing. The company, the customer and the amounts are invented.")


def rupees(amount, sign="Rs. "):
    return f"{sign}{Decimal(amount):,.2f}"


def split(amount, *shares):
    """Break an amount into printed charges that add up to it."""
    parts = [(Decimal(amount) * Decimal(s)).quantize(Decimal("0.01")) for s in shares]
    return [*parts, Decimal(amount) - sum(parts)]


def kaveri(bill, account):
    _, start, end, due, amount, number, _ = bill
    page, (_, holder, acct, _) = Page(), account
    page.text_at(18, 24, "KAVERI VOLT ELECTRICITY SUPPLY COMPANY LIMITED", 14, True)
    page.text_at(18, 32, "Electricity bill")
    left = [
        f"Consumer name: {'Mr.' if holder == 2 else 'Mrs.'} {PEOPLE[holder]}",
        f"Account ID: {acct[:4]} {acct[4:7]} {acct[7:]}",
        f"Bill number: {number}",
    ]
    right = [
        f"Billing period: {d(start):%d-%m-%Y} to {d(end):%d-%m-%Y}",
        f"Units consumed: {UNITS[number]} kWh",
        f"Due date: {d(due):%d-%m-%Y}",
    ]
    for n, (a, b) in enumerate(zip(left, right, strict=True)):
        page.text_at(18, 46 + 8 * n, a)
        page.text_at(110, 46 + 8 * n, b)
    for n, (name, value) in enumerate(
        zip(["Energy charges", "Fixed charges", "Electricity tax"], split(amount, "0.8", "0.12"), strict=True)
    ):
        page.text_at(18, 82 + 8 * n, name)
        page.text_at(150, 82 + 8 * n, f"{value:,.2f}")
    page.text_at(18, 114, "Previous balance: Rs. 0.00")
    page.text_at(18, 126, f"Net amount payable: {rupees(amount)}", 14, True)
    return page


def skylark(bill, account):
    _, start, end, due, amount, _, _ = bill
    page, (_, holder, acct, _) = Page(), account
    page.text_at(18, 24, "Skylark Mobile Ltd.", 18, True)
    page.text_at(18, 34, "Monthly statement")
    page.text_at(18, 46, f"Bill for: {PEOPLE[holder]}")
    boxes = [
        ("Relationship number", "XXXXXX" + acct[-4:]),
        ("Bill period", f"{d(start):%d %b %Y} - {d(end):%d %b %Y}"),
        ("Due date", f"{d(due):%d %b %Y}"),
        ("Total due", rupees(amount)),
    ]
    for x, (label, value) in zip((18, 62, 122, 158), boxes, strict=True):
        page.text_at(x, 62, label, 10)
        page.text_at(x, 70, value, 11, True)
    for n, (name, value) in enumerate(zip(["Plan charges", "GST"], split(amount, "0.8475"), strict=True)):
        page.text_at(18, 88 + 8 * n, name)
        page.text_at(158, 88 + 8 * n, f"{value:,.2f}")
    return page


def nimbus(bill, account):
    _, start, end, due, amount, number, _ = bill
    page, (_, holder, acct, _) = Page(), account
    page.text_at(18, 24, "Nimbus Fibernet Pvt. Ltd.", 16, True)
    page.text_at(18, 33, "Tax invoice")
    rows = [
        ("Subscriber", f"Mr. {PEOPLE[holder]}"),
        ("Customer ID", f"{acct[:2]}-{acct[2:]}"),
        ("Invoice no.", number),
        ("Service period", f"{d(start):%d/%m/%Y} - {d(end):%d/%m/%Y}"),
        ("Plan", "Fibre 200 Mbps"),
        ("Pay before", f"{d(due):%d/%m/%Y}"),
        ("Amount payable", rupees(amount, "INR ")),
    ]
    for n, (label, value) in enumerate(rows):
        page.text_at(18, 48 + 9 * n, label)
        page.text_at(80, 48 + 9 * n, value, 11, True)
    return page


def tulsi(bill, account):
    _, start, end, due, amount, number, _ = bill
    page, (_, holder, acct, _) = Page(), account
    page.text_at(18, 24, "TULSI GAS", 20, True)
    page.text_at(18, 33, "Piped gas bill")
    lines = [
        f"Name: {PEOPLE[holder].upper()}",
        f"BP number: {acct}",
        f"Bill no: {number}",
        f"Period: {d(start).day} {d(start):%b %Y} to {d(end).day} {d(end):%b %Y}",
        f"Gas used: {GAS[number]} SCM",
        f"Current charges: {Decimal(amount):,.2f}",
        f"Amount to pay: {rupees(amount)}",
        f"Pay by: {d(due).day} {d(due):%b %Y}",
    ]
    for n, line in enumerate(lines):
        page.text_at(18, 48 + 9 * n, line, 11, n == 6)
    return page


LAYOUTS = {1: kaveri, 2: skylark, 3: nimbus, 6: tulsi}


def file_name(bill):
    account = ACCOUNTS[bill[0]]
    return f"{VENDORS[account[0]][0].split()[0].lower()}-{account[2][-4:]}-{bill[2][:7]}.pdf"


# ---------- the client's database ----------

SCHEMA = """-- The client's database, in the client's own words. Two links are declared, four are not.
drop table if exists app_log, txn, inv_mst, connections, vendors, members cascade;
create table members (id int primary key, full_nm text not null, mobile text);
create table vendors (id int primary key, vname text not null, cat char(1) not null);
create table connections (
  id int primary key, vendor_id int not null references vendors (id), owner_ref int not null, acct_no text not null, opened_on date);
create table inv_mst (
  inv_id int primary key, conn_id int not null references connections (id), inv_no text not null,
  frm_dt date not null, to_dt date not null, due_dt date not null, amt numeric(10,2) not null, curr char(3) not null,
  created_at timestamp not null);
create table txn (
  txn_id int primary key, txn_dt date not null, amt numeric(10,2) not null, payee int not null, paid_by int not null,
  mode text not null, inv_ref text);
create table app_log (id int primary key, at timestamp not null, level text not null, msg text not null);
"""


def value(v):
    return "null" if v is None else str(v) if isinstance(v, int) else "'" + str(v).replace("'", "''") + "'"


def insert(table, rows):
    return f"insert into {table} values\n" + ",\n".join("  (" + ", ".join(map(value, r)) + ")" for r in rows) + ";\n"


def client_sql():
    bills = [b for b in BILLS if b[6] in ("db", "both")]
    return "\n".join(
        [
            SCHEMA,
            insert("members", [(1, PEOPLE[1], "90000 11111"), (2, PEOPLE[2], "90000 22222"), (3, PEOPLE[3], None)]),
            insert("vendors", [(n, name, cat) for n, (name, cat) in VENDORS.items()]),
            insert("connections", [(row, v, p, no, f"20{18 + row}-04-0{row}") for v, p, no, row in ACCOUNTS.values() if row]),
            insert(
                "inv_mst",
                [
                    (
                        2001 + n,
                        ACCOUNTS[a][3],
                        no,
                        start,
                        end,
                        due,
                        TYPED_WRONG.get(no, amount),
                        "INR",
                        f"{d(due) - timedelta(days=14)} 09:{n:02}:00",
                    )
                    for n, (a, start, end, due, amount, no, _) in enumerate(bills)
                ],
            ),
            insert("txn", [(9001 + n, *p) for n, p in enumerate(PAYMENTS)]),
            insert(
                "app_log",
                [(1, "2026-12-01 08:00:00", "info", "nightly backup done"), (2, "2026-12-02 08:00:00", "warn", "disk 81% full")],
            ),
            "grant usage on schema public to client_reader;\ngrant select on all tables in schema public to client_reader;\n",
        ]
    )


# ---------- what is really true ----------

TRUTH = {
    "today": str(TODAY),
    "tables": {
        "members": "person",
        "vendors": "company",
        "connections": "account",
        "inv_mst": "bill",
        "txn": "payment",
        "app_log": None,
    },
    "document": "bill",
    "columns": {
        "members.id": "row",
        "members.full_nm": "person.name",
        "members.mobile": "person.phone",
        "vendors.id": "row",
        "vendors.vname": "company.name",
        "vendors.cat": "company.kind",
        "connections.id": "row",
        "connections.vendor_id": "link",
        "connections.owner_ref": "link",
        "connections.acct_no": "account.number",
        "connections.opened_on": "account.opened",
        "inv_mst.inv_id": "row",
        "inv_mst.conn_id": "link",
        "inv_mst.inv_no": "bill.number",
        "inv_mst.frm_dt": "bill.period.start",
        "inv_mst.to_dt": "bill.period.end",
        "inv_mst.due_dt": "bill.due",
        "inv_mst.amt": "bill.amount",
        "inv_mst.curr": "bill.amount.currency",
        "inv_mst.created_at": "skip",
        "txn.txn_id": "row",
        "txn.txn_dt": "payment.date",
        "txn.amt": "payment.amount",
        "txn.payee": "link",
        "txn.paid_by": "link",
        "txn.mode": "payment.method",
        "txn.inv_ref": "payment.bill number",
    },
    "types": {
        "person.name": ["person_name"],
        "person.phone": ["string"],
        "company.name": ["string"],
        "company.kind": ["enum"],
        "account.number": ["masked_ref"],
        "account.opened": ["date"],
        "bill.number": ["string"],
        "bill.period.start": ["date"],
        "bill.period.end": ["date"],
        "bill.due": ["date"],
        "bill.amount": ["money"],
        "bill.amount.currency": ["string", "enum"],
        "payment.date": ["date"],
        "payment.amount": ["money"],
        "payment.method": ["enum", "string"],
        "payment.bill number": ["string"],
        "bill.units used": ["decimal", "int"],
        "bill.gas used": ["decimal", "int"],
    },
    "links": {
        "connections.vendor_id": "vendors.id",
        "connections.owner_ref": "members.id",
        "inv_mst.conn_id": "connections.id",
        "txn.payee": "vendors.id",
        "txn.paid_by": "members.id",
    },
    "codes": {
        "vendors.cat": {
            "E": ["electricity", "power"],
            "M": ["mobile", "mobile phone", "telecom", "telecommunications", "cellular", "phone"],
            "N": ["internet", "broadband", "network", "fibre", "fiber"],
            "W": ["water"],
            "O": ["other", "grocery", "groceries", "shop", "retail", "store"],
            "G": ["gas", "piped gas"],
        }
    },
    "unique": {
        "person": [["person.name"]],
        "company": [["company.name"]],
        "account": [["company", "account.number"]],
        "bill": [["account", "bill.period"], ["account", "bill.number"]],
        "payment": [],
    },
    "pays": {
        "left": "txn",
        "right": "inv_mst",
        "reference": ["txn.inv_ref", "inv_mst.inv_no"],
        "always": [["txn.payee", "inv_mst.conn_id > connections.vendor_id"]],
        "usually": [["txn.paid_by", "inv_mst.conn_id > connections.owner_ref"]],
        "amount": ["txn.amt", "inv_mst.amt"],
        "dates": ["txn.txn_dt", "inv_mst.due_dt"],
        "days": [7, 45],
        "others_can": True,
        "in_parts": True,
    },
    "labels": {
        "Consumer name": "person.name",
        "Bill for": "person.name",
        "Subscriber": "person.name",
        "Name": "person.name",
        "Account ID": "account.number",
        "Relationship number": "account.number",
        "Customer ID": "account.number",
        "BP number": "account.number",
        "Bill number": "bill.number",
        "Invoice no.": "bill.number",
        "Bill no": "bill.number",
        "Billing period": "bill.period",
        "Bill period": "bill.period",
        "Service period": "bill.period",
        "Period": "bill.period",
        "Due date": "bill.due",
        "Pay before": "bill.due",
        "Pay by": "bill.due",
        "Net amount payable": "bill.amount",
        "Total due": "bill.amount",
        "Amount payable": "bill.amount",
        "Amount to pay": "bill.amount",
        "Units consumed": "bill.units used",
        "Gas used": ["bill.gas used", "bill.units used"],
        "Heading": "company.name",
    },
    "new_words": {
        "Units consumed": "How much electricity was used in the billing period.",
        "Gas used": "How much gas was used in the billing period.",
    },
    "same_name": [
        ["Kaveri Volt", "Kaveri Volt Electricity Supply Company Limited"],
        ["Skylark Mobile", "Skylark Mobile Ltd."],
        ["Nimbus Fibernet", "Nimbus Fibernet Pvt. Ltd."],
        ["Tulsi Gas", "TULSI GAS"],
    ],
    "access": "own accounts only",
}


def questions():
    """Questions with the right answer, worked out by hand from the lists above.

    I changed prompts until "ask" and "also" were right. "unseen" was written after that and asked once, so it is the honest test."""
    return [
        {
            "ask": "How much is still due to Skylark Mobile?",
            "also": ["What do we owe Skylark Mobile right now?"],
            "unseen": "What's our outstanding balance with Skylark?",
            "total": "1041.50",
            "about": "2 accounts, one bill stored twice",
        },
        {
            "ask": "How much is still due on the Kaveri Volt electricity bills?",
            "also": ["Outstanding amount on our Kaveri Volt power bills?"],
            "unseen": "How much do we still need to pay Kaveri Volt?",
            "total": "2348.00",
            "about": "one unpaid, one paid in part",
        },
        {
            "ask": "Which bills are overdue today?",
            "also": ["Show me every bill we are late on."],
            "unseen": "Which of our bills have gone past their due date without being paid in full?",
            "rows": ["kaveri-9118-2026-11.pdf", "kaveri-0562-2026-11.pdf", "tulsi-1882-2026-11.pdf"],
            "about": "all three exist only as PDFs",
        },
        {
            "ask": "When is the next water bill due and how much is left to pay on it?",
            "also": ["What is the due date of the upcoming water bill, and the balance on it?"],
            "unseen": "What's the deadline for our next water payment, and what's the remaining amount?",
            "says": ["668.00", "5 Jan 2027"],
            "about": "database only",
        },
        {
            "ask": "How many Skylark Mobile bills do we have?",
            "also": ["Number of bills from Skylark Mobile so far?"],
            "unseen": "How many bills has Skylark Mobile sent us?",
            "total": "7",
            "about": "4 in each source, one in both",
        },
        {
            "ask": "What did electricity cost us for October 2026?",
            "also": ["How much was our power bill in total for the month of October 2026?"],
            "unseen": "Total electricity charges billed for October 2026, please.",
            "total": "2707.00",
            "about": "one bill in both sources, one only as a PDF",
        },
        {
            "ask": "What did Nimbus Fibernet bill in total for September to November 2026?",
            "also": ["Add up what Nimbus Fibernet charged us from September through November 2026."],
            "unseen": "What was the total of Nimbus Fibernet's invoices from 1 September to 30 November 2026?",
            "total": "3537.00",
            "about": "one in the database, two as PDFs",
        },
        {
            "ask": "How much is still due to Nimbus Fibernet?",
            "also": ["What is our unpaid balance with Nimbus Fibernet?"],
            "unseen": "Do we still owe Nimbus Fibernet anything, and how much?",
            "conflict": ["1179.00", "1197.00"],
            "about": "the two sources disagree",
        },
        {
            "ask": "What is the total still due across all our bills?",
            "also": ["If we paid off every open bill today, how much would that be?"],
            "unseen": "Total outstanding across every vendor?",
            "conflict": ["1179.00", "1197.00"],
            "about": "one bill is in dispute",
        },
        {
            "ask": "How much is still left to pay on Leela Rao's October 2026 electricity bill?",
            "also": ["Is anything left to pay on Leela Rao's electricity bill for October 2026?"],
            "unseen": "What is the remaining balance on Leela Rao's electricity bill for October 2026?",
            "total": "0.00",
            "about": "bill only as a PDF, payment only in the database",
        },
        {
            "ask": "How much has Vikram Rao paid to Nimbus Fibernet?",
            "also": ["Total of the payments Vikram Rao made to Nimbus Fibernet?"],
            "unseen": "What do Vikram Rao's payments to Nimbus Fibernet add up to?",
            "total": "2358.00",
            "about": "payments",
        },
        {
            "ask": "Which was our largest bill?",
            "also": ["What is the highest amount we were ever billed?"],
            "unseen": "What's the most expensive bill we've received?",
            "says": ["1,888.00", "Kaveri Volt"],
            "about": "only as a PDF",
        },
        {
            "ask": "How many units of electricity did Leela Rao use in November 2026?",
            "also": ["What was Leela Rao's electricity consumption in November 2026?"],
            "unseen": "Leela Rao's power usage for November 2026, in units?",
            "total": "182",
            "about": "a word only the PDFs have",
        },
        {
            "ask": "How much is still due to Zephyr Telecom?",
            "also": ["What do we owe Zephyr Telecom?"],
            "unseen": "Any balance left with Zephyr Telecom?",
            "refuse": "no source knows this company, which is not the same as zero",
            "about": "no such company",
        },
        {
            "ask": "What is our credit score?",
            "also": ["When does Vikram Rao's passport expire?"],
            "unseen": "What is the Wi-Fi password at home?",
            "refuse": "nobody stores that",
            "about": "not in the ontology",
        },
        {
            "ask": "How much is still due on my bills?",
            "also": ["What do I still have to pay?"],
            "unseen": "What's my remaining balance in total?",
            "as": "Leela Rao",
            "total": "1000.00",
            "about": "a member sees only their own accounts",
        },
        {
            "ask": "How much is still due on Anita Rao's bills?",
            "also": ["What does Anita Rao owe?"],
            "unseen": "How much does Anita Rao still owe?",
            "as": "Leela Rao",
            "refuse": "a member learns nothing about someone else",
            "about": "a member asks about someone else",
        },
        {
            "ask": "How much has Rao paid to Kaveri Volt?",
            "also": ["Total payments by Rao to Kaveri Volt?"],
            "unseen": "What has Rao paid Kaveri Volt so far?",
            "which": ["Anita Rao", "Leela Rao", "Vikram Rao"],
            "about": "three people have this name, so it asks which one",
        },
    ]


def new_questions():
    """Other questions altogether, written last. The first try got 11 of 14.

    Two of the misses had "October 2026" as an invoice number. After that I added one check: a name or a number has to be
    written in the question, or the model gets a second try. The prompt stayed the same."""
    return [
        {"ask": "How much did we pay in cash in total?", "total": "1498.00", "about": "a code in a column"},
        {
            "ask": "Which payments were made by card in November 2026, and what do they add up to?",
            "total": "2309.60",
            "about": "a list and its sum",
        },
        {
            "ask": "What is the smallest bill we ever got?",
            "rows": ["skylark-2277-2026-10.pdf", "skylark-2277-2026-11.pdf"],
            "about": "two bills share the place",
        },
        {
            "ask": "How much gas did Leela Rao use from September to November 2026?",
            "total": "32.1",
            "about": "a word only the PDFs have, over three bills",
            "still_wrong": "it finds 32.1 SCM, but gives no total because the electricity bills print no gas",
        },
        {"ask": "Which bills fall due in January 2027?", "says": ["Sahya Water"], "about": "the due date, not the period"},
        {"ask": "How much did Anita Rao pay in October 2026?", "total": "2013.00", "about": "who paid, not whose bill it was"},
        {
            "ask": "How much was Vikram Rao's mobile bill that was due on 26 November 2026?",
            "total": "399.00",
            "about": "one day, and a kind of company the PDF does not print",
        },
        {"ask": "When did we last pay Sahya Water?", "says": ["4 Nov 2026"], "about": "the latest of several"},
        {"ask": "How many bills are unpaid right now?", "total": "7", "about": "the rule, over both sources"},
        {
            "ask": "How much do we owe on bills that are due before 20 December 2026?",
            "total": "2888.00",
            "about": "one of the three is paid in part",
        },
        {
            "ask": "Did we pay the Nimbus Fibernet bill for October 2026?",
            "total": "0.00",
            "about": "bill on paper, payment in the database",
        },
        {
            "ask": "Who paid Anita Rao's Kaveri Volt bill for September 2026?",
            "linked": "Vikram Rao",
            "about": "only the rule knows, no column says it",
        },
        {"ask": "How much have we paid to Corner Grocer?", "total": "3637.00", "about": "a shop that sends no bills"},
        {"ask": "What is our account number at Sahya Water?", "says": ["8213"], "about": "only the last 4 digits may leave"},
    ]


def main():
    folder = HERE / "documents"
    folder.mkdir(exist_ok=True)
    for old in folder.glob("*.pdf"):
        old.unlink()
    files = {}
    for bill in BILLS:
        if bill[6] != "db":
            LAYOUTS[ACCOUNTS[bill[0]][0]](bill, ACCOUNTS[bill[0]]).output(str(folder / file_name(bill)))
            files[file_name(bill)] = bill
    (HERE / "client.sql").write_text(client_sql())
    answers = {
        name: {
            "company.name": VENDORS[ACCOUNTS[b[0]][0]][0],
            "person.name": PEOPLE[ACCOUNTS[b[0]][1]],
            "account.number": ACCOUNTS[b[0]][2][-4:],
            "bill.period.start": b[1],
            "bill.period.end": b[2],
            "bill.due": b[3],
            "bill.amount": b[4],
            "bill.number": b[5],
            "bill.units used": UNITS.get(b[5]),
            "bill.gas used": GAS.get(b[5]),
        }
        for name, b in files.items()
    }
    both = [file_name(b) for b in BILLS if b[6] == "both"]
    (HERE / "truth.json").write_text(
        json.dumps(
            TRUTH | {"documents": answers, "in_both": both, "questions": questions(), "new_questions": new_questions()}, indent=1
        )
        + "\n"
    )
    count = {w: sum(b[6] == w for b in BILLS) for w in ("db", "doc", "both")}
    print(f"{len(BILLS)} bills: {count['db']} only in the database, {count['doc']} only as PDFs, {count['both']} in both")
    print(f"{len(files)} PDFs, {count['db'] + count['both']} database rows, {len(PAYMENTS)} payments")


if __name__ == "__main__":
    main()
