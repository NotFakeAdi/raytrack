"""Poll /stats until real webhook traffic arrives. Baseline excludes the
synthetic diagnostic event already in the database."""
import time, json, urllib.request

URL = "https://web-production-ce923.up.railway.app/stats"
start = time.time()
base = None
last = None
while time.time() - start < 3300:                 # ~55 minutes
    try:
        d = json.load(urllib.request.urlopen(URL, timeout=20))
        cur = (d["events"], d["alerts"])
        if base is None:
            base = cur
            print(f"baseline events={base[0]} alerts={base[1]}", flush=True)
        if cur != last:
            mins = int((time.time() - start) / 60)
            print(f"[{mins:3d}m] events={cur[0]} (+{cur[0]-base[0]})  "
                  f"alerts={cur[1]} (+{cur[1]-base[1]})", flush=True)
            last = cur
        if cur[1] > base[1]:
            print("\nALERT FIRED FROM LIVE ON-CHAIN ACTIVITY — chain verified end to end",
                  flush=True)
            break
    except Exception as e:
        print(f"poll error {type(e).__name__}", flush=True)
    time.sleep(60)
print("watch finished", flush=True)
