exec(open('ws_test.py',encoding='utf-8-sig').read().split('p=psutil.Process')[0])
print(run('cat /proc/sys/kernel/random/boot_id; systemctl is-active launcher pinea-detector pinea-voice || true'))
assert read('main.py')==board
assert [pc.read_bytes(),vg.read_bytes()]==new
if run('systemctl is-active pinea-detector || true').strip()!=b'active':
 print(run('systemctl stop launcher && systemd-run --collect --unit=pinea-detector -p KillSignal=SIGINT --setenv=LD_LIBRARY_PATH=/usr/local/lib:/usr/lib:/opt/lib:/opt/usr/lib:/soc/lib --working-directory=/root/pineacam_app/pineacam_app /usr/local/bin/python3 -u main.py'))
 time.sleep(4)
verify(board)
print(run('systemctl is-active --quiet pinea-voice || (cd /root/pinea_voice_1.1.12 && systemd-run --collect --unit=pinea-voice --working-directory="$PWD" -p UMask=0077 -p StandardOutput=null -p StandardError=null "$PWD/o5-harness-rs" --config /root/o5_config.json --headless)'))
time.sleep(2)
print(run('systemctl is-active pinea-voice pinea-detector'))
