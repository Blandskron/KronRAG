# KronRAG by BLANDSKRON

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="kronrag/console/brand/kronrag-on-dark.webp">
  <img src="kronrag/console/brand/kronrag-on-light.webp" alt="KronRAG" width="300">
</picture>

**KronRAG es un producto de BLANDSKRON.**

[Imagen en Docker Hub](https://hub.docker.com/r/blandskron/kronrag) · [Registro de cambios](CHANGELOG.md) · [Roadmap](ROADMAP.md)

Plataforma open source y autohospedable de conocimiento y recuperación para aplicaciones y agentes. Carga tus documentos, y tus programas los consultan por API con citas que se pueden comprobar.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/probar-oscuro.webp">
  <img src="docs/images/probar.webp" alt="Consola de KronRAG: una consulta y los fragmentos que encuentra, con su sección y su posición">
</picture>

> **Es una 0.x: puede cambiar entre versiones.** Su calidad está [medida con modelos reales](docs/evaluacion.md#medido-con-modelos-reales), en pruebas pequeñas, y nadie ajeno al proyecto ha revisado su seguridad. Lee los [límites](docs/seguridad.md#límites-conocidos).

## Empezar

Con [Docker](https://docs.docker.com/get-started/get-docker/) en marcha:

```bash
git clone https://github.com/Blandskron/KronRAG.git
cd KronRAG
cp .env.example .env    # y pon una contraseña en KRONRAG_DB_PASSWORD
docker compose up -d --wait
docker compose logs kronrag
```

Usa la imagen [blandskron/kronrag](https://hub.docker.com/r/blandskron/kronrag), para `amd64` y `arm64`. Con `--build` se construye desde el código.

1. Abre el enlace que aparece y crea tu cuenta.
2. Crea una base y carga un documento. **No hace falta ningún modelo**: sin él, busca por palabras.
3. Pruébala en **Probar** y crea una clave en **Claves de API**.

```bash
curl http://localhost:8060/api/v1/search \
  -H "Authorization: Bearer $KRONRAG_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"query": "¿Cuál es el plazo de devolución?", "knowledge_base_ids": ["…"]}'
```

Para buscar por significado, pulsa **Usar el modelo incluido** en **Modelos**, o [conecta](docs/operacion.md#conectar-modelos) uno de OpenAI, Azure OpenAI, Ollama, vLLM o cualquiera compatible.

## Qué hace

| | |
|---|---|
| **Documentos** | PDF, Word, Excel, PowerPoint, texto, Markdown, HTML, CSV, JSON, XML y páginas web. Con versiones y sin duplicados |
| **Fragmentos** | Por estructura, recursivos o fijos. Cada uno sabe su página, su sección y su posición exacta |
| **Búsqueda** | Semántica, por palabras (BM25) o híbrida, con filtros. Con un modelo de embeddings incluido, y otro opcional que reordena |
| **Permisos** | Por organización, base y documento, dentro de la consulta. Quién pregunta lo puede decir [KronIAM](docs/integrar.md#exigir-el-token-de-la-persona) |
| **Privacidad** | Correos, RUT, tarjetas e IBAN [ocultos antes de indexar](docs/seguridad.md#datos-sensibles), con sus fallos publicados, y [plazos](docs/seguridad.md#cuánto-se-guarda) que borran lo vencido |
| **Respuestas** | Con citas comprobadas y en streaming. Dice cuándo los documentos no lo saben |
| **Tu propio modelo** | `/context` te da el texto listo y tú generas la respuesta |
| **Medir** | Si recupera bien (Recall, Precision, MRR y nDCG) y si responde bien (fidelidad, citas y cobertura), con tus preguntas |

Lo que **todavía no** hace, como OCR, reranking, conectores, roles, MCP u otros motores vectoriales, está en el [roadmap](ROADMAP.md), por paquetes.

## Documentación

| Quieres | Lee |
|---|---|
| Usarlo desde tu aplicación o agente | [Integrar](docs/integrar.md), con [ejemplos que se ejecutan](docs/integrar.md#ejemplos) |
| Instalarlo, configurarlo y hacer copias | [Operar](docs/operacion.md) |
| Saber si recupera y responde bien | [Medir](docs/evaluacion.md) |
| Entenderlo por dentro | [Arquitectura](docs/arquitectura.md), [decisiones](docs/decisiones.md) e [investigación](docs/investigacion.md) |
| Saber qué protege y qué no | [Seguridad](docs/seguridad.md) |
| Cambiarlo | [CONTRIBUTING](CONTRIBUTING.md) y [AGENTS](AGENTS.md) |

La referencia de la API está en tu instancia, en `/api/docs` y `/api/redoc`.

## Licencia y marca

[Apache-2.0](LICENSE). Los nombres y logotipos de BLANDSKRON y KronRAG quedan fuera de ella: lee [NOTICE](NOTICE).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="kronrag/console/brand/blandskron-on-dark.webp">
  <img src="kronrag/console/brand/blandskron-on-light.webp" alt="BLANDSKRON" width="160">
</picture>
