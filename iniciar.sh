#!/usr/bin/env bash
# Arranca SARA en Linux, WSL o macOS.   Uso:  bash iniciar.sh
# Opciones extra que se pasan al servidor: --no-abrir  --puerto 8765  --host 0.0.0.0
set -e
cd "$(dirname "$0")"

PY=""
for candidato in python3 python; do
  if command -v "$candidato" >/dev/null 2>&1 && \
     "$candidato" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$candidato"
    break
  fi
done

if [ -z "$PY" ]; then
  echo "SARA necesita Python 3.10 o superior."
  echo "En Ubuntu/WSL:  sudo apt update && sudo apt install -y python3"
  exit 1
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Creado el archivo .env (pon ahí tus claves de API cuando quieras usar modelos reales)."
fi

exec "$PY" -m sara servidor "$@"
