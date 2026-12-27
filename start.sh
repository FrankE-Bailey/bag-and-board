#!/bin/sh
# Starts Bag & Board on Linux or macOS: ./start.sh, then open http://localhost:8095
cd "$(dirname "$0")" || exit 1
exec "${PYTHON:-python3}" server.py "$@"
