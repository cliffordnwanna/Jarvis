# Sends the backend's environment variables to the Vercel BACKEND project (run from the repo root,
# after `npx vercel link`). Reads values from your local .env and pipes them straight into the Vercel
# CLI: values are never printed. Prints variable NAMES only.
#   .\deploy\vercel\push-env.ps1 -Target preview -FrontendOrigin https://<frontend-preview-url>
param(
  [ValidateSet('preview', 'production')] [string]$Target = 'preview',
  [Parameter(Mandatory)] [string]$FrontendOrigin
)
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 pipes to native commands as UTF-8 WITH a byte-order mark by default, which gets stored
# as part of every value (e.g. "﻿1"). Force BOM-less UTF-8 for the pipe.
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
if (-not (Test-Path .env)) { throw 'Run from the repo root (.env not found).' }

$envMap = @{}
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$') { $envMap[$Matches[1]] = $Matches[2].Trim('"', "'") }
}

# CRON_SECRET: created once, stored outside the repo, never printed.
$secretFile = Join-Path $HOME '.jarvis\cron_secret'
if (-not (Test-Path $secretFile)) {
  New-Item -ItemType Directory -Force (Split-Path $secretFile) | Out-Null
  $bytes = New-Object byte[] 36
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  [IO.File]::WriteAllText($secretFile, [Convert]::ToBase64String($bytes))
}

$set = [ordered]@{}
foreach ($k in 'OPENAI_API_KEY','SUPABASE_URL','SUPABASE_ANON_KEY','SUPABASE_SERVICE_ROLE_KEY',
               'LIVEKIT_URL','LIVEKIT_API_KEY','LIVEKIT_API_SECRET','TOMTOM_API_KEY','TAVILY_API_KEY') {
  if ($envMap[$k]) { $set[$k] = $envMap[$k] } else { Write-Warning "not in .env, skipped: $k" }
}
$session = $envMap['DATABASE_URL']
if (-not $session -or $session -notmatch ':5432/') { throw 'DATABASE_URL (session pooler :5432) not found in .env' }
$set['DATABASE_URL']      = $session -replace ':5432/', ':6543/'   # transaction pooler for the app
$set['MEM0_DATABASE_URL'] = $session                                # Mem0 needs the session pooler (prepared statements)
$set['DB_DISABLE_PREPARE'] = '1'
$set['DB_POOL_MIN'] = '1'
$set['DB_POOL_MAX'] = '2'
$set['DISABLE_INPROCESS_SCHEDULER'] = '1'
$set['EXTRA_CORS_ORIGINS'] = $FrontendOrigin
$set['APP_ENV'] = 'production'
$set['CRON_SECRET'] = (Get-Content $secretFile -Raw).Trim()

foreach ($name in $set.Keys) {
  # --force overwrites an existing value. If the CLI asks for a Git branch, press Enter (all branches).
  # Native stderr (CLI banners/hints) must not be fatal: judge success by the exit code.
  $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  # --value instead of piping: Windows PowerShell 5.1 pipes add a hidden BOM that ends up inside the stored value.
  # (The value is on this process's command line only for the instant the CLI runs; it is never printed.)
  npx vercel env add $name $Target --value $set[$name] --force --yes 2>&1 | Out-Null
  $code = $LASTEXITCODE; $ErrorActionPreference = $prev
  if ($code -ne 0) { throw "vercel env add failed for $name (exit $code)" }
  Write-Host "set $name ($Target)"
}
Write-Host "Done. CRON_SECRET is stored in $secretFile (needed once for deploy\vercel\pg_cron_jobs.sql)."
