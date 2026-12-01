#!/bin/bash
#
# reviewer.sh -- start, stop and check the Academic Manuscript Reviewer app.
#
#   ./scripts/reviewer.sh start   [--dev] [--store PATH]
#   ./scripts/reviewer.sh stop    [--dev]
#   ./scripts/reviewer.sh restart [--dev] [--store PATH]
#   ./scripts/reviewer.sh status  [--dev]
#
# Two independent app instances:
#   normal  port REVIEWER_PORT     (default 8091)  store REVIEWER_STORE
#   --dev   port REVIEWER_DEV_PORT (default 8092)  store REVIEWER_DEV_STORE
#
# The model is never started, stopped, reloaded or switched here. Both
# instances connect to the llama-server already running at REVIEWER_MODEL_URL
# (default http://127.0.0.1:8081) and refuse to start if it is not answering.
# Manage the model with scripts/qwen_service.sh or wherever you started it.
#
# Settings are read from local.env and may be overridden in the environment.
# A review store is never chosen implicitly: an instance whose store is not
# named (by --store, the environment or local.env) does not start.
#
# Written for the bash 3.2 that macOS ships; no newer bash features.

set -uo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

VENV_PYTHON="$PROJECT_DIR/.venv/bin/python"
APP_PY="$PROJECT_DIR/app/server.py"
RUN_DIR="$PROJECT_DIR/run"
LOG_DIR="$PROJECT_DIR/logs"
HOST="127.0.0.1"

usage() {
  sed -n '3,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-2}"
}

# --- Arguments ---------------------------------------------------------------
COMMAND="${1:-}"; [[ $# -gt 0 ]] && shift
INSTANCE="normal"; STORE_ARG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dev)   INSTANCE="dev"; shift ;;
    --store) [[ $# -ge 2 ]] || usage; STORE_ARG="$2"; shift 2 ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option: $1" >&2; usage ;;
  esac
done

# --- Settings ----------------------------------------------------------------
# One setting from local.env, read in a subshell so nothing else in that file
# (for example its LLAMA_SERVER_MODE) affects this script. Environment wins.
setting() {
  local name="$1" value="${!1:-}"
  if [[ -z "$value" && -f "$PROJECT_DIR/local.env" ]]; then
    value="$(bash -c 'set -a; source "$1" >/dev/null 2>&1; printf "%s" "${!2:-}"' _ "$PROJECT_DIR/local.env" "$name")"
  fi
  printf '%s' "$value"
}

MODEL_URL="$(setting REVIEWER_MODEL_URL)"; MODEL_URL="${MODEL_URL:-http://127.0.0.1:8081}"
MODEL_URL="${MODEL_URL%/}"
if [[ "$INSTANCE" == "dev" ]]; then
  PORT="$(setting REVIEWER_DEV_PORT)"; PORT="${PORT:-8092}"
  STORE="${STORE_ARG:-$(setting REVIEWER_DEV_STORE)}"; STORE_KEY="REVIEWER_DEV_STORE"
  LABEL="development app"
else
  PORT="$(setting REVIEWER_PORT)"; PORT="${PORT:-8091}"
  STORE="${STORE_ARG:-$(setting REVIEWER_STORE)}"; STORE_KEY="REVIEWER_STORE"
  LABEL="app"
fi
STORE="${STORE/#\~/$HOME}"
PID_FILE="$RUN_DIR/reviewer-$INSTANCE.pid"
INFO_FILE="$RUN_DIR/reviewer-$INSTANCE.info"
LOG_FILE="$LOG_DIR/reviewer-$INSTANCE.log"
mkdir -p "$RUN_DIR" "$LOG_DIR"

say() { printf '%s\n' "$*"; }

# --- Processes ---------------------------------------------------------------
listener_pid() {            # pid listening on TCP port $1, or empty
  lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null | head -1
}
is_this_app() {             # pid $1 is this folder's app/server.py
  local pid="$1" cmd cwd
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null || return 1
  cmd="$(ps -p "$pid" -o command= 2>/dev/null)"
  [[ "$cmd" == *"$APP_PY"* ]] && return 0
  [[ "$cmd" == *"server.py"* ]] || return 1
  # Started with a relative path (for example from this folder by hand).
  cwd="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
  [[ "$cwd" == "$PROJECT_DIR" && "$cmd" == *"app/server.py"* ]]
}
recorded_pid() { [[ -f "$PID_FILE" ]] && cat "$PID_FILE" 2>/dev/null || true; }

# The instance's process: the recorded one if it is still this app, else this
# app listening on the instance's port (started some other way).
instance_pid() {
  local pid; pid="$(recorded_pid)"
  if is_this_app "$pid"; then printf '%s' "$pid"; return; fi
  pid="$(listener_pid "$PORT")"
  if is_this_app "$pid"; then printf '%s' "$pid"; fi
}

http_code() { curl -s -o /dev/null -m "${2:-3}" -w '%{http_code}' "$1" 2>/dev/null || true; }

# --- Model server (checked, never managed) -----------------------------------
model_report() {            # prints a description; returns 0 when usable
  local code props
  code="$(http_code "$MODEL_URL/health")"
  case "$code" in
    200) ;;
    503) say "  Model:        $MODEL_URL is loading a model; try again when it has finished."; return 1 ;;
    000|"") say "  Model:        no model server is answering at $MODEL_URL."
            say "                Start it first (for example ./scripts/qwen_service.sh start, or"
            say "                wherever you normally start llama-server). This script never starts it."
            return 1 ;;
    *) say "  Model:        $MODEL_URL answered HTTP $code on /health; it is not ready."; return 1 ;;
  esac
  props="$(curl -s -m 3 "$MODEL_URL/props" 2>/dev/null || true)"
  "$VENV_PYTHON" - "$props" "$MODEL_URL" <<'PY' 2>/dev/null || say "  Model:        $MODEL_URL (ready)"
