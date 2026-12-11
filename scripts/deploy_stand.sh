#!/usr/bin/env bash
# Стенд «Мандата» на чистом сервере Ubuntu 22.04 или 24.04: Python из пакетов системы, служба systemd,
# nginx с HTTPS (Let's Encrypt), HSTS, лимиты частоты, запрет индексации. Консоль сотрудника — /console/.
# Запуск от root из папки проекта (клон репозитория):
#   bash scripts/deploy_stand.sh stand.example.ru
# Модель-советник: ключ читается из файла (права 600) и попадает только в /etc/mandat-stand.env (права 600), в
# репозиторий, журнал выкладки и историю команд — никогда. По умолчанию — OpenRouter:
#   MANDAT_STAND_LLM_KEY_FILE=/root/mandat-llm.key bash scripts/deploy_stand.sh stand.example.ru
# Сервер в России (OpenRouter отвечает ему 403) — YandexGPT Pro 5.1 через Yandex AI Studio, хост берётся из адреса:
#   MANDAT_STAND_LLM_KEY_FILE=/root/mandat-llm.key MANDAT_STAND_LLM_BASE_URL=https://ai.api.cloud.yandex.net/v1 \
#   MANDAT_STAND_LLM_MODEL='gpt://<каталог>/yandexgpt-5.1/latest' MANDAT_STAND_LLM_EXTRA='{}' \
#   bash scripts/deploy_stand.sh stand.example.ru
# MANDAT_STAND_LLM_KEY=off снимает модель. Повторный запуск обновляет код и перезапускает службу; настройки в
# /etc/mandat-stand.env сохраняются. Каждая выкладка — релиз /opt/mandat-stand/releases/<коммит> со своей .venv,
# служба работает из ссылки current, хранятся 3 последних. Новый релиз, который не поднялся, сменяется прежним сам.
# Откат одной командой: bash scripts/deploy_stand.sh rollback [<релиз>]; список: bash scripts/deploy_stand.sh releases
# За API Gateway (TLS у шлюза): nginx пускает только запросы с заголовком X-Mandat-Gateway: <секрет>, адрес клиента
# берёт из X-Forwarded-For. Секрет создаётся сам и хранится только в /etc/mandat-stand.env, на экран не выводится:
#   MANDAT_STAND_BEHIND_GATEWAY=1 MANDAT_STAND_ORIGINS=<домен шлюза> bash scripts/deploy_stand.sh <HOST>
# Свой секрет — файлом MANDAT_STAND_GATEWAY_SECRET_FILE (32–46 знаков A-Z a-z 0-9 _ -), снять режим —
# MANDAT_STAND_GATEWAY_SECRET=off.
# Эксплуатация: часовой пояс Москвы, swap на машине меньше 2 ГБ, потолок журнала systemd, сторож здоровья службы и
# nginx, ежедневная копия данных в 03:15 МСК (14 копий; с MANDAT_STAND_BACKUP_AGE_RECIPIENT=age1… — в age),
# проверка восстановления копии по воскресеньям, fail2ban для sshd и nginx, автоматические обновления безопасности.
# Без сертификата стенд остаётся работать по HTTP, а выкладка завершается с ошибкой; только HTTP — MANDAT_STAND_HTTPS=0.
set -euo pipefail
# Файлы приложения должна читать служба не от root: при umask 077 у оператора pip ставил пакет с правами 600, и служба
# падала с ModuleNotFoundError. Секреты (env, конфиг шлюза) получают 600 явно через chmod ниже.
umask 022

SRC=$(cd "$(dirname "$0")/.." && pwd)
APP=/opt/mandat-stand
# Релизы: releases/<коммит>[-dirty…] со своей .venv; current — ссылка на работающий.
RELEASES=$APP/releases
CURRENT=$APP/current
KEEP_RELEASES=3
STATE=/var/lib/mandat-stand
BACKUPS=/var/backups/mandat-stand
ENV_FILE=/etc/mandat-stand.env
UNIT=/etc/systemd/system/mandat-stand.service
HARDENING=/etc/systemd/system/mandat-stand.service.d/hardening.conf
SITE=/etc/nginx/sites-available/mandat-stand
WATCHDOG=/usr/local/sbin/mandat-stand-watchdog
WATCHDOG_ENV=/etc/mandat-stand-watchdog.env
BACKUP_BIN=/usr/local/sbin/mandat-stand-backup
LOCK=/run/lock/mandat-stand-deploy.lock
PORT=${MANDAT_STAND_PORT:-8000}
LLM_KEY=${MANDAT_STAND_LLM_KEY:-}
# Ключ модели из файла: в командной строке и истории оболочки его нет.
if [ -n "${MANDAT_STAND_LLM_KEY_FILE:-}" ]; then LLM_KEY=$(tr -d '[:space:]' < "$MANDAT_STAND_LLM_KEY_FILE"); fi
# Потолок памяти службы (systemd MemoryHigh и MemoryMax): маленькая машина не уходит в OOM всей системой.
MEMORY_HIGH=${MANDAT_STAND_MEMORY_HIGH:-800M}
MEMORY_MAX=${MANDAT_STAND_MEMORY_MAX:-1G}
LLM_MODEL=${MANDAT_STAND_LLM_MODEL:-mistralai/mistral-small-3.2-24b-instruct}
LLM_BUDGET=${MANDAT_STAND_LLM_BUDGET:-1}
# Провайдер модели: адрес OpenAI-совместимого API, разрешённые хосты (по умолчанию — хост из адреса) и доп. поля.
LLM_BASE_URL=${MANDAT_STAND_LLM_BASE_URL:-https://openrouter.ai/api/v1}
# OpenRouter: только провайдеры без хранения запросов и стоимость вызова в ответе (её считает дневной бюджет).
# Yandex AI Studio поля OpenRouter не нужны: MANDAT_STAND_LLM_EXTRA='{}'.
OPENROUTER_EXTRA='{"provider":{"data_collection":"deny"},"usage":{"include":true}}'
LLM_EXTRA=${MANDAT_STAND_LLM_EXTRA:-$OPENROUTER_EXTRA}
EMAIL=${MANDAT_STAND_EMAIL:-}
SWAP_MB=${MANDAT_STAND_SWAP_MB:-1024}
FAIL2BAN=${MANDAT_STAND_FAIL2BAN:-1}
FAIL2BAN_IGNORE=${MANDAT_STAND_FAIL2BAN_IGNORE:-}
HTTPS=${MANDAT_STAND_HTTPS:-1}
# Копии: открытые ключи age через запятую (закрытый ключ на машину не кладётся) и свой скрипт загрузки оператора.
BACKUP_AGE=${MANDAT_STAND_BACKUP_AGE_RECIPIENT:-}
BACKUP_UPLOAD=${MANDAT_STAND_BACKUP_UPLOAD:-}
ACTION=deploy TARGET="" DOMAIN=""
case "${1:-}" in
  rollback) ACTION=rollback; TARGET=${2:-} ;;
  releases) ACTION=releases ;;
  *) DOMAIN=${1:-${MANDAT_STAND_DOMAIN:-}} ;;
esac

log() { printf '\n== %s\n' "$*"; }
die() { printf 'ошибка: %s\n' "$*" >&2; exit 1; }
warn() { printf 'предупреждение: %s\n' "$*" >&2; }
# Хост адреса модели — так, как его разбирает служба (urllib.parse): разбор строки средствами bash расходился с ним
# на адресах с ?, # и [IPv6], и проверка списка хостов здесь и в службе видела бы разные хосты.
url_host() {
  python3 - "$1" <<'PY'
import sys
from urllib.parse import urlsplit

try:
    parts = urlsplit(sys.argv[1])
    parts.port
except ValueError:
    sys.exit(1)
if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
    sys.exit(1)
print(parts.hostname.lower())
PY
}
[ "$(id -u)" = 0 ] || die "запустите от root"
# Одна выкладка или откат за раз: вторая, запущенная параллельно, перемешала бы релизы, unit и nginx. Блокировка
# снимается сама с выходом скрипта; сторож здоровья, пока она держится, службу не трогает.
mkdir -p "$(dirname "$LOCK")"
exec 9>"$LOCK"
flock -n 9 || die "уже идёт другая выкладка или откат ($LOCK): дождитесь их конца"
command -v python3 >/dev/null || die "нужен python3"
LLM_HOST=$(url_host "$LLM_BASE_URL") || die "MANDAT_STAND_LLM_BASE_URL: нужен адрес https://<хост>/…, без логина в адресе"
LLM_HOSTS=${MANDAT_STAND_LLM_HOSTS:-$LLM_HOST}; LLM_HOSTS=${LLM_HOSTS,,}
case "$LLM_HOSTS" in ''|*[!A-Za-z0-9.,-]*) die "MANDAT_STAND_LLM_HOSTS: только имена хостов через запятую, без схемы и пробелов" ;; esac
case ",$LLM_HOSTS," in *",$LLM_HOST,"*) ;; *) die "MANDAT_STAND_LLM_HOSTS не содержит $LLM_HOST — хост из MANDAT_STAND_LLM_BASE_URL" ;; esac
case "$LLM_EXTRA" in *"'"* | *$'\n'*) die "MANDAT_STAND_LLM_EXTRA: JSON в одну строку, без одинарных кавычек" ;; '{'*'}') ;; *) die "MANDAT_STAND_LLM_EXTRA: нужен JSON-объект, например '{}'" ;; esac
for limit in "$MEMORY_HIGH" "$MEMORY_MAX"; do
  [[ "$limit" =~ ^[0-9]+[KMG]$ ]] || die "MANDAT_STAND_MEMORY_HIGH и MANDAT_STAND_MEMORY_MAX: число с K, M или G, например 800M"
