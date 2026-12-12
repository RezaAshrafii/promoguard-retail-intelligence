param(
    [ValidatePattern("\S")]
    [string]$Model,

    [ValidateSet("medium", "high", "xhigh", "max")]
    [string]$Reasoning = "high",

    [ValidateSet("phase", "continue")]
    [string]$RunMode = "phase",

    [ValidatePattern("^S(?:0[0-9]|1[0-9]|20)$")]
    [string]$Package,

    [string]$StabilityRoadmapPath,

    [switch]$Preview
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RequiredRootFiles = @("AGENTS.md", "pyproject.toml", "ROADMAP.md")
$MissingRootFiles = @($RequiredRootFiles | Where-Object { -not (Test-Path -LiteralPath (Join-Path $ProjectRoot $_)) })

if ($MissingRootFiles.Count -gt 0) {
    throw "Resolved project root '$ProjectRoot' is missing required file(s): $($MissingRootFiles -join ', ')"
}

if ($Preview -and -not $Package) {
    throw "Preview requires one package ID, for example -Package S00 -Preview."
}

if ($Package -and $RunMode -ne "phase") {
    throw "A package run cannot be combined with legacy -RunMode '$RunMode'. Omit -RunMode or use the existing phase/continue mode without -Package."
}

$LaunchPrompt = @"
Read AGENTS.md, docs/development/implementation-agent-prompt.md, and ROADMAP.md completely before acting.
Run mode is: $RunMode.
Resume the single ACTIVE roadmap phase from the repository's current state. Implement it end to end, validate it, and update ROADMAP.md using observed evidence. In phase mode, activate the next phase but stop before implementing it. Do not commit, push, deploy, use paid APIs, or change global configuration. End with the required evidence report.
"@

if ($Package) {
    if (-not $StabilityRoadmapPath -or -not (Test-Path -LiteralPath $StabilityRoadmapPath -PathType Leaf)) {
        throw "One-package mode requires -StabilityRoadmapPath pointing to the supplied stability roadmap file."
    }

    $RoadmapLines = Get-Content -LiteralPath $StabilityRoadmapPath -Encoding UTF8
    $PackageHeaderIndex = -1
    for ($Index = 0; $Index -lt $RoadmapLines.Count; $Index++) {
        if ($RoadmapLines[$Index] -match "^### $Package \|") {
            $PackageHeaderIndex = $Index
            break
        }
    }
    if ($PackageHeaderIndex -lt 0) {
        throw "Package '$Package' was not found in '$StabilityRoadmapPath'."
    }

    $PackageEndIndex = $RoadmapLines.Count
    for ($Index = $PackageHeaderIndex + 1; $Index -lt $RoadmapLines.Count; $Index++) {
        if ($RoadmapLines[$Index] -match '^### S(?:0[0-9]|1[0-9]|20) \|' -or $RoadmapLines[$Index] -match '^## [0-9۰-۹]+[.٫]') {
            $PackageEndIndex = $Index
            break
        }
    }
    $SelectedPackageText = ($RoadmapLines[$PackageHeaderIndex..($PackageEndIndex - 1)] -join [Environment]::NewLine)

    $LaunchPrompt = @"
Read AGENTS.md, docs/development/implementation-agent-prompt.md, ROADMAP.md, and the package text included below before acting.
Execute only stability package $Package. Do not activate or implement another package or roadmap phase. Keep Phase 8 as the only ACTIVE product phase.
Record the initial Git state, runtime versions, input-roadmap SHA-256, baseline result, changed files, and test results in tmp/stabilization-qa/progress.md. Preserve unrelated user changes and existing local files.
Before editing, add a small independent regression check for the selected acceptance criteria. Implement the smallest change that meets the package. Run the checks stated by that package; mark anything not executed as NOT_RUN and external/person-dependent requirements as BLOCKED.
Do not commit, push, deploy, contact anyone, use paid APIs, change global configuration, edit private submission data, or make business-impact claims. Stop after this package and report the next package without starting it.

Selected package source: $StabilityRoadmapPath

$SelectedPackageText
"@
}

$CodexArguments = @("-C", $ProjectRoot)
if ($Model) {
    $CodexArguments += @("-m", $Model)
}
$CodexArguments += @(
    "-c", "model_reasoning_effort=`"$Reasoning`"",
    "-s", "workspace-write",
    "-a", "on-request",
    $LaunchPrompt
)

Write-Host "Starting PromoGuard implementation agent"
Write-Host "Project: $ProjectRoot"
if ($Package) {
    $ModelLabel = if ($Model) { $Model } else { "Codex configured default" }
    Write-Host "Mode: one stability package | Package: $Package | Model: $ModelLabel | Reasoning: $Reasoning"
} else {
    $ModelLabel = if ($Model) { $Model } else { "Codex configured default" }
    Write-Host "Model: $ModelLabel | Reasoning: $Reasoning | Mode: $RunMode"
}

if ($Preview) {
    Write-Host "Preview only: Codex was not invoked."
    Write-Host "Resolved root: $ProjectRoot"
    Write-Host "Selected package: $Package"
    Write-Host "Package source: $StabilityRoadmapPath"
    Write-Host "Prompt preview:"
    Write-Host $LaunchPrompt
    return
}

if (-not (Get-Command codex -ErrorAction SilentlyContinue)) {
    throw "Codex CLI was not found on PATH. Install or open Codex once, then retry."
}

& codex @CodexArguments
