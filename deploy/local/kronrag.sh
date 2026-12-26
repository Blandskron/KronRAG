#!/bin/sh
# Arranca KronRAG para un proyecto, crea su base de conocimiento y escribe app.env.
#   sh kronrag.sh miapp tu@correo.org    la primera vez
#   sh kronrag.sh                        después; repetirlo no duplica nada
# Con el puerto 8060 ocupado, la primera vez: KRONRAG_PORT=8070 sh kronrag.sh miapp tu@correo.org
set -eu
cd "$(dirname "$0")"
umask 077

if [ ! -f .env ]; then
  proyecto=${1:-}
  case $proyecto in
    "" | [!a-z0-9]* | *[!a-z0-9-]*)
      echo "Uso: sh kronrag.sh <proyecto> <correo>. El proyecto, en minúsculas y con guiones." >&2
      exit 1 ;;
  esac
  case ${2:-} in
    ?*@?*) ;;
    *) echo "La primera vez, indica el correo de quien administra." >&2; exit 1 ;;
  esac
  puerto=${KRONRAG_PORT:-8060}
  cat > .env <<FIN
COMPOSE_PROJECT_NAME=$proyecto-kronrag
KRONRAG_DB_PASSWORD=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
KRONRAG_PORT=$puerto
KRONRAG_PUBLIC_URL=http://localhost:$puerto
FIN
fi

# Lo que ya había, para comprobarlo en lugar de crear otra clave.
leer() { [ ! -f app.env ] || sed -n "s/^$1=//p" app.env; }
KRONRAG_API_KEY=$(leer KRONRAG_API_KEY)
KRONRAG_BASE=$(leer KRONRAG_BASE)
export KRONRAG_API_KEY KRONRAG_BASE

docker compose up --detach --wait --no-build
trap 'rm -f app.env.nuevo' EXIT
docker compose exec -T -e KRONRAG_API_KEY -e KRONRAG_BASE kronrag \
  python - "${1:-}" "${2:-}" < preparar.py > app.env.nuevo
mv app.env.nuevo app.env
echo "Listo: app.env."
