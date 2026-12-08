#!/usr/bin/env bash
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo 'Запустите через sudo.' >&2; exit 1; fi
src=$(cd -- "$(dirname -- "$0")" && pwd)
alerts=${1:-/usr/lib/zabbix/alertscripts}
if [[ $alerts != /* ]]; then echo 'Укажите абсолютный AlertScriptsPath.' >&2; exit 1; fi
getent group zabbix >/dev/null || { echo 'Не найдена группа zabbix.' >&2; exit 1; }
if [[ ! -d $alerts ]]; then echo "Нет каталога $alerts. Проверьте AlertScriptsPath." >&2; exit 1; fi
# Isolated installation; do not overwrite existing ZNT files or existing secrets.
target="$alerts/znt-modern"
install -d -o root -g zabbix -m 0750 "$target"
install -d -o root -g zabbix -m 0770 "$target/cache"
install -o root -g zabbix -m 0640 "$src/zbxTelegramModern.py" "$target/zbxTelegramModern.py"
install -o root -g zabbix -m 0640 "$src/actions-modern.example" "$target/actions-modern.example"
install -o root -g zabbix -m 0640 "$src/actions-autoregistration.example" "$target/actions-autoregistration.example"
install -o root -g zabbix -m 0640 "$src/actions-discovery.example" "$target/actions-discovery.example"
install -o root -g zabbix -m 0640 "$src/actions-internal-problem.example" "$target/actions-internal-problem.example"
install -o root -g zabbix -m 0640 "$src/actions-internal-recovery.example" "$target/actions-internal-recovery.example"
install -o root -g zabbix -m 0640 "$src/actions-service-problem.example" "$target/actions-service-problem.example"
install -o root -g zabbix -m 0640 "$src/actions-service-recovery.example" "$target/actions-service-recovery.example"
install -o root -g zabbix -m 0640 "$src/actions-service-update.example" "$target/actions-service-update.example"
install -o root -g zabbix -m 0640 "$src/requirements-modern.txt" "$target/requirements-modern.txt"
if [[ ! -e $target/znt-modern.json ]]; then
  install -o root -g zabbix -m 0640 "$src/znt-modern.example.json" "$target/znt-modern.json"
fi
python3 -m venv "$target/venv"
"$target/venv/bin/python" -m pip install -r "$target/requirements-modern.txt"
# Bash printf %q protects paths; arguments are forwarded without shell interpretation.
{
  printf '#!/usr/bin/env bash\nset -euo pipefail\n'
  printf 'export MPLCONFIGDIR=%q\n' "$target/cache"
  printf 'exec %q %q "$@"\n' "$target/venv/bin/python" "$target/zbxTelegramModern.py"
} > "$alerts/znt-modern.sh.tmp"
install -o root -g zabbix -m 0750 "$alerts/znt-modern.sh.tmp" "$alerts/znt-modern.sh"
rm -f -- "$alerts/znt-modern.sh.tmp"
printf '\nГотово. Заполните %s/znt-modern.json; затем запустите тест и настройте Media Type по README.\n' "$target"
