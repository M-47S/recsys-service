#Requires -Version 5.1
<#
.SYNOPSIS
    Подготовка Windows-хоста для RecSys.
.DESCRIPTION
    Создаёт структуру директорий в .\projectHost\, проверяет docker,
    docker compose, наличие собранных образов и .env.
.EXAMPLE
    .\setup.ps1
#>

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot

try {
    function Log-Info { param([string]$Msg) Write-Host "[setup] $Msg" -ForegroundColor Green }
    function Log-Warn { param([string]$Msg) Write-Host "[setup] $Msg" -ForegroundColor Yellow }
    function Log-Err  { param([string]$Msg) Write-Host "[setup] $Msg" -ForegroundColor Red }

    # --- Pre-flight checks ---
    if (-not (Test-Path 'docker-compose.yml')) {
        Log-Err "docker-compose.yml not found in $PWD"
        Log-Err "Run setup.ps1 from project root"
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

    # --- Directories ---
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

    # --- Images ---
    Log-Info ""
    Log-Info "Checking pre-built images"

    $images = @(
        @{ Name = 'event_collector:1.0';        Build = 'cd event_collector; docker build -t event_collector:1.0 .; cd ..' },
        @{ Name = 'recommendation_service:1.0'; Build = 'cd recomendation_service; docker build -t recommendation_service:1.0 .; cd ..' },
        @{ Name = 'regular_pipeline:1.0';       Build = 'cd regular_pipeline; docker build -t regular_pipeline:1.0 .; cd ..' }
    )

    $missing = 0
    foreach ($img in $images) {
        $name = $img['Name']
        $buildCmd = $img['Build']
        & docker image inspect $name 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Log-Info "  [OK] $name"
        }
        else {
            Log-Warn "  [MISSING] $name"
            Log-Warn "    $buildCmd"
            $missing = $missing + 1
        }
    }

    if ($missing -gt 0) {
        Log-Warn ""
        Log-Warn "Missing images: $missing. Build them first, then re-run setup.ps1"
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
        Log-Warn "  Neither .env nor .env.template found - defaults from compose will be used"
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