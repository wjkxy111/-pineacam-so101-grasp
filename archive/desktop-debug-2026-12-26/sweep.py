import socket, concurrent.futures
def check(i):
    ip=f"192.168.21.{i}"
    s=socket.socket(); s.settimeout(0.6)
    try:
        s.connect((ip,22)); return ip
    except Exception:
        return None
    finally:
        s.close()
with concurrent.futures.ThreadPoolExecutor(64) as e:
    print([r for r in e.map(check, range(2,255)) if r])
