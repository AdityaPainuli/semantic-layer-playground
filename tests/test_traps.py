"""Questions with a trap in them: they look plain, a quick answer comes easily, and it is wrong. Another model wrote them to
break the code, with the code open in front of it. 61 of its 200 came out right at first. These are the most telling ones.

Each has the form that says what is asked, and the right answer from SQL on the same rows. Two made-up companies: the library
of test_tables.py, and a shop with what a library has none of, such as times of day, currencies and names that end in a plus."""

from datetime import date
from decimal import Decimal

import psycopg
import pytest

from semlayer import config
from semlayer.context import settle
from semlayer.values import show
from tests.test_tables import (
    EVERY_LOAN,
    FEBRUARY,
    LOANS,
    MARCH,
    TODAY,
    YEAR,
    asker,
    filtered,
    form,
    is_,
    number,
    row,
    signed_from,
    when,
)

CANNOT, TOTAL = "nobody can tell", "the total"
CAME_TO = [settle.CAME_TO]
CASES = {"library": [], "shop": []}


def case(company, question, table, columns, right, **replies):
    """columns: what to look at in the answer, or its total. right: SQL, the rows, or that there is no answer. replies: what
    the model says to the small questions, if that is not the usual."""
    CASES[company].append(pytest.param(question, table, columns, right, replies, id=question))


def in_library(*about, **replies):
    case("library", *about, **replies)


def in_shop(*about, **replies):
    case("shop", *about, **replies)


# ---------- library ----------

MEMBER, LENT_AT = row("Member", "Member.member_no"), row("Loan.lent_at", "Loan.lent_at.name")
MONTH, BACK = row("Loan.lent_on", by="month"), row("Loan.returned_on", by="month")
OPEN, LATE = is_("Loan.state", "open"), when("Loan.returned_on", test="after", value="Loan.due_on")
IN_2025, IN_2024 = when("Loan.lent_on"), when("Loan.lent_on", **YEAR(2024))
ALL_LOANS = number("all_loans", "count", "Loan", over="everything")
SO_FAR, SHARE = [("so_far", "loans", "running total")], [("share", "loans / all_loans", "percent")]
NOVEL = is_("Book.genre", "novel") | {"asked_by": "borrowed a novel"}
WAS_LATE = LATE | {"asked_by": "brought a book back late"}
MEMBERS = "from loan l join member m on m.id = l.member_id"

# A condition has to hold for the very record that ties two things.
in_library(
    "How many members borrowed something at each branch in 2025?",
    form([row("Branch", "Branch.name")], [number("members", "count", "Member", IN_2025)]),
    ("name", "members"),
    """select b.name, count(distinct l.member_id) from branch b
       left join loan l on l.lent_at = b.id and l.lent_on between '2025-01-01' and '2025-12-31' group by 1""",
    way=["Loan.lent_at"],
)
in_library(
    "What are the books worth that each member has now?",
    form([MEMBER], [number("worth", "total", "Book.price", OPEN)]),
    ("member no", "worth"),
    """select m.member_no, coalesce(sum(b.price), 0) from member m left join loan l on l.member_id = m.id and l.state = 'O'
       left join book b on b.id = l.book_id group by 1""",
    means=CAME_TO,
)
in_library(
    "How many different books did each member borrow at North?",
    form([MEMBER], [number("books", "count", "Book", is_("Loan.lent_at.name", "North"))]),
    ("member no", "books"),
    """select m.member_no, count(distinct l.book_id) from member m
       left join loan l on l.member_id = m.id and l.lent_at = 1 group by 1""",
)

# What was called off ties nothing.
in_library(
    "Which members have borrowed a cookbook?",
    form([row("Member", "Member.member_no", only=[is_("Book.genre", "cooking")])]),
    ("member no",),
    f"select distinct m.member_no {MEMBERS} join book b on b.id = l.book_id where b.genre = 'cooking' and l.state <> 'X'",
    took_place=True,
)
in_library(
    "How many different books has each member borrowed?",
    form([MEMBER], [number("books", "count", "Book")]),
    ("member no", "books"),
    """select m.member_no, count(distinct l.book_id) from member m
       left join loan l on l.member_id = m.id and l.state <> 'X' group by 1""",
    took_place=True,
)

