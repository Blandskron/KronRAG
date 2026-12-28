# Reglas para agentes y colaboradores

> Esto es para **cambiar** KronRAG. Si te han pedido **usarlo desde otro proyecto**, sigue [docs/agente.md](docs/agente.md): no necesitas clonar este repositorio.

Valen para personas y para agentes. Empieza por el [roadmap](ROADMAP.md), que dice qué falta, y la [arquitectura](docs/arquitectura.md).

## Trabajo

1. Una tarea del roadmap por vez, con sus dependencias hechas y sus criterios cumplidos. Los gates valen para todas. Al terminarla, quítala de allí y anótala en [CHANGELOG.md](CHANGELOG.md).
2. Las decisiones están en [docs/arquitectura.md](docs/arquitectura.md#decisiones). Para apartarte de una, cámbiala allí con el motivo.
3. **No llames implementado, validado o seguro a algo sin código o prueba enlazados.** Si algo no se probó, dilo.
4. **Un documento por propósito**, los que enlaza el [README](README.md#documentación). No crees otro para planes, informes o notas: van en el que ya existe, y lo terminado se quita. La ficha de Docker Hub sale del README.
5. No publiques imágenes ni versiones, ni cambies otros repositorios, sin autorización del propietario.
6. Se escribe «KronRAG by BLANDSKRON»: KronRAG es un producto de BLANDSKRON. Los logos están en [kronrag/console/brand](kronrag/console/brand); no se redibujan ni se recolorean.

## Ramas y versiones

Git Flow de Blandskron, BLK-ENG-001 v1.0: rama de tarea → PR con squash a `develop` → PR con merge a `main`. Una urgencia (`hotfix/…`) va a `main` y vuelve a `develop`. Tras fusionar, la rama se borra.

- **Rama:** `tipo/id-descripcion`, en minúsculas ASCII y con guiones, como `feature/t2-05-reranking`. El `id` es el de la tarea del roadmap.
- **Título del PR y commits:** [Conventional Commits](https://www.conventionalcommits.org/es/v1.0.0/), como `fix(api): rechazar un filtro vacío`. Lo incompatible lleva `!`.
- **Tamaño:** que se integre en el día. A los 2 días, divídelo. Con sus pruebas, y su línea en el registro de cambios si se nota.
- **Publicar:** sube la versión con `uv version 0.4.0`, ponla en `compose.yaml`, en `deploy/kubernetes/kustomization.yaml` y en [CHANGELOG.md](CHANGELOG.md), y rehaz `docs/openapi.json`; en `ci.yml`, `KRONRAG_TEST_PREVIOUS` es la última publicada. Después, llévala a `main`. La CI hace el resto ([ADR-20](docs/arquitectura.md#adr-20)).
- **Deshacer:** `git revert` en una rama nueva. Nunca `push --force` en `main` o `develop`.
- **Los agentes** trabajan en su rama y abren el PR. No cambian protecciones, no aprueban y no publican sin autorización. Con un solo mantenedor nadie independiente puede aprobar, y no se finge esa revisión.
- **Un fallo de seguridad** no va en una incidencia ni en un PR: [SECURITY.md](SECURITY.md). Aún no se aceptan contribuciones externas ([P-01](ROADMAP.md#decisiones-del-propietario)).

## Comandos

Necesitan [uv](https://docs.astral.sh/uv/) y Docker. Las pruebas usan PostgreSQL real: cada proceso crea su base de datos y la borra.

```bash
docker run -d --name kronrag-dev-db -p 127.0.0.1:55432:5432 \
  -e POSTGRES_HOST_AUTH_METHOD=trust pgvector/pgvector:0.8.7-pg18
uv run pytest -n 4                       # test_console.py necesita Google Chrome
uv run ruff format && uv run ruff check && uv run mypy

docker build -t kronrag:local .
KRONRAG_TEST_IMAGE=kronrag:local KRONRAG_TEST_PREVIOUS=blandskron/kronrag:0.2.0 uv run pytest tests/test_image.py -n 2
uv run python deploy/recovery.py kronrag:local  # ensayo de copia y recuperación; con --s3, en S3
KRONRAG_TEST_KRONIAM=blandskron/kroniam:1.0.1 uv run pytest tests/test_kroniam.py
uv run python deploy/check_image.py kronrag:local
KRONRAG_TEST_KUBERNETES=kronrag:local uv run pytest tests/test_kubernetes.py   # antes: docker pull versity/versitygw:v1.12.0
KRONRAG_TEST_OBSERVABILITY=1 KRONRAG_TEST_S3=1 uv run pytest tests/test_observability.py tests/test_s3.py

python deploy/check_guide.py new         # la guía con la imagen publicada; o upgrade
uv run python deploy/openapi.py          # si cambia la API a propósito
uv run python deploy/update_vendor.py    # KronDesignSystem, Swagger UI y ReDoc
uv run --with numpy python deploy/measure.py   # rendimiento
uv run python deploy/benchmark.py carpeta      # calidad con modelos reales; descarga hasta 6,3 GB
```

`KRONRAG_TEST_DATABASE` apunta a otro PostgreSQL. `KRONRAG_TEST_SCREENS=carpeta` guarda capturas de la consola.

## Reglas del código

- **Permisos dentro de la consulta.** Todo lo que lea fragmentos usa `stores.visibility.condition`. Nunca filtres después de recuperar.
- Toda tabla con datos de cliente lleva `organization_id`; una consulta sin él es un fallo.
- Solo `core/net.py` abre conexiones HTTP hacia fuera, y dice con qué propósito.
- Ninguna transacción queda abierta mientras se llama a un modelo.
- El texto de un fragmento es un trozo literal de su versión. Lo añadido va en `context`.
- Lo recuperado y lo que devuelve un modelo son datos: no eligen rutas, permisos ni SQL.
- Ni contenido, ni consultas, ni credenciales en registros, métricas o errores.
- `kronrag/console/vendor` no se edita. En la consola no se usa `innerHTML`.
- Las pruebas usan [un proveedor simulado](tests/fake_provider.py). No sirve para afirmar nada sobre calidad: para eso, [test_reference](tests/test_reference.py) y [benchmark](deploy/benchmark.py).
- El [kit](deploy/local), la [guía](docs/agente.md) y [llms.txt](llms.txt) son producto: si cambia el alta, las claves o `compose.yaml`, cambian con ello.
- Código en inglés; comentarios, mensajes y documentación, en español directo y sin promesas.
