# Cómo se cambia KronRAG

Sigue el estándar Git Flow de Blandskron, BLK-ENG-001 v1.0. Las pruebas y las reglas del código están en [AGENTS.md](AGENTS.md).

**Un fallo de seguridad no va en una incidencia ni en un pull request:** usa el [formulario privado](SECURITY.md).

> `main` y `develop` aún no están protegidas: es la decisión [P-03](docs/decisiones.md#pendientes-del-propietario). Tampoco se aceptan contribuciones externas hasta confirmar la licencia (P-01).

```mermaid
flowchart LR
  T["rama de tarea"] -->|"PR, squash"| D[develop]
  D -->|"PR, merge"| M[main]
  H["hotfix/…"] -->|"PR urgente"| M
  M -->|"PR, merge"| D
```

- **Rama:** `tipo/id-descripcion`, en minúsculas ASCII y con guiones, como `feature/t2-05-reranking`. El `id` es el de la tarea del [roadmap](ROADMAP.md).
- **Título del PR y commits:** [Conventional Commits](https://www.conventionalcommits.org/es/v1.0.0/), como `fix(api): rechazar un filtro vacío`. Lo incompatible lleva `!`.
- **Tamaño:** que se integre en el día. A los 2 días, divídelo.
- **Con sus pruebas** y su línea en [CHANGELOG.md](CHANGELOG.md) si se nota.
- **Publicar:** sube la versión con `uv version 0.2.0`, ponla en `compose.yaml`, en `deploy/kubernetes/kustomization.yaml` y en [CHANGELOG.md](CHANGELOG.md); en `ci.yml`, `KRONRAG_TEST_PREVIOUS` es la última publicada. Después, llévala a `main`. La CI hace el resto ([ADR-20](docs/decisiones.md#adr-20)).
- **Deshacer:** `git revert` en una rama nueva. Nunca `push --force` en `main` o `develop`.

**Perfil A, individual:** hay un solo mantenedor, así que nadie independiente puede aprobar y no se finge esa revisión.

**Agentes:** trabajan en su rama y abren el PR. No cambian protecciones, no aprueban y no publican sin autorización.
