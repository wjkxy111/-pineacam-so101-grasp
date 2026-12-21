import getpass, ipaddress, sys, socket, paramiko
from pathlib import Path

host = str(ipaddress.IPv4Address(sys.argv[1] if len(sys.argv)>1 else '10.100.152.195'))
client = paramiko.SSHClient()
client.load_host_keys(str(Path.home()/'.ssh'/'known_hosts'))
sock = socket.create_connection((host,22),timeout=6)
if not sock.recv(128, socket.MSG_PEEK).startswith(b'SSH-'):
    sys.exit('No SSH banner')
password = getpass.getpass('SSH password: ') if sys.stdin.isatty() else sys.stdin.readline().strip()
client.connect(host, username='root',password=password,sock=sock,look_for_keys=False,
               allow_agent=False,banner_timeout=6,auth_timeout=8)
def run(cmd):
    _, out, err = client.exec_command(cmd,timeout=100)
    print(out.read().decode(errors='replace'),err.read().decode(errors='replace'))
    if out.channel.recv_exit_status():
        raise RuntimeError('Remote command failed')
if __name__=='__main__':
    run("""uname -a; systemctl is-enabled launcher pinea-detector pinea-voice pinea-arm; systemctl is-active launcher pinea-detector pinea-voice pinea-arm; systemctl cat launcher; ls /maixapp; ip -4 addr; cat /maixapp/modelbest/run/busy; df -h /root""")
