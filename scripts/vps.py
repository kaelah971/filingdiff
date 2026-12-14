import sys, os, pathlib
import paramiko
PW = pathlib.Path(r"C:\Users\emman\.t3\userdata\secrets\files\19828d226ea3bee180ab33375c42c4d8").read_text().strip()
HOST, USER = "38.49.217.165", "claude-babe"
def client():
    c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=PW, timeout=25, banner_timeout=25)
    return c
if __name__ == "__main__":
    cmd = " ".join(sys.argv[1:]) or "whoami"
    c = client()
    stdin, stdout, stderr = c.exec_command(cmd, timeout=120)
    import sys as _s
    out = stdout.read().decode(errors="replace"); err = stderr.read().decode(errors="replace")
    _s.stdout.buffer.write(out.encode("utf-8", "replace"))
    if err.strip(): _s.stdout.buffer.write(("STDERR: " + err[:1500]).encode("utf-8", "replace"))
    c.close()
