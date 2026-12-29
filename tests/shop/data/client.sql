drop table if exists fine, booking, cut, material, call, parcel, delivery, contract, tariff, visit, payment, ticket, item, purchase_line, purchase, product, employee, customer, shop, city, country cascade;

create table country (id int primary key, name text not null);
insert into country values (1, 'Norway'), (2, 'Sweden'), (3, 'Denmark');

create table city (id int primary key, name text not null, country_id int not null references country);
insert into city values (1, 'Oslo', 1), (2, 'Malmo', 2), (3, 'Bergen', 1);

create table shop (id int primary key, name text not null, city_id int not null references city);
insert into shop values (1, 'Harbour', 1), (2, 'Station', 2), (3, 'Hill', 3);

create table customer (id int primary key, customer_no text not null, full_name text not null, country_id int not null references country);
insert into customer values
  (1, 'C1', 'Anna Moe', 1), (2, 'C2', 'Bo Ek', 2), (3, 'C3', 'Carl Friis', 3), (4, 'C4', 'Dina Dahl', 1), (5, 'C5', 'Egil Ask', 2);

create table employee (id int primary key, employee_no text not null, full_name text not null, manager_id int references employee,
  salary numeric(12,2) not null, hired_on date not null);
insert into employee values
  (1, 'E1', 'Mia Berg', null, 9000, '2015-01-01'),
  (2, 'E2', 'Nils Voll', 1, 6000, '2016-01-01'),
  (3, 'E3', 'Oda Lie', 1, 5000, '2017-01-01'),
  (4, 'E4', 'Per Aas', 2, 4000, '2018-01-01'),
  (5, 'E5', 'Rita Sand', 2, 3000, '2019-01-01'),
  (6, 'E6', 'Stig Hol', 3, 3500, '2020-01-01');

create table product (id int primary key, sku text not null, name text not null, label text not null, list_price text not null,
  weight text not null);
insert into product values
  (1, 'P1', 'Lamp', 'AP', '$ 100.00', '900 g'),
  (2, 'P2', 'Lamp', 'A', '₹ 5000.00', '2 kg'),
  (3, 'P3', 'Fridge', 'APP', '$ 900.00', '60 kg'),
  (4, 'P4', 'Oven', 'B', '$ 400.00', '35 kg'),
  (5, 'P5', 'Kettle', 'A', '$ 40.00', '800 g');

create table purchase (id int primary key, purchase_no text not null, customer_id int not null references customer,
  shop_id int not null references shop, placed_at timestamp not null, status text not null, shipping numeric(12,2) not null);
insert into purchase values
  (1, 'O1', 1, 2, '2025-05-10 09:00', 'D', 10.00),
  (2, 'O2', 1, 1, '2025-06-03 10:00', 'D', 10.00),
  (3, 'O3', 2, 1, '2025-06-30 14:30', 'D', 20.00),
  (4, 'O4', 3, 1, '2025-06-30 00:00', 'X', 5.00),
  (5, 'O5', 3, 3, '2025-08-12 12:00', 'D', 5.00),
  (6, 'O6', 2, 2, '2025-12-31 18:45', 'D', 7.00),
  (7, 'O7', 4, 1, '2025-08-31 23:10', 'X', 9.00);

-- Told apart by the purchase and the product, which is what the dictionary says. O2 has the same product on two lines.
create table purchase_line (id int primary key, purchase_id int not null references purchase, product_id int not null references product,
  quantity int not null, price numeric(12,2) not null);
insert into purchase_line values
  (1, 1, 1, 1, 100.00), (2, 1, 3, 1, 900.00), (3, 2, 1, 1, 100.00), (4, 2, 1, 1, 100.00), (5, 2, 4, 1, 400.00),
  (6, 3, 3, 2, 900.00), (7, 4, 4, 1, 400.00), (8, 5, 5, 3, 40.00), (9, 6, 2, 1, 50.00), (10, 7, 5, 1, 40.00);

-- The same lines once more, each with a number of its own.
create table item (id int primary key, purchase_id int not null references purchase, product_id int not null references product,
  quantity int not null, price numeric(12,2) not null, paid_cents int not null);
insert into item select id, purchase_id, product_id, quantity, price, (price * quantity * 5)::int from purchase_line;

create table ticket (id int primary key, ticket_no text not null, customer_id int not null references customer, opened_on date not null);
insert into ticket values (1, 'T1', 1, '2025-06-10'), (2, 'T2', 1, '2025-07-01'), (3, 'T3', 3, '2025-08-20');

