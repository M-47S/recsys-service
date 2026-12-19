#Requires -Version 5.1
<#
.SYNOPSIS
    Prepare Windows host for RecSys stack.

.DESCRIPTION
    Creates ./projectHost/ structure, pulls all images (infra + app),
    verifies .env, prints next steps.

.EXAMPLE
    .\setup.ps1

.NOTES
    If PowerShell blocks scripts:
        Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
    Or:
        powershell -ExecutionPolicy Bypass -File .\setup.ps1

    Save file as UTF-8 with BOM to preserve non-ASCII chars.
#>

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot

try {
    function Log-Info { param([string]$Msg) Write-Host "[setup] $Msg" -ForegroundColor Green }
    function Log-Warn { param([string]$Msg) Write-Host "[setup] $Msg" -ForegroundColor Yellow }
    function Log-Err  { param([string]$Msg) Write-Host "[setup] $Msg" -ForegroundColor Red }

    # --- Pre-flight ---
    if (-not (Test-Path 'docker-compose.yml')) {
        Log-Err "docker-compose.yml not found in $PWD"
        Log-Err "Run setup.ps1 from the project root"
        exit 1
    }

    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Log-Err "docker is not installed"
        exit 1
    }

    & docker compose version 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Log-Err "docker compose (v2) is not available"
        exit 1
    }

    # --- Directory structure ---
    $PROJECT_HOST = '.\projectHost'
    Log-Info ""
    Log-Info "Creating directory structure in $PROJECT_HOST"

    $dirs = @(
        "$PROJECT_HOST\data\postgres",
        "$PROJECT_HOST\data\redis",
        "$PROJECT_HOST\data\qdrant",
        "$PROJECT_HOST\data\rabbitmq",
        "$PROJECT_HOST\mlflow\artifacts",
        "$PROJECT_HOST\optuna",
        "$PROJECT_HOST\logs\event_collector",
        "$PROJECT_HOST\logs\recomendation_service",
        "$PROJECT_HOST\logs\regular_pipeline"
    )

    foreach ($d in $dirs) {
        if (Test-Path $d) {
            Log-Info "  = $d (already exists)"
        }
        else {
            New-Item -ItemType Directory -Path $d -Force | Out-Null
            Log-Info "  + $d (created)"
        }
    }

    # --- Pull images ---
    $infraImages = @(
        'postgres:16-alpine',
        'redis:7-alpine',
        'qdrant/qdrant:v1.12.4',
        'rabbitmq:3.13-management-alpine',
        'ghcr.io/mlflow/mlflow:v2.9.2'
    )

    $appImages = @(
        @{ Name = 'm47s/event_collector:1.0';        Build = 'cd event_collector; docker build -t m47s/event_collector:1.0 .; cd ..' },
        @{ Name = 'm47s/recommendation_service:1.0'; Build = 'cd recomendation_service; docker build -t m47s/recommendation_service:1.0 .; cd ..' },
        @{ Name = 'm47s/regular_pipeline:1.2';       Build = 'cd regular_pipeline; docker build -t m47s/regular_pipeline:1.2 .; cd ..' }
    )

    Log-Info ""
    Log-Info "Pulling infrastructure images"

    foreach ($img in $infraImages) {
        Log-Info "  -> docker pull $img"
        & docker pull $img 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Log-Info "  [OK] $img"
        }
        else {
            & docker image inspect $img 2>&1 | Out-Null
            if ($LASTEXITCODE -eq 0) {
                Log-Warn "  [LOCAL] $img (pull failed, using local image)"
            }
            else {
                Log-Err "  [MISSING] $img"
            }
        }
    }

    Log-Info ""
    Log-Info "Pulling application images"

    $missingApp = 0
    foreach ($entry in $appImages) {
        $name = $entry['Name']
        $buildCmd = $entry['Build']
        Log-Info "  -> docker pull $name"
        & docker pull $name 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Log-Info "  [OK] $name"
        }
        else {
            & docker image inspect $name 2>&1 | Out-Null
            if ($LASTEXITCODE -eq 0) {
                Log-Warn "  [LOCAL] $name (pull failed, using local build)"
            }
            else {
                Log-Err "  [MISSING] $name"
                Log-Err "    $buildCmd"
                $missingApp++
            }
        }
    }

    if ($missingApp -gt 0) {
        Log-Warn ""
        Log-Warn "Missing application images: $missingApp"
        Log-Warn "Build them (commands above), then re-run setup.ps1"
    }

    # --- .env ---
    Log-Info ""
    if (Test-Path '.env') {
        Log-Info "  [OK] .env present"
    }
    elseif (Test-Path '.env.template') {
        Log-Warn "  .env missing - copying from .env.template"
        Copy-Item '.env.template' '.env'
        Log-Info "  [OK] .env created"
    }
    else {
        Log-Warn "  Neither .env nor .env.template found - compose defaults will be used"
    }

    # --- Structure dump ---
    Log-Info ""
    Log-Info "Structure of $PROJECT_HOST"
    $base = (Get-Location).Path
    Get-ChildItem -Path $PROJECT_HOST -Recurse -Directory -ErrorAction SilentlyContinue |
        Sort-Object FullName |
        ForEach-Object {
            $rel = $_.FullName.Substring($base.Length + 1)
            Write-Host "  $rel" -ForegroundColor DarkGray
        }
}
finally {
    Pop-Location
}