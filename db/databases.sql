create database system;
create database client;
-- The only login the connector gets on the client's side: read only, and no long queries.
create role client_reader login password 'reader';
alter role client_reader set default_transaction_read_only = on;
alter role client_reader set statement_timeout = '5s';