# A month in which nothing happened is a month too.
in_library(
    "How many loans were there per month on average in 2025?",
    form([MONTH], [LOANS], overall=("average", "loans")),
    TOTAL,
    "select count(*) / 12.0 from loan where lent_on between '2025-01-01' and '2025-12-31'",
)
in_library(
    "In how many months of 2025 was nothing lent?",
    form([MONTH], [LOANS], keep=[("loans", "is", "0")], overall=("count", None)),
    TOTAL,
    """select 12 - count(distinct date_trunc('month', lent_on)) from loan
       where lent_on between '2025-01-01' and '2025-12-31'""",
)
in_library(
    "How many loans were there in December 2025, and how many more than in the month before?",
    form([MONTH], [LOANS], [("more", "loans", "change")], order_by="Loan.lent_on", order="largest first", first=1),
    ("month", "loans", "more"),
    [("Dec 2025", 3, 3)],  # and not one more than in March, the last month with a loan
)
in_library(
    "On which weekday are the fewest books lent?",
    form([row("Loan.lent_on", by="weekday")], [EVERY_LOAN], order_by="loans", order="smallest first", first=1),
    ("weekday", "loans"),
    """select trim(to_char(d, 'Day')), count(l.id) from generate_series('2026-01-05'::date, '2026-01-11', '1 day') d
       left join loan l on extract(dow from l.lent_on) = extract(dow from d) group by 1 having count(l.id) = 0""",
)
in_library(
    "From which genres was nothing borrowed in 2024?",
    form([row("Book.genre")], [number("loans", "count", "Loan", IN_2024)], keep=[("loans", "is", "0")]),
    ("genre",),
    """select distinct genre from book where genre not in (select b.genre from loan l join book b on b.id = l.book_id
       where l.lent_on between '2024-01-01' and '2024-12-31')""",
)
in_library(
    "In how many months did books come back?",
    form([BACK], [EVERY_LOAN], overall=("count", None)),
    TOTAL,
    "select count(distinct date_trunc('month', returned_on)) from loan",  # what is still out makes no month
)

# A running total is worked out over all rows, before any of them is left out or put in another order.
in_library(
    "In which month of 2025 did the number of loans since January pass 3?",
    form([MONTH], [LOANS], SO_FAR, [("so_far", "above", "3")], "Loan.lent_on", "smallest first", 1),
    ("month", "so far"),
    [("Mar 2025", 4)],
)
in_library(
    "In which month did each branch reach 2 loans?",
    form(
        [LENT_AT, MONTH], [EVERY_LOAN], SO_FAR, [("so_far", "at least", "2")], "Loan.lent_on", "smallest first", 1, "Loan.lent_at"
    ),
    ("name", "month"),
    [("North", "Jan 2025"), ("South", "Mar 2025")],
)

# A total over a few rows: three of them, also if a fourth one is just as good, and a thing that is in two rows only once.
in_library(
    "What share of all loans do the three busiest members have?",
    form([MEMBER], [EVERY_LOAN, ALL_LOANS], SHARE, (), "loans", "largest first", 3, overall=("total", "share")),
    TOTAL,
    """select 100.0 * sum(n) / (select count(*) from loan)
       from (select count(*) n from loan group by member_id order by 1 desc limit 3) x""",
)
in_library(
    "How many books did the two busiest members borrow?",
    form([MEMBER], [number("books", "count", "Loan")], (), (), "books", "largest first", 2, overall=("total", "books")),
    TOTAL,
    "select count(distinct book_id) from loan where member_id in (1, 2)",
    means=[settle.ONLY_ONCE],
)
in_library(
    "What share of all members do the two busiest branches serve together?",
    form(
        [LENT_AT],
        [number("members", "count", "Member"), number("all_members", "count", "Member", over="everything")],
        [("share", "members / all_members", "percent")],
        order_by="members",
        order="largest first",
        first=2,
        overall=("total", "share"),
    ),
    TOTAL,
    "select 100.0 * count(distinct member_id) / (select count(*) from member) from loan where lent_at in (1, 2)",
)

# A row can be the end of a link: only those that a record points at.
in_library(
    "At which branches have books been lent?",
    form([LENT_AT]),
    ("name",),
    "select distinct b.name from loan l join branch b on b.id = l.lent_at",
)
in_library(
    "What did the people pay in fees that each member brought in?",
    form(
        [row("Member.invited_by", "Member.invited_by.member_no")],
        [number("fees", "total", "Loan.fee")],
        keep=[("fees", "above", "0")],
    ),
    ("member no", "fees"),
    """select i.member_no, sum(l.fee) from member m join member i on i.id = m.invited_by
       join loan l on l.member_id = m.id group by 1 having sum(l.fee) > 0""",
    means=CAME_TO,
)