done
case "$HTTPS" in 0|1) ;; *) die "MANDAT_STAND_HTTPS: 1 (по умолчанию, сертификат Let's Encrypt) или 0 (только HTTP)" ;; esac
if [ -n "$BACKUP_AGE" ] && [ "$BACKUP_AGE" != off ]; then
  for key in ${BACKUP_AGE//,/ }; do
    [[ "$key" =~ ^age1[0-9a-z]{58}$ ]] || die "MANDAT_STAND_BACKUP_AGE_RECIPIENT: открытые ключи age (age1…) через запятую"
  done
fi
if [ -n "$BACKUP_UPLOAD" ] && [ "$BACKUP_UPLOAD" != off ]; then
  [[ "$BACKUP_UPLOAD" =~ ^/[A-Za-z0-9._/-]+$ ]] && [ -x "$BACKUP_UPLOAD" ] \
    || die "MANDAT_STAND_BACKUP_UPLOAD: абсолютный путь к исполняемому скрипту оператора"
fi
[[ -z "$TARGET" || "$TARGET" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "релиз: имя из bash scripts/deploy_stand.sh releases"

python_bin() {
  for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
      echo "$candidate"; return 0
    fi
  done
  return 1
}

install_package() {  # install_package <каталог релиза>: своя .venv релиза
  # Зависимости только из lock-файлов с хешами, как в Docker-образе; сам пакет — без зависимостей. Каждый шаг
  # проверяется явно: функцию вызывают в условии, где set -e не действует.
  local dir=$1 py
  py=$(python_bin) || return 1
  "$py" -m venv "$dir/.venv" || return 1
  "$dir/.venv/bin/pip" install -q --require-hashes -r "$dir/requirements/pip.lock" || return 1
  "$dir/.venv/bin/pip" install -q --require-hashes -r "$dir/requirements/runtime.lock" -r "$dir/requirements/build.lock" \
    || return 1
  "$dir/.venv/bin/pip" install -q --no-deps --no-build-isolation --force-reinstall "$dir" || return 1
}

self_check() {
  log "Проверка"
  local url="http://127.0.0.1:$PORT" jar sid
  for _ in $(seq 1 30); do curl -fsS "$url/health" >/dev/null 2>&1 && break; sleep 1; done
  curl -fsS "$url/health" | grep -q '"console":true' || die "служба не отвечает или консоль выключена: journalctl -u mandat-stand -n 50"
  curl -fsS -o /dev/null "$url/console/" || die "страница консоли не открылась"
  # Сессия консоли и демо-кейс через HTTP API: cookie передаётся явно, у неё Secure для HTTPS.
  sid=$(curl -fsS -D - -o /dev/null -H 'Content-Type: application/json' -d '{}' "$url/console/api/session" \
    | tr -d '\r' | sed -n 's/^[Ss]et-[Cc]ookie: mandat_console=\([^;]*\).*/\1/p')
  [ -n "$sid" ] || die "сессия консоли не открылась"
  jar="mandat_console=$sid"
  curl -fsS -b "$jar" -H 'Content-Type: application/json' -d '{"demo":"14_old_director_charter_cleared"}' \
    "$url/console/api/check" | grep -q '"verdict":"confirmed"' || die "демо-кейс не прошёл проверку"
  curl -fsS -b "$jar" -H 'Content-Type: application/json' -d '{}' "$url/console/api/dbo/issue" \
    | grep -q '"verdict":"confirmed"' || die "удостоверение ДБО не выпущено"
  curl -fsS -b "$jar" -H 'Content-Type: application/json' -d '{"scenario":"pay"}' "$url/console/api/dbo/authorize" \
    | grep -q '"allowed":true' || die "допуск платежа не прошёл"
  [ "$(curl -sS -o /dev/null -w '%{http_code}' -I "$url/console/api/check")" = 405 ] \
    || die "HEAD на маршруте с действием не отвергнут"
  echo "служба: $(curl -fsS "$url/health")"
}

# Перезапуск службы с проверкой стенда (как self_check, без вывода). Ложь — служба не поднялась или не отвечает.
start_ok() {
  systemctl daemon-reload
  systemctl reset-failed mandat-stand 2>/dev/null || true
  systemctl restart mandat-stand 2>/dev/null && ( self_check ) >/dev/null 2>&1
}

# --- релизы ------------------------------------------------------------------------------------------------------

release_id() {  # коммит выкладки для BUILD и /health; -dirty — в выкладываемых файлах есть незакоммиченные правки
  local sha
  if [ -n "${MANDAT_COMMIT:-}" ]; then echo "${MANDAT_COMMIT,,}"; return 0; fi
  sha=$(git -c safe.directory="$SRC" -C "$SRC" rev-parse HEAD 2>/dev/null) || { echo local; return 0; }
  if [ -n "$(git -c safe.directory="$SRC" -C "$SRC" status --porcelain -- src pyproject.toml README.md LICENSE \
      NOTICE.md evidence.json submission/analytics/out/model_values.json requirements 2>/dev/null)" ]; then
    echo "$sha-dirty"
  else
    echo "$sha"
  fi
}

releases_by_age() {  # имена каталогов релизов, от нового к старому
  [ -d "$RELEASES" ] || return 0
  find "$RELEASES" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %f\n' | sort -rn | cut -d' ' -f2-
}

current_release() {  # имя работающего релиза; пусто — ссылки current ещё нет
  if [ -L "$CURRENT" ]; then basename "$(readlink -f "$CURRENT")"; fi
}

previous_release() {  # самый свежий собранный релиз, кроме работающего
  local current name
  current=$(current_release)
  releases_by_age | while read -r name; do
    if [ "$name" != "$current" ] && [ -f "$RELEASES/$name/.complete" ]; then echo "$name"; break; fi
  done
}

prune_releases() {  # оставить KEEP_RELEASES собранных релизов, работающий — всегда; недособранные удалить
  local current name kept=1
  current=$(current_release)
  releases_by_age | while read -r name; do
    [ "$name" = "$current" ] && continue
    if [ -f "$RELEASES/$name/.complete" ] && [ "$kept" -lt "$KEEP_RELEASES" ]; then kept=$((kept + 1)); continue; fi
    rm -rf "${RELEASES:?}/$name"
  done
}

link_release() {  # link_release <имя>: ссылка current меняется одним rename, служба видит старый или новый релиз
  ln -sfn "$RELEASES/$1" "$CURRENT.new" && mv -Tf "$CURRENT.new" "$CURRENT"
}

build_release() {  # build_release <каталог>: файлы релиза, BUILD и своя .venv; собранный помечен .complete
  local dir=$1
  rm -rf "$dir"
  mkdir -p "$dir/submission/analytics/out"
  cp -a "$SRC/src" "$dir/src"
  find "$dir/src" -name __pycache__ -prune -exec rm -rf {} +
  cp "$SRC/pyproject.toml" "$SRC/README.md" "$SRC/LICENSE" "$SRC/NOTICE.md" "$dir/"
  # Вкладка «Аналитика» консоли берёт числа сборки из рабочего каталога службы, как BUILD.
  cp "$SRC/evidence.json" "$dir/"
  cp "$SRC/submission/analytics/out/model_values.json" "$dir/submission/analytics/out/"
  cp -a "$SRC/requirements" "$dir/requirements"
  echo "$RELEASE" > "$dir/BUILD"  # виден в /health: какой коммит работает на стенде
  if ! install_package "$dir"; then
    rm -rf "$dir"
    die "зависимости релиза не установились: служба работает на прежнем релизе"
  fi
  chown -R root:root "$dir"
  touch "$dir/.complete"
}

# --- ограничения systemd -----------------------------------------------------------------------------------------

harden_conf() {  # harden_conf [af] [sys] [deny]: drop-in службы с принятыми ограничениями
  local group
  echo "# Ограничения службы, прошедшие проверку запуска: scripts/deploy_stand.sh добавляет их по одному."
  echo "[Service]"
  for group in "$@"; do
    case "$group" in
      af) echo "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" ;;
      # Запрещённый вызов возвращает EPERM, а не убивает процесс: редкий путь кода даёт ошибку запроса, а не падение.
      sys) printf '%s\n' "SystemCallArchitectures=native" "SystemCallFilter=@system-service" "SystemCallErrorNumber=EPERM" ;;
      deny) echo "SystemCallFilter=~@privileged @resources" ;;
    esac
  done
}

harden_name() {
  case "$1" in
    af) echo "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" ;;
    sys) echo "SystemCallFilter=@system-service" ;;
    deny) echo "SystemCallFilter=~@privileged @resources" ;;
  esac
}

harden() {  # каждое ограничение — отдельным шагом с проверкой запуска; не поднялась — ограничение снимается
  local accepted=() group last=ok
  mkdir -p "$(dirname "$HARDENING")"
  if [ -f "$HARDENING" ] && [ "$(cat "$HARDENING")" = "$(harden_conf af sys deny)" ]; then
    echo "ограничения systemd приняты прошлой выкладкой, служба с ними только что прошла проверку"
    return 0
  fi
  for group in af sys deny; do
    if [ "$group" = deny ] && [[ " ${accepted[*]-} " != *" sys "* ]]; then continue; fi
    harden_conf "${accepted[@]}" "$group" > "$HARDENING"
    if start_ok; then
      accepted+=("$group")
      last=ok
      echo "ограничение $(harden_name "$group"): служба стартует, оставлено"
    else
      last=failed
      warn "ограничение $(harden_name "$group"): служба с ним не стартует, снято"
    fi
  done
  if [ "$last" = failed ]; then
    harden_conf "${accepted[@]}" > "$HARDENING"
    start_ok || { rm -f "$HARDENING"; start_ok; } \
      || die "служба не стартует и без ограничений systemd: journalctl -u mandat-stand -n 80"
  fi
}

# --- файл настроек -----------------------------------------------------------------------------------------------

