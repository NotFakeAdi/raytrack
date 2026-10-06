import json, subprocess, sys, time

URL = "https://web-production-ce923.up.railway.app/health"

def once():
    t0 = time.time()
    try:
        raw = subprocess.run(["curl", "-s", "--max-time", "45", URL],
                             capture_output=True, text=True, timeout=60).stdout
    except Exception as e:
        return {"err": type(e).__name__, "took": round(time.time()-t0, 1)}
    if not raw:
        return {"err": "empty", "took": round(time.time()-t0, 1)}
    try:
        d = json.loads(raw)
    except Exception:
        return {"err": "unparsable", "took": round(time.time()-t0, 1)}
    st = d.get("state", {}) or {}
    store = st.get("store", {}) or {}
    disk = store.get("disk", {}) or {}
    return {
        "release": st.get("release", ""),
        "db_mb": disk.get("raytrack-data.db_mb"),
        "free_pages_mb": disk.get("free_pages_mb"),
        "free_pct": disk.get("free_pages_pct"),
        "av": disk.get("auto_vacuum"),
        "wal": disk.get("wal_mb"),
        "reclaim": store.get("reclaim"),
        "took": round(time.time()-t0, 1),
    }

prev_av = None
for i in range(int(sys.argv[1]) if len(sys.argv) > 1 else 30):
    r = once()
    ts = time.strftime("%H:%M:%S")
    if r.get("err"):
        print(f"{ts}  {r['err']:12s} ({r['took']}s)  <- store may be locked by the rebuild", flush=True)
    else:
        print(f"{ts}  {r['release']}  db={r['db_mb']}MB  empty={r['free_pages_mb']}MB "
              f"({r['free_pct']}%)  auto_vacuum={r['av']}  wal={r['wal']}  ({r['took']}s)", flush=True)
        rc = r.get("reclaim") or {}
        # The TOP-LEVEL key only. Matching the string "vacuum" anywhere in
        # the blob hits "auto_vacuum" inside the nested disk reading and
        # reports a rebuild that never ran.
        if isinstance(rc, dict) and isinstance(rc.get("vacuum"), dict):
            print("   VACUUM:", json.dumps(rc["vacuum"])[:320], flush=True)
        if r.get("av") == "INCREMENTAL" and prev_av not in (None, "INCREMENTAL"):
            print("   >>> MODE CHANGED -- the rebuild completed", flush=True)
        prev_av = r.get("av")
    time.sleep(20)
