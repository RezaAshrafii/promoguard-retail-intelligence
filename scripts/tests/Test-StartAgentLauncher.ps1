$ErrorActionPreference = "Stop"

$RepositoryRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$LauncherPath = Join-Path $RepositoryRoot "scripts/start-agent.ps1"
$FixtureRoadmapPath = Join-Path $env:TEMP ("promoguard-stability-test-" + [guid]::NewGuid().ToString("N") + ".md")
$Failures = [System.Collections.Generic.List[string]]::new()
$Global:CodexStubCalls = 0
$Global:CodexStubArguments = @()

@'
### S00 | Fixture package
- Fixture marker: only-S00-content

### S01 | Next fixture package
- Fixture marker: must-not-be-included
'@ | Set-Content -LiteralPath $FixtureRoadmapPath -Encoding UTF8

function global:codex {
    $Global:CodexStubCalls += 1
    $Global:CodexStubArguments = @($args)
}

function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { $Failures.Add($Message) }
}

function Get-ArgumentValue {
    param([string[]]$Arguments, [string]$Flag)
    $Index = [Array]::IndexOf($Arguments, $Flag)
    if ($Index -lt 0 -or $Index + 1 -ge $Arguments.Length) { return $null }
    return $Arguments[$Index + 1]
}

Push-Location $env:TEMP
try {
    $PreviewOutput = @(& $LauncherPath -Package S00 -StabilityRoadmapPath $FixtureRoadmapPath -Preview *>&1 | ForEach-Object { $_.ToString() }) -join "`n"
    Assert-True ($PreviewOutput.Contains($RepositoryRoot)) "Preview should resolve the repository root from outside the repository."
    Assert-True ($PreviewOutput.Contains("S00")) "Preview should identify the selected package."
    Assert-True ($Global:CodexStubCalls -eq 0) "Preview must not invoke Codex."

    $Global:CodexStubCalls = 0
    $InvalidPackageFailed = $false
    try { & $LauncherPath -Package S99 -Preview *> $null } catch { $InvalidPackageFailed = $true }
    Assert-True $InvalidPackageFailed "Unknown package IDs must be rejected."
    Assert-True ($Global:CodexStubCalls -eq 0) "An invalid package must not invoke Codex."

    $Global:CodexStubCalls = 0
    $MissingRoadmapFailed = $false
    try { & $LauncherPath -Package S00 *> $null } catch { $MissingRoadmapFailed = $true }
    Assert-True $MissingRoadmapFailed "One-package mode must require the supplied roadmap file."
    Assert-True ($Global:CodexStubCalls -eq 0) "A package run without its roadmap must not invoke Codex."

    $Global:CodexStubCalls = 0
    & $LauncherPath -Package S00 -StabilityRoadmapPath $FixtureRoadmapPath -Model test-model -Reasoning high *> $null
    Assert-True ($Global:CodexStubCalls -eq 1) "A valid one-package run should invoke Codex once."
    Assert-True ((Get-ArgumentValue $Global:CodexStubArguments "-C") -eq $RepositoryRoot) "Codex should receive the repository root."
    Assert-True ((Get-ArgumentValue $Global:CodexStubArguments "-m") -eq "test-model") "An explicitly selected model should be forwarded unchanged."
    $PackagePrompt = $Global:CodexStubArguments[-1]
    Assert-True ($PackagePrompt.Contains("S00")) "The launch prompt should contain the selected package ID."
    Assert-True ($PackagePrompt.Contains("Execute only stability package S00")) "The launch prompt should execute only the selected package."
    Assert-True (-not $PackagePrompt.Contains("activate the next phase")) "One-package mode must not ask Codex to activate a phase."
    Assert-True ($PackagePrompt.Contains("only-S00-content")) "The selected package text should be included."
    Assert-True (-not $PackagePrompt.Contains("must-not-be-included")) "A one-package prompt must exclude adjacent packages."

    $Global:CodexStubCalls = 0
    & $LauncherPath -RunMode phase *> $null
    $LegacyPrompt = $Global:CodexStubArguments[-1]
    Assert-True ($Global:CodexStubCalls -eq 1) "The existing phase launcher mode should remain available."
    Assert-True ($LegacyPrompt.Contains("Run mode is: phase")) "The existing phase prompt should be preserved."
}
finally {
    Pop-Location
    Remove-Item Function:\codex -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $FixtureRoadmapPath -Force -ErrorAction SilentlyContinue
}

if ($Failures.Count -gt 0) {
    $Failures | ForEach-Object { Write-Error $_ }
    exit 1
}

Write-Output "Launcher regression checks passed (5 scenarios)."
