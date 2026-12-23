# Registro de cambios

Sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y [versionado semántico](https://semver.org/lang/es/). Hasta la 1.0, una versión menor puede traer cambios incompatibles, que se anotan aquí.

## 0.1.0

Primera versión, con imagen en [Docker Hub](https://hub.docker.com/r/blandskron/kronrag).

### Añadido

- Bases de conocimiento con documentos en PDF, Word, Excel, PowerPoint, texto, Markdown, HTML, CSV, JSON y XML, o desde una página web.
- Procesamiento en segundo plano, con reintentos, versiones, detección de duplicados y reindexación sin parar de responder.
- Fragmentación por estructura, recursiva y fija, con posición exacta, página y sección.
- Búsqueda semántica, léxica (BM25) e híbrida, con filtros y permisos por documento.
- Contexto para tu propio modelo y respuestas con citas comprobadas, también en streaming.
- Modelos compatibles con la API de OpenAI. Funciona sin ninguno.
- Consola, claves de API con alcances, auditoría, métricas de Prometheus y `kronrag evaluate`.
- Evaluación en la plataforma: conjuntos de preguntas con versión, ejecuciones y comparación pregunta a pregunta, por API y en la consola.
- La configuración de búsqueda tiene versiones: se publica desde la consola o la API, se vuelve atrás sin reindexar, y cada consulta dice cuál usó.
- `kronrag evaluate` compara con un informe anterior y falla si la recuperación empeora.
- Imagen sin privilegios y Compose con PostgreSQL y pgvector.
