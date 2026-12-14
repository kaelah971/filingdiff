import sys, os, time, pathlib, paramiko
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from vps import client
local = sys.argv[1]; remote = sys.argv[2]
c = client(); sftp = c.open_sftp()
lsize = os.path.getsize(local)
try: rsize = sftp.stat(remote).st_size
except IOError: rsize = 0
print(f"local {lsize/1e6:.1f}MB remote {rsize/1e6:.1f}MB", flush=True)
if rsize > lsize: rsize = 0
with open(local, "rb") as f:
    f.seek(rsize)
    mode = "r+" if rsize else "wb"
    rf = sftp.open(remote, mode)
    rf.seek(rsize)
    t0 = time.time(); sent = rsize; last = -10
    while True:
        chunk = f.read(512 * 1024)
        if not chunk: break
        rf.write(chunk); sent += len(chunk)
        pct = int(sent * 100 / lsize)
        if pct >= last + 10:
            last = pct; print(f"{pct}% {sent/1e6:.0f}MB {time.time()-t0:.0f}s", flush=True)
    rf.close()
print("FINAL SIZE:", sftp.stat(remote).st_size, "expected", lsize, flush=True)
sftp.close(); c.close()
