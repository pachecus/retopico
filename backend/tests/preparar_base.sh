#!/usr/bin/env bash
# Deja lista la base de prueba (mariadb_test) para correr los tests.
#
# Se corre desde la raíz del repo, en bash (en Windows, Git Bash):
#
#   bash backend/tests/preparar_base.sh
#
# Hace, en orden:
#   1. Levanta mariadb_test y construye la imagen de los tests.
#   2. Crea el esquema con `alembic upgrade head`.
#   3. Carga los catálogos (pasos de preprocesamiento, modelos y métodos de
#      evaluación) con las consultas SQL de los README, si están vacíos.
#   4. Importa el corpus del último export del snapshot 2019 que haya en
#      backend/lib/db_manager/exports/, si todavía no está completo.
#
# Se puede correr de nuevo sin problema: cada paso se saltea si ya está hecho.
# Nunca toca mi_mariadb: el export de la base real se hace aparte (ver
# backend/tests/README.md) y es de sólo lectura.
set -euo pipefail

COMPOSE=(docker compose -f docker-compose.test.yml)
# Git Bash convierte las rutas que empiezan con / en rutas de Windows antes de
# pasárselas a docker; esto lo apaga.
export MSYS_NO_PATHCONV=1

SNAPSHOT_ID=7
EXPORTS=backend/lib/db_manager/exports

# Las consultas de los README que arman los catálogos, en este orden: los
# modelos tienen un UPDATE que va después de sus INSERT.
README_SEMILLAS=(
  backend/lib/preprocessing/README.md
  backend/lib/nlp_processor/README.md
  backend/lib/evaluation/README.md
)

if [[ ! -f docker-compose.test.yml ]]; then
  echo "Correlo desde la raíz del repo (donde está docker-compose.test.yml)." >&2
  exit 1
fi

sql() {
  # Consulta contra la base de prueba, con el usuario de prueba.
  docker exec -i mariadb_test mariadb -N -u tests -ptests social_media_test "$@"
}

echo "── 1. Base de prueba e imagen de los tests"
"${COMPOSE[@]}" up -d db_test
until docker ps --filter name=mariadb_test --format '{{.Status}}' | grep -q healthy; do
  sleep 3
done
"${COMPOSE[@]}" build tests

echo "── 2. Esquema"
"${COMPOSE[@]}" run --rm -w /backend/lib/db_manager tests alembic upgrade head

echo "── 3. Catálogos"
if [[ "$(sql -e 'SELECT COUNT(*) FROM preprocessing')" == "0" ]]; then
  for readme in "${README_SEMILLAS[@]}"; do
    echo "   $readme"
    # Cada bloque ```sql del README, tal cual.
    awk '/^```sql/{p=1; next} /^```/{p=0} p' "$readme" | sql
  done
else
  echo "   ya están cargados"
fi
sql -e "SELECT CONCAT('   ', COUNT(*), ' pasos') FROM preprocessing;
        SELECT CONCAT('   ', COUNT(*), ' modelos') FROM model;
        SELECT CONCAT('   ', COUNT(*), ' métodos de evaluación') FROM evaluation_method;"

echo "── 4. Corpus del snapshot ${SNAPSHOT_ID}"
if "${COMPOSE[@]}" run --rm tests python -m lib.db_manager.corpus_io verificar \
     | grep -q "id ${SNAPSHOT_ID} .* ok$"; then
  echo "   ya está completo"
else
  zip=$(ls -t "${EXPORTS}"/corpus_ss${SNAPSHOT_ID}_*.zip 2>/dev/null | head -n 1 || true)
  if [[ -z "$zip" ]]; then
    echo "   No hay export del snapshot ${SNAPSHOT_ID} en ${EXPORTS}." >&2
    echo "   Generalo desde la base real (sólo lee):" >&2
    echo "   docker exec api sh -c 'cd /app && python -m lib.db_manager.corpus_io exportar --snapshot ${SNAPSHOT_ID}'" >&2
    exit 1
  fi
  echo "   importando $(basename "$zip")"
  "${COMPOSE[@]}" run --rm tests \
    python -m lib.db_manager.corpus_io importar "/backend/lib/db_manager/exports/$(basename "$zip")" \
    | grep -v -E '^  messages +[0-9.]+$'
fi

echo "── 5. Ids nuevos por encima del corte"
# Como en la base real: un mensaje que inserte un test (los de recolección) tiene que
# quedar fuera del snapshot. Sin esto el autoincremento sigue desde el último
# mensaje importado, que está por debajo de `max_id_m_ss`, y el snapshot 2019
# "ganaría" mensajes.
corte=$(sql -e "SELECT MAX(max_id_m_ss) + 1 FROM snapshot")
sql -e "ALTER TABLE messages AUTO_INCREMENT = ${corte}"
echo "   messages arranca en ${corte}"

echo "── Lista. Para correr los tests:"
echo "   docker compose -f docker-compose.test.yml run --rm tests"
