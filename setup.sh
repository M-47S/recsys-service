#!/usr/bin/env bash

# Run from the project root (where docker-compose.yml lives).

set -euo pipefail

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

info()  { echo -e "${GREEN}[setup]${NC} $*"; }
warn()  { echo -e "${YELLOW}[setup]${NC} $*"; }
error() { echo -e "${RED}[setup]${NC} $*" >&2; }

# --------------------------------------------------------------------
# Pre-flight checks
# --------------------------------------------------------------------
if [ ! -f "docker-compose.yml" ]; then
    error "docker-compose.yml not found in $PWD"
    error "Run setup.sh from the project root"
    exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
    error "docker is not installed"
    error "Install: apt update && apt install -y docker.io"
    exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
    error "docker compose plugin is not installed"
    exit 1
fi

# --------------------------------------------------------------------
# Directory structure
# --------------------------------------------------------------------
PROJECT_HOST="./projectHost"

info ""
info "Creating directory structure in ${PROJECT_HOST}/"

DIRS=(
    "${PROJECT_HOST}/data/postgres"
    "${PROJECT_HOST}/data/redis"
    "${PROJECT_HOST}/data/qdrant"
    "${PROJECT_HOST}/data/rabbitmq"
    "${PROJECT_HOST}/mlflow/artifacts"
    "${PROJECT_HOST}/optuna"
    "${PROJECT_HOST}/logs/event_collector"
    "${PROJECT_HOST}/logs/recomendation_service"
    "${PROJECT_HOST}/logs/regular_pipeline"
)

for d in "${DIRS[@]}"; do
    if [ -d "$d" ]; then
        info "  = $d (already exists)"
    else
        mkdir -p "$d"
        info "  + $d (created)"
    fi
done

# --------------------------------------------------------------------
# Permissions on data dirs (needed for alpine images with different uids)
# --------------------------------------------------------------------
info ""
info "Setting permissions on data dirs (chmod 777)"
for d in postgres redis qdrant rabbitmq; do
    if [ -d "${PROJECT_HOST}/data/${d}" ]; then
        chmod 777 "${PROJECT_HOST}/data/${d}" 2>/dev/null || warn "chmod ${d} failed"
    fi
done

# --------------------------------------------------------------------
# Pull images: infrastructure + project
# --------------------------------------------------------------------
INFRA_IMAGES=(
    "postgres:16-alpine"
    "redis:7-alpine"
    "qdrant/qdrant:v1.12.4"
    "rabbitmq:3.13-management-alpine"
    "ghcr.io/mlflow/mlflow:v2.9.2"
)

APP_IMAGES=(
    "m47s/event_collector:1.0"
    "m47s/recommendation_service:1.0"
    "m47s/regular_pipeline:1.2"
)

info ""
info "Pulling infrastructure images"

for img in "${INFRA_IMAGES[@]}"; do
    info "  -> docker pull ${img}"
    if docker pull "${img}" >/dev/null 2>&1; then
        info "  [OK] ${img}"
    else
        if docker image inspect "${img}" >/dev/null 2>&1; then
            warn "  [LOCAL] ${img} (pull failed, using local image)"
        else
            error "  [MISSING] ${img}"
        fi
    fi
done

info ""
info "Pulling application images"

MISSING_APP=0
for img in "${APP_IMAGES[@]}"; do
    info "  -> docker pull ${img}"
    if docker pull "${img}" >/dev/null 2>&1; then
        info "  [OK] ${img}"
    else
        if docker image inspect "${img}" >/dev/null 2>&1; then
            warn "  [LOCAL] ${img} (pull failed, using local build)"
        else
            error "  [MISSING] ${img}"
            case "${img}" in
                m47s/event_collector:1.0)
                    error "    build: cd event_collector && docker build -t ${img} . && cd .."
                    ;;
                m47s/recommendation_service:1.0)
                    error "    build: cd recomendation_service && docker build -t ${img} . && cd .."
                    ;;
                m47s/regular_pipeline:1.2)
                    error "    build: cd regular_pipeline && docker build -t ${img} . && cd .."
                    ;;
            esac
            MISSING_APP=$((MISSING_APP + 1))
        fi
    fi
done

if [ "$MISSING_APP" -gt 0 ]; then
    warn ""
    warn "Missing application images: ${MISSING_APP}"
    warn "Build them (commands above), then re-run setup.sh"
fi

# --------------------------------------------------------------------
# .env
# --------------------------------------------------------------------
info ""
if [ -f ".env" ]; then
    info "  [OK] .env present"
elif [ -f ".env.template" ]; then
    warn "  .env missing - copying from .env.template"
    cp .env.template .env
    info "  [OK] .env created"
else
    warn "  Neither .env nor .env.template found - compose defaults will be used"
fi

# --------------------------------------------------------------------
# Structure dump
# --------------------------------------------------------------------
info ""
info "Structure of ${PROJECT_HOST}/:"
if command -v tree >/dev/null 2>&1; then
    tree -L 3 "${PROJECT_HOST}"
else
    find "${PROJECT_HOST}" -maxdepth 3 -type d | sort
fi
