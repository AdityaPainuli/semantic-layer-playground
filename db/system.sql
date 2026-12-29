-- Our own Postgres. Packs, what was read from documents, and a log of every model call and answer.
-- There is no table per class: a new kind of record needs no new table here.

create schema if not exists views;

-- ---------- packs: the ontology, the mappings and the access rules ----------

create table if not exists pack_revisions (
  sha256 text primary key,
  kind text not null,
  id text not null,
  version text not null,
  pack jsonb not null,
  created_at timestamptz not null default now(),
  unique (kind, id, version)
);
create table if not exists pack_signatures (
  sha256 text not null references pack_revisions,
  signer text not null,
  record_sha256 text not null,          -- the onboarding record the signer looked at
  public_key text not null,
  signature text not null,
  signed_at timestamptz not null default now(),
  primary key (sha256, signer)
);
create table if not exists workspace_installs (
  workspace text not null,
  kind text not null,
  id text not null,
  sha256 text not null references pack_revisions,
  installed_at timestamptz not null default now(),
  primary key (workspace, kind, id)
);

-- ---------- onboarding: what was seen, suggested, tested and answered ----------

create table if not exists onboarding_records (
  source text primary key,
  stage text not null,
  record jsonb not null,
  updated_at timestamptz not null default now()
);

-- ---------- sources, and the values read from documents ----------

create table if not exists sources (
  id text primary key,
  connector text not null,
  mode text not null,                   -- live: read when asked. on_change: read once, stored here
  snapshot jsonb,                       -- what the source looked like when its mapping was signed
  registered_at timestamptz not null default now()
);
create table if not exists files (
  sha256 text primary key,
  source text not null references sources,
  name text not null,
  status text not null,                 -- read, held or gone
  reasons jsonb not null default '[]',
  mapping text references pack_revisions,
  read_at timestamptz not null default now()
);
create table if not exists passages (
  file text not null references files,
  page int not null,
  text text not null,
  primary key (file, page)
);
create table if not exists records (
  id bigint generated always as identity primary key,
  class text not null,
  identity text not null,
  unique (class, identity)
);
-- One value, said by one document, with the place it was read from.
create table if not exists record_assertions (
  id bigint generated always as identity primary key,
  record bigint not null references records,
  file text not null references files,
  word text not null,
  value text not null,
  page int not null,
  quote text not null,
  box real[] not null,
  matched_by text not null,
  trust int not null,
  mapping text not null references pack_revisions,
  created_at timestamptz not null default now(),
  withdrawn_at timestamptz              -- set when a newer mapping reads the same file again
);
create index if not exists record_assertions_current on record_assertions (record, file) where withdrawn_at is null;
create table if not exists record_links (
  record bigint not null references records,
  ref text not null,
  to_record bigint not null references records,
  file text not null references files,
  primary key (record, ref, file)
);

-- ---------- logs ----------

create table if not exists model_runs (
  id bigint generated always as identity primary key,
  job text not null,
  prompt_sha256 text not null,
  data_class text not null,
  replayed boolean not null,
  seconds numeric not null,
  tokens_out int,
  at timestamptz not null default now()
);
create table if not exists fact_reads (
  id bigint generated always as identity primary key,
  actor text not null,
  role text not null,
  purpose text not null,
  class text not null,
  words text[] not null,
  only_rows text,                       -- the row rule that was applied, if any
  at timestamptz not null default now()
);
create table if not exists decision_receipts (
  id bigint generated always as identity primary key,
  actor text not null,
  question text not null,
  request jsonb not null,
  answer jsonb not null,
  packs jsonb not null,                 -- the exact versions this answer depends on
  at timestamptz not null default now()
);
-- One id per question. It ties these rows together, and its trace in MLflow has the same one.
alter table model_runs add column if not exists question_id uuid;
alter table model_runs add column if not exists tokens_in int;
alter table model_runs add column if not exists model text;
alter table fact_reads add column if not exists question_id uuid;
alter table decision_receipts add column if not exists question_id uuid;

-- ---------- the role a query of the model runs as ----------
-- It gets the right to read the temporary tables of one question, for as long as they are there. Nothing else is ever granted.
do $$ begin
  create role semlayer_query nologin;
exception when duplicate_object or unique_violation then null;
end $$;
