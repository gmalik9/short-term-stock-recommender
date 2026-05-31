#!/usr/bin/env bash
# Helper for managing the short-term-trader stack (Streamlit + FastAPI sidecar).
# Usage: ./run.sh <command>

set -euo pipefail

APP_SERVICE="app"
API_SERVICE="api"
APP_CONTAINER="short-term-trader"
URL="http://localhost:8502"
API_URL="http://localhost:8503"
HEALTH="${URL}/_stcore/health"
COMPOSE=(docker compose)

cd "$(dirname "$0")"

c_red()   { printf "\033[31m%s\033[0m\n" "$*"; }
c_grn()   { printf "\033[32m%s\033[0m\n" "$*"; }
c_ylw()   { printf "\033[33m%s\033[0m\n" "$*"; }
c_cyn()   { printf "\033[36m%s\033[0m\n" "$*"; }

wait_healthy() {
  c_cyn "Waiting for ${HEALTH} ..."
  for i in {1..30}; do
    if curl -fsS "${HEALTH}" >/dev/null 2>&1; then
      c_grn "Healthy. Open ${URL}  ·  API at ${API_URL}/docs"
      return 0
    fi
    sleep 1
  done
  c_red "App did not become healthy in 30s. Recent logs:"
  "${COMPOSE[@]}" logs --tail=30 "${APP_SERVICE}" || true
  return 1
}

cmd_start() {
  c_cyn "Starting containers (no rebuild)..."
  "${COMPOSE[@]}" up -d
  wait_healthy
}

cmd_stop() { c_cyn "Stopping..."; "${COMPOSE[@]}" stop; c_grn "Stopped."; }
cmd_down() { c_cyn "Tearing down..."; "${COMPOSE[@]}" down; c_grn "Down."; }
cmd_restart() { c_cyn "Restarting..."; "${COMPOSE[@]}" restart; wait_healthy; }

cmd_rebuild() {
  c_cyn "Rebuilding image and recreating containers..."
  "${COMPOSE[@]}" up -d --build
  wait_healthy
}

cmd_refresh() {
  c_cyn "Full refresh: down -> build --no-cache -> up..."
  "${COMPOSE[@]}" down --remove-orphans || true
  "${COMPOSE[@]}" build --no-cache
  "${COMPOSE[@]}" up -d
  wait_healthy
}

cmd_hard_reset() {
  c_ylw "Hard reset: remove container + image + volumes, rebuild from scratch."
  read -r -p "Continue? [y/N] " ans
  case "${ans:-N}" in y|Y|yes|YES) ;; *) c_red "Aborted."; return 1 ;; esac
  "${COMPOSE[@]}" down -v --rmi local --remove-orphans || true
  "${COMPOSE[@]}" build --no-cache --pull
  "${COMPOSE[@]}" up -d
  wait_healthy
}

cmd_logs()      { "${COMPOSE[@]}" logs -f --tail=100 "${APP_SERVICE}"; }
cmd_api_logs()  { "${COMPOSE[@]}" logs -f --tail=100 "${API_SERVICE}"; }

cmd_status() {
  "${COMPOSE[@]}" ps
  echo
  if curl -fsS "${HEALTH}" >/dev/null 2>&1; then c_grn "App health: OK"; else c_red "App health: FAIL"; fi
  if curl -fsS "${API_URL}/health" >/dev/null 2>&1; then c_grn "API health: OK"; else c_ylw "API health: not responding (may still be starting)"; fi
}

cmd_shell() { "${COMPOSE[@]}" exec "${APP_SERVICE}" /bin/bash; }
cmd_test()  { c_cyn "Running pytest..."; "${COMPOSE[@]}" exec "${APP_SERVICE}" python -m pytest tests/ -v; }
cmd_open()  { command -v open >/dev/null 2>&1 && open "${URL}" || c_cyn "Visit ${URL}"; }

cmd_mcp_stdio() {
  c_cyn "Starting MCP server on stdio (Ctrl-C to exit)..."
  "${COMPOSE[@]}" exec "${APP_SERVICE}" python -m mcp_server.server
}

usage() {
  cat <<EOF
$(c_cyn "short-term-trader control script")

Usage: ./run.sh <command>

Commands:
  start         Start containers
  stop          Stop containers
  down          Stop and remove containers
  restart       Restart containers
  rebuild       Rebuild image (with cache) and recreate
  refresh       Full refresh: down -> build --no-cache -> up
  hard-reset    Remove containers + images + volumes, then rebuild
  logs          Tail Streamlit logs
  api-logs      Tail FastAPI logs
  status        Show container + health status
  shell         Open a bash shell in the app container
  test          Run pytest inside the container
  mcp-stdio     Start MCP server on stdio (for Claude Desktop / agents)
  open          Open the app in browser
  help          Show this message
EOF
}

case "${1:-help}" in
  start)       cmd_start ;;
  stop)        cmd_stop ;;
  down)        cmd_down ;;
  restart)     cmd_restart ;;
  rebuild)     cmd_rebuild ;;
  refresh)     cmd_refresh ;;
  hard-reset|hard_reset|reset) cmd_hard_reset ;;
  logs)        cmd_logs ;;
  api-logs|api_logs) cmd_api_logs ;;
  status|ps)   cmd_status ;;
  shell|sh|bash) cmd_shell ;;
  test|tests|pytest) cmd_test ;;
  mcp-stdio|mcp) cmd_mcp_stdio ;;
  open)        cmd_open ;;
  help|-h|--help) usage ;;
  *) c_red "Unknown command: $1"; echo; usage; exit 1 ;;
esac
