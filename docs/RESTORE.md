# Backup and restore (JARVIS database)

The Supabase project is on the Free plan: there are **no dashboard backups and no point-in-time recovery**. The only backups are the ones taken by hand
with this page. It is the only database, and it holds the owner's seeded memory.

**Never restore into production.** A restore always goes into a scratch target (a new, throwaway Supabase project or a local Postgres 17 with
pgvector), and the row counts are compared there. If production itself is ever damaged, stop and decide with the owner; this page does not cover
writing into production.

Backups contain personal data (conversations, memories, people, OAuth token rows). They live in `<home>\Backups\jarvis\`, outside the repo.
Never commit, upload, paste or print them.

---

## 1. What you need

- **PostgreSQL 17 client tools** (`pg_dump`, `psql`). The server is 17.x and `pg_dump` must be the same major version or newer.
  Windows: `winget install PostgreSQL.PostgreSQL.17` (or the EDB installer with only "Command Line Tools" ticked), then add
  `C:\Program Files\PostgreSQL\17\bin` to `PATH`. Check: `pg_dump --version`.
- Optional: the **Supabase CLI** (`supabase db dump`), which wraps `pg_dump` with Supabase's exclusions. Either route below works.
- The **session pooler** URL (port **5432**), never the transaction pooler (6543): `pg_dump` needs a session. Locally that is
  `MEM0_DATABASE_URL`, or `DATABASE_URL` in `.env` when it is the 5432 one. The URL contains the database password: read it into the
  environment, never onto the command line where it lands in shell history, and never echo it.

```powershell
# Load the session-pooler URL from the gitignored .env without printing it.
$line = Get-Content .env | Where-Object { $_ -match '^(MEM0_DATABASE_URL|DATABASE_URL)=' } | Sort-Object { $_ -notmatch '^MEM0' } | Select-Object -First 1
$env:PROD_DB = $line.Substring($line.IndexOf('=') + 1).Trim('"', "'")
if (([uri]($env:PROD_DB -replace '^postgres(ql)?://', 'http://')).Port -ne 5432) { throw 'not the session pooler (5432)' }
```

---

## 2. Take a full logical backup

One folder per backup, named by UTC time:

```powershell
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
$dir = "$HOME\Backups\jarvis\full-$stamp"
New-Item -ItemType Directory -Force $dir | Out-Null
```

### Route A: `pg_dump` (recommended)

```powershell
# Schema and data of the application schemas, in one consistent snapshot (pg_dump uses a single REPEATABLE READ transaction).
pg_dump --dbname=$env:PROD_DB --format=custom --no-owner --no-privileges `
  --schema=public --schema=vault --schema=cron `
  --file="$dir\jarvis.dump"