env_set() {  # env_set КЛЮЧ ЗНАЧЕНИЕ: строка КЛЮЧ= заменяется, остальные строки файла остаются как были
  local tmp
  tmp=$(mktemp "$ENV_FILE.XXXXXX")
  { grep -v "^$1=" "$ENV_FILE" || true; printf '%s=%s\n' "$1" "$2"; } > "$tmp"
  chmod 600 "$tmp" && mv -f "$tmp" "$ENV_FILE"
}

env_unset() {  # env_unset КЛЮЧ: только строка КЛЮЧ=
  local tmp
  tmp=$(mktemp "$ENV_FILE.XXXXXX")
  { grep -v "^$1=" "$ENV_FILE" || true; } > "$tmp"
  chmod 600 "$tmp" && mv -f "$tmp" "$ENV_FILE"
}

if [ "$ACTION" = releases ]; then
  current=$(current_release)
  releases_by_age | while read -r name; do
    mark=" " note=""
    [ "$name" = "$current" ] && mark="*"
    [ -f "$RELEASES/$name/.complete" ] || note="  (не собран)"
    printf '%s %s  %s  BUILD %s%s\n' "$mark" "$name" "$(date -r "$RELEASES/$name" '+%Y-%m-%d %H:%M')" \
      "$(cat "$RELEASES/$name/BUILD" 2>/dev/null || echo -)" "$note"
  done
  exit 0
fi

if [ "$ACTION" = rollback ]; then
  log "Откат"
  FROM=$(current_release)
  [ -n "$FROM" ] || die "релизов нет: откат появится после выкладки этим скриптом ($RELEASES)"
  TARGET=${TARGET:-$(previous_release)}
  [ -n "$TARGET" ] || die "другого собранного релиза нет: bash scripts/deploy_stand.sh releases"
  [ -f "$RELEASES/$TARGET/.complete" ] || die "релиза $TARGET нет или он не собран: bash scripts/deploy_stand.sh releases"
  [ "$TARGET" != "$FROM" ] || die "релиз $TARGET уже работает"
  link_release "$TARGET"
  if ! start_ok; then
    link_release "$FROM"
    start_ok || die "релиз $TARGET не поднялся, и $FROM после возврата тоже: journalctl -u mandat-stand -n 80"
    die "релиз $TARGET не поднялся: возвращён $FROM, он работает"
  fi
  self_check
  echo "Работает релиз $TARGET (был $FROM). Вернуть: bash scripts/deploy_stand.sh rollback $FROM"
  exit 0
fi

[ -n "$DOMAIN" ] || die "укажите домен: bash scripts/deploy_stand.sh stand.example.ru"

log "Пакеты"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq nginx certbot python3-certbot-nginx curl ca-certificates unattended-upgrades >/dev/null
if { [ -n "$BACKUP_AGE" ] && [ "$BACKUP_AGE" != off ]; } \
  || { [ -z "$BACKUP_AGE" ] && grep -qs '^MANDAT_STAND_BACKUP_AGE_RECIPIENT=' "$ENV_FILE"; }; then
  apt-get install -y -qq age >/dev/null || die "копии шифруются age: apt-get install age (Ubuntu 22.04+, universe)"
fi
if ! python_bin >/dev/null; then
  # Ubuntu 22.04: системный Python 3.10, пакету нужен 3.11+ (universe).
  apt-get install -y -qq python3.11 python3.11-venv >/dev/null || die "нужен Python 3.11+: apt-get install python3.11 python3.11-venv"
fi
PYV=$(python_bin) || die "нужен Python 3.11+"
apt-get install -y -qq "$("$PYV" -c 'import sys; print(f"python{sys.version_info[0]}.{sys.version_info[1]}-venv")')" >/dev/null \
  || apt-get install -y -qq python3-venv >/dev/null

log "Система: часовой пояс, swap, журнал systemd, обновления безопасности"
# Время стенда — московское: день бюджета модели, копия в 03:15 и журналы nginx читаются без пересчёта.
if [ "$(timedatectl show -p Timezone --value 2>/dev/null)" != Europe/Moscow ]; then
  timedatectl set-timezone Europe/Moscow 2>/dev/null \
    || { ln -sf /usr/share/zoneinfo/Europe/Moscow /etc/localtime && echo Europe/Moscow > /etc/timezone; }
fi
timedatectl set-ntp true 2>/dev/null || true
MEM_KB=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
if [ "$MEM_KB" -lt 2097152 ] && ! swapon --noheadings --show=NAME | grep -q .; then
  # Меньше 2 ГБ памяти: swap-файл страхует службу от OOM на пике (прогон корпуса, установка зависимостей).
  if [ ! -f /swapfile ]; then
    fallocate -l "${SWAP_MB}M" /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count="$SWAP_MB" status=none
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
  fi
  if swapon /swapfile 2>/dev/null; then
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    echo 'vm.swappiness=10' > /etc/sysctl.d/90-mandat-stand.conf
    sysctl -q -p /etc/sysctl.d/90-mandat-stand.conf || true
  else
    warn "swap не включился (контейнер или файловая система без swap-файлов): стенд работает без него"
  fi
fi
# Служба пишет журнал только в journald (файлов журнала у неё нет, logrotate не нужен); журнал аудита
# journal.jsonl сам делится на сегменты и logrotate не трогается: обрезка разорвала бы цепочку хешей.
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/mandat-stand.conf <<'CONF'
# Журнал systemd на маленьком сервере: не больше 200 МБ на диске и месяца истории.
[Journal]
SystemMaxUse=200M
RuntimeMaxUse=50M
MaxRetentionSec=1month
CONF
systemctl restart systemd-journald
# Обновления безопасности ставятся сами (источники -security из 50unattended-upgrades), перезагрузку делает оператор.
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT
cat > /etc/apt/apt.conf.d/52mandat-stand-upgrades <<'APT'
Unattended-Upgrade::Automatic-Reboot "false";
APT

