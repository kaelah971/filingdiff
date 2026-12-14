import sys, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from vps import client
c = client(); t = c.get_transport(); ch = t.open_session()
ch.exec_command(sys.argv[1])
time.sleep(1.5)
try:
    ch.close()
except Exception: pass
try: t.close()
except Exception: pass
print("launched")
