<#
.SYNOPSIS
  One-time Telegram setup for the JARVIS API (docs/PROACTIVE_PLAN.md, Stage 1). Run from the repo root, in Windows PowerShell 5.1 or 7.

.DESCRIPTION
  1. Reads the bot token with hidden input and the bot username (not secret); checks both against Telegram's getMe.
  2. Generates the webhook secret: 32 bytes from a cryptographic RNG, hex-encoded (64 chars of 0-9a-f; Telegram allows A-Z a-z 0-9 _ -).
  3. Adds TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET to the API project (Production) as Sensitive variables, and
     TELEGRAM_BOT_USERNAME as a normal one. Values go to the Vercel CLI on stdin, never on a command line.
  4. Calls setWebhook (the API's /telegram/webhook, that secret_token, allowed_updates ["message"], drop_pending_updates) and then
     getWebhookInfo, printing only url, pending_update_count and last_error_message.
  The token and the secret are never printed and never written to disk; they are cleared at the end. Running it again replaces both
  (a new secret in Vercel AND in Telegram), so a half-finished run is fixed by running it again.

  It does NOT redeploy and does NOT set TELEGRAM_ENABLED: the API reads the new variables only after the next deployment, and stays
  off until TELEGRAM_ENABLED=1. Until then the webhook route answers 200 and does nothing.

  -FromEnvFile reads TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME from the repo's .env instead of prompting. It refuses unless .env is
  gitignored and not tracked. The token is never printed; remove the two lines from .env afterwards (the values then live in Vercel).

.EXAMPLE
  .\deploy\telegram\setup-telegram.ps1
.EXAMPLE
  .\deploy\telegram\setup-telegram.ps1 -FromEnvFile
#>
[CmdletBinding()]
param(
  [string]$Project = 'jarvis-api',
  [string]$ApiUrl = 'https://jarvis-api-sooty.vercel.app',
  [switch]$FromEnvFile,
  [string]$EnvFile = '.env'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$link = Join-Path $repo '.vercel\project.json'
if (-not (Test-Path $link) -or ((Get-Content $link -Raw | ConvertFrom-Json).projectName -ne $Project)) {
  throw "The repo root is not linked to the Vercel project '$Project' (.vercel\project.json). Run 'npx vercel link' there first."
}

function Read-Plain([string]$prompt) {
  $secure = Read-Host -Prompt $prompt -AsSecureString
  $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
  try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

function Read-EnvValue([string]$path, [string]$name) {
  # The last NAME=value line wins, as in python-dotenv; surrounding quotes are removed. The value is returned, never printed.
  $value = $null
  foreach ($line in [IO.File]::ReadAllLines($path)) {
    if ($line -match "^\s*(export\s+)?$([regex]::Escape($name))\s*=(.*)$") { $value = $Matches[2].Trim().Trim('"', "'") }
  }
  if (-not $value) { throw "$name is missing or empty in $path" }
  return $value
}

function Invoke-Telegram([string]$token, [string]$method, $body) {
  # The URL contains the token: it is never printed, and errors are reduced to Telegram's own description (which never contains it).
  $uri = "https://api.telegram.org/bot$token/$method"
  try {
    if ($null -eq $body) { return Invoke-RestMethod -Method Get -Uri $uri -TimeoutSec 20 -Verbose:$false }
    return Invoke-RestMethod -Method Post -Uri $uri -ContentType 'application/json' -Body ($body | ConvertTo-Json -Compress) -TimeoutSec 20 -Verbose:$false
  } catch {
    $why = 'no response'
    $resp = $_.Exception.Response
    if ($resp) {
      try { $why = ((New-Object IO.StreamReader($resp.GetResponseStream())).ReadToEnd() | ConvertFrom-Json).description } catch { $why = "HTTP $([int]$resp.StatusCode)" }
    }
    throw "Telegram $method failed: $why"
  }
}

function Set-VercelVariable([string]$name, [string]$value, [bool]$sensitive) {
  # stdin, no trailing newline, so the value is exact and never appears in a command line or the process list.
  $flag = if ($sensitive) { '--sensitive' } else { '--no-sensitive' }
  $psi = New-Object Diagnostics.ProcessStartInfo
  $psi.FileName = $env:ComSpec
  $psi.Arguments = "/d /c npx --yes vercel env add $name production $flag --force --yes --project $Project"
  $psi.WorkingDirectory = $repo
  $psi.UseShellExecute = $false
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  # .NET Framework builds the child's stdin writer from [Console]::InputEncoding and writes that encoding's byte-order mark (U+FEFF) the
  # moment the process starts; Vercel then stored the mark as part of every value. A BOM-less UTF-8 encoding for this one start sends
  # exactly the value's bytes.
  $previousEncoding = [Console]::InputEncoding
  try {
    [Console]::InputEncoding = New-Object Text.UTF8Encoding $false
    $p = [Diagnostics.Process]::Start($psi)
  } finally { [Console]::InputEncoding = $previousEncoding }
  $p.StandardInput.Write($value)
  $p.StandardInput.Close()
  $null = $p.StandardOutput.ReadToEndAsync(); $null = $p.StandardError.ReadToEndAsync()     # drained, not shown
  if (-not $p.WaitForExit(180000)) { try { $p.Kill() } catch {}; throw "vercel env add $name timed out" }
  if ($p.ExitCode -ne 0) { throw "vercel env add $name failed (exit $($p.ExitCode)). Nothing was sent to Telegram; run the script again." }
  Write-Host "  $name set on $Project (Production$(if ($sensitive) { ', Sensitive' }))"
}

$token = $null; $secret = $null; $bytes = $null
try {
  # 1. token and username: from .env (gitignored, untracked) or typed (token hidden)
  if ($FromEnvFile) {
    $envPath = Join-Path $repo $EnvFile
    if (-not (Test-Path $envPath)) { throw "$EnvFile not found in the repo root" }
    Push-Location $repo
    $eap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'          # PowerShell 5.1 turns git's stderr into a terminating error under 'Stop'; exit codes decide
    try {
      & git check-ignore -q -- $EnvFile 2>$null
      if ($LASTEXITCODE -ne 0) { throw "$EnvFile is not gitignored: refusing to read secrets from it" }
      & git ls-files --error-unmatch -- $EnvFile 2>$null | Out-Null
      if ($LASTEXITCODE -eq 0) { throw "$EnvFile is tracked by git: refusing to read secrets from it" }
    } finally { $ErrorActionPreference = $eap; $global:LASTEXITCODE = 0; Pop-Location }    # "untracked" exits 1: not the script's result
    $token = (Read-EnvValue $envPath 'TELEGRAM_BOT_TOKEN').Trim()
    $username = (Read-EnvValue $envPath 'TELEGRAM_BOT_USERNAME').Trim().TrimStart('@')
    Write-Host "Read TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME from $EnvFile (gitignored, untracked)."
  } else {
    $token = (Read-Plain 'Bot token from @BotFather (input hidden)').Trim()
    $username = (Read-Host -Prompt 'Bot username (ends in "bot", without @)').Trim().TrimStart('@')
  }
  if ($token -notmatch '^\d{5,15}:[A-Za-z0-9_-]{30,}$') { throw 'That does not look like a bot token (digits, a colon, then 30+ letters/digits/_/-).' }
  if ($username -notmatch '^[A-Za-z][A-Za-z0-9_]{2,30}bot$') { throw "'$username' is not a bot username (5-32 chars, ends in 'bot')." }
  $me = Invoke-Telegram $token 'getMe' $null
  if (-not $me.ok -or $me.result.username -ne $username) {
    throw "The token belongs to @$($me.result.username), not @$username. Nothing was changed."
  }
  Write-Host "Token checked: it belongs to @$username."

  # 2. webhook secret: 32 random bytes from the OS cryptographic RNG, hex (works on PowerShell 5.1: no Convert.ToHexString)
  $bytes = New-Object byte[] 32
  $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
  try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
  $secret = -join ($bytes | ForEach-Object { $_.ToString('x2') })
  if ($secret.Length -ne 64) { throw 'secret generation failed' }

  # 3. Vercel (Production)
  Write-Host 'Adding the variables to Vercel...'
  Set-VercelVariable 'TELEGRAM_BOT_TOKEN' $token $true
  Set-VercelVariable 'TELEGRAM_WEBHOOK_SECRET' $secret $true
  Set-VercelVariable 'TELEGRAM_BOT_USERNAME' $username $false

  # 4. Telegram webhook with the same secret
  $hook = "$($ApiUrl.TrimEnd('/'))/telegram/webhook"
  $set = Invoke-Telegram $token 'setWebhook' @{ url = $hook; secret_token = $secret; allowed_updates = @('message'); drop_pending_updates = $true }
  if (-not $set.ok) { throw 'Telegram setWebhook returned ok=false' }
  $info = (Invoke-Telegram $token 'getWebhookInfo' $null).result
  Write-Host "Webhook set."
  Write-Host "  url:                  $($info.url)"
  Write-Host "  pending_update_count: $($info.pending_update_count)"
  $lastError = if ($info.PSObject.Properties['last_error_message']) { $info.last_error_message } else { '(none)' }
  Write-Host "  last_error_message:   $lastError"
  Write-Host ''
  Write-Host 'Next: redeploy the API so it reads the new variables. TELEGRAM_ENABLED stays off until you set it.'
}
finally {
  if ($bytes) { [Array]::Clear($bytes, 0, $bytes.Length) }
  $token = $null; $secret = $null
  Remove-Variable token, secret, bytes -ErrorAction SilentlyContinue
  [GC]::Collect()
}
