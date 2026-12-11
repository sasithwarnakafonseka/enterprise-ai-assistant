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

# shared session / rate-limit store: start a local Redis if one is installed (brew install redis)
REDIS_PID=""
if [[ -z "${REDIS_URL:-}" ]] && command -v redis-server >/dev/null; then
  REDIS_PASSWORD="$(python -c 'import secrets;print(secrets.token_urlsafe(24))')"
  lsof -ti:6379 | xargs kill 2>/dev/null || true
  redis-server --port 6379 --bind 127.0.0.1 --requirepass "$REDIS_PASSWORD" --save '' --appendonly no > logs/redis.log 2>&1 &
  REDIS_PID=$!
  export REDIS_URL="redis://:${REDIS_PASSWORD}@127.0.0.1:6379/0"
  sleep 1
fi

export MCP_SERVICE_TOKEN="${MCP_SERVICE_TOKEN:-$(python -c 'import secrets;print(secrets.token_urlsafe(32))')}"
export MCP_TRANSPORT=http MCP_HTTP_URL=http://127.0.0.1:8001/mcp

python -m app.mcp_server.server --http > logs/mcp.log 2>&1 &  MCP_PID=$!
uvicorn app.main:app --port 8000 > logs/api.log 2>&1 &          API_PID=$!
streamlit run ui/streamlit_app.py --server.port 8501 > logs/ui.log 2>&1 & UI_PID=$!
trap 'echo; echo "stopping..."; kill $MCP_PID $API_PID $UI_PID $REDIS_PID 2>/dev/null; exit 0' INT TERM

for i in $(seq 1 30); do curl -sf http://127.0.0.1:8000/health >/dev/null && break; sleep 1; done
echo ""
echo "  MCP service : http://127.0.0.1:8001   (pid $MCP_PID, logs/mcp.log)"
echo "  API service : http://127.0.0.1:8000/docs (pid $API_PID, logs/api.log)"
echo "  UI          : http://localhost:8501     (pid $UI_PID, logs/ui.log)"
if [[ -n "$REDIS_PID" ]]; then echo "  Redis       : 127.0.0.1:6379 (pid $REDIS_PID, password-protected, sessions + rate limits)"
else echo "  Redis       : not installed - using in-memory stores (brew install redis)"; fi
echo ""
echo "  Users: viewer/viewer123 · analyst/analyst123 · admin/admin123"
echo "  Module versions: $(curl -s http://127.0.0.1:8000/health | python -c 'import sys,json;print(json.load(sys.stdin)["modules"])')"
echo "  Press Ctrl+C to stop all services."
(sleep 2; open http://localhost:8501 2>/dev/null || true) &
wait