create table payment (id int primary key, payment_no text not null, customer_id int not null references customer,
  paid_on date not null, way text not null, amount numeric(12,2) not null);
insert into payment values
  (1, 'Y1', 1, '2025-06-03', 'I', 600.00), (2, 'Y2', 1, '2025-06-20', 'O', 700.00), (3, 'Y3', 2, '2025-06-30', 'I', 300.00),
  (4, 'Y4', 3, '2025-08-12', 'I', 120.00), (5, 'Y5', 2, '2025-05-20', 'O', 100.00);

create table visit (id int primary key, customer_id int not null references customer, came_at timestamp not null, reason text not null);
insert into visit values (1, 1, '2025-06-03 09:00', 'L'), (2, 1, '2025-06-03 17:00', 'L'), (3, 2, '2025-06-04 11:00', 'R'), (4, 3, '2025-06-05 00:00', 'L');

-- Plans that differ in a sign only.
create table tariff (id int primary key, name text not null, fee numeric(12,2) not null);
insert into tariff values (1, 'M', 20), (2, 'M+', 30), (3, 'L', 40);

create table contract (id int primary key, contract_no text not null, customer_id int not null references customer,
  tariff_id int not null references tariff, began_on date not null, ended_on date);
insert into contract values
  (1, 'K1', 1, 1, '2024-02-01', null), (2, 'K2', 2, 2, '2024-05-01', '2025-04-30'), (3, 'K3', 3, 2, '2025-01-01', null),
  (4, 'K4', 4, 3, '2025-03-01', null), (5, 'K5', 2, 1, '2025-05-01', null);

-- Nothing but the number of the row tells two deliveries apart, and the dictionary says so by naming nothing.
create table delivery (id int primary key, purchase_id int not null references purchase, left_on date not null);
insert into delivery values (1, 1, '2025-05-12'), (2, 2, '2025-06-04'), (3, 2, '2025-06-04'), (4, 3, '2025-07-01');
create table parcel (id int primary key, parcel_no text not null, delivery_id int not null references delivery, kilos numeric(8,2) not null);
insert into parcel values (1, 'B1', 1, 3), (2, 'B2', 1, 60), (3, 'B3', 2, 1), (4, 'B4', 3, 35), (5, 'B5', 4, 120);

-- Names with a sign that Python takes for a letter and Postgres does not.
create table material (id int primary key, name text not null, price numeric(12,2) not null);
insert into material values (1, 'Cable 3x1.5 mm²', 2.50), (2, 'Pipe ½ inch', 4.00), (3, 'Cord', 1.00);
create table cut (id int primary key, cut_no text not null, material_id int not null references material, metres int not null, made_on date not null);
insert into cut values (1, 'S1', 1, 10, '2025-06-01'), (2, 'S2', 1, 20, '2025-06-02'), (3, 'S3', 2, 5, '2025-06-02'), (4, 'S4', 3, 7, '2025-07-01');

create table call (id int primary key, call_no text not null, customer_id int not null references customer, rang_at timestamp not null);
insert into call values (1, 'R1', 1, '2025-12-30 08:00'), (2, 'R2', 1, '2026-01-02 09:00'), (3, 'R3', 2, '2026-01-05 10:15');

-- Amounts written the way it is done in Oslo: a comma before the cents.
create table fine (id int primary key, fine_no text not null, customer_id int not null references customer, amount text not null, given_on date not null);
insert into fine values (1, 'F1', 1, '12,50', '2025-03-01'), (2, 'F2', 1, '7,50', '2025-04-01'), (3, 'F3', 2, '100,00', '2025-05-01');

-- A booking can be done, still to come or called off.
create table booking (id int primary key, booking_no text not null, customer_id int not null references customer, shop_id int not null references shop,
  set_for date not null, state text not null);
insert into booking values
  (1, 'A1', 1, 1, '2025-09-01', 'D'), (2, 'A2', 2, 1, '2026-02-01', 'P'), (3, 'A3', 3, 2, '2025-09-10', 'X'), (4, 'A4', 1, 2, '2025-10-01', 'D'),
  (5, 'A5', 4, 2, '2026-01-20', 'P'), (6, 'A6', 4, 1, '2025-11-01', 'D');

grant select on all tables in schema public to client_reader;
