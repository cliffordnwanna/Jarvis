# Builds the secrets file for the LiveKit Cloud voice worker, OUTSIDE the repo, from your local .env.
# Prints names only. Delete the file after `lk agent create`:  Remove-Item $env:TEMP\jarvis-worker.secrets
# LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET are deliberately excluded: LiveKit injects them.
$ErrorActionPreference = 'Stop'
if (-not (Test-Path .env)) { throw 'Run from the repo root (.env not found).' }
$envMap = @{}
Get-Content .env | ForEach-Object {
  if ($_ -match '^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$') { $envMap[$Matches[1]] = $Matches[2].Trim('"', "'") }
}
$out = Join-Path $env:TEMP 'jarvis-worker.secrets'
$lines = @()
foreach ($k in 'OPENAI_API_KEY','DEEPGRAM_API_KEY','SUPABASE_URL','SUPABASE_ANON_KEY','SUPABASE_SERVICE_ROLE_KEY',
               'DATABASE_URL','TOMTOM_API_KEY','TAVILY_API_KEY') {
  if ($envMap[$k]) { $lines += "$k=$($envMap[$k])"; Write-Host "included $k" } else { Write-Warning "not in .env, skipped: $k" }
}
# Optional model overrides (code defaults live in backend/models.py): include only if set in .env
foreach ($k in 'JARVIS_CHAT_MODEL','JARVIS_BACKGROUND_MODEL','JARVIS_MEMORY_MODEL') {
  if ($envMap[$k]) { $lines += "$k=$($envMap[$k])"; Write-Host "included $k" }
}
# Connectors (Google Drive/Gmail/Calendar and LivePortfolio reads in voice). All four or none: the tools only register when they are present.
# PORTFOLIO_TOKEN_KEY must be the SAME value as in the API project, or the stored tokens cannot be decrypted. The API keeps these as
# sensitive variables that cannot be read back, so they must be in .env here (copy them from where you saved them).
foreach ($k in 'GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','PORTFOLIO_TOKEN_KEY') {
  if ($envMap[$k]) { $lines += "$k=$($envMap[$k])"; Write-Host "included $k" } else { Write-Warning "not in .env, skipped: $k (voice will not have its connector tools)" }
}
$lines += 'JARVIS_PORTFOLIO=1'; Write-Host 'included JARVIS_PORTFOLIO'
$lines += 'APP_ENV=production'; Write-Host 'included APP_ENV'
[IO.File]::WriteAllText($out, ($lines -join "`n") + "`n")
Write-Host "Wrote $out"
