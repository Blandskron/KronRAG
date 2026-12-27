#!/bin/sh
# Arranca KronRAG para un proyecto, crea su base de conocimiento y escribe app.env.
#   sh kronrag.sh miapp tu@correo.org    la primera vez
#   sh kronrag.sh                        después; repetirlo no duplica nada
#   sh kronrag.sh cargar <carpeta>       sube lo nuevo y lo cambiado; con --delete, borra lo que
#                                        ya no está en la carpeta, y con --dry-run solo lo dice
# Con el puerto 8060 ocupado, la primera vez: KRONRAG_PORT=8070 sh kronrag.sh miapp tu@correo.org
set -eu
carpeta=
if [ "${1:-}" = cargar ]; then
  [ -d "${2:-}" ] || { echo "Uso: sh kronrag.sh cargar <carpeta> [--delete] [--dry-run]" >&2; exit 1; }
  # Con -W, en Git Bash: la ruta como la entiende Docker en Windows.
  carpeta=$(cd "$2" && { pwd -W 2>/dev/null || pwd; })
  shift 2
fi
cd "$(dirname "$0")"
umask 077

if [ -n "$carpeta" ] && [ ! -f app.env ]; then
  echo "Falta app.env: arranca antes con sh kronrag.sh <proyecto> <correo>." >&2
  exit 1
fi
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
if [ -n "$carpeta" ]; then
  # Como quien la ejecuta, para leer también lo que solo puede leer esa persona.
  export MSYS_NO_PATHCONV=1
  exec docker compose run --rm --no-deps -T --user "$(id -u):$(id -g)" \
    -v "$carpeta:/carga:ro" -e KRONRAG_API_KEY -e KRONRAG_BASE kronrag \
    load /carga --url http://kronrag:8060 --prefix "$(basename "$carpeta")" "$@"
fi
trap 'rm -f app.env.nuevo' EXIT
docker compose exec -T -e KRONRAG_API_KEY -e KRONRAG_BASE kronrag \
  python - "${1:-}" "${2:-}" < preparar.py > app.env.nuevo
mv app.env.nuevo app.env
echo "Listo: app.env."
