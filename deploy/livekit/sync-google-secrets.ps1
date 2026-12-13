# Gives the LiveKit voice worker the SAME Google OAuth client as the API (Vercel project jarvis-api).
#
# Why: a refresh token only works with the client that issued it. The API issued the stored Gmail/Calendar/Drive tokens with its
# GOOGLE_CLIENT_ID/SECRET. If the worker holds a different pair, every voice Google call is refused (and, before the fix in
# backend/connections/google.py, that refusal deleted the stored token).
#
# Why it asks instead of reading Vercel: both variables are "Sensitive" in Vercel, so `vercel env pull` returns the placeholder
# "[SENSITIVE]" (checked 2026-12-13). Paste the values from where you keep them (Google Cloud Console -> APIs & Services -> Credentials ->
# the JARVIS OAuth client): the SAME client whose ID appears as client_id=... in the address bar when you press Connect in Settings.
#
# What it never does: print a value, keep a file, or touch any other secret (no --overwrite, so the other 12 worker secrets stay).
# Changing worker secrets RESTARTS the worker. Run from the repo root:
#   .\deploy\livekit\sync-google-secrets.ps1                                   asks for both values (hidden input)
#   .\deploy\livekit\sync-google-secrets.ps1 -FromEnvFile                      reads both from .env (gitignored), prints neither
#   ... -ConfirmTail abc123                                                     no prompt: applies only if the client ID ends in abc123
#                                                                               (the last 6 characters of client_id= in the Connect URL)
param(
  [switch]$FromEnvFile,
  [string]$EnvFile = '.env',
  [string]$ConfirmTail = '',
  [string]$WorkerDir = 'backend'     # any checkout whose livekit.toml binds the worker, e.g. a clean tagged worktree
)
$ErrorActionPreference = 'Stop'
$lk = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\LiveKit.LiveKitCLI_Microsoft.Winget.Source_8wekyb3d8bbwe\lk.exe'
if (-not (Test-Path $lk)) { $lk = (Get-Command lk -ErrorAction Stop).Source }
if (-not (Test-Path (Join-Path $WorkerDir 'livekit.toml'))) { throw "No livekit.toml in $WorkerDir (run from the repo root, or pass -WorkerDir)." }

function Read-Plain([string]$prompt) {
  $secure = Read-Host -Prompt $prompt -AsSecureString
  $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
  try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

function Read-EnvValue([string]$path, [string]$name) {
  # Last uncommented NAME=value line wins (dotenv behaviour); surrounding quotes removed. The value is returned, never printed.
  $value = $null
  foreach ($line in [IO.File]::ReadAllLines((Resolve-Path $path))) {
    if ($line -match "^\s*$name\s*=\s*(.*)$") { $value = $matches[1].Trim().Trim('"').Trim("'") }
  }
  return $value
}

if ($FromEnvFile) {
  if (-not (Test-Path $EnvFile)) { throw "$EnvFile not found." }
  & git check-ignore -q $EnvFile
  if ($LASTEXITCODE -ne 0) { throw "$EnvFile is not gitignored; refusing to read secrets from it." }
  $id = Read-EnvValue $EnvFile 'GOOGLE_CLIENT_ID'
  $secret = Read-EnvValue $EnvFile 'GOOGLE_CLIENT_SECRET'
  if (-not $id) { throw "GOOGLE_CLIENT_ID is missing or empty in $EnvFile. Nothing changed." }
  if (-not $secret) { throw "GOOGLE_CLIENT_SECRET is missing or empty in $EnvFile. Nothing changed." }
} else {
  $id = Read-Plain 'GOOGLE_CLIENT_ID (input hidden)'
  $secret = Read-Plain 'GOOGLE_CLIENT_SECRET (input hidden)'
}
if ($id -notmatch '^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$') { throw 'That does not look like a Google OAuth client ID (digits-letters.apps.googleusercontent.com).' }
if ($secret.Length -lt 20) { throw 'The client secret looks too short.' }
$tail = $id.Split('.')[0]; $tail = $tail.Substring($tail.Length - 6)
Write-Host "Client ID ends in ...$tail"
if ($ConfirmTail) {
  if ($ConfirmTail -cne $tail) { Write-Host "Does NOT match the expected ...$ConfirmTail from the Connect URL. Nothing changed."; return }
  Write-Host "Matches the Connect URL (...$ConfirmTail). Applying."
} elseif ((Read-Host 'Compare with client_id=... in the Connect URL from Settings. Same client? Type yes to apply and restart the worker') -ne 'yes') {
  Write-Host 'Nothing changed.'; return
}

# Secrets file readable by the current user only, deleted in every case.
$file = Join-Path $env:TEMP ("jarvis-google-" + [guid]::NewGuid().ToString('N') + '.env')
try {
  New-Item -ItemType File -Path $file | Out-Null
  icacls $file /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
  [IO.File]::WriteAllText($file, "GOOGLE_CLIENT_ID=$id`nGOOGLE_CLIENT_SECRET=$secret`n")
  Push-Location $WorkerDir
  # lk writes status lines ("Using project ...") to stderr; under 'Stop' Windows PowerShell 5.1 turns the first one into a terminating
  # error and the update never runs. Let native stderr through for this call and judge by the exit code instead.
  $ErrorActionPreference = 'Continue'
  try {
    & $lk agent update-secrets --secrets-file $file 2>&1 | ForEach-Object { "$_" } | Where-Object { $_ -notmatch 'GOOGLE_CLIENT_SECRET=' -and $_ -notmatch 'RemoteException|NativeCommandError|CategoryInfo|FullyQualifiedErrorId|^At |^\+' }
    $code = $LASTEXITCODE
  } finally { Pop-Location; $ErrorActionPreference = 'Stop' }
  if ($code -ne 0) { throw "lk agent update-secrets failed (exit $code). Nothing was confirmed." }
} finally {
  if (Test-Path $file) { Remove-Item $file -Force }
  $id = $null; $secret = $null
}
Write-Host "Secrets file deleted: $(-not (Test-Path $file))"
Push-Location $WorkerDir
$ErrorActionPreference = 'Continue'
try { & $lk agent secrets 2>$null | Select-String 'GOOGLE_' | ForEach-Object { $_.Line } } finally { Pop-Location; $ErrorActionPreference = 'Stop' }
Write-Host 'Names and dates only. The worker restarts; reconnect Gmail in Settings (its token was cleared on 2026-12-13), then ask voice for your latest email.'
