#!/usr/bin/env python3
"""Use the board's own MAP screen. Credentials stay on the board."""
import subprocess, sys, ipaddress, base64
remote = r"""
set -eu
umask 077
cd /root/pinea_voice_1.1.12
test -x ./o5-harness-rs
test -s /root/o5_config.json
app=/root/pineacam_app/pineacam_app
py=/usr/local/bin/python3
test -f "$app/main.py"
test -f "$app/config.json"
check_bound() {
 "$py" -c 'from map_demos.config import has_credentials; exit(0 if has_credentials() else 1)'
}
start_detector() {
 systemd-run --quiet --collect --unit=pinea-detector --working-directory="$app" "$py" -u main.py
}
if systemctl is-active --quiet pinea-voice; then echo "Voice already running"; exit 0; fi
if ! check_bound; then
 if systemctl is-active --quiet launcher; then echo 'Exit launcher before pairing'; exit 1; fi
 pid=$(cat /maixapp/modelbest/run/busy)
 [[ "$pid" =~ ^[0-9]+$ && "$pid" -gt 1 ]]
 test "$(readlink /proc/$pid/cwd)" = "$app"
 test "$(tr '\0' ' ' </proc/$pid/cmdline)" = 'python3 -u main.py ' || grep -zqx 'main.py' /proc/$pid/cmdline
 echo "Switching detector to MAP pairing for up to 5 minutes"
 kill -INT "$pid"
 for i in {1..25}; do if ! kill -0 "$pid" 2>/dev/null; then break; fi; sleep .4; done
 if kill -0 "$pid" 2>/dev/null; then echo 'Detector still busy'; exit 1; fi
 trap start_detector EXIT
 timeout -k 5 300 "$py" -c 'from o5_setup import run_setup; run_setup()' >pairing.log 2>&1 || true
 trap - EXIT
 start_detector
fi
for i in {1..20}; do
 if curl -fsS --max-time 2 -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8010/tool/detect_blocks 2>/dev/null | "$py" -c 'import sys,json; assert json.load(sys.stdin)["status"]=="success"' 2>/dev/null; then break; fi
 sleep 1
done
curl -fsS --max-time 3 -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8010/tool/detect_blocks | "$py" -c 'import sys,json; d=json.load(sys.stdin);print(d["status"],d["fps"]);assert d["status"]=="success"'
check_bound || { echo 'MAP binding incomplete'; exit 1; }
systemd-run --collect --unit=pinea-voice --working-directory="$PWD" -p UMask=0077 -p StandardOutput=null -p StandardError=null "$PWD/o5-harness-rs" --config /root/o5_config.json --headless
sleep 6
systemctl is-active pinea-voice
"""
if __name__ == '__main__':
    host = str(ipaddress.IPv4Address(sys.argv[1] if len(sys.argv)>1 else '10.100.152.195'))
    data = base64.b64encode(remote.encode()).decode()
    sys.exit(subprocess.call(['ssh','-o','ConnectTimeout=7','root@'+host,'echo '+data+' | base64 -d | bash']))
