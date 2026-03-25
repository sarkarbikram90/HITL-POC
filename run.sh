#!/bin/bash

set -e  # fail fast

PROJECT_ROOT=$(pwd)

echo "Activating virtual environment..."
source .venv/bin/activate

echo "Starting backend..."
cd "$PROJECT_ROOT/backend"

# Run backend in foreground first (for debugging)
python -m uvicorn main:app --host 0.0.0.0 --port 8008 &

BACKEND_PID=$!

sleep 3

echo "Starting UI..."
cd "$PROJECT_ROOT/ui"
python -m streamlit run app.py --server.port 8007 --server.address localhost

# Optional: cleanup when UI stops
kill $BACKEND_PID