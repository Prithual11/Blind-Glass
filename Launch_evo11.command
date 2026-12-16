#!/bin/bash
cd "$(dirname "$0")"
echo "Starting evo11 Smart Blind Glasses App..."
(sleep 1.5 && open "http://127.0.0.1:8080") &
exec python/.venv/bin/python app/evo11_app.py --port 8080