case "$SRC" in "$APP" | "$APP"/*) die "запустите скрипт из клона репозитория, а не из $APP" ;; esac
RELEASE=$(release_id)
[[ "$RELEASE" =~ ^([0-9a-f]{7,40}(-dirty)?|local)$ ]] || die "MANDAT_COMMIT: коммит, 7–40 знаков hex и, если нужно, -dirty"
# Чистый коммит — один каталог на коммит, повторная выкладка его берёт. Правки без коммита каждый раз собираются в
# новый каталог: работающий релиз под службой не переписывается.
RELEASE_NAME=$RELEASE
case "$RELEASE" in *-dirty | local) RELEASE_NAME="$RELEASE.$(date +%Y%m%d-%H%M%S)" ;; esac
log "Релиз $RELEASE_NAME в $RELEASES"
id mandat >/dev/null 2>&1 || useradd --system --home-dir "$STATE" --shell /usr/sbin/nologin mandat
mkdir -p "$RELEASES" "$STATE" "$BACKUPS"
if [ -f "$RELEASES/$RELEASE_NAME/.complete" ] && [ "$RELEASE_NAME" = "$RELEASE" ]; then
  echo "релиз $RELEASE уже собран: выкладка берёт его"
  touch "$RELEASES/$RELEASE_NAME"
else
  [ "$RELEASE_NAME" != "$(current_release)" ] \
    || die "релиз $RELEASE_NAME работает, но не собран до конца: удалите ссылку $CURRENT"
  build_release "$RELEASES/$RELEASE_NAME"
fi
chown mandat:mandat "$STATE" "$BACKUPS" && chmod 700 "$STATE" "$BACKUPS"
# Состояние до выкладки: если новый релиз не поднимется, вернутся прежние ссылка, unit, ограничения и настройки.
SAVED=$(mktemp -d)
trap 'rm -rf "$SAVED"' EXIT
PREV_LINK=$(readlink "$CURRENT" 2>/dev/null || true)
for saved in "$ENV_FILE:env" "$UNIT:unit" "$HARDENING:hardening"; do
  if [ -f "${saved%:*}" ]; then cp -p "${saved%:*}" "$SAVED/${saved##*:}"; fi
done

log "Настройки службы: $ENV_FILE"
# В файле будут ключ модели и секрет шлюза: права 600 с момента создания, а не после того, как ключ записан.
if [ ! -f "$ENV_FILE" ]; then
  (umask 077 && cat > "$ENV_FILE" <<ENV
# Стенд «Мандата»: консоль сотрудника /console/ на вымышленных данных. В pilot и prod консоль не стартует.
MANDAT_ENV=demo
MANDAT_STAND=1
# Учётные записи консоли сервер создаёт сам на каждую сессию браузера: operator, reviewer (юрист), dbo.
# Токены живут в памяти службы и в браузер не уходят; admin и удаление кейсов консоли недоступны.
MANDAT_STAND_SECURE_COOKIE=1
MANDAT_STAND_DIR=$STATE
MANDAT_API_JOURNAL=$STATE/journal.jsonl
# Лимит запросов API по адресу держит nginx (limit_req). Адрес клиента служба берёт из X-Forwarded-For, который
# nginx перезаписывает, и только от 127.0.0.1: лимиты консоли (сессии, прогон, модель) — по клиенту, а не общие.
MANDAT_API_RATE_PER_MIN=0
MANDAT_TRUSTED_PROXIES=127.0.0.1
MANDAT_API_MAX_CONCURRENCY=64
ENV
  )
fi
chown root:root "$ENV_FILE" && chmod 600 "$ENV_FILE"
# Стенд, выложенный раньше: без этой строки служба видела всех клиентов как 127.0.0.1 и делила их лимиты консоли.
grep -q '^MANDAT_TRUSTED_PROXIES=' "$ENV_FILE" || echo "MANDAT_TRUSTED_PROXIES=127.0.0.1" >> "$ENV_FILE"
# Ключ псевдонимизации реквизитов перед моделью: свой у каждого стенда, иначе токены строятся на открытом ключе
# разработки и ИНН в запросе к модели подбирается перебором. Создаётся один раз и дальше не меняется.
grep -q '^MANDAT_PII_KEY=' "$ENV_FILE" \
  || echo "MANDAT_PII_KEY=$(openssl rand -hex 32 2>/dev/null || od -An -N32 -tx1 /dev/urandom | tr -d ' \n')" >> "$ENV_FILE"
if [ -n "$LLM_KEY" ]; then
  # Заменяются только строки, которые ведёт выкладка. Свои строки MANDAT_LLM_* оператора (пороги предохранителя,
  # кэш, потолки токенов и вызовов, частная сеть модели) остаются: прежний sed по префиксу стирал и их.
  if [ "$LLM_KEY" = off ]; then
    for key in MANDAT_LLM_BASE_URL MANDAT_LLM_MODEL MANDAT_LLM_API_KEY MANDAT_LLM_ALLOWED_HOSTS MANDAT_LLM_EXTRA; do
      env_unset "$key"
    done
  else
    env_set MANDAT_LLM_BASE_URL "$LLM_BASE_URL"
    env_set MANDAT_LLM_MODEL "$LLM_MODEL"
    env_set MANDAT_LLM_API_KEY "$LLM_KEY"
    env_set MANDAT_LLM_ALLOWED_HOSTS "$LLM_HOSTS"
    env_set MANDAT_LLM_EXTRA "'$LLM_EXTRA'"
    env_set MANDAT_LLM_BUDGET_USD_PER_DAY "$LLM_BUDGET"
  fi
elif grep -q '^MANDAT_LLM_API_KEY=' "$ENV_FILE"; then
  # Модель уже подключена: недостающие настройки дописываются, адрес, ключ и выбор модели остаются. Поля OpenRouter
  # дописываются только модели OpenRouter: YandexGPT и модель банка без строки MANDAT_LLM_EXTRA работают с '{}'.
  if ! grep -q '^MANDAT_LLM_EXTRA=' "$ENV_FILE" \
    && { [ -n "${MANDAT_STAND_LLM_EXTRA:-}" ] || grep -q '^MANDAT_LLM_BASE_URL=https://openrouter\.ai/' "$ENV_FILE"; }; then
    echo "MANDAT_LLM_EXTRA='$LLM_EXTRA'" >> "$ENV_FILE"
  fi
  grep -q '^MANDAT_LLM_BUDGET_USD_PER_DAY=' "$ENV_FILE" || echo "MANDAT_LLM_BUDGET_USD_PER_DAY=$LLM_BUDGET" >> "$ENV_FILE"
fi
# Счётчики дня модели (вызовы, токены, расход) — в файле: перезапуск службы не обнуляет бюджет.
grep -q '^MANDAT_LLM_BUDGET_FILE=' "$ENV_FILE" || echo "MANDAT_LLM_BUDGET_FILE=$STATE/llm-budget.json" >> "$ENV_FILE"
# Темп модели на весь стенд: не больше MANDAT_STAND_LLM_PER_MINUTE вызовов в минуту (5), сверх — ответ по правилам.
# Явное значение при запуске заменяет строку; без него остаётся то, что оператор уже записал.
if [ -n "${MANDAT_STAND_LLM_PER_MINUTE:-}" ]; then
  env_set MANDAT_LLM_CALLS_PER_MINUTE "$MANDAT_STAND_LLM_PER_MINUTE"
else
  grep -q '^MANDAT_LLM_CALLS_PER_MINUTE=' "$ENV_FILE" || echo "MANDAT_LLM_CALLS_PER_MINUTE=5" >> "$ENV_FILE"
fi
# Потолок вызовов модели за день по Москве (MANDAT_STAND_LLM_CALLS_PER_DAY, 300 на стенде): посетителям хватает
# с запасом, а худший случай за сутки втрое дешевле потолка по умолчанию в коде (1000).
if [ -n "${MANDAT_STAND_LLM_CALLS_PER_DAY:-}" ]; then
  env_set MANDAT_LLM_BUDGET_CALLS_PER_DAY "$MANDAT_STAND_LLM_CALLS_PER_DAY"
else
  grep -q '^MANDAT_LLM_BUDGET_CALLS_PER_DAY=' "$ENV_FILE" || echo "MANDAT_LLM_BUDGET_CALLS_PER_DAY=300" >> "$ENV_FILE"
fi
# Потолок токенов за день (MANDAT_STAND_LLM_TOKENS_PER_DAY, 600 000 на стенде): 300 вызовов по ~4,6 тыс. токенов
# в худшем случае не пройдут, а обычный день стенда укладывается с запасом.
if [ -n "${MANDAT_STAND_LLM_TOKENS_PER_DAY:-}" ]; then
  env_set MANDAT_LLM_BUDGET_TOKENS_PER_DAY "$MANDAT_STAND_LLM_TOKENS_PER_DAY"
else
  grep -q '^MANDAT_LLM_BUDGET_TOKENS_PER_DAY=' "$ENV_FILE" || echo "MANDAT_LLM_BUDGET_TOKENS_PER_DAY=600000" >> "$ENV_FILE"
fi
if [ -n "${MANDAT_STAND_ORIGINS:-}" ]; then  # адреса HTTPS-прокси перед стендом (API Gateway), через запятую
  case "$MANDAT_STAND_ORIGINS" in
    *[!A-Za-z0-9.,:-]*) echo "MANDAT_STAND_ORIGINS: только имена хостов через запятую, без схемы и пробелов" >&2; exit 1 ;;
  esac
  sed -i '/^MANDAT_STAND_ORIGINS=/d' "$ENV_FILE"
  echo "MANDAT_STAND_ORIGINS=$MANDAT_STAND_ORIGINS" >> "$ENV_FILE"
fi
# Режим «за шлюзом»: секрет из запуска, иначе из $ENV_FILE (повторный запуск режим сохраняет), иначе новый.
GATEWAY_SECRET=${MANDAT_STAND_GATEWAY_SECRET:-}
if [ -n "${MANDAT_STAND_GATEWAY_SECRET_FILE:-}" ]; then
  GATEWAY_SECRET=$(tr -d '[:space:]' < "$MANDAT_STAND_GATEWAY_SECRET_FILE")
fi
GATEWAY_NEW=0
if [ "$GATEWAY_SECRET" = off ] || [ "${MANDAT_STAND_BEHIND_GATEWAY:-}" = 0 ]; then
  sed -i '/^MANDAT_STAND_GATEWAY_SECRET=/d' "$ENV_FILE"
  GATEWAY_SECRET=""
else
  [ -n "$GATEWAY_SECRET" ] || GATEWAY_SECRET=$(sed -n 's/^MANDAT_STAND_GATEWAY_SECRET=//p' "$ENV_FILE" | tail -n 1)
  if [ -z "$GATEWAY_SECRET" ] && [ "${MANDAT_STAND_BEHIND_GATEWAY:-}" = 1 ]; then
    # 160 бит: 40 знаков hex. Сравнение в map nginx без учёта регистра, поэтому только строчные hex.
    GATEWAY_SECRET=$(openssl rand -hex 20 2>/dev/null || od -An -N20 -tx1 /dev/urandom | tr -d ' \n')
    GATEWAY_NEW=1
  fi
fi
if [ -n "$GATEWAY_SECRET" ]; then
  case "$GATEWAY_SECRET" in
    *[!A-Za-z0-9_-]*) die "MANDAT_STAND_GATEWAY_SECRET: только A-Z a-z 0-9 _ -" ;;
  esac
  # Не короче 32 знаков; не длиннее 46 — ключ map должен поместиться в корзину хеша nginx (64 байта).
  [ "${#GATEWAY_SECRET}" -ge 32 ] && [ "${#GATEWAY_SECRET}" -le 46 ] || die "MANDAT_STAND_GATEWAY_SECRET: от 32 до 46 знаков"
  sed -i '/^MANDAT_STAND_GATEWAY_SECRET=/d' "$ENV_FILE"
  echo "MANDAT_STAND_GATEWAY_SECRET=$GATEWAY_SECRET" >> "$ENV_FILE"
  # Браузер видит HTTPS шлюза: cookie сессии с Secure, хотя до машины запрос идёт по HTTP.
  if grep -q '^MANDAT_STAND_SECURE_COOKIE=' "$ENV_FILE"; then
    sed -i 's/^MANDAT_STAND_SECURE_COOKIE=.*/MANDAT_STAND_SECURE_COOKIE=1/' "$ENV_FILE"
  else
    echo "MANDAT_STAND_SECURE_COOKIE=1" >> "$ENV_FILE"
  fi
  grep -q '^MANDAT_STAND_ORIGINS=' "$ENV_FILE" \
    || warn "за шлюзом нужен MANDAT_STAND_ORIGINS=<домен шлюза>: иначе консоль отклонит POST со страницы шлюза"
fi
GATEWAY_HOST=$(sed -n 's/^MANDAT_STAND_ORIGINS=//p' "$ENV_FILE" | tail -n 1 | cut -d, -f1)
# Копии: открытые ключи age и скрипт загрузки оператора хранятся в настройках, повторный запуск их сохраняет; off снимает.
if [ "$BACKUP_AGE" = off ]; then env_unset MANDAT_STAND_BACKUP_AGE_RECIPIENT
elif [ -n "$BACKUP_AGE" ]; then env_set MANDAT_STAND_BACKUP_AGE_RECIPIENT "$BACKUP_AGE"; fi
if [ "$BACKUP_UPLOAD" = off ]; then env_unset MANDAT_STAND_BACKUP_UPLOAD
elif [ -n "$BACKUP_UPLOAD" ]; then env_set MANDAT_STAND_BACKUP_UPLOAD "$BACKUP_UPLOAD"; fi
if grep -q '^MANDAT_STAND_BACKUP_UPLOAD=' "$ENV_FILE" && ! grep -q '^MANDAT_STAND_BACKUP_AGE_RECIPIENT=' "$ENV_FILE"; then
  warn "MANDAT_STAND_BACKUP_UPLOAD работает только с MANDAT_STAND_BACKUP_AGE_RECIPIENT: открытые копии не выгружаются"
