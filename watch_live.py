"""Poll /stats until the first real webhook event lands."""
import time, json, urllib.request
URL = "https://web-production-ce923.up.railway.app/stats"
start = time.time()
last = None
while time.time() - start < 900:            # up to 15 minutes
    try:
        d = json.load(urllib.request.urlopen(URL, timeout=20))
        cur = (d["events"], d["alerts"])
        if cur != last:
            print(f"[{int(time.time()-start):4d}s] events={cur[0]}  alerts={cur[1]}", flush=True)
            last = cur
        if cur[0] > 0:
            print(f"\nFIRST EVENT RECEIVED after {int(time.time()-start)}s", flush=True)
            if cur[1] > 0:
                print("ALERT ALSO SENT — full chain verified", flush=True)
                break
    except Exception as e:
        print(f"[{int(time.time()-start):4d}s] poll error {type(e).__name__}", flush=True)
    time.sleep(20)
print("watch finished", flush=True)