# Two conditions, and one record that has to meet both of them, or two records.
in_library(
    "Which members have borrowed a novel and have brought a book back late?",
    form([row("Member", "Member.member_no", only=[NOVEL, WAS_LATE])]),
    ("member no",),
    """select member_no from member where id in (select member_id from loan where returned_on > due_on)
       and id in (select member_id from loan l join book b on b.id = l.book_id where genre = 'novel')""",
    means=["it can be two"],
)
in_library(
    "Who borrowed something in February 2025 and again in March, and which books?",
    form([row("Member", "Member.member_no", only=[FEBRUARY, MARCH]), row("Book", "Book.title")]),
    ("member no", "book title"),
    [("M2", "The Long Winter"), ("M2", "Bees")],
    means=[settle.ONE_OF_EACH],
)
in_library(
    "Which members borrowed a cookbook, and which books did they borrow altogether?",
    form([row("Member", "Member.member_no", only=[is_("Book.genre", "cooking")]), row("Book", "Book.title")]),
    ("member no", "book title"),
    f"""select distinct m.member_no, b.title {MEMBERS} join book b on b.id = l.book_id
        where m.id in (select member_id from loan where book_id = 2)""",
    means=["all of them"],
)

# What ends, what is empty, and what is over.
in_library(
    "Which branches stay open after 31 March 2026?",
    form([row("Branch", "Branch.name", only=[filtered("Branch.closed_on", "after, or empty", "2026-03-31")])]),
    ("name",),
    "select name from branch where closed_on is null or closed_on > '2026-03-31'",
)
in_library(
    "Which of our branches have no books out right now?",
    form([LENT_AT], [number("out", "count", "Loan", OPEN)], keep=[("out", "is", "0")]),
    ("name",),
    """select name from branch where (closed_on is null or closed_on >= '2026-01-05')
       and id not in (select lent_at from loan where state = 'O')""",
    means=[settle.THOSE_OF_TODAY],
)
in_library(
    "How many loans were brought back to another branch than North?",
    form([], [number("loans", "count", "Loan", filtered("Loan.returned_at", "is not", ["North"]))]),
    TOTAL,
    "select count(*) from loan where returned_at <> 1",  # what is still out was brought back to none
)

# Two columns that would have the same name, the first of each month, and the day a loan was made, not the first of its month.
in_library(
    "Which books cost more than the average price, and what do they cost?",
    form(
        [row("Book", "Book.title", "Book.price")],
        [number("price", "average", "Book.price", over="everything")],
        keep=[("Book.price", "above", "price")],
    ),
    ("title", "price"),
    "select title, price from book where price > (select avg(price) from book)",
    means=CAME_TO,
)
in_library(
    "What was the first loan of each month?",
    form(
        [MONTH, row("Loan", "Loan.loan_no", "Loan.lent_on")],
        order_by="Loan.lent_on",
        order="smallest first",
        first=1,
        first_of_each="Loan.lent_on",
    ),
    ("month", "loan no"),
    """select distinct on (date_trunc('month', lent_on)) to_char(lent_on, 'Mon YYYY'), loan_no from loan
       order by date_trunc('month', lent_on), lent_on""",
)
in_library(
    "How many days has each open loan been out, month by month?",
    form([MONTH, row("Loan", "Loan.loan_no", only=[OPEN])], formulas=[("days", "today - Loan.lent_on", "number")]),
    ("loan no", "days"),
    "select loan_no, date '2026-01-05' - lent_on from loan where state = 'O'",
)

# What is still to be paid, although the payments are for whole loans and the amounts stand in their lines.
OWED = number("open", "total", "Charge.amount")
LEFT = """(select l.*, l.fee - coalesce((select sum(amount) from instalment i where i.loan_id = l.id and i.state = 'P'), 0) o
           from loan l) x"""
