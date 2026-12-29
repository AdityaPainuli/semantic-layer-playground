-- A made-up library. Every trap for a careless query is in here once: a member without loans, two members with one name,
-- a book nobody borrowed, loans that are open or cancelled, a page count that nobody knows, two links to one table.
drop table if exists till, complaint, instalment, charge, loan, book, author, member, branch cascade;

create table branch (id int primary key, name text not null, opened_on date not null, closed_on date);
insert into branch values
  (1, 'North', '2020-01-01', null),
  (2, 'South', '2021-05-01', '2026-03-31'),
  (3, 'Old Mill', '2015-01-01', '2024-12-31');

create table member (id int primary key, member_no text not null, full_name text not null, phone text, level text not null,
  joined_on date not null, left_on date, invited_by int references member);
insert into member values
  (1, 'M1', 'Eva Lind', '555 0101', 'A', '2024-01-10', null, null),
  (2, 'M2', 'Jon Berg', '555 0102', 'A', '2024-03-01', null, 1),
  (3, 'M3', 'Eva Lind', '555 0101', 'C', '2025-02-01', null, 1),
  (4, 'M4', 'Siv Dahl', '555 0104', 'S', '2025-06-01', '2025-12-31', 2),
  (5, 'M5', 'Ole Krag', null, 'A', '2025-07-01', null, null);

create table author (id int primary key, name text not null);
insert into author values (1, 'Ida Holm'), (2, 'Per Lund');

create table book (id int primary key, title text not null, author_id int not null references author, genre text not null,
  price numeric(12,2) not null, pages int);
insert into book values
  (1, 'The Long Winter', 1, 'novel', 20.00, 300),
  (2, 'Bread', 1, 'cooking', 30.00, null),
  (3, 'Bees', 2, 'nature', 25.00, 120),
  (4, 'Moss', 2, 'nature', 15.00, 80);

create table loan (id int primary key, loan_no text not null, member_id int not null references member,
  book_id int not null references book, lent_at int not null references branch, returned_at int references branch,
  lent_on date not null, due_on date not null, returned_on date, state text not null, fee numeric(12,2) not null);
insert into loan values
  (1, 'L1', 1, 1, 1, 1, '2025-01-05', '2025-01-26', '2025-01-20', 'R', 1.00),
  (2, 'L2', 1, 2, 1, 2, '2025-02-10', '2025-03-03', '2025-03-10', 'R', 3.00),
  (3, 'L3', 2, 1, 2, 2, '2025-02-15', '2025-03-08', '2025-03-08', 'R', 1.00),
  (4, 'L4', 2, 3, 2, 1, '2025-03-20', '2025-04-10', '2025-04-30', 'R', 5.00),
  (5, 'L5', 1, 3, 1, null, '2025-12-10', '2025-12-31', null, 'O', 1.00),
  (6, 'L6', 4, 1, 1, null, '2025-12-20', '2026-01-10', null, 'O', 1.00),
  (7, 'L7', 3, 2, 2, null, '2025-12-22', '2026-01-12', null, 'X', 0.00),
  (8, 'L8', 2, 1, 1, 1, '2024-12-30', '2025-01-20', '2025-01-10', 'R', 1.00);

-- The same fees once more, line by line.
create table charge (id int primary key, loan_id int not null references loan, line_no int not null, what text not null,
  amount numeric(12,2) not null);
insert into charge values
  (1, 1, 1, 'lending', 1.00),
  (2, 2, 1, 'lending', 1.00),
  (3, 2, 2, 'delay', 2.00),
  (4, 3, 1, 'lending', 1.00),
  (5, 4, 1, 'lending', 1.00),
  (6, 4, 2, 'delay', 4.00),
  (7, 5, 1, 'lending', 1.00),
  (8, 6, 1, 'lending', 1.00),
  (9, 8, 1, 'lending', 1.00);

-- The fees were paid in parts. The bank took one of them back, and L5 has not paid anything yet.
create table instalment (id int primary key, receipt_no text not null, loan_id int not null references loan,
  paid_on date not null, state text not null, amount numeric(12,2) not null);
insert into instalment values
  (1, 'P1', 1, '2025-01-05', 'P', 1.00),
  (2, 'P2', 2, '2025-02-12', 'P', 1.00),
  (3, 'P3', 2, '2025-03-10', 'P', 1.00),
  (4, 'P4', 3, '2025-02-15', 'P', 1.00),
  (5, 'P5', 4, '2025-03-30', 'P', 2.00),
  (6, 'P6', 4, '2025-04-04', 'B', 3.00),
  (7, 'P7', 4, '2025-04-29', 'P', 3.00),
  (8, 'P8', 6, '2025-12-20', 'P', 1.00),
  (9, 'P9', 8, '2024-12-30', 'P', 1.00);

create table complaint (id int primary key, complaint_no text not null, member_id int not null references member,
  made_on date not null, about text not null);
insert into complaint values
  (1, 'C1', 1, '2025-03-12', 'noise'),
  (2, 'C2', 2, '2025-04-12', 'damaged book'),
  (3, 'C3', 2, '2025-05-02', 'noise');

create table till (id int primary key, entry_no text not null, member_id int not null references member,
  booked_on date not null, way text not null, amount numeric(12,2) not null);
insert into till values
  (1, 'T1', 1, '2025-01-20', 'I', 10.00),
  (2, 'T2', 1, '2025-01-28', 'O', 4.00),
  (3, 'T3', 2, '2025-02-03', 'I', 6.00);

grant select on all tables in schema public to client_reader;
