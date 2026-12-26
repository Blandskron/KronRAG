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

### Que lo haga tu agente

Con [Docker](https://docs.docker.com/get-started/get-docker/) en marcha, abre **tu proyecto** en tu agente de código y pégale esto:

```text
Añade a este proyecto búsqueda en documentos con KronRAG. Lee entera esta guía y síguela:
https://raw.githubusercontent.com/Blandskron/KronRAG/main/docs/agente.md
Mi correo de administrador es: tu@correo.org
Los documentos están en: (una carpeta, una tabla, unas páginas…)
Déjalo funcionando en mi equipo y dime qué has cambiado.
```

Arranca KronRAG, crea la base y la clave, carga los documentos y conecta tu aplicación. No hace falta clonar nada. [Qué hace exactamente](docs/agente.md).

### A mano

```bash
git clone https://github.com/Blandskron/KronRAG.git
cd KronRAG
cp .env.example .env    # y pon una contraseña en KRONRAG_DB_PASSWORD
docker compose up -d --wait
docker compose logs kronrag
```

1. Abre el enlace que aparece y crea tu cuenta.
2. En **Modelos**, pulsa **Usar el modelo incluido** para buscar por significado. Sin ningún modelo, busca por palabras.
3. Crea una base, carga un documento y pruébala en **Probar**.
4. Crea una clave en **Claves de API** y [conecta tu aplicación](docs/integrar.md).

Usa la imagen [blandskron/kronrag](https://hub.docker.com/r/blandskron/kronrag), para `amd64` y `arm64`.

> **La imagen publicada es la 0.1.0** y va por detrás de este código: no trae el modelo incluido, el reordenado, los datos sensibles, los plazos, los tokens de KronIAM, S3 ni las trazas. Hasta la 0.2.0, añade `--build` para tenerlos. [Qué cambia](CHANGELOG.md#sin-publicar).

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

Lo que **todavía no** hace, como OCR, conectores, roles, MCP u otros motores vectoriales, está en el [roadmap](ROADMAP.md).

## Documentación

| Quieres | Lee |
|---|---|
| Que un agente lo añada a tu proyecto | [Guía para agentes](docs/agente.md). Los agentes empiezan por [llms.txt](llms.txt) |
| Usarlo desde tu aplicación | [Integrar](docs/integrar.md), con [ejemplos que se ejecutan](docs/integrar.md#ejemplos) |
| Instalarlo, configurarlo y hacer copias | [Operar](docs/operacion.md) |
| Saber si recupera y responde bien | [Medir](docs/evaluacion.md) |
| Entenderlo por dentro | [Arquitectura](docs/arquitectura.md) y [decisiones](docs/decisiones.md) |
| Saber qué protege y qué no | [Seguridad](docs/seguridad.md) |
| Cambiarlo | [CONTRIBUTING](CONTRIBUTING.md) y [AGENTS](AGENTS.md) |

La referencia de la API está en tu instancia, en `/api/docs` y `/api/redoc`.

## Licencia y marca

[Apache-2.0](LICENSE). Los nombres y logotipos de BLANDSKRON y KronRAG quedan fuera de ella: lee [NOTICE](NOTICE).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="kronrag/console/brand/blandskron-on-dark.webp">
  <img src="kronrag/console/brand/blandskron-on-light.webp" alt="BLANDSKRON" width="160">
</picture>