in_library(
    "What do the members still owe us, by the genre of the book?",
    form([row("Book.genre")], [OWED]),
    ("genre", "open"),
    f"select b.genre, sum(o) from {LEFT} join book b on b.id = x.book_id group by 1",
    means=[settle.STILL_OPEN],
)
in_library(
    "What is still open, by kind of charge?",
    form([row("Charge.what")], [OWED]),
    TOTAL,
    CANNOT,  # nobody knows which line a payment was for
    means=[settle.STILL_OPEN],
)
in_library(
    "How much has each member paid into the till, less what they got back?",
    form([MEMBER], [number("paid", "total", "Till.amount")]),
    ("member no", "paid"),
    """select m.member_no, coalesce(sum(case t.way when 'I' then t.amount else -t.amount end), 0) from member m
       left join till t on t.member_id = m.id group by 1""",
    means=["taken off"],
)
in_library(
    "How many loans and how many complaints are there for each member and genre?",
    form([MEMBER, row("Book.genre")], [EVERY_LOAN, number("complaints", "count", "Complaint")]),
    TOTAL,
    CANNOT,  # nothing says which genre a complaint is about
)

# ---------- shop ----------

SHOP, CUSTOMER = row("Shop", "Shop.name"), row("Customer", "Customer.customer_no")
MANAGER = row("Employee.manager", "Employee.manager.employee_no")
PLACED, PURCHASES = row("Purchase.placed_at", by="month"), number("purchases", "count", "Purchase")
WORTH, PIECES = "Item.price * Item.quantity", number("pieces", "total", "Item.quantity")
SOLD = "from item i join purchase p on p.id = i.purchase_id where p.status = 'D'"
IN_SHOPS = "from purchase p join shop s on s.id = p.shop_id join city c on c.id = s.city_id"


def within(word, first, last):
    return {"word": word, "test": "within", "first_day": first, "last_day": last}


# A time of day belongs to its day, also on the last one.
in_shop(
    "How many purchases were placed in June 2025?",
    form([], [number("purchases", "count", "Purchase", within("Purchase.placed_at", "2025-06-01", "2025-06-30"))]),
    TOTAL,
    "select count(*) from purchase where placed_at >= '2025-06-01' and placed_at < '2025-07-01'",
)
in_shop(
    "How many calls have come in since 1 January 2026?",
    form([], [number("calls", "count", "Call", within("Call.rang_at", "2026-01-01", TODAY))]),
    TOTAL,
    "select count(*) from call where rang_at >= '2026-01-01'",
)
in_shop(
    "How many visits did each customer make to the show room?",
    form([CUSTOMER], [number("visits", "count", "Visit")]),
    ("customer no", "visits"),  # two of them on one day
    "select c.customer_no, count(v.id) from customer c left join visit v on v.customer_id = c.id group by 1",
)

# A sign at the end of a name is a part of it, and two equal lines of one purchase are two.
in_shop(
    "How many products are there per energy label?",
    form([row("Product.label")], [number("products", "count", "Product")]),
    ("label", "products"),
    "select case label when 'APP' then 'A++' when 'AP' then 'A+' else label end, count(*) from product group by 1",
)
in_shop(
    "How many contracts are there for the tariff M?",
    form([], [number("contracts", "count", "Contract", is_("Tariff.name", "M"))]),
    TOTAL,
    "select count(*) from contract where tariff_id = 1",  # and not those for M+
)
in_shop(
    "How many metres were cut of each material?",
    form([row("Material", "Material.name")], [number("metres", "total", "Cut.metres")]),
    ("name", "metres"),
    "select m.name, coalesce(sum(c.metres), 0) from material m left join cut c on c.material_id = m.id group by 1",
)
in_shop(
    "How many pieces were ordered?",
    form([], [number("pieces", "total", "PurchaseLine.quantity")]),
    TOTAL,
    "select sum(quantity) from purchase_line",
)

# The line of a cancelled purchase was not sold, although only the purchase says so.
in_shop(
    "How many pieces did we sell of each product?",
    form([row("Product", "Product.sku")], [PIECES]),
    ("sku", "pieces"),
    f"select sku, coalesce((select sum(i.quantity) {SOLD} and i.product_id = x.id), 0) from product x",
    took_place=True,
)
in_shop(
    "What does a purchase come to on average in each shop?",
    form([SHOP], [number("worth", "average", WORTH)]),
    ("name", "worth"),
    f"""select s.name, avg(w) from (select p.shop_id, sum(i.quantity * i.price) w {SOLD} group by p.id) x
        join shop s on s.id = x.shop_id group by 1""",
    took_place=True,
    means=["purchase"],
)

