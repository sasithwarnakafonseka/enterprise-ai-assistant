#!/usr/bin/env bash
# Run every module as its own service, locally, with one command:
#   ./scripts/run_local.sh
#
#   mcp  (enterprise data service)  :8001  - separate process, service-token protected
#   api  (gateway + LangGraph agents) :8000 - talks to mcp over HTTP
#   ui   (Streamlit)                 :8501 - talks to api over HTTP/SSE
#
# Ctrl+C stops all three.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -d .venv ]] && source .venv/bin/activate

# free the ports from any earlier run
for port in 8000 8001 8501; do lsof -ti:"$port" | xargs kill 2>/dev/null || true; done
sleep 1

mkdir -p logs

# build the local index on first run
[[ -f data/index/local_index.json ]] || python scripts/ingest.py --local

# shared session / rate-limit store: our own password-protected Redis on port 6380, so it never
# clashes with a Homebrew "brew services" Redis on 6379 (install: brew install redis)
REDIS_PID=""
REDIS_PORT=6380
if [[ -z "${REDIS_URL:-}" ]] && command -v redis-server >/dev/null; then
  REDIS_PASSWORD="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')"
  lsof -ti:$REDIS_PORT | xargs kill 2>/dev/null || true
  for i in $(seq 1 20); do lsof -ti:$REDIS_PORT >/dev/null || break; sleep 0.25; done
  redis-server --port $REDIS_PORT --bind 127.0.0.1 --requirepass "$REDIS_PASSWORD" --save '' --appendonly no > logs/redis.log 2>&1 &
  REDIS_PID=$!
  export REDIS_URL="redis://:${REDIS_PASSWORD}@127.0.0.1:${REDIS_PORT}/0"
  # verify exactly as the app will connect (password auth through redis-py), not just "something answers"
  ok=""
  for i in $(seq 1 20); do
    python -c 'import os,redis;redis.Redis.from_url(os.environ["REDIS_URL"],socket_timeout=1).ping()' 2>/dev/null && { ok=1; break; }
    sleep 0.25
  done
  if [[ -z "$ok" ]]; then
    echo "  redis did not start on port $REDIS_PORT (see logs/redis.log) - using in-memory stores"
    kill $REDIS_PID 2>/dev/null || true; unset REDIS_URL; REDIS_PID=""
  fi
fi

# local S3: no S3 configured -> start one on 127.0.0.1:9000.
#   MinIO if it is already installed (persistent, has a web console), otherwise the
#   pure-Python S3 server installed with the project (no Homebrew, no download, re-seeded each run).
MINIO_PID=""; S3_KIND=""
DOC_SOURCE="${DOCUMENT_SOURCE:-$(sed -n 's/^DOCUMENT_SOURCE=//p' .env 2>/dev/null | tr -d '"' | tail -1)}"
DOC_SOURCE="${DOC_SOURCE:-local}"
if [[ "$DOC_SOURCE" == s3 && -z "${S3_BUCKET:-}" ]] && ! grep -qs '^S3_BUCKET=.' .env && { command -v minio >/dev/null || command -v moto_server >/dev/null; }; then
  mkdir -p data/minio
  CRED=data/minio/.credentials
  if [[ ! -f "$CRED" ]]; then   # one local "account", created once and reused (MinIO needs the same root keys)
    umask 077
    printf 'MINIO_ROOT_USER=%s\nMINIO_ROOT_PASSWORD=%s\n' "dev-$(python -c 'import secrets;print(secrets.token_hex(4))')" \
      "$(python -c 'import secrets;print(secrets.token_urlsafe(24))')" > "$CRED"
  fi
  set -a; source "$CRED"; set +a
  lsof -ti:9000,9001 | xargs kill 2>/dev/null || true
  for i in $(seq 1 20); do lsof -ti:9000 >/dev/null || break; sleep 0.25; done
  if command -v minio >/dev/null; then
    minio server data/minio/store --address 127.0.0.1:9000 --console-address 127.0.0.1:9001 > logs/minio.log 2>&1 &
    S3_KIND=minio
  else
    moto_server -H 127.0.0.1 -p 9000 > logs/s3.log 2>&1 &
    S3_KIND=python
  fi
  MINIO_PID=$!
  export S3_BUCKET=bank-knowledge S3_ENDPOINT_URL=http://127.0.0.1:9000 \
         S3_ACCESS_KEY_ID="$MINIO_ROOT_USER" S3_SECRET_ACCESS_KEY="$MINIO_ROOT_PASSWORD"
  for i in $(seq 1 30); do curl -s -o /dev/null http://127.0.0.1:9000/ && break; sleep 0.5; done
  if python scripts/s3_local.py seed; then :; else
    echo "  local S3 did not start (see logs/) - using the built-in sample documents"
    kill $MINIO_PID 2>/dev/null || true; MINIO_PID=""; S3_KIND=""
    unset S3_BUCKET S3_ENDPOINT_URL S3_ACCESS_KEY_ID S3_SECRET_ACCESS_KEY; DOC_SOURCE=local; export DOCUMENT_SOURCE=local
  fi
