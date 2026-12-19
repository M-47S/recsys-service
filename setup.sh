#!/usr/bin/env bash

# Обязательно cделать <chmod +x setup.sh> и запускать из корня проекта (там, где docker-compose.yml).

set -euo pipefail

# ═══════════════════════════════════════════════════════
# Цветной вывод
# ═══════════════════════════════════════════════════════
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

info()  { echo -e "${GREEN}[setup]${NC} $*"; }
warn()  { echo -e "${YELLOW}[setup]${NC} $*"; }
error() { echo -e "${RED}[setup]${NC} $*" >&2; }

# ═══════════════════════════════════════════════════════
# Санитарные проверки
# ═══════════════════════════════════════════════════════
if [ ! -f "docker-compose.yml" ]; then
    error "docker-compose.yml не найден в текущей директории"
    error "Запустите скрипт из корня проекта: cd <project_root> && ./setup.sh"
    exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
    error "docker не установлен"
    error "Установка: apt update && apt install -y docker.io"
    exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
    error "docker compose plugin не установлен"
    error "Установка: apt update && apt install -y docker-compose-plugin"
    exit 1
fi

# ═══════════════════════════════════════════════════════
# Структура директорий
# ═══════════════════════════════════════════════════════
PROJECT_HOST="./projectHost"

info "Создаём структуру директорий в ${PROJECT_HOST}/"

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

# ═══════════════════════════════════════════════════════
# Права доступа на data-директории
# ═══════════════════════════════════════════════════════
info ""
info "Настраиваем права доступа на data-директории (chmod 777)"
chmod 777 "${PROJECT_HOST}/data/postgres" 2>/dev/null || warn "chmod postgres failed"
chmod 777 "${PROJECT_HOST}/data/redis"    2>/dev/null || warn "chmod redis failed"
chmod 777 "${PROJECT_HOST}/data/qdrant"   2>/dev/null || warn "chmod qdrant failed"
chmod 777 "${PROJECT_HOST}/data/rabbitmq" 2>/dev/null || warn "chmod rabbitmq failed"

# ═══════════════════════════════════════════════════════
# Проверка образов
# ═══════════════════════════════════════════════════════
info ""
info "Проверяем наличие собранных образов:"

IMAGES=(
    "event_collector:1.0"
    "recommendation_service:1.0"
    "regular_pipeline:1.0"
)

MISSING=0
for img in "${IMAGES[@]}"; do
    if docker image inspect "$img" >/dev/null 2>&1; then
        info "  [OK] $img"
    else
        warn "  [MISSING] $img"
        # Подсказываем, как собрать
        case "$img" in
            event_collector:1.0)
                warn "    cd event_collector && docker build -t $img . && cd .."
                ;;
            recommendation_service:1.0)
                warn "    cd recomendation_service && docker build -t $img . && cd .."
                ;;
            regular_pipeline:1.0)
                warn "    cd regular_pipeline && docker build -t $img . && cd .."
                ;;
        esac
        MISSING=$((MISSING + 1))
    fi
done

if [ "$MISSING" -gt 0 ]; then
    warn ""
    warn "Не найдено образов: $MISSING"
    warn "Соберите их (команды выше) и перезапустите setup.sh"
fi

# ═══════════════════════════════════════════════════════
# Проверка .env
# ═══════════════════════════════════════════════════════
info ""
if [ -f ".env" ]; then
    info "  [OK] .env найден"
else
    if [ -f ".env.template" ]; then
        warn "  [MISSING] .env — копируем из .env.template"
        cp .env.template .env
        info "  [OK] .env создан из шаблона"
    else
        warn "  [MISSING] .env и .env.template — будут использованы дефолты из compose"
    fi
fi

# ═══════════════════════════════════════════════════════
# Итоговая структура
# ═══════════════════════════════════════════════════════
info ""
info "Структура ${PROJECT_HOST}/:"
if command -v tree >/dev/null 2>&1; then
    tree -L 3 "${PROJECT_HOST}"
else
    find "${PROJECT_HOST}" -maxdepth 3 -type d | sort
fi

# ═══════════════════════════════════════════════════════
# Что дальше
# ═══════════════════════════════════════════════════════
info ""
info "═══════════ Setup complete ═══════════"
info ""
info "Дальнейшие шаги:"
info "  1) docker compose up -d"
info "  2) docker compose ps                    # дождаться healthy"
info "  3) docker compose logs -f               # следить за логами"
info ""
info "Проверка эндпоинтов:"
info "  curl http://localhost:5000/healthcheck"
info "  curl http://localhost:5001/healthcheck"
info ""
info "Остановка:"
info "  docker compose down                     # данные сохраняются"
info "  docker compose down && rm -rf ${PROJECT_HOST}/data/*   # полный сброс БД"