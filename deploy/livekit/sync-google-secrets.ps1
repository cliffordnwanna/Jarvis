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
# Changing worker secrets RESTARTS the worker. Run from the repo root:  .\deploy\livekit\sync-google-secrets.ps1
$ErrorActionPreference = 'Stop'
$lk = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\LiveKit.LiveKitCLI_Microsoft.Winget.Source_8wekyb3d8bbwe\lk.exe'
if (-not (Test-Path $lk)) { $lk = (Get-Command lk -ErrorAction Stop).Source }
if (-not (Test-Path 'backend\livekit.toml')) { throw 'Run from the repo root (backend\livekit.toml binds the worker).' }

function Read-Plain([string]$prompt) {
  $secure = Read-Host -Prompt $prompt -AsSecureString
  $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
  try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim() } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

$id = Read-Plain 'GOOGLE_CLIENT_ID (input hidden)'
$secret = Read-Plain 'GOOGLE_CLIENT_SECRET (input hidden)'
if ($id -notmatch '^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$') { throw 'That does not look like a Google OAuth client ID (digits-letters.apps.googleusercontent.com).' }
if ($secret.Length -lt 20) { throw 'The client secret looks too short.' }
$tail = $id.Split('.')[0]; $tail = $tail.Substring($tail.Length - 6)
Write-Host "Client ID ends in ...$tail  (compare with client_id=... in the Connect URL from Settings before going on)"
if ((Read-Host 'Same client as the API? Type yes to apply and restart the worker') -ne 'yes') { Write-Host 'Nothing changed.'; return }

# Secrets file readable by the current user only, deleted in every case.
$file = Join-Path $env:TEMP ("jarvis-google-" + [guid]::NewGuid().ToString('N') + '.env')
try {
  New-Item -ItemType File -Path $file | Out-Null
  icacls $file /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
  [IO.File]::WriteAllText($file, "GOOGLE_CLIENT_ID=$id`nGOOGLE_CLIENT_SECRET=$secret`n")
  Push-Location backend
  try { & $lk agent update-secrets --secrets-file $file 2>&1 | ForEach-Object { "$_" } | Where-Object { $_ -notmatch 'GOOGLE_CLIENT_SECRET=' } }
  finally { Pop-Location }
} finally {
  if (Test-Path $file) { Remove-Item $file -Force }
  $id = $null; $secret = $null
}
Write-Host "Secrets file deleted: $(-not (Test-Path $file))"
Push-Location backend
try { & $lk agent secrets 2>&1 | ForEach-Object { "$_" } | Select-String 'GOOGLE_' | ForEach-Object { $_.Line } } finally { Pop-Location }
Write-Host 'Names and dates only. The worker restarts; reconnect Gmail in Settings (its token was cleared on 2026-12-13), then ask voice for your latest email.'