import json, os, sys
props, url = json.loads(sys.argv[1] or "{}"), sys.argv[2]
name = os.path.basename(props.get("model_path") or "") or "model name not reported"
ctx = (props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx")
print(f"  Model:        {url} (ready) -- {name}" + (f", context {ctx:,} tokens" if ctx else ""))
if isinstance(ctx, int) and ctx < 32768:
    print(f"                WARNING: reviews need 32,768 tokens; the app will refuse to start a review.")
PY
  return 0
}

served_model_path() {
  curl -s -m 3 "$MODEL_URL/props" 2>/dev/null | "$VENV_PYTHON" -c \
    'import json,sys; print(json.load(sys.stdin).get("model_path") or "")' 2>/dev/null || true
}

app_store() {               # the store the running app on $PORT reports
  curl -s -m 3 "http://$HOST:$PORT/api/reviews" 2>/dev/null | "$VENV_PYTHON" -c '
import json, sys
d = json.load(sys.stdin); s = d.get("store") or {}
n = len(d.get("reviews") or [])
print((s.get("path") or "not reported") + (f" ({n} saved review(s))" if s.get("available", True) else " -- NOT AVAILABLE: " + (s.get("error") or "")))' 2>/dev/null || true
}

# --- Commands ----------------------------------------------------------------
cmd_status() {
  local pid how store
  pid="$(instance_pid)"
  say "Academic Manuscript Reviewer -- $LABEL ($INSTANCE)"
  if [[ -n "$pid" ]]; then
    how="started by reviewer.sh"; [[ "$pid" == "$(recorded_pid)" ]] || how="started outside reviewer.sh"
    say "  State:        running (pid $pid, $how)"
    say "  Address:      http://$HOST:$PORT"
    store="$(app_store)"
    say "  Review store: ${store:-could not be read from the app}"
  else
    say "  State:        not running"
    say "  Port:         $PORT ($( [[ -n "$(listener_pid "$PORT")" ]] && echo "in use by another program, pid $(listener_pid "$PORT")" || echo free))"
    say "  Review store: ${STORE:-not configured ($STORE_KEY)}"
  fi
  model_report || true
  [[ -n "$pid" ]]
}

# Everything a start needs except a free port. Used by start, and by restart
# before it stops anything, so a restart that could not start again leaves the
# running app alone.
preflight() {
  if [[ -z "$STORE" ]]; then
    say "  ERROR: no review store is configured for the $LABEL."
    say "         Name it once in local.env, for example:"
    say "           $STORE_KEY=\"\$HOME/Academic Manuscript Reviewer/sessions\""
    say "         or for this start only: ./scripts/reviewer.sh start$( [[ $INSTANCE == dev ]] && echo ' --dev') --store PATH"
    return 1
  fi
  if [[ ! -d "$STORE" ]]; then
    say "  ERROR: the review store does not exist: $STORE"
    say "         Nothing else is used instead. Connect the drive, correct the path, or"
    say "         create an empty store with: mkdir -p \"$STORE\""
    return 1
  fi
  if [[ ! -x "$VENV_PYTHON" || ! -f "$APP_PY" ]]; then
    say "  ERROR: the application or its Python environment is missing ($VENV_PYTHON)."
    return 1
  fi
  if ! "$VENV_PYTHON" "$SCRIPT_DIR/check_install.py" --quiet >/dev/null 2>&1; then
    say "  ERROR: the Python environment cannot run the app. Details:"
    "$VENV_PYTHON" "$SCRIPT_DIR/check_install.py" 2>&1 | sed 's/^/         /' | tail -8
    return 1
  fi
  if ! model_report; then
    say "  The $LABEL was not started."
    return 1
  fi
  return 0
}