fi

# pull documents from the configured source (S3, SMB or mounted NAS) and re-index what changed
# local: parse files dropped into data/documents/<public|internal|confidential|restricted>/... ; others: sync the source
python scripts/sync_nas.py --summary || echo "  document sync failed (see above) - answers use what was synced before"

# Pinecone configured: make sure the index exists and holds the current documents (local index is always rebuilt too)
if [[ "${VECTOR_BACKEND:-$(sed -n 's/^VECTOR_BACKEND=//p' .env 2>/dev/null | tail -1)}" == pinecone ]]; then
  if python scripts/ingest.py > logs/ingest.log 2>&1; then
    echo "  Pinecone    : index ready ($(python -c 'import json;d=json.loads(open("logs/ingest.log").read().strip().splitlines()[-1]);print(d["documents"],"documents,",d["chunks"],"chunks")' 2>/dev/null || echo 'see logs/ingest.log'))"
  else
    echo "  Pinecone    : could not load the index - answers will use the local index (see logs/ingest.log)"
  fi
fi

export MCP_SERVICE_TOKEN="${MCP_SERVICE_TOKEN:-$(python -c 'import secrets;print(secrets.token_urlsafe(32))')}"
export MCP_TRANSPORT=http MCP_HTTP_URL=http://127.0.0.1:8001/mcp

python -m app.mcp_server.server --http > logs/mcp.log 2>&1 &  MCP_PID=$!
uvicorn app.main:app --port 8000 > logs/api.log 2>&1 &          API_PID=$!
streamlit run ui/streamlit_app.py --server.port 8501 > logs/ui.log 2>&1 & UI_PID=$!
trap 'echo; echo "stopping..."; kill $MCP_PID $API_PID $UI_PID $REDIS_PID $MINIO_PID 2>/dev/null; exit 0' INT TERM

for i in $(seq 1 30); do curl -sf http://127.0.0.1:8000/health >/dev/null && break; sleep 1; done
echo ""
echo "  MCP service : http://127.0.0.1:8001   (pid $MCP_PID, logs/mcp.log)"
echo "  API service : http://127.0.0.1:8000/docs (pid $API_PID, logs/api.log)"
echo "  UI          : http://localhost:8501     (pid $UI_PID, logs/ui.log)"
if [[ -n "$REDIS_PID" ]]; then echo "  Redis       : 127.0.0.1:$REDIS_PORT (pid $REDIS_PID, password-protected, sessions + rate limits)"
else echo "  Redis       : not installed - using in-memory stores (brew install redis)"; fi
if [[ "$S3_KIND" == minio ]]; then echo "  Local S3    : MinIO, http://127.0.0.1:9001 console, bucket $S3_BUCKET (login in data/minio/.credentials)"
elif [[ "$S3_KIND" == python ]]; then echo "  Local S3    : http://127.0.0.1:9000, bucket $S3_BUCKET (built-in S3 server, documents seeded each run)"
elif [[ -n "${S3_BUCKET:-}" ]]; then echo "  S3          : bucket $S3_BUCKET (configured)"
fi
case "$DOC_SOURCE" in
  local)  echo "  Documents   : local folder ${DOCUMENTS_DIR:-data/documents} - add files under public/ internal/ confidential/ restricted/ (DOCUMENT_SOURCE=local; folder | smb | s3 also available)";;
  *)      echo "  Documents   : DOCUMENT_SOURCE=$DOC_SOURCE, synced into data/nas_documents";;
esac
echo ""
echo "  Users: viewer/viewer123 · analyst/analyst123 · admin/admin123"
echo "  Module versions: $(curl -s http://127.0.0.1:8000/health | python -c 'import sys,json;print(json.load(sys.stdin)["modules"])')"
echo "  Press Ctrl+C to stop all services."
(sleep 2; open http://localhost:8501 2>/dev/null || true) &
wait
