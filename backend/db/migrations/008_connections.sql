-- Generic Connections layer (Gmail, Calendar, Drive first). APPLIED to the live database between 2026-12-03 (file added) and 2026-12-09
-- (rows in use); the exact apply date was not recorded.
-- NEW table only; nothing existing is altered or deleted. The one secret is the OAuth refresh token, encrypted by the API with a key derived
-- from PORTFOLIO_TOKEN_KEY (HKDF, one context per provider) before it is stored: the database never holds it in the clear.
-- The LivePortfolio connection keeps its own table (portfolio_oauth, 0 rows when this was written): it uses dynamic client registration and
-- is waiting on its first consent, so it is deliberately not moved.
-- Follows CLAUDE.md "Database safety": RLS on, every privilege revoked from anon and authenticated, service role only.

begin;

create table if not exists public.connections (
    id                    uuid primary key default gen_random_uuid(),
    user_id               uuid not null references public.users(id) on delete cascade,
    provider              text not null,          -- google_gmail | google_calendar | google_drive (one row per service, own consent)
    scopes                text not null default '',
    refresh_token_enc     text,                   -- Fernet token; null until connected, cleared on revoke
    account_email         text,                   -- shown in Settings; read from the ID token before anything is stored
    status                text not null default 'pending',   -- pending | connected | needs_reconnect
    pending_state         text unique,            -- single-use OAuth state (10 minutes)
    pending_verifier_enc  text,                   -- encrypted PKCE verifier
    pending_expires_at    timestamptz,
    connected_at          timestamptz,
    last_error            text,                   -- short reason, never a token
    created_at            timestamptz not null default now(),
    updated_at            timestamptz not null default now(),
    unique (user_id, provider)
);

alter table public.connections enable row level security;
revoke all on public.connections from anon, authenticated;

commit;

-- ROLLBACK (derived from nothing the user wrote; the table only holds connection state):
--   begin; drop table if exists public.connections; commit;
