"""Backup, apply, verify and roll back migration 010 (docs/PROACTIVE_PLAN.md, "Applying migration 010"). Run from the repo root.

  python deploy\\db\\migrate_010.py backup              read-only: nudge_history + users rows and the schema facts 010 touches, to
                                                        <home>\\Backups\\jarvis\\before-010-<YYYYMMDD-HHMMSS>.json (+ its SHA-256)
  python deploy\\db\\migrate_010.py apply --backup FILE  refuses unless FILE exists, is under an hour old and its hash matches; runs
                                                        010_notifications.sql in one transaction
  python deploy\\db\\migrate_010.py verify               read-only checks that everything 010 adds is there (exit 1 if not)
  python deploy\\db\\migrate_010.py rollback             runs rollback/010_notifications.sql (it refuses while chats are linked)

Reads DATABASE_URL from .env (never printed). Prints counts, names and hashes only, never row contents.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "backend" / "db" / "migrations" / "010_notifications.sql"
ROLLBACK = ROOT / "backend" / "db" / "migrations" / "rollback" / "010_notifications.sql"
BACKUPS = Path.home() / "Backups" / "jarvis"
MAX_BACKUP_AGE = dt.timedelta(hours=1)


SESSION_PORT = 5432      # Supabase session pooler; schema changes never go through the transaction pooler (:6543)


def session_url(values: dict) -> str:
    """MEM0_DATABASE_URL (the session pooler by convention) if set, else DATABASE_URL; refuses anything not on port 5432."""
    from urllib.parse import urlparse
    url = (values.get("MEM0_DATABASE_URL") or values.get("DATABASE_URL") or "").replace("postgresql+asyncpg://", "postgresql://")
    if not url:
        sys.exit("No MEM0_DATABASE_URL or DATABASE_URL in .env")
    port = urlparse(url).port
    print(f"database port: {port}")
    if port != SESSION_PORT:
        sys.exit(f"refusing: port {port} is not the session pooler ({SESSION_PORT})")
    return url


def connect(read_only: bool):
    import psycopg
    from dotenv import dotenv_values
    conn = psycopg.connect(session_url(dotenv_values(ROOT / ".env")), connect_timeout=15, prepare_threshold=None)
    conn.read_only = read_only
    return conn


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def backup() -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    out = BACKUPS / f"before-010-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    with connect(read_only=True) as conn, conn.cursor() as cur:
        cur.execute("SET statement_timeout = '60s'")
        data = {"taken_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "tables": {}, "schema": {}}
        for table in ("nudge_history", "users"):
            cur.execute(f"select to_jsonb(t) from public.{table} t")
            rows = [r[0] for r in cur.fetchall()]
            data["tables"][table] = rows
            cur.execute("select column_name, data_type, column_default from information_schema.columns where table_schema='public' "
                        "and table_name=%s order by ordinal_position", (table,))
            data["schema"][table] = [list(r) for r in cur.fetchall()]
        cur.execute("select indexname, indexdef from pg_indexes where schemaname='public' and tablename='nudge_history'")
        data["schema"]["nudge_history_indexes"] = [list(r) for r in cur.fetchall()]
        conn.rollback()
    out.write_text(json.dumps(data, default=str), encoding="utf-8")
    digest = sha256(out)
    out.with_suffix(".sha256").write_text(digest + "\n", encoding="utf-8")
    print(f"backup: {out}")
    print(f"rows: nudge_history={len(data['tables']['nudge_history'])} users={len(data['tables']['users'])}  sha256={digest}")
    return out


def check_backup(path: Path) -> None:
    if not path.is_file() or not re.fullmatch(r"before-010-\d{8}-\d{6}\.json", path.name):
        sys.exit(f"refusing: {path} is not a before-010 backup")
    age = dt.datetime.now() - dt.datetime.fromtimestamp(path.stat().st_mtime)
    if age > MAX_BACKUP_AGE:
        sys.exit(f"refusing: backup is {age} old (take a fresh one)")
    recorded = path.with_suffix(".sha256").read_text(encoding="utf-8").strip()
    if recorded != sha256(path):
        sys.exit("refusing: backup hash does not match its .sha256 file")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data["tables"].get("users"):
        sys.exit("refusing: backup has no users rows")


def run_file(path: Path) -> None:
    sql = path.read_text(encoding="utf-8-sig")
    with connect(read_only=False) as conn:
        conn.autocommit = True                       # the file has its own begin/commit; a failure rolls the whole file back
        conn.execute(sql)
    print(f"ran {path.name}")


def verify() -> bool:
    checks = {
        "telegram_links exists, RLS on": "select relrowsecurity from pg_class where oid = to_regclass('public.telegram_links')",
        "notification_deliveries exists, RLS on": "select relrowsecurity from pg_class where oid = to_regclass('public.notification_deliveries')",
        "anon/authenticated have no access": """select not exists (select 1 from information_schema.role_table_grants where table_schema='public'
              and table_name in ('telegram_links','notification_deliveries') and grantee in ('anon','authenticated'))""",
        "nudge_history.subject_key + local_date": """select count(*) = 2 from information_schema.columns where table_schema='public'
              and table_name='nudge_history' and column_name in ('subject_key','local_date')""",
        "unique index (partial)": """select indexdef like '%UNIQUE%' and indexdef like '%WHERE (subject_key IS NOT NULL)%' from pg_indexes
              where schemaname='public' and indexname='nudge_history_subject_day_uniq'""",
        "pair check": "select exists (select 1 from pg_constraint where conname = 'nudge_history_subject_day_pair')",
        "code_attempts capped at 5": "select exists (select 1 from pg_constraint where conname = 'telegram_links_code_spent')",
        "morning_nudge_time default 06:30": """select column_default like '''06:30%' from information_schema.columns where table_schema='public'
              and table_name='users' and column_name='morning_nudge_time'""",
        "no old row got a key": "select not exists (select 1 from public.nudge_history where subject_key is not null and delivered_at < now() - interval '1 hour')",
    }
    ok = True
    with connect(read_only=True) as conn, conn.cursor() as cur:
        for name, query in checks.items():
            cur.execute(query)
            row = cur.fetchone()
            passed = bool(row and row[0])
            ok &= passed
            print(f"{'PASS' if passed else 'FAIL'}  {name}")
        cur.execute("select count(*) from public.nudge_history"); print("nudge_history rows:", cur.fetchone()[0])
        conn.rollback()
    return ok


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup")
    apply_p = sub.add_parser("apply"); apply_p.add_argument("--backup", required=True, type=Path)
    sub.add_parser("verify")
    sub.add_parser("rollback")
    args = parser.parse_args(argv)
    if args.cmd == "backup":
        backup()
    elif args.cmd == "apply":
        check_backup(args.backup)
        run_file(MIGRATION)
        return 0 if verify() else 1
    elif args.cmd == "verify":
        return 0 if verify() else 1
    elif args.cmd == "rollback":
        run_file(ROLLBACK)
    return 0


if __name__ == "__main__":
    sys.exit(main())
