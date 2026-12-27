# Reglas para agentes y colaboradores

> Esto es para **cambiar** KronRAG. Si te han pedido **usarlo desde otro proyecto**, sigue [docs/agente.md](docs/agente.md): no necesitas clonar este repositorio.

Empieza por el [roadmap](ROADMAP.md), que dice qué falta, y la [arquitectura](docs/arquitectura.md).

## Trabajo

1. Una tarea del roadmap por vez, con sus dependencias hechas y sus criterios cumplidos. Los gates valen para todas. Al terminarla, quítala de allí y anótala en [CHANGELOG.md](CHANGELOG.md).
2. Las decisiones están en [docs/decisiones.md](docs/decisiones.md). Para apartarte de una, cámbiala allí con el motivo.
3. **No llames implementado, validado o seguro a algo sin código o prueba enlazados.** Si algo no se probó, dilo.
4. No publiques imágenes ni versiones, ni cambies otros repositorios, sin autorización del propietario.
5. Las ramas y los commits, en [CONTRIBUTING.md](CONTRIBUTING.md).
6. Se escribe «KronRAG by BLANDSKRON»: KronRAG es un producto de BLANDSKRON. Los logos están en [kronrag/console/brand](kronrag/console/brand); no se redibujan ni se recolorean.

## Comandos

Necesitan [uv](https://docs.astral.sh/uv/) y Docker. Las pruebas usan PostgreSQL real: cada proceso crea su base de datos y la borra.

```bash
docker run -d --name kronrag-dev-db -p 127.0.0.1:55432:5432 \
  -e POSTGRES_HOST_AUTH_METHOD=trust pgvector/pgvector:0.8.7-pg18
uv run pytest -n 4                       # test_console.py necesita Google Chrome
uv run ruff format && uv run ruff check && uv run mypy

docker build -t kronrag:local .
KRONRAG_TEST_IMAGE=kronrag:local KRONRAG_TEST_PREVIOUS=blandskron/kronrag:0.1.0 uv run pytest tests/test_image.py -n 2
uv run python deploy/recovery.py kronrag:local  # ensayo de copia y recuperación; con --s3, en S3
KRONRAG_TEST_KRONIAM=blandskron/kroniam:1.0.1 uv run pytest tests/test_kroniam.py
uv run python deploy/check_image.py kronrag:local
KRONRAG_TEST_KUBERNETES=kronrag:local uv run pytest tests/test_kubernetes.py   # antes: docker pull versity/versitygw:v1.12.0
KRONRAG_TEST_OBSERVABILITY=1 KRONRAG_TEST_S3=1 uv run pytest tests/test_observability.py tests/test_s3.py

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
