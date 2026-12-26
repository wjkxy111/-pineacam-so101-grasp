import paramiko,sys
s=paramiko.SSHClient()
s.set_missing_host_key_policy(paramiko.AutoAddPolicy())
s.connect('10.100.152.195',username='root',password=sys.stdin.readline().strip(),look_for_keys=False,allow_agent=False,timeout=5)
def run(c):
 _,o,e=s.exec_command(c)
 print(o.read().decode(),e.read().decode())
if __name__=='__main__': run(sys.argv[1])
