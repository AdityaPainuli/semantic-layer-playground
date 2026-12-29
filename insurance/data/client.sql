-- The client's database: the insurance set of data.world, see NOTICE.md. Made by make_data.py.
drop table if exists claim, claim_amount, loss_payment, loss_reserve, expense_payment, expense_reserve, claim_coverage, policy_coverage_detail, policy, policy_amount, agreement_party_role, premium, catastrophe cascade;

create table claim (
  claim_identifier int,
  catastrophe_identifier int,
  claim_description varchar(5000),
  claims_made_date timestamp,
  company_claim_number varchar(20),
  company_subclaim_number varchar(5),
  insurable_object_identifier int,
  occurrence_identifier int,
  entry_into_claims_made_program_date timestamp,
  claim_open_date timestamp,
  claim_close_date timestamp,
  claim_reopen_date timestamp,
  claim_status_code varchar(5),
  claim_reported_date timestamp,
  primary key (claim_identifier));
insert into claim (claim_identifier, catastrophe_identifier, company_claim_number, insurable_object_identifier, occurrence_identifier, claim_open_date, claim_close_date) values
  ('1', '4', '12312701', '1', '1', '2019-01-15', '2019-01-31'),
  ('2', '4', '12312702', '2', '2', '2019-06-02', '2019-06-27');

create table claim_amount (
  claim_amount_identifier bigint,
  claim_identifier int,
  claim_offer_identifier int,
  amount_type_code varchar(20),
  event_date timestamp,
  claim_amount decimal(15,2),
  insurance_type_code char(1),
  primary key (claim_amount_identifier));
insert into claim_amount (claim_amount_identifier, claim_identifier, claim_amount) values
  ('1', '1', '1000'),
  ('2', '1', '1100'),
  ('3', '1', '1200'),
  ('4', '1', '1300'),
  ('5', '2', '2100'),
  ('6', '2', '2200'),
  ('7', '2', '2300'),
  ('8', '2', '2400');

create table loss_payment (
  claim_amount_identifier bigint,
  primary key (claim_amount_identifier));
insert into loss_payment (claim_amount_identifier) values
  ('3'),
  ('7');

create table loss_reserve (
  claim_amount_identifier bigint,
  primary key (claim_amount_identifier));
insert into loss_reserve (claim_amount_identifier) values
  ('1'),
  ('5');

create table expense_payment (
  claim_amount_identifier bigint,
  primary key (claim_amount_identifier));
insert into expense_payment (claim_amount_identifier) values
  ('4'),
  ('8');

create table expense_reserve (
  claim_amount_identifier bigint,
  primary key (claim_amount_identifier));
insert into expense_reserve (claim_amount_identifier) values
  ('2'),
  ('6');

create table claim_coverage (
  claim_identifier int,
  effective_date timestamp,
  policy_coverage_detail_identifier int,
  primary key (claim_identifier, effective_date, policy_coverage_detail_identifier));
insert into claim_coverage (claim_identifier, effective_date, policy_coverage_detail_identifier) values
  ('1', '2019-01-01', '5'),
  ('2', '2019-01-01', '5');

create table policy_coverage_detail (
  effective_date timestamp,
  policy_coverage_detail_identifier int,
  coverage_identifier int,
  insurable_object_identifier int,
  policy_identifier int,
  coverage_part_code varchar(20),
  coverage_description varchar(2000),
  expiration_date timestamp,
  coverage_inclusion_exclusion_code char(1),
  primary key (effective_date, policy_coverage_detail_identifier));
insert into policy_coverage_detail (effective_date, policy_coverage_detail_identifier, insurable_object_identifier, policy_identifier, expiration_date) values
  ('2015-01-01', '1', '1', '1', '2015-12-31'),
  ('2016-01-01', '2', '1', '1', '2016-12-31'),
  ('2017-01-01', '3', '1', '1', '2017-12-31'),
  ('2018-01-01', '4', '1', '1', '2018-12-31'),
  ('2019-01-01', '5', '1', '1', '2019-12-31'),
  ('2019-06-01', '6', '2', '2', '2020-05-31');