# Two ways from one thing to another. The shorter one is not always the one that is meant.
in_shop(
    "How many purchases were made in the shops of each country?",
    form([row("Country", "Country.name")], [PURCHASES]),
    ("name", "purchases"),
    f"""select n.name, count(x.country_id) from country n left join (select c.country_id {IN_SHOPS}) x
        on x.country_id = n.id group by 1""",
    way=["City.country"],
)
in_shop(
    "How many purchases were made in shops in Norway?",
    form([], [number("purchases", "count", "Purchase", is_("Country.name", "Norway"))]),
    TOTAL,
    f"select count(*) {IN_SHOPS} where c.country_id = 1",
    way=["City.country"],
)
in_shop(
    "How many customers came to an appointment in each shop?",
    form([SHOP], [number("customers", "count", "Customer")]),
    ("name", "customers"),
    """select s.name, count(distinct b.customer_id) from shop s
       left join booking b on b.shop_id = s.id and b.state = 'D' group by 1""",
    took_place=True,
    way=["Booking"],
)

# What is worked out for each manager is about the people who report to them.
in_shop(
    "How many people report to each manager, and what do they earn on average?",
    form([MANAGER], [number("people", "count", "Employee"), number("pay", "average", "Employee.salary")]),
    ("employee no", "people", "pay"),
    """select m.employee_no, count(*), avg(e.salary) from employee e
       join employee m on m.id = e.manager_id group by 1""",
)
in_shop(
    "Who are the managers?",
    form([MANAGER]),
    ("employee no",),
    "select distinct m.employee_no from employee e join employee m on m.id = e.manager_id",
)

# Rupees and dollars, grams and kilos: no order among them. And a comma before the cents.
for what, asked in (("list_price", "What is our most expensive product?"), ("weight", "What is our heaviest product?")):
    best = {"order_by": f"Product.{what}", "order": "largest first", "first": 1}
    in_shop(asked, form([row("Product", "Product.sku", f"Product.{what}")], **best), ("sku",), CANNOT)
in_shop(
    "What do the fines come to?",
    form([], [number("fines", "total", "Fine.amount")]),
    TOTAL,
    "select sum(replace(amount, ',', '.')::numeric) from fine",
)
in_shop(
    "What was the largest payment, and from whom?",
    form(
        [row("Payment", "Payment.payment_no", "Payment.amount", "Customer.full_name")],
        order_by="Payment.amount",
        order="largest first",
        first=1,
    ),
    ("payment no",),
    "select payment_no from payment where way = 'I' order by amount desc limit 1",  # a larger one was paid back
)


# ---------- and how they are judged ----------


def plain(value):
    if isinstance(value, (int, float, Decimal)):
        return round(Decimal(str(value)), 2)
    return show(value) if isinstance(value, date) else value


def cell(r, name):
    """A month as it is written, a number as it was worked out, not as it is rounded to be read."""
    value = r["raw"].get(name)
    return plain(value) if isinstance(value, (int, Decimal)) and f"{name}#by" not in r["raw"] else r["shown"][name]


def judge(monkeypatch, question, table, columns, right, replies):
    out = asker(monkeypatch)(question, *[table] * 3, **replies)
    if right == CANNOT:
        assert out["status"] in ("cannot", "not_enough")
        return
    if isinstance(right, str):
        with psycopg.connect(config.CLIENT_DB_OWNER) as db:
            right = db.execute(right).fetchall()
    right = sorted((tuple(plain(v) for v in r) for r in right), key=str)
    if columns == TOTAL:
        assert plain(Decimal(out["total"])) == right[0][0]
    else:
        assert sorted((tuple(cell(r, name) for name in columns) for r in out["rows"]), key=str) == right


@pytest.fixture(scope="module")
def company(request):
    with signed_from(request.param) as packs:
        yield packs


EVERY = [pytest.param(name, *c.values, id=c.id) for name, cases in CASES.items() for c in cases]


@pytest.mark.parametrize("company, question, table, columns, right, replies", EVERY, indirect=["company"])
def test_the_answer_is_what_sql_says(company, monkeypatch, question, table, columns, right, replies):
    judge(monkeypatch, question, table, columns, right, replies)
