#!/usr/bin/env sh
# Конвенция практикума: streamlit run ui/app.py. Обёртка нужна, чтобы команда
# работала из корня и без активированного venv, а браузер открывался на том же
# экране врача, который проверяют на защите.
set -eu
cd "$(dirname "$0")"
PYTHON="${PYTHON:-.venv/bin/python}"
if [ ! -x "$PYTHON" ]; then
  printf '%s\n' 'Сначала окружение: python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt' >&2
  exit 1
fi
exec "$PYTHON" -m streamlit run ui/app.py --server.address 0.0.0.0 "$@"
