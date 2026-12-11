#!/usr/bin/env bash
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
python -c "import fastapi, pandas, sklearn, httpx" 2>/dev/null || pip install --no-cache-dir -r requirements.txt
python run.py