create table policy (
  policy_identifier int,
  effective_date timestamp,
  expiration_date timestamp,
  policy_number varchar(50),
  status_code varchar(20),
  geographic_location_identifier int,
  primary key (policy_identifier));
insert into policy (policy_identifier, effective_date, expiration_date, policy_number) values
  ('1', '2015-01-01', '2019-12-31', '31003000336'),
  ('2', '2019-06-01', '2020-05-31', '31003000337');

create table policy_amount (
  policy_amount_identifier bigint,
  geographic_location_identifier int,
  policy_identifier int,
  effective_date timestamp,
  amount_type_code varchar(5),
  earning_begin_date timestamp,
  earning_end_date timestamp,
  policy_coverage_detail_identifier int,
  policy_amount decimal(15,2),
  insurable_object_identifier int,
  insurance_type_code char(1),
  primary key (policy_amount_identifier));
insert into policy_amount (policy_amount_identifier, policy_identifier, effective_date, amount_type_code, policy_coverage_detail_identifier, policy_amount) values
  ('1', '1', '2015-01-01', null, '1', '1000000'),
  ('2', '1', '2015-01-01', 'Year', '1', '15000'),
  ('3', '1', '2016-01-01', null, '2', '1000000'),
  ('4', '1', '2016-01-01', 'Year', '2', '16000'),
  ('5', '1', '2017-01-01', null, '3', '1000000'),
  ('6', '1', '2017-01-01', 'Year', '3', '17000'),
  ('7', '1', '2018-01-01', null, '4', '1000000'),
  ('8', '1', '2018-01-01', 'Year', '4', '18000'),
  ('9', '1', '2019-01-01', null, '5', '1000000'),
  ('10', '1', '2019-01-01', 'Year', '5', '20000'),
  ('11', '2', '2019-06-01', null, '6', '600000'),
  ('12', '2', '2019-06-01', 'Year', '6', '12000');

create table agreement_party_role (
  agreement_identifier int,
  party_identifier bigint,
  party_role_code varchar(20),
  effective_date timestamp,
  expiration_date timestamp,
  primary key (agreement_identifier, party_identifier, party_role_code));
insert into agreement_party_role (agreement_identifier, party_identifier, party_role_code) values
  ('1', '1', 'PH'),
  ('1', '2', 'AG'),
  ('2', '1', 'PH'),
  ('2', '2', 'AG');

create table premium (
  policy_amount_identifier bigint,
  primary key (policy_amount_identifier));
insert into premium (policy_amount_identifier) values
  ('2'),
  ('4'),
  ('6'),
  ('8'),
  ('10'),
  ('12');

create table catastrophe (
  catastrophe_identifier int,
  catastrophe_type_code varchar(20),
  catastrophe_name varchar(100),
  industry_catastrophe_code varchar(20),
  company_catastrophe_code varchar(20),
  primary key (catastrophe_identifier));
insert into catastrophe (catastrophe_identifier, catastrophe_name) values
  ('1', 'Hurricane'),
  ('2', 'Tornado'),
  ('3', 'Flood'),
  ('4', 'Fire');

-- The links they declare. Links to tables that are not in the set are left out.
alter table claim add foreign key (catastrophe_identifier) references catastrophe(catastrophe_identifier);
alter table claim_amount add foreign key (claim_identifier) references claim(claim_identifier);
alter table claim_coverage add foreign key (claim_identifier) references claim(claim_identifier);
alter table claim_coverage add foreign key (effective_date,policy_coverage_detail_identifier) references policy_coverage_detail(effective_date,policy_coverage_detail_identifier);
alter table policy_amount add foreign key (effective_date,policy_coverage_detail_identifier) references policy_coverage_detail(effective_date,policy_coverage_detail_identifier);
alter table policy_amount add foreign key (policy_identifier) references policy(policy_identifier);
alter table premium add foreign key (policy_amount_identifier) references policy_amount(policy_amount_identifier);

grant usage on schema public to client_reader;
grant select on all tables in schema public to client_reader;
