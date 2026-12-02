#!/bin/sh
# Single-container entry point (Render, docker run): API on localhost:8000, Streamlit UI on $PORT.
set -e
uvicorn api.main:app --host "${API_HOST:-127.0.0.1}" --port 8000 &
API_PID=$!
streamlit run dashboard/app.py --server.port "${PORT:-8501}" --server.address 0.0.0.0 &
UI_PID=$!
# Exit (and let the platform restart the container) if either process stops.
while kill -0 "$API_PID" 2>/dev/null && kill -0 "$UI_PID" 2>/dev/null; do sleep 5; done
echo "a process exited; stopping container" >&2
exit 1
