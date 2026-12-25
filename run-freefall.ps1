<#
.SYNOPSIS
    Loads non-empty variables from local .env into this process only and runs Freefall from .venv.
.EXAMPLE
    .\run-freefall.ps1 doctor
    .\run-freefall.ps1 run --provider fake:demo --decider local --text "hi"
    .\run-freefall.ps1 run --dry-run --text "open Notepad" --provider openai:gpt-6-luna
    .\run-freefall.ps1 run --live --text "scroll down" --provider gemini:gemini-3.1-flash-lite --decider local
    .\run-freefall.ps1 serve --provider openrouter:anthropic/claude-haiku-5.5 --decider local
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$FreefallArgs
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvExe = Join-Path $RepoRoot ".venv\Scripts\freefall.exe"
$EnvFile = Join-Path $RepoRoot ".env"

if (-not (Test-Path $VenvExe)) {
    Write-Error "Virtual environment not found at $VenvExe. Run: python -m venv .venv; .\.venv\Scripts\pip install -e '.[dev,voice]'"
    exit 1
}

if (Test-Path $EnvFile) {
    Get-Content -Path $EnvFile -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -eq "" -or $line.StartsWith("#")) { return }
        $idx = $line.IndexOf("=")
        if ($idx -lt 1) { return }
        $key = $line.Substring(0, $idx).Trim()
        $val = $line.Substring($idx + 1).Trim()
        # Strip matching surrounding quotes if present
        if (($val.StartsWith('"') -and $val.EndsWith('"')) -or ($val.StartsWith("'") -and $val.EndsWith("'"))) {
            if ($val.Length -ge 2) {
                $val = $val.Substring(1, $val.Length - 2)
            }
        }
        # Only set if non-empty and not already overridden in the current shell
        if ($val -ne "" -and -not (Test-Path "Env:$key")) {
            Set-Item -Path "Env:$key" -Value $val
        }
    }
}

if (-not $FreefallArgs -or $FreefallArgs.Count -eq 0) {
    & $VenvExe --help
    exit $LASTEXITCODE
}

& $VenvExe @FreefallArgs
exit $LASTEXITCODE
