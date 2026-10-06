#!/bin/bash
curl -s --max-time 40 https://web-production-ce923.up.railway.app/health | PYTHONIOENCODING=utf-8 python -c "
import sys, json, time
d = json.load(sys.stdin)['state']['store']
b = d.get('biggest') or {}
dk = d.get('disk') or {}
print(json.dumps({'ts': int(time.time()), 'db_mb': dk.get('raytrack-data.db_mb'), 'rows': b}))
"
