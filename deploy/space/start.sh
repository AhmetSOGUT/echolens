#!/usr/bin/env bash
# Starts the demo's backend in its Space: PostgreSQL, Qdrant and Redis on localhost, the
# demo bundle loaded into them, then the API on the Space's port. A Space's disk doesn't
# outlive a restart, so every start begins from an empty archive and imports the bundle.
set -euo pipefail

state=/tmp/echolens
pg_bin=$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -n 1)
mkdir -p "$state/qdrant"

"$pg_bin/initdb" --pgdata="$state/postgres" --username=echolens --auth=trust >/dev/null
"$pg_bin/pg_ctl" --pgdata="$state/postgres" --log="$state/postgres.log" --wait \
  -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories=$state" start
"$pg_bin/createdb" --host=127.0.0.1 --username=echolens echolens

redis-server --bind 127.0.0.1 --save '' --appendonly no --daemonize yes \
  --logfile "$state/redis.log"

(
  cd "$state/qdrant"
  QDRANT__SERVICE__HOST=127.0.0.1 \
    QDRANT__STORAGE__STORAGE_PATH="$state/qdrant/storage" \
    QDRANT__STORAGE__SNAPSHOTS_PATH="$state/qdrant/snapshots" \
    QDRANT__TELEMETRY_DISABLED=true \
    exec qdrant >"$state/qdrant.log" 2>&1
) &

python - <<'EOF'
import time
import urllib.request

for _ in range(60):
    try:
        urllib.request.urlopen("http://127.0.0.1:6333/readyz", timeout=1)
        break
    except OSError:
        time.sleep(0.5)
else:
    raise SystemExit("Qdrant didn't start: see /tmp/echolens/qdrant.log")
EOF

# The default models are in the image; this fetches others the Space's variables name. A
# Hugging Face outage mustn't keep the Space down when the models are already here.
echolens download-models || echo "Some models couldn't be downloaded; questions may fail."
echolens archive import demo.jsonl.gz

exec uvicorn echolens.api:create_app --factory --host 0.0.0.0 --port 7860