# The auth user rows (public.users.id has a foreign key to auth.users.id). Data only.
pg_dump --dbname=$env:PROD_DB --format=custom --data-only --table=auth.users --table=auth.identities --file="$dir\auth-users.dump"
```

- `public` holds everything JARVIS owns: users, conversations, messages, memories (`jarvis_memories`, Mem0), memory files, people,
  goals, nudges, deliveries, Telegram links, Google connections, LangGraph checkpoints, world state.
- `vault` holds the two job secrets (`jarvis_backend_url`, `jarvis_cron_secret`), encrypted with a key that **does not travel** with
  the dump. On a scratch project you create new ones (section 4).
- `cron` holds the `pg_cron` schedule. It is recreated from `deploy/vercel/pg_cron_jobs.sql`, `deploy/vercel/pg_cron_portfolio.sql` and
  migration 011 instead of restored, so a scratch project never calls the production API.

### Route B: Supabase CLI

```powershell
supabase db dump --db-url $env:PROD_DB -f "$dir\roles.sql" --role-only
supabase db dump --db-url $env:PROD_DB -f "$dir\schema.sql"
supabase db dump --db-url $env:PROD_DB -f "$dir\data.sql" --use-copy --data-only
```

### Either route: record the row counts and hashes, in the same folder

Exact counts of every table in `public`, read-only:

```powershell
$counts = @'
select table_name,
       (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', table_schema, table_name), false, true, '')))[1]::text::bigint as row_count
from information_schema.tables
where table_schema = 'public' and table_type = 'BASE TABLE'
order by table_name;
'@
psql $env:PROD_DB --no-psqlrc --set=ON_ERROR_STOP=1 --tuples-only --no-align --field-separator=',' -c "set default_transaction_read_only = on;" -c $counts |
  Out-File -Encoding utf8 "$dir\row-counts.csv"
Get-ChildItem $dir -File | Get-FileHash -Algorithm SHA256 | ForEach-Object { "$($_.Hash.ToLower())  $(Split-Path $_.Path -Leaf)" } |
  Out-File -Encoding utf8 "$dir\SHA256SUMS"
Remove-Item Env:\PROD_DB
```

The counts are taken a moment after the dump, so a busy table (`checkpoints`, `nudge_history`, `api_usage`) can differ by a few rows.
Take the backup when nothing is running (no voice call, no chat, outside the 5-minute reminder job if you can), or note which tables moved.

A backup is not proven until it has been restored once (sections 3–5). Do that the first time and after any schema change.

---

## 3. Make a scratch target

Pick one. Neither is production; check that before every restore (section 4, first block).

- **Scratch Supabase project:** a new project in the dashboard (Free plan allows two), same region is not needed. Enable the
  `vector`, `pg_cron`, `pg_net`, `pgcrypto`, `uuid-ossp` extensions (Database > Extensions). Copy its **session pooler** URL.
- **Local Postgres 17 + pgvector:** e.g. Docker `pgvector/pgvector:pg17`. `pg_cron`, `pg_net` and `vault` are Supabase extensions and
  will not exist locally: restore `public` only (`pg_restore --schema=public`) and expect the errors noted below.

```powershell
$env:SCRATCH_DB = Read-Host 'Scratch session-pooler URL' -AsSecureString | ForEach-Object { [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($_)) }
```

---

## 4. Restore into the scratch target

**Refuse production first.** On Supabase poolers the database user is `postgres.<project-ref>`; on a direct connection the host is
`db.<project-ref>.supabase.co`. This takes production's project ref from `.env` and stops if the scratch URL mentions it anywhere
(two projects in one region share the same pooler host, so the host alone proves nothing):

```powershell
$prodLine = Get-Content .env | Where-Object { $_ -match '^(MEM0_DATABASE_URL|DATABASE_URL)=' } | Select-Object -First 1
$prod = [uri](($prodLine.Substring($prodLine.IndexOf('=') + 1).Trim('"', "'")) -replace '^postgres(ql)?://', 'http://')
$prodRef = ($prod.UserInfo.Split(':')[0] -split '\.', 2)[1]
if (-not $prodRef -and $prod.Host -match '^db\.([a-z0-9]+)\.supabase\.co$') { $prodRef = $Matches[1] }
if (-not $prodRef) { throw 'Could not read the production project ref; not restoring.' }
$scratch = [uri]($env:SCRATCH_DB -replace '^postgres(ql)?://', 'http://')
if ("$($scratch.UserInfo.Split(':')[0])@$($scratch.Host)" -match [regex]::Escape($prodRef)) {
  throw 'REFUSED: the scratch URL points at the production project.'
}
Remove-Variable prodLine, prod
```

### Route A restore

```powershell
$dir = "$HOME\Backups\jarvis\full-<stamp>"
# 1. auth user rows first, so public.users' foreign key holds. On a scratch Supabase project auth.users exists already.
pg_restore --dbname=$env:SCRATCH_DB --data-only --no-owner --disable-triggers "$dir\auth-users.dump"
# 2. schema + data of public only (vault and cron are recreated, not restored).
pg_restore --dbname=$env:SCRATCH_DB --schema=public --no-owner --no-privileges --exit-on-error "$dir\jarvis.dump"
```

`--disable-triggers` on step 1 stops Supabase's `on_auth_user_created` trigger from inserting a second `public.users` row before step 2.
If `pg_restore` stops on an object that already exists in a fresh Supabase project (an extension, a Supabase-managed function), drop
`--exit-on-error`, let it finish, and read every error: only "already exists" on objects Supabase created itself is acceptable.

### Route B restore (Supabase CLI dumps)

```powershell
psql $env:SCRATCH_DB --single-transaction --set=ON_ERROR_STOP=1 --file "$dir\roles.sql" --file "$dir\schema.sql" `
  --command 'SET session_replication_role = replica' --file "$dir\data.sql"
```

Check whether `data.sql` contains `auth.users` rows (`Select-String -Path "$dir\data.sql" -Pattern 'COPY "auth"."users"' -SimpleMatch`). If it
does not, insert a stub `auth.users` row with the owner's id (from `public.users`) before loading `data.sql`, or the foreign key fails.

### After either restore

- Re-apply what the dump deliberately left out, **pointing at nothing real**: do not create the vault secrets or the cron jobs on a scratch
  project unless you are testing them, and then only with a scratch API URL. A scratch project with production's `jarvis_backend_url`
  would call the production API every minute.
- Never point the deployed API or the voice worker at the scratch project.

---

## 5. Check the restore: row counts must match

Run the same count query (`$counts`, defined in section 2; define it again in a new shell) on the scratch target and compare with the file
taken at backup time:

```powershell
psql $env:SCRATCH_DB --no-psqlrc --set=ON_ERROR_STOP=1 --tuples-only --no-align --field-separator=',' -c $counts | Out-File -Encoding utf8 "$dir\row-counts-restored.csv"
$a = Import-Csv "$dir\row-counts.csv" -Header table, rows
$b = Import-Csv "$dir\row-counts-restored.csv" -Header table, rows
Compare-Object $a $b -Property table, rows | Format-Table
```

No output from `Compare-Object` means every table and count matches. Any line is a table that is missing, extra, or a different size: the
backup is not proven until it is explained. Also confirm `SHA256SUMS` still matches the files (`Get-FileHash`) so the backup on disk is the
one that was tested.

Spot checks that need no message text: `select count(*) from public.jarvis_memories where vector is null` (expect 0);
`select max(created_at) from public.messages` (close to the backup time).

When done, delete the scratch project or container. It holds a full copy of personal data.

---

## Smaller backups used before a change

Before a migration, `deploy/db/migrate_010.py backup` writes a JSON copy of only the tables that migration touches, with its sha256, to the
same folder. That is a targeted undo for one change, not a full backup. Take a full backup (section 2) as well before anything that could lose
data across tables.