fi
chown root:root "$ENV_FILE" && chmod 600 "$ENV_FILE"

cat > "$UNIT" <<UNIT
[Unit]
Description=Mandat demo stand (staff console)
After=network-online.target
Wants=network-online.target
# Не больше 5 запусков за 5 минут: дальше служба остаётся упавшей, и её поднимает сторож здоровья.
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
User=mandat
Group=mandat
# Работающий релиз — ссылка current: откат меняет ссылку и перезапускает службу, unit остаётся тем же.
WorkingDirectory=$CURRENT
EnvironmentFile=$ENV_FILE
# Каталоги демо-издателя прежних запусков: ключи их списков жили в памяти процесса, списки больше не нужны.
ExecStartPre=/usr/bin/find $STATE -mindepth 1 -maxdepth 1 -type d -name mandat-stand-* -exec rm -rf {} +
ExecStart=$CURRENT/.venv/bin/mandat serve --host 127.0.0.1 --port $PORT
Restart=always
RestartSec=5
TimeoutStopSec=20
# Память службы: сверх MemoryHigh ядро её поджимает, на MemoryMax останавливает службу, а не всю машину.
MemoryHigh=$MEMORY_HIGH
MemoryMax=$MEMORY_MAX
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$STATE
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
CapabilityBoundingSet=
# RestrictAddressFamilies и SystemCallFilter — в mandat-stand.service.d/hardening.conf: выкладка добавляет их по
# одному и оставляет только те, с которыми служба стартует.

[Install]
WantedBy=multi-user.target
UNIT

log "Переключение на релиз $RELEASE_NAME"
link_release "$RELEASE_NAME"
systemctl enable -q mandat-stand
if ! start_ok; then
  started=0
  if [ -f "$HARDENING" ]; then
    warn "релиз не поднялся с ограничениями systemd прошлой выкладки: пробую без них"
    rm -f "$HARDENING"
    if start_ok; then started=1; fi
  fi
  if [ "$started" = 0 ]; then
    # Прежнее состояние целиком: ссылка (или выкладка до релизов), unit, ограничения, настройки.
    if [ -n "$PREV_LINK" ]; then
      ln -sfn "$PREV_LINK" "$CURRENT.new" && mv -Tf "$CURRENT.new" "$CURRENT"
    else
      rm -f "$CURRENT"
    fi
    for saved in "$UNIT:unit" "$HARDENING:hardening"; do
      if [ -f "$SAVED/${saved##*:}" ]; then cp -p "$SAVED/${saved##*:}" "${saved%:*}"; else rm -f "${saved%:*}"; fi
    done
    if [ -f "$SAVED/env" ]; then cp -p "$SAVED/env" "$ENV_FILE"; fi
    if [ -f "$SAVED/unit" ] && start_ok; then
      die "релиз $RELEASE_NAME не поднялся: работает прежний (${PREV_LINK:-выкладка до релизов}), journalctl -u mandat-stand -n 80"
    fi
    die "релиз $RELEASE_NAME не поднялся, прежнего нет или он тоже не поднялся: journalctl -u mandat-stand -n 80"
  fi
fi

log "Ограничения systemd: по одному, с проверкой запуска"
harden
prune_releases
# Выкладка до релизов держала код и .venv прямо в $APP: новый релиз поднялся, старые файлы больше не нужны.
for old in src src.prev src.new .venv BUILD BUILD.prev pyproject.toml README.md LICENSE NOTICE.md evidence.json \
  submission requirements build; do
  rm -rf "${APP:?}/$old"
done

log "Сторож здоровья, копии данных и проверка восстановления"
cat > "$WATCHDOG" <<'SH'
#!/usr/bin/env bash
# Сторож стенда «Мандата», раз в минуту. check — от пользователя службы, без прав root: /health службы напрямую и
# через nginx тем же путём, что посетитель (за шлюзом — с секретом шлюза в заголовке из stdin curl: в аргументах процесса
# и в журнале его нет). После MANDAT_STAND_WATCHDOG_FAILS неудач подряд (3) выходит с ошибкой, и systemd запускает
# repair от root: тот перезапускает то, что не отвечает, — службу или nginx. Остановленную оператором службу не
# поднимает; пока идёт выкладка или откат, молчит. probe — одна проверка без счётчика (её делает выкладка).
set -u
mode=${1:-check}
port=${MANDAT_STAND_PORT:-8000}
limit=${MANDAT_STAND_WATCHDOG_FAILS:-3}
count=${RUNTIME_DIRECTORY:-/run/mandat-stand-watchdog}/fails
lock=${MANDAT_STAND_DEPLOY_LOCK:-/run/lock/mandat-stand-deploy.lock}
if [ "$mode" != probe ] && [ -e "$lock" ]; then
  flock -n -E 75 "$lock" true 2>/dev/null
  if [ $? -eq 75 ]; then echo "идёт выкладка: проверка пропущена"; exit 0; fi
fi
direct() { curl -fsS -m 10 -o /dev/null "http://127.0.0.1:$port/health"; }
via_nginx() {  # код возврата — код curl: 7, 28, 52, 56 — nginx не отвечает, 22 — ответил ошибкой
  local domain=${MANDAT_STAND_DOMAIN:-}
  local args=(-fsS -m 10 -o /dev/null)
  [ -n "$domain" ] || return 0
  if [ "${MANDAT_STAND_WATCHDOG_TLS:-0}" = 1 ]; then
    args+=(-k --resolve "$domain:443:127.0.0.1" "https://$domain/health")
  else
    args+=(-H "Host: $domain" "http://127.0.0.1/health")
  fi
  if [ -n "${MANDAT_STAND_GATEWAY_SECRET:-}" ]; then
    printf 'X-Mandat-Gateway: %s\n' "$MANDAT_STAND_GATEWAY_SECRET" | curl "${args[@]}" -H @-
  else
    curl "${args[@]}"
  fi
}
state=$(systemctl is-active mandat-stand 2>/dev/null)
if [ "$state" = inactive ] && [ "$mode" != probe ]; then rm -f "$count"; exit 0; fi
case "$mode" in
  probe)
    if [ "$state" != active ] || ! direct; then echo "служба не отвечает ($state)"; exit 1; fi
    via_nginx
    code=$?
    if [ "$code" != 0 ]; then echo "через nginx стенд не отвечает (код curl $code)"; exit 1; fi
    echo "служба и nginx отвечают"
    ;;
  check)
    problem=""
    if [ "$state" = failed ] || ! direct; then
      problem="служба"
    elif ! via_nginx; then
      problem="nginx"
    fi
    if [ -z "$problem" ]; then rm -f "$count"; exit 0; fi
    fails=$(( $(cat "$count" 2>/dev/null || echo 0) + 1 ))
    if [ "$fails" -lt "$limit" ]; then
      echo "$fails" > "$count"
      echo "здоровье не ответило ($problem): неудача $fails из $limit"
      exit 0
    fi
    rm -f "$count"
    echo "здоровье не ответило ($problem) $limit раз подряд: перезапуск"
    exit 1
    ;;
  repair)
    if [ "$state" = failed ] || ! direct; then
      echo "служба не отвечает: перезапуск mandat-stand"
      systemctl reset-failed mandat-stand 2>/dev/null || true
      exec systemctl restart mandat-stand
    fi
    via_nginx
    code=$?
    case "$code" in
      0) echo "служба и nginx отвечают: перезапуск не нужен" ;;
      7 | 28 | 52 | 56)
        if ! nginx -t -q 2>/dev/null; then
          echo "nginx не отвечает, а его настройка не проходит nginx -t: нужен оператор"
          exit 1
        fi
        echo "nginx не отвечает (код curl $code): перезапуск nginx"
        systemctl reset-failed nginx 2>/dev/null || true
        exec systemctl restart nginx
        ;;
      *)
        echo "nginx отвечает ошибкой (код curl $code): перезапуск не поможет, нужен оператор"
        exit 1
        ;;
    esac
    ;;
  *)
    echo "режим: check, repair или probe" >&2
    exit 2
    ;;
esac
SH
chmod 755 "$WATCHDOG"
cat > /etc/systemd/system/mandat-stand-watchdog.service <<UNIT
[Unit]
Description=Mandat stand health watchdog (service and nginx)
After=mandat-stand.service nginx.service
# Три неудачи подряд: сторож выходит с ошибкой, перезапуск делает отдельная служба от root.
OnFailure=mandat-stand-watchdog-repair.service

[Service]
Type=oneshot
# Проверке root не нужен: пользователь службы, только чтение файловой системы, счётчик неудач — в /run.
User=mandat
Group=mandat
# Порт, имя стенда, HTTPS и секрет шлюза — в своём файле (600): ключа модели и ключа ПДн у сторожа нет.
EnvironmentFile=-$WATCHDOG_ENV
RuntimeDirectory=mandat-stand-watchdog
RuntimeDirectoryPreserve=yes
ExecStart=$WATCHDOG check
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
UNIT
cat > /etc/systemd/system/mandat-stand-watchdog-repair.service <<UNIT
[Unit]
Description=Mandat stand watchdog repair: restart the service or nginx that does not answer

[Service]
Type=oneshot
EnvironmentFile=-$WATCHDOG_ENV
ExecStart=$WATCHDOG repair
UNIT
cat > /etc/systemd/system/mandat-stand-watchdog.timer <<'UNIT'
[Unit]
Description=Mandat stand health watchdog, every minute

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min
AccuracySec=5s

