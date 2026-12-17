#!/bin/sh
# Starts one part of the system. Shell only: the work is in the Python modules.
#   init  create the database if it is missing, build the guidance store if it is missing (runs once)
#   mcp   the MCP server
#   app   the API and case manager screens
#   eval  the measurement (any extra arguments go to eval.run; default: the CI set, once)
#   demo  reset the database and send the five demo messages to the app
#   *     any other command, as given (for example: python -m pytest -q)
set -e

case "$1" in
  init)
    if [ ! -f "$UCJ_DB_PATH" ]; then
      python -m data.seed --path "$UCJ_DB_PATH"
    else
      echo "init: database $UCJ_DB_PATH exists, kept (paused messages survive)"
    fi
    if [ ! -f rag/chroma_store/chroma.sqlite3 ]; then
      python -m rag.ingest
    else
      echo "init: guidance store exists, kept"
    fi
    ;;
  mcp)
    exec python -m mcp_server.server
    ;;
  app)
    exec uvicorn api.main:app --host 0.0.0.0 --port 8000
    ;;
  eval)
    shift
    if [ "$#" -eq 0 ]; then set -- --pipeline graph --ids eval/ci_cases.txt; fi
    exec python -m eval.run "$@"
    ;;
  demo)
    exec python -m data.demo --api "${UCJ_API_URL:-http://app:8000}"
    ;;
  *)
    exec "$@"
    ;;
esac
