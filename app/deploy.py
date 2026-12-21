"""Install for next boot via OpenSSH. Keep running services unchanged."""
import base64
import ipaddress
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def payload():
    def encode(name):
        return base64.b64encode((ROOT / name).read_bytes().replace(b'\r\n', b'\n')).decode()

    return r'''set -eu
umask 077
test "$(id -u)" = 0
test -d /run/systemd/system
test -x /usr/local/bin/python3
test -r /root/pineacam_app/pineacam_app/main.py
test -r /root/pineacam_app/pineacam_app/config.json
test -x /root/pinea_voice_1.1.12/o5-harness-rs
test -r /root/o5_config.json
dir=/root/PineaArm
unit=/etc/systemd/system/pinea-arm.service
backup=$(mktemp -d /root/pinea-backup.XXXXXX)
echo "Backup $backup"
cd "$backup"
echo APP64 | base64 -d > new.py
echo UNIT64 | base64 -d > pinea-arm.service
/usr/local/bin/python3 -m py_compile new.py
if command -v systemd-analyze >/dev/null; then systemd-analyze verify "$backup/pinea-arm.service"; fi
test ! -L "$dir"
test ! -L "$unit"
test ! -L "$dir/app.py"
if test -f "$dir/app.py"; then cp -p "$dir/app.py" old.py; fi
if test -f "$unit"; then cp -p "$unit" old.service; fi
for s in launcher pinea-detector pinea-voice pinea-arm; do
    state=$(systemctl is-enabled "$s.service" 2>/dev/null || true)
    case "$state" in
        enabled) echo "$s.service" >> enabled ;;
        disabled|not-found|'') ;;
        *) echo "$s has unexpected state $state"; exit 1 ;;
    esac
done
touch enabled
cat > rollback.sh <<'END'
set -eu
cd "$(dirname "$0")"
systemctl disable pinea-arm.service
if test -f old.py; then cp -p old.py /root/PineaArm/app.py; else rm -f /root/PineaArm/app.py; fi
unit=/etc/systemd/system/pinea-arm.service
if test -f old.service; then cp -p old.service "$unit"; else rm -f "$unit"; fi
systemctl daemon-reload
while read -r s; do systemctl enable "$s"; done < enabled
END
mkdir -p "$dir"
trap 'sh "$backup/rollback.sh"' EXIT
install -m 600 new.py "$dir/app.py"
install -m 644 pinea-arm.service "$unit"
systemctl daemon-reload
while read -r s; do
    if test "$s" != pinea-arm.service; then systemctl disable "$s"; fi
done < enabled
systemctl enable pinea-arm.service
systemctl is-enabled pinea-arm.service
cmp new.py "$dir/app.py"
cmp pinea-arm.service "$unit"
trap - EXIT
echo "Enabled for next boot. Rollback: sh $backup/rollback.sh"
'''.replace('APP64', encode('app.py')).replace('UNIT64', encode('pinea-arm.service'))


if __name__ == '__main__':
    host = str(ipaddress.IPv4Address(sys.argv[1] if len(sys.argv) > 1 else '10.100.152.195'))
    subprocess.run(['ssh', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=6',
                    '-o', 'HostKeyAlias=10.100.152.195', 'root@' + host, 'sh -s'],
                   input=payload().encode(), check=True)