[Install]
WantedBy=timers.target
UNIT
cat > "$BACKUP_BIN" <<'SH'
#!/usr/bin/env bash
# Копии данных стенда «Мандата»: mandat-stand-backup daily | restore-check, от пользователя службы (таймеры systemd).
# С MANDAT_STAND_BACKUP_AGE_RECIPIENT (открытые ключи age через запятую) копия — tar, зашифрованный age:
# mandat-ГГГГММДД-ЧЧММСС.tar.age; закрытого ключа на машине нет, расшифровывают копию у себя. Открытые копии,
# снятые до включения шифрования, тоже шифруются. MANDAT_STAND_BACKUP_UPLOAD — свой скрипт оператора (например,
# выгрузка в Object Storage): получает путь свежей зашифрованной копии; открытые копии он не получает никогда.
set -euo pipefail
mode=${1:-daily}
mandat=${MANDAT_STAND_APP:-/opt/mandat-stand}/current/.venv/bin/mandat
state=${MANDAT_STAND_DIR:-/var/lib/mandat-stand}
out=${MANDAT_STAND_BACKUPS:-/var/backups/mandat-stand}
keep=${MANDAT_STAND_BACKUP_KEEP:-14}
upload=${MANDAT_STAND_BACKUP_UPLOAD:-}
recipients=() keys=${MANDAT_STAND_BACKUP_AGE_RECIPIENT:-}
for key in ${keys//,/ }; do recipients+=(-r "$key"); done

newest() {  # newest <шаблон>: имя самой свежей копии; имена mandat-ГГГГММДД-ЧЧММСС упорядочены по времени
  find "$out" -mindepth 1 -maxdepth 1 -name "$1" -printf '%f\n' | sort -r | head -n 1
}
encrypt() {  # encrypt <каталог копии> [ключи]: tar | age рядом с каталогами копий, затем открытый каталог удаляется
  local dir=$1 name target n=1
  shift
  name=$(basename "$dir") target="$out/$(basename "$dir").tar.age"
  while [ -e "$target" ]; do n=$((n + 1)) target="$out/$name-$n.tar.age"; done
  tar -C "$(dirname "$dir")" -cf - "$name" | age "$@" -o "$out/.$name.tar.age.partial"
  mv -f "$out/.$name.tar.age.partial" "$target"
  rm -rf "$dir"
  echo "$target"
}
snapshot() {  # snapshot <каталог>: свежая копия mandat backup; печатает её путь, код — как у mandat backup
  local status=0
  "$mandat" backup --data-dir "$state" --out "$1" --keep 1 --exclude 'mandat-stand-*' >&2 || status=$?
  find "$1" -mindepth 1 -maxdepth 1 -type d -name 'mandat-*' | head -n 1
  return "$status"
}

case "$mode" in
  daily)
    if [ "${#recipients[@]}" -eq 0 ]; then
      exec "$mandat" backup --data-dir "$state" --out "$out" --keep "$keep" --exclude 'mandat-stand-*'
    fi
    staging=$(mktemp -d "$out/.staging.XXXXXX")
    trap 'rm -rf "$staging"' EXIT
    status=0
    fresh=$(snapshot "$staging") || status=$?
    [ -n "$fresh" ] || exit "$(( status == 0 ? 1 : status ))"
    # Открытые копии, снятые до включения шифрования, — тоже в age: открытых данных в каталоге копий не остаётся.
    for dir in "$out"/mandat-*/; do
      if [ -d "$dir" ]; then encrypt "${dir%/}" "${recipients[@]}" >/dev/null; fi
    done
    sealed=$(encrypt "$fresh" "${recipients[@]}")
    find "$out" -mindepth 1 -maxdepth 1 -name 'mandat-*.tar.age' -printf '%f\n' | sort -r | tail -n +"$((keep + 1))" \
      | while read -r old; do rm -f "$out/$old"; done
    echo "копия зашифрована: $sealed"
    if [ -n "$upload" ]; then
      "$upload" "$sealed" || { echo "выгрузка копии не удалась: $upload" >&2; status=1; }
    fi
    exit "$status"
    ;;
  restore-check)
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    if [ "${#recipients[@]}" -eq 0 ]; then
      # Восстановление — копия каталога, как в инструкции; восстановленное сверяется с манифестом копии.
      latest=$(newest 'mandat-*')
      [ -n "$latest" ] || { echo "копий нет: $out" >&2; exit 1; }
      cp -a "$out/$latest" "$work/"
      "$mandat" backup-verify "$work/$latest"  # без exec: временный каталог удаляет trap
      exit 0
    fi
    # Зашифрованные копии: закрытого ключа на машине нет. Последняя копия свежая и в формате age, а весь путь
    # копия → tar → age → расшифровка → распаковка → проверка проходится на свежей копии с одноразовым ключом.
    latest=$(newest 'mandat-*.tar.age')
    [ -n "$latest" ] || { echo "зашифрованных копий нет: $out" >&2; exit 1; }
    [ "$(head -c 21 "$out/$latest")" = "age-encryption.org/v1" ] || { echo "$latest: не файл age" >&2; exit 1; }
    if [ -z "$(find "$out/$latest" -mmin -2940)" ]; then
      echo "$latest старше двух суток: ежедневная копия не снимается" >&2
      exit 1
    fi
    age-keygen -o "$work/key" 2>/dev/null
    fresh=$(snapshot "$work/plain")
    tar -C "$work/plain" -cf - "$(basename "$fresh")" | age -r "$(age-keygen -y "$work/key")" -o "$work/copy.tar.age"
    mkdir "$work/restored"
    age -d -i "$work/key" "$work/copy.tar.age" | tar -C "$work/restored" -xf -
    "$mandat" backup-verify "$work/restored/$(basename "$fresh")"
    ;;
  *)
    echo "режим: daily или restore-check" >&2
    exit 2
    ;;
esac
SH
chmod 755 "$BACKUP_BIN"
for timer in backup restore-check; do
  if [ "$timer" = backup ]; then what="Mandat stand backup of $STATE" run=daily rw="$STATE $BACKUPS"
  else what="Mandat stand restore check of the newest backup" run=restore-check rw="$STATE"; fi
  cat > "/etc/systemd/system/mandat-stand-$timer.service" <<UNIT
[Unit]
Description=$what

[Service]
Type=oneshot
User=mandat
Group=mandat
EnvironmentFile=$ENV_FILE
Environment=MANDAT_STAND_APP=$APP MANDAT_STAND_BACKUPS=$BACKUPS
ExecStart=$BACKUP_BIN $run
Nice=10
IOSchedulingClass=idle
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$rw
UNIT
done
cat > /etc/systemd/system/mandat-stand-backup.timer <<'UNIT'
[Unit]
Description=Mandat stand backup, daily at 03:15 Moscow time

[Timer]
OnCalendar=*-*-* 03:15:00 Europe/Moscow
Persistent=true

[Install]
WantedBy=timers.target
UNIT
cat > /etc/systemd/system/mandat-stand-restore-check.timer <<'UNIT'
[Unit]
Description=Mandat stand restore check of the newest backup, Sundays at 04:40 Moscow time

[Timer]
OnCalendar=Sun *-*-* 04:40:00 Europe/Moscow
Persistent=true

