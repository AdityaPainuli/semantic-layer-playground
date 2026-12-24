-- The client's database, in the client's own words. Two links are declared, four are not.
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

insert into members values
  (1, 'Anita Rao', '90000 11111'),
  (2, 'Vikram Rao', '90000 22222'),
  (3, 'Leela Rao', null);

insert into vendors values
  (1, 'Kaveri Volt', 'E'),
  (2, 'Skylark Mobile', 'M'),
  (3, 'Nimbus Fibernet', 'N'),
  (4, 'Sahya Water', 'W'),
  (5, 'Corner Grocer', 'O'),
  (6, 'Tulsi Gas', 'G');

insert into connections values
  (1, 1, 1, '4417229118', '2019-04-01'),
  (2, 1, 3, '4417230562', '2020-04-02'),
  (3, 2, 1, '9100881907', '2021-04-03'),
  (4, 3, 2, 'NF204417', '2022-04-04'),
  (5, 4, 1, 'RR0078213', '2023-04-05');

insert into inv_mst values
  (2001, 1, 'KV-2607-9118', '2026-07-01', '2026-07-31', '2026-08-15', '1642.00', 'INR', '2026-08-01 09:00:00'),
  (2002, 1, 'KV-2608-9118', '2026-08-01', '2026-08-31', '2026-09-15', '1718.00', 'INR', '2026-09-01 09:01:00'),
  (2003, 1, 'KV-2609-9118', '2026-09-01', '2026-09-30', '2026-10-15', '1595.00', 'INR', '2026-10-01 09:02:00'),
  (2004, 1, 'KV-2610-9118', '2026-10-01', '2026-10-31', '2026-11-15', '1759.00', 'INR', '2026-11-01 09:03:00'),
  (2005, 2, 'KV-2609-0562', '2026-09-01', '2026-09-30', '2026-10-15', '912.00', 'INR', '2026-10-01 09:04:00'),
  (2006, 3, 'SM-1907-0926', '2026-08-07', '2026-09-06', '2026-09-26', '589.00', 'INR', '2026-09-12 09:05:00'),
  (2007, 3, 'SM-1907-1026', '2026-09-07', '2026-10-06', '2026-10-26', '589.00', 'INR', '2026-10-12 09:06:00'),
  (2008, 3, 'SM-1907-1126', '2026-10-07', '2026-11-06', '2026-11-26', '731.60', 'INR', '2026-11-12 09:07:00'),
  (2009, 3, 'SM-1907-1226', '2026-11-07', '2026-12-06', '2026-12-26', '589.00', 'INR', '2026-12-12 09:08:00'),
  (2010, 4, 'NF/26/09/4417', '2026-09-01', '2026-09-30', '2026-09-28', '1179.00', 'INR', '2026-09-14 09:09:00'),
  (2011, 4, 'NF/26/12/4417', '2026-12-01', '2026-12-31', '2026-12-28', '1179.00', 'INR', '2026-12-14 09:10:00'),
  (2012, 5, 'SW-0815-8213', '2026-06-16', '2026-08-15', '2026-09-05', '640.00', 'INR', '2026-08-22 09:11:00'),
  (2013, 5, 'SW-1015-8213', '2026-08-16', '2026-10-15', '2026-11-05', '655.00', 'INR', '2026-10-22 09:12:00'),
  (2014, 5, 'SW-1215-8213', '2026-10-16', '2026-12-15', '2027-01-05', '668.00', 'INR', '2026-12-22 09:13:00');

insert into txn values
  (9001, '2026-08-11', '1642.00', 1, 1, 'upi', null),
  (9002, '2026-09-03', '640.00', 4, 1, 'upi', null),
  (9003, '2026-09-09', '1718.00', 1, 1, 'upi', null),
  (9004, '2026-09-20', '589.00', 2, 1, 'card', null),
  (9005, '2026-09-22', '1310.00', 5, 1, 'card', null),
  (9006, '2026-09-25', '1179.00', 3, 2, 'card', null),
  (9007, '2026-10-10', '912.00', 1, 1, 'upi', null),
  (9008, '2026-10-14', '1595.00', 1, 2, 'upi', null),
  (9009, '2026-10-15', '512.00', 6, 1, 'upi', null),
  (9010, '2026-10-21', '589.00', 2, 1, 'card', null),
  (9011, '2026-10-21', '399.00', 2, 2, 'card', null),
  (9012, '2026-10-27', '1179.00', 3, 2, 'card', null),
  (9013, '2026-10-30', '872.00', 5, 2, 'card', null),
  (9014, '2026-11-04', '655.00', 4, 2, 'upi', null),
  (9015, '2026-11-12', '1759.00', 1, 1, 'upi', 'KV-2610-9118'),
  (9016, '2026-11-12', '948.00', 1, 1, 'upi', 'KV-2610-0562'),
  (9017, '2026-11-17', '498.00', 6, 3, 'cash', null),
  (9018, '2026-11-24', '399.00', 2, 2, 'card', null),
  (9019, '2026-11-25', '731.60', 2, 1, 'card', null),
  (9020, '2026-11-26', '1179.00', 3, 1, 'card', null),
  (9021, '2026-12-14', '1000.00', 1, 3, 'cash', null),
  (9022, '2026-12-19', '1455.00', 5, 1, 'card', null);

insert into app_log values
  (1, '2026-12-01 08:00:00', 'info', 'nightly backup done'),
  (2, '2026-12-02 08:00:00', 'warn', 'disk 81% full');

grant usage on schema public to client_reader;
grant select on all tables in schema public to client_reader;