cmd_start() {
  local pid other served
  say "Starting the $LABEL on port $PORT..."
  pid="$(instance_pid)"
  if [[ -n "$pid" ]]; then
    say "  Already running (pid $pid) at http://$HOST:$PORT -- nothing started."
    say "  Use 'restart' to restart it."
    return 0
  fi
  other="$(listener_pid "$PORT")"
  if [[ -n "$other" ]]; then
    say "  ERROR: port $PORT is in use by another program (pid $other: $(ps -p "$other" -o command= 2>/dev/null | cut -c1-80))."
    say "         It is not this application, so it has been left alone."
    return 1
  fi
  preflight || return 1
  served="$(served_model_path)"

  # local.env is exported as the existing launcher does, then the connection,
  # port and store for this instance are set explicitly on top of it. The
  # model server is external to the app: it can never restart or switch it.
  (
    cd "$PROJECT_DIR" || exit 1
    if [[ -f "$PROJECT_DIR/local.env" ]]; then set -a; source "$PROJECT_DIR/local.env" >/dev/null 2>&1; set +a; fi
    unset QWEN_SERVICE_MANAGED
    export LLAMA_SERVER_MODE=external LLAMA_SERVER_URL="$MODEL_URL" QWEN_LLM_BACKEND=llama-server \
           QWEN_APP_PORT="$PORT" QWEN_REVIEW_STORE="$STORE" \
           REVIEW_PASSES="${REVIEW_PASSES:-3}" QWEN_VISION_TABLES="${QWEN_VISION_TABLES:-0}"
    exec nohup "$VENV_PYTHON" "$APP_PY" --backend llama-server --llama-url "$MODEL_URL" \
         ${served:+--model "$served"} --host "$HOST" --port "$PORT" >> "$LOG_FILE" 2>&1 < /dev/null
  ) &
  pid=$!
  echo "$pid" > "$PID_FILE"
  printf 'port=%s\nstore=%s\nmodel_url=%s\nstarted=%s\n' "$PORT" "$STORE" "$MODEL_URL" "$(date '+%Y-%m-%d %H:%M:%S')" > "$INFO_FILE"


  for _ in $(seq 1 90); do
    if [[ "$(http_code "http://$HOST:$PORT/v1/models")" == "200" ]]; then
      say "  Running (pid $pid)."
      say "  Address:      http://$HOST:$PORT"
      say "  Review store: $(app_store)"
      say "  Log:          $LOG_FILE"
      return 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      say "  ERROR: the app exited during start-up. Last lines of $LOG_FILE:"
      tail -n 15 "$LOG_FILE" | sed 's/^/    /'
      rm -f "$PID_FILE"
      return 1
    fi
    sleep 1
  done
  say "  ERROR: the app did not answer within 90 seconds; see $LOG_FILE (pid $pid left running)."
  return 1
}

cmd_stop() {
  local pid
  pid="$(instance_pid)"
  if [[ -z "$pid" ]]; then
    local other; other="$(listener_pid "$PORT")"
    say "The $LABEL is not running on port $PORT."
    [[ -n "$other" ]] && say "  Port $PORT is used by another program (pid $other); it has been left alone."
    rm -f "$PID_FILE"
    return 0
  fi
  [[ "$pid" == "$(recorded_pid)" ]] || say "Note: this $LABEL was started outside reviewer.sh; it is this folder's app on port $PORT."
  say "Stopping the $LABEL (pid $pid, port $PORT)... the model server is not touched."
  kill "$pid" 2>/dev/null
  for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
  if kill -0 "$pid" 2>/dev/null; then
    kill -9 "$pid" 2>/dev/null; sleep 0.5
  fi
  if kill -0 "$pid" 2>/dev/null; then
    say "  ERROR: pid $pid did not stop."
    return 1
  fi
  rm -f "$PID_FILE"
  say "  Stopped."
}

case "$COMMAND" in
  start)   cmd_start ;;
  stop)    cmd_stop ;;
  restart)
    say "Checking before restarting the $LABEL on port $PORT..."
    if ! preflight; then say "  Restart refused; the running $LABEL (if any) was left as it was."; exit 1; fi
    cmd_stop && sleep 1 && cmd_start ;;
  status)  cmd_status ;;
  ""|-h|--help|help) usage 0 ;;
  *) echo "Unknown command: $COMMAND" >&2; usage ;;
esac
