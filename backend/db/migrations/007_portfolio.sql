-- LivePortfolio integration (read path). NEW tables only; nothing existing is altered, nothing is deleted.
-- Everything here is a DERIVED cache of the owner's public portfolio plus one secret (the OAuth refresh token, encrypted by the API
-- with PORTFOLIO_TOKEN_KEY before it is stored: the database never holds it in the clear). Safe to drop: see ROLLBACK at the bottom.
-- Follows CLAUDE.md "Database safety": RLS on, all privileges revoked from anon and authenticated, service role only.

begin;

create table if not exists public.portfolio_snapshots (
    id            uuid primary key default gen_random_uuid(),
    user_id       uuid not null references public.users(id) on delete cascade,
    version       integer not null,
    content       jsonb not null,            -- PII-stripped (no email, phone or WhatsApp)
    content_hash  text not null,
    fetched_at    timestamptz not null default now(),
    unique (user_id, version)
);

create table if not exists public.portfolio_sync_state (
    user_id         uuid primary key references public.users(id) on delete cascade,
    last_version    integer,
    last_synced_at  timestamptz,
    last_error      text,                    -- short reason, never a token or portfolio text
    updated_at      timestamptz not null default now()
);

-- Derived chunks, replaced wholesale on each version change. ~20-40 rows per user, so retrieval embeds the query and ranks them
-- in the API (no pgvector index or RPC needed). `embedding` is the text-embedding-3-small vector as a JSON array.
create table if not exists public.portfolio_chunks (
    id            uuid primary key default gen_random_uuid(),
    user_id       uuid not null references public.users(id) on delete cascade,
    chunk_id      text not null,             -- stable: portfolio:project:<slug>
    section       text not null,
    portfolio_version integer not null,
    source        text not null default 'portfolio',
    content       text not null,
    content_hash  text not null,
    embedding     jsonb,
    created_at    timestamptz not null default now(),
    unique (user_id, chunk_id)
);

-- One row per user. refresh_token_enc is Fernet ciphertext. client_id / client_secret_enc are the OAuth client JARVIS registered.
create table if not exists public.portfolio_oauth (
    user_id            uuid primary key references public.users(id) on delete cascade,
    client_id          text not null,
    client_secret_enc  text,
    refresh_token_enc  text,
    pending_state      text,                 -- the OAuth `state` of an authorisation in progress (single use)
    pending_verifier_enc text,               -- PKCE verifier of that authorisation, encrypted
    pending_expires_at timestamptz,
    connected_at       timestamptz,
    updated_at         timestamptz not null default now()
);

alter table public.portfolio_snapshots  enable row level security;
alter table public.portfolio_sync_state enable row level security;
alter table public.portfolio_chunks     enable row level security;
alter table public.portfolio_oauth      enable row level security;

revoke all on public.portfolio_snapshots, public.portfolio_sync_state, public.portfolio_chunks, public.portfolio_oauth from anon, authenticated;

commit;

-- ROLLBACK (derived data and one re-creatable connection; safe):
-- begin;
-- drop table if exists public.portfolio_oauth, public.portfolio_chunks, public.portfolio_sync_state, public.portfolio_snapshots;
-- commit;