[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload

log "nginx и HTTPS для $DOMAIN"
# Тяжёлые действия (модель, прогон, шлюз): за API Gateway посетители приходят через общий NAT чаще, чем напрямую.
HEAVY_RATE=30r/m MEDIUM_RATE=60r/m
if [ -n "$GATEWAY_SECRET" ]; then HEAVY_RATE=120r/m MEDIUM_RATE=240r/m; fi
LIMITS_CONF=/etc/nginx/conf.d/mandat-stand-limits.conf
GATEWAY_CONF=/etc/nginx/conf.d/mandat-stand-gateway.conf
BANNED_DIR=/etc/nginx/mandat-stand-banned.d
# Прежняя настройка nginx стенда: если новая не пройдёт nginx -t, вернётся она, и nginx останется рабочим.
NGINX_SAVED=$(mktemp -d)
for conf in "$LIMITS_CONF" "$GATEWAY_CONF" "$SITE"; do
  if [ -f "$conf" ]; then cp -p "$conf" "$NGINX_SAVED/"; fi
done
# Ссылки sites-enabled — тоже: первая выкладка без прежнего сайта не оставит ссылку в пустоту, а снятый сайт
# default вернётся.
for link in mandat-stand default; do
  if [ -L "/etc/nginx/sites-enabled/$link" ]; then cp -P "/etc/nginx/sites-enabled/$link" "$NGINX_SAVED/enabled-$link"; fi
done
nginx_restore() {
  local conf link
  for conf in "$LIMITS_CONF" "$GATEWAY_CONF" "$SITE"; do
    if [ -f "$NGINX_SAVED/$(basename "$conf")" ]; then cp -p "$NGINX_SAVED/$(basename "$conf")" "$conf"; else rm -f "$conf"; fi
  done
  for link in mandat-stand default; do
    rm -f "/etc/nginx/sites-enabled/$link"
    if [ -L "$NGINX_SAVED/enabled-$link" ]; then cp -P "$NGINX_SAVED/enabled-$link" "/etc/nginx/sites-enabled/$link"; fi
  done
}
mkdir -p "$BANNED_DIR"
cat > "$LIMITS_CONF" <<NGINX
# Лимиты по адресу клиента (за шлюзом — по адресу из X-Forwarded-For): API, действия консоли, новая сессия и проверка
# кейса, тяжёлые действия, файлы страницы, одновременные соединения. Значения задаёт scripts/deploy_stand.sh, правка
# руками пропадёт при следующей выкладке. Ключ IPv6 — сеть /64 (первые 8 байт адреса): адрес внутри своей /64
# абонент меняет на каждый запрос, и лимит по полному адресу он бы обходил.
map \$binary_remote_addr \$mandat_client {
    "~(?s)^(?<net>.{8}).{8}\$" \$net;
    default \$binary_remote_addr;
}
limit_req_zone \$mandat_client zone=mandat_api:10m rate=10r/s;
limit_req_zone \$mandat_client zone=mandat_medium:10m rate=$MEDIUM_RATE;
limit_req_zone \$mandat_client zone=mandat_heavy:10m rate=$HEAVY_RATE;
# Файлы страницы: при первом открытии их два десятка, а посетители часто сидят за одним NAT.
limit_req_zone \$mandat_client zone=mandat_static:10m rate=30r/s;
limit_conn_zone \$mandat_client zone=mandat_conn:10m;
limit_req_status 429;
limit_conn_status 429;
server_tokens off;
NGINX
GATEWAY_SERVER=""
if [ -n "$GATEWAY_SECRET" ]; then
  mkdir -p "$BANNED_DIR"
  # Файл с секретом читает только root (мастер nginx читает настройки от root).
  (umask 077 && cat > "$GATEWAY_CONF" <<NGINX
# Стенд «Мандата» за API Gateway: секрет шлюза (scripts/deploy_stand.sh, копия — в $ENV_FILE).
# map ищет значение заголовка целиком по хешу: ни префиксов, ни регулярных выражений, по которым секрет можно
# угадывать по частям; разница времени сравнения — наносекунды на фоне миллисекунд сети, перебор 160 бит
# невозможен. Сравнение без учёта регистра, поэтому секрет — строчные hex.
map \$http_x_mandat_gateway \$mandat_gateway {
    default 0;
    $GATEWAY_SECRET 1;
}
map \$mandat_gateway \$mandat_refused {
    1 0;
    default 1;
}
# Отказ без секрета пишется отдельно и с адресом соединения: X-Forwarded-For в таком запросе пишет кто угодно.
log_format mandat_refused '\$realip_remote_addr - - [\$time_local] "\$request" \$status \$body_bytes_sent "\$http_user_agent"';
# Журнал доступа за шлюзом — combined и в конце X-Forwarded-For от шлюза: видно, чей адрес в цепочке последний (его
# nginx берёт адресом клиента для лимитов и бана). Если там адреса шлюза, а не клиентов, real_ip настроен не на тот хоп.
log_format mandat_gateway '\$remote_addr - \$remote_user [\$time_local] "\$request" \$status \$body_bytes_sent "\$http_referer" "\$http_user_agent" "\$http_x_forwarded_for"';
NGINX
  )
  chmod 600 "$GATEWAY_CONF"
  GATEWAY_SERVER="
    # За шлюзом: без заголовка X-Mandat-Gateway с секретом — 403 на любой путь, /health тоже (шлюз шлёт секрет
    # и на него), так что прямой путь по HTTP на машину закрыт. Самопроверка выкладки ходит в службу мимо nginx,
    # сторож здоровья — и через nginx, с секретом из /etc/mandat-stand-watchdog.env.
    if (\$mandat_gateway = 0) {
        return 403;
    }
    # Адрес клиента — из X-Forwarded-For. set_real_ip_from 0.0.0.0/0 (верить заголовку от любого соединения)
    # допустимо ТОЛЬКО потому, что запрос без секрета получает 403 раньше лимитов, бана и журнала доступа:
    # всё, что дошло до limit_req и fail2ban, пришло от шлюза. Берётся последний адрес цепочки — его дописал
    # шлюз (real_ip_recursive off); левые адреса присылает сам клиент, с recursive on и доверием ко всем
    # адресам nginx взял бы самый левый, и клиент выбирал бы себе адрес для лимитов и бана.
    set_real_ip_from 0.0.0.0/0;
    set_real_ip_from ::/0;
    real_ip_header X-Forwarded-For;
    real_ip_recursive off;
    access_log /var/log/nginx/access.log mandat_gateway if=\$mandat_gateway;
    access_log /var/log/nginx/mandat-stand-refused.log mandat_refused if=\$mandat_refused;
    # Секрет дальше nginx не идёт.
    proxy_set_header X-Mandat-Gateway \"\";"
else
  rm -f "$GATEWAY_CONF"
fi
REJECT_TLS=""
NGINX_VERSION=$(nginx -v 2>&1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
if [ "$(printf '%s\n1.19.4\n' "$NGINX_VERSION" | sort -V | head -1)" = 1.19.4 ]; then
  REJECT_TLS="    listen 443 ssl default_server;
    ssl_reject_handshake on;"
fi
cat > "$SITE" <<NGINX
# Чужое имя хоста — соединение закрывается без ответа (444), по HTTPS — без рукопожатия.
server {
    listen 80 default_server;
    listen [::]:80 default_server;
$REJECT_TLS
    server_name _;
    return 444;
}

server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;
    client_max_body_size 1m;
    # Медленный клиент не держит соединение: заголовок и тело — каждое за 10 с, соединений с адреса — до 30.
    client_header_timeout 10s;
    client_body_timeout 10s;
    limit_conn mandat_conn 30;
    # Бан fail2ban — запрет адреса клиента в самом nginx: за шлюзом iptables видит только адреса шлюза, а IPv6
    # запрещается сетью /64 сразу (scripts/deploy_stand.sh, mandat-stand-ban).
    include $BANNED_DIR/*.conf;
    proxy_hide_header Strict-Transport-Security;
    proxy_hide_header X-Robots-Tag;
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header X-Robots-Tag "noindex, nofollow" always;$GATEWAY_SERVER
    proxy_set_header Host \$host;
    # Адрес клиента для службы (MANDAT_TRUSTED_PROXIES=127.0.0.1): заголовок перезаписывается, присланный клиентом
    # X-Forwarded-For дальше nginx не идёт. За шлюзом \$remote_addr — адрес после real_ip.
    proxy_set_header X-Forwarded-For \$remote_addr;
    proxy_set_header X-Forwarded-Proto \$scheme;
    proxy_http_version 1.1;
    proxy_read_timeout 60s;

    location /v1/ {
        limit_req zone=mandat_api burst=20 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
    }
    location /access/v1/ {
        limit_req zone=mandat_api burst=20 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
    }
    location ~ ^/console/api/(eval|consult|gate)\$ {
        limit_req zone=mandat_heavy burst=20 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
    }
    location ~ ^/console/api/(check|session)\$ {
        limit_req zone=mandat_medium burst=20 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
    }
    location /console/static/ {
        limit_req zone=mandat_static burst=200 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
    }
    location /console/api/ {
        limit_req zone=mandat_api burst=40 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
    }
    location / {
        limit_req zone=mandat_api burst=60 nodelay;
        proxy_pass http://127.0.0.1:$PORT;
    }
}
NGINX
ln -sf "$SITE" /etc/nginx/sites-enabled/mandat-stand
rm -f /etc/nginx/sites-enabled/default
if [ -n "$REJECT_TLS" ] && ! nginx -t -q 2>/dev/null; then
  # Старый nginx без ssl_reject_handshake: чужие имена отсекаются только по HTTP.
  sed -i '/listen 443 ssl default_server;/d;/ssl_reject_handshake on;/d' "$SITE"
fi
if ! nginx -t -q; then
  nginx_restore
  nginx -t -q && systemctl reload nginx
  die "новая настройка nginx не прошла nginx -t: прежняя восстановлена, nginx работает на ней"
fi
systemctl reload nginx
rm -rf "$NGINX_SAVED"
# Упавший nginx поднимается сам: без него стенд недоступен, хотя служба жива. Сторож здоровья ходит и через nginx.
mkdir -p /etc/systemd/system/nginx.service.d
cat > /etc/systemd/system/nginx.service.d/mandat-stand.conf <<'UNIT'
# Стенд «Мандата» (scripts/deploy_stand.sh): nginx после падения перезапускается через 5 секунд.
[Unit]
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Restart=on-failure
RestartSec=5s
UNIT
systemctl daemon-reload
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow OpenSSH >/dev/null; ufw allow 'Nginx Full' >/dev/null; fi
CONTACT=(--register-unsafely-without-email)
[ -n "$EMAIL" ] && CONTACT=(-m "$EMAIL")
TLS=0 HTTPS_MISSING=0
cookie() {  # cookie 0|1: Secure у cookie сессии; служба перезапускается, только если значение поменялось
  if ! grep -q "^MANDAT_STAND_SECURE_COOKIE=$1\$" "$ENV_FILE"; then
    env_set MANDAT_STAND_SECURE_COOKIE "$1"
    start_ok || die "служба не поднялась после смены MANDAT_STAND_SECURE_COOKIE: journalctl -u mandat-stand -n 80"
  fi
}
if [ -n "$GATEWAY_SECRET" ]; then
  # TLS у шлюза: сертификат на машине не нужен, а редирект certbot на HTTPS увёл бы шлюз на прямой адрес.
  URL="https://${GATEWAY_HOST:-$DOMAIN}/console/"
elif [ "$HTTPS" = 0 ]; then
  URL="http://$DOMAIN/console/"
  echo "HTTPS выключен (MANDAT_STAND_HTTPS=0): стенд работает по HTTP"
  cookie 0
elif certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos "${CONTACT[@]}" --redirect --keep-until-expiring -q; then
  URL="https://$DOMAIN/console/" TLS=1
  cookie 1
else
  # Стенд остаётся работать по HTTP, но выкладка закончится с ошибкой: HTTPS просили, а его нет.
  URL="http://$DOMAIN/console/" HTTPS_MISSING=1
  warn "сертификат не выпущен (DNS домена должен указывать на этот сервер): стенд работает по HTTP"
  cookie 0
fi
if [ "$FAIL2BAN" = 1 ]; then
  log "fail2ban: sshd, поток сверх лимитов nginx, подбор токена API"
  apt-get install -y -qq fail2ban python3-systemd >/dev/null
  cat > /etc/fail2ban/filter.d/mandat-stand-auth.conf <<'F2B'
# Подбор токена API стенда: ответы 401 и 403 на /v1/ и /access/v1/ в журнале доступа nginx (формат combined).
# Консоль ходит в API внутри процесса службы, её запросы сюда не попадают.
[Definition]
failregex = ^<HOST> \S+ \S+ \[\] "(?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS) /(?:v1|access/v1)/\S* HTTP/[\d.]+" (?:401|403)
ignoreregex =
datepattern = ^[^\[]*\[({DATE})
              {^LN-BEG}
F2B
  # Бан тюрем nginx — строкой deny в самом nginx, напрямую и за шлюзом: за шлюзом соединения приходят с адресов
  # шлюза, и iptables клиента не остановит. Файл тюрьмы правится под flock, nginx перезагружается пачкой — не чаще
  # раза в 5 секунд, а не на каждый бан. IPv6 запрещается сетью /64.
  cat > /usr/local/sbin/mandat-stand-ban <<SH
#!/usr/bin/env bash
# Бан fail2ban стенда «Мандата» в nginx: mandat-stand-ban start|stop|ban|unban <тюрьма> [адрес].
set -eu
dir=$BANNED_DIR
cmd=\${1:-} list=\${2:-mandat} ip=\${3:-}
case "\$list" in ''|*[!a-z0-9-]*) echo "тюрьма: строчные буквы, цифры и дефис" >&2; exit 2 ;; esac
case "\$cmd" in
  ban|unban)
    case "\$ip" in ''|*[!0-9A-Fa-f:.]*) echo "адрес: IPv4 или IPv6" >&2; exit 2 ;; esac
    case "\$ip" in *:*) ip="\$ip/64" ;; esac ;;
  start|stop) ;;
  *) echo "команда: start, stop, ban или unban" >&2; exit 2 ;;
esac
file="\$dir/\$list.conf"
mkdir -p "\$dir"
exec 9>"\$dir/.lock"
flock -w 10 9
case "\$cmd" in
  start) touch "\$file" ;;
  stop) rm -f "\$file" ;;
  ban) grep -qxF "deny \$ip;" "\$file" 2>/dev/null || echo "deny \$ip;" >> "\$file" ;;
  unban) { grep -vxF "deny \$ip;" "\$file" 2>/dev/null || true; } > "\$file.tmp" && mv "\$file.tmp" "\$file" ;;
esac
flock -u 9
# Перезагрузка пачкой: один таймер на 5 с на все баны; пока он ждёт, следующий бан к нему только присоединяется.
systemd-run --quiet --unit=mandat-stand-nginx-reload --on-active=5 /bin/systemctl reload nginx 2>/dev/null || true
SH
  chmod 755 /usr/local/sbin/mandat-stand-ban
  cat > /etc/fail2ban/action.d/mandat-stand-nginx.conf <<'F2B'
# Бан стенда «Мандата» в nginx: строка deny в /etc/nginx/mandat-stand-banned.d/<list>.conf (mandat-stand-ban).
[Definition]
actionstart = /usr/local/sbin/mandat-stand-ban start <list>
actionstop = /usr/local/sbin/mandat-stand-ban stop <list>
actioncheck =
actionban = /usr/local/sbin/mandat-stand-ban ban <list> <ip>
actionunban = /usr/local/sbin/mandat-stand-ban unban <list> <ip>

[Init]
list = mandat
F2B
  F2B_ACTION_REQ="action = mandat-stand-nginx[list=limit-req]"
  F2B_ACTION_AUTH="action = mandat-stand-nginx[list=auth]"
  F2B_ACTION_CONSOLE="action = mandat-stand-nginx[list=console]"
  cat > /etc/fail2ban/jail.d/mandat-stand.conf <<JAIL
# Стенд «Мандата». Свои адреса и NAT офиса — в MANDAT_STAND_FAIL2BAN_IGNORE при запуске выкладки.
[DEFAULT]
ignoreip = 127.0.0.1/8 ::1 $FAIL2BAN_IGNORE

[sshd]
enabled = true
backend = systemd
maxretry = 5
findtime = 10m
bantime = 1h

# Сотни отказов limit_req в минуту на API и действиях консоли — скрипт, а не человек. Сессии, проверки и тяжёлые
# действия считает своя тюрьма с порогом выше, файлы страницы — никто: в их лимит упираются люди за одним NAT.
[nginx-limit-req]
enabled = true
backend = auto
filter = nginx-limit-req[ngx_limit_req_zones="mandat_api"]
port = http,https
logpath = /var/log/nginx/error.log
findtime = 1m
maxretry = 300
bantime = 10m
$F2B_ACTION_REQ

[mandat-stand-auth]
enabled = true
backend = auto
filter = mandat-stand-auth
port = http,https
logpath = /var/log/nginx/access.log
findtime = 10m
maxretry = 20
bantime = 1h
$F2B_ACTION_AUTH

# Консоль: новые сессии и проверки (средняя зона) и тяжёлые действия. Порог выше, чем у API: в эти лимиты
# упираются и люди за одним NAT, а скрипт даёт сотни отказов в минуту.
[mandat-stand-console]
enabled = true
backend = auto
filter = nginx-limit-req[ngx_limit_req_zones="mandat_medium|mandat_heavy"]
port = http,https
logpath = /var/log/nginx/error.log
findtime = 1m
maxretry = 120
bantime = 10m
$F2B_ACTION_CONSOLE
JAIL
  if fail2ban-client -t >/dev/null 2>&1; then
    systemctl enable -q fail2ban
    systemctl restart fail2ban
  else
    warn "настройка fail2ban не прошла fail2ban-client -t: правила стенда сняты, остальное работает"
    rm -f /etc/fail2ban/jail.d/mandat-stand.conf
    systemctl restart fail2ban || true
  fi
fi

self_check
if [ -n "$GATEWAY_SECRET" ]; then
  # Проверка через nginx на этой машине: шлюз начнёт слать секрет, когда его впишут в спецификацию.
  code=$(curl -sS -o /dev/null -w '%{http_code}' -H "Host: $DOMAIN" http://127.0.0.1/health || true)
  [ "$code" = 403 ] || die "без заголовка X-Mandat-Gateway nginx ответил $code, а не 403: прямой путь открыт"
  # Секрет — через stdin curl, не в аргументах: аргументы видны в ps.
  printf 'X-Mandat-Gateway: %s\n' "$GATEWAY_SECRET" \
    | curl -fsSI -H @- -H "Host: $DOMAIN" http://127.0.0.1/console/ | grep -qi '^strict-transport-security' \
    || die "с заголовком шлюза консоль не открылась или без HSTS: nginx -t, /var/log/nginx/error.log"
elif [ "${URL#https}" != "$URL" ]; then
  curl -fsSI "$URL" | grep -qi '^strict-transport-security' || die "HTTPS без HSTS: проверьте nginx"
fi
echo
# Настройки сторожа — отдельным файлом 600: порт, имя стенда, HTTPS и секрет шлюза, без ключа модели и ключа ПДн.
(umask 077 && {
  printf 'MANDAT_STAND_PORT=%s\n' "$PORT"
  printf 'MANDAT_STAND_DOMAIN=%s\n' "$DOMAIN"
  printf 'MANDAT_STAND_WATCHDOG_TLS=%s\n' "$TLS"
  if [ -n "$GATEWAY_SECRET" ]; then printf 'MANDAT_STAND_GATEWAY_SECRET=%s\n' "$GATEWAY_SECRET"; fi
} > "$WATCHDOG_ENV")
chown root:root "$WATCHDOG_ENV" && chmod 600 "$WATCHDOG_ENV"
# Запрос сторожа один раз сейчас: стенд отвечает и напрямую, и через nginx (за шлюзом — с секретом). Настройки — в
# окружении процесса, а не в аргументах.
( set -a && . "$WATCHDOG_ENV" && set +a && "$WATCHDOG" probe ) \
  || die "сторож не видит стенд через nginx: nginx -t, /var/log/nginx/error.log"
systemctl enable -q --now mandat-stand-watchdog.timer mandat-stand-backup.timer mandat-stand-restore-check.timer
systemctl is-active --quiet mandat-stand-watchdog.timer || die "сторож здоровья не запущен: systemctl status mandat-stand-watchdog.timer"
systemctl start mandat-stand-backup.service || die "копия данных не снята: journalctl -u mandat-stand-backup -n 50"
systemctl start mandat-stand-restore-check.service \
  || die "проверка восстановления копии не прошла: journalctl -u mandat-stand-restore-check -n 50"
echo
echo "Стенд:   $URL"
echo "Здоровье: ${URL%/console/}/health"
echo "Журнал службы: journalctl -u mandat-stand -f"
echo "Релиз: $RELEASE_NAME; релизы — bash scripts/deploy_stand.sh releases, откат — bash scripts/deploy_stand.sh rollback"
if grep -q '^MANDAT_STAND_BACKUP_AGE_RECIPIENT=' "$ENV_FILE"; then
  echo "Копии данных: $BACKUPS, зашифрованы age (каждый день в 03:15 МСК, последние 14; проверка восстановления — по воскресеньям)"
else
  echo "Копии данных: $BACKUPS (каждый день в 03:15 МСК, последние 14; проверка восстановления — по воскресеньям)"
fi
if [ -n "$GATEWAY_SECRET" ]; then
  echo
  echo "За шлюзом: без заголовка X-Mandat-Gateway nginx отвечает 403, отказы — /var/log/nginx/mandat-stand-refused.log"
  if [ "$GATEWAY_NEW" = 1 ]; then
    echo "Секрет шлюза создан и записан в $ENV_FILE (права 600); на экран он не выводится."
  fi
  echo "В спецификации API Gateway, в headers каждой интеграции: X-Mandat-Gateway: <секрет из $ENV_FILE>"
  echo "Прочитать секрет на машине: grep ^MANDAT_STAND_GATEWAY_SECRET= $ENV_FILE"
fi
if [ "$HTTPS_MISSING" = 1 ]; then
  # Стенд работает, но не так, как просили: код выхода не 0, чтобы это не прошло незамеченным в автоматизации.
  die "HTTPS не настроен: сертификат не выпущен, стенд работает по HTTP ($URL). Проверьте DNS домена и запустите \
выкладку снова; только HTTP — MANDAT_STAND_HTTPS=0"
fi
