#!/bin/sh
set -e
cd /app
if ! python -c "import fastapi, uvicorn, httpx" 2>/dev/null; then
  pip install --no-cache-dir -r /app/backend/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
fi
exec uvicorn backend.main:app --host 0.0.0.0 --port 8090
