"""deploy/telegram/setup-telegram.ps1 (never run by tests): the token and webhook secret must never be printed, written to disk or put on a
command line; the secret comes from a cryptographic RNG in a way that works on Windows PowerShell 5.1. Text checks only."""
import os
import re
import unittest

PATH = os.path.join(os.path.dirname(__file__), "..", "..", "deploy", "telegram", "setup-telegram.ps1")
with open(PATH, encoding="utf-8-sig") as f:
    SCRIPT = f.read()
CODE = "\n".join(line for line in SCRIPT.splitlines() if not line.lstrip().startswith("#"))


class SetupTelegramScriptTests(unittest.TestCase):
    def test_token_is_read_hidden(self):
        self.assertIn("-AsSecureString", CODE)
        self.assertIn("ZeroFreeBSTR", CODE)

    def test_secret_is_32_random_bytes_hex_without_powershell_7_apis(self):
        self.assertIn("[Security.Cryptography.RandomNumberGenerator]::Create()", CODE)
        self.assertIn("New-Object byte[] 32", CODE)
        self.assertIn("ToString('x2')", CODE)
        for newer in ("ToHexString", "Get-SecureRandom", "RandomNumberGenerator]::GetBytes(", "Get-Random"):
            self.assertNotIn(newer, CODE)

    def test_secrets_never_printed_written_or_on_a_command_line(self):
        for line in CODE.splitlines():
            if re.search(r"Write-(Host|Output|Verbose|Information)|Out-File|Set-Content|Add-Content|>>?\s*\S", line):
                self.assertNotRegex(line, r"\$(token|secret|bytes)\b", line.strip())
        self.assertNotIn("--value", CODE)                                      # values go on stdin
        self.assertIn("RedirectStandardInput = $true", CODE)
        self.assertIn("$p.StandardInput.Write($value)", CODE)
        self.assertRegex(CODE, r"Arguments = \"[^\"]*\$name[^\"]*\"")
        self.assertNotRegex(CODE, r"Arguments = \"[^\"]*\$value")
        self.assertEqual(CODE.count("-Verbose:$false"), 2)                     # Invoke-RestMethod -Verbose would echo the URL with the token

    def test_values_reach_vercel_without_a_byte_order_mark(self):
        # PowerShell 5.1's child stdin wrote U+FEFF before every value; Vercel stored it and the webhook-secret compare always failed.
        start = CODE.index("[Diagnostics.Process]::Start($psi)")
        self.assertLess(CODE.index("[Console]::InputEncoding = New-Object Text.UTF8Encoding $false"), start)
        self.assertRegex(CODE, r"finally \{ \[Console\]::InputEncoding = \$previousEncoding \}")
        self.assertLess(start, CODE.index("$p.StandardInput.Write($value)"))

    def test_from_env_file_refuses_an_unignored_or_tracked_env(self):
        self.assertIn("[switch]$FromEnvFile", CODE)
        self.assertIn("git check-ignore -q -- $EnvFile", CODE)
        self.assertIn("git ls-files --error-unmatch -- $EnvFile", CODE)
        self.assertLess(CODE.index("git check-ignore"), CODE.index("Read-EnvValue $envPath 'TELEGRAM_BOT_TOKEN'"))
        self.assertIn("Read-EnvValue $envPath 'TELEGRAM_BOT_USERNAME'", CODE)

    def test_vercel_variables_and_webhook_settings(self):
        self.assertIn("Set-VercelVariable 'TELEGRAM_BOT_TOKEN' $token $true", CODE)
        self.assertIn("Set-VercelVariable 'TELEGRAM_WEBHOOK_SECRET' $secret $true", CODE)
        self.assertIn("Set-VercelVariable 'TELEGRAM_BOT_USERNAME' $username $false", CODE)
        self.assertIn("env add $name production", CODE)
        self.assertIn("[string]$ApiUrl = 'https://jarvis-api-sooty.vercel.app'", CODE)
        self.assertIn("/telegram/webhook", CODE)
        self.assertIn("secret_token = $secret; allowed_updates = @('message'); drop_pending_updates = $true", CODE)
        for shown in ("$($info.url)", "$($info.pending_update_count)", "$lastError"):
            self.assertIn(shown, CODE)

    def test_secrets_are_cleared_and_nothing_else_is_switched_on(self):
        self.assertRegex(CODE, r"finally \{[^}]*Array\]::Clear\(\$bytes")
        self.assertIn("Remove-Variable token, secret, bytes", CODE)
        self.assertNotIn("TELEGRAM_ENABLED'", CODE)                            # enabling is a separate, deliberate step
        self.assertNotRegex(CODE, r"vercel\s+(re)?deploy")


if __name__ == "__main__":
    unittest.main()
