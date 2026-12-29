# Registro de cambios

Sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y [versionado semántico](https://semver.org/lang/es/). Hasta la 1.0, una versión menor puede traer cambios incompatibles, que se anotan aquí.

## Sin publicar

**Incompatible:** volver a cargar un documento ya no quita lo que no envías. Si contabas con ello para vaciar los atributos o abrir un documento, ahora hay que decirlo: `"attributes": {}` y `"allowed_principals": null`.

**Al actualizar:** las migraciones 0007–0011 añaden columnas, tablas vacías y restricciones. Conservan los documentos y las bases existentes. No hace falta reindexar.

**Incompatible:** las listas de bases y claves se paginan (50 por defecto, 200 máximo). Recorre `offset` hasta `total`.

### Añadido

- **T5-07:** [Medición reproducible de escala](docs/operacion.md#medición-de-carga-en-ci-t5-07) con 20 000, 100 000 y un millón de fragmentos, 1000 bases y 1/10/50 clientes. Recall HNSW frente a exacta: 1,00/0,99/0,86. R10 no cumple: híbrida principal p95 3478,84 ms a 100 000 y diez clientes; siete respuestas HTTP 500 a un millón y 50 clientes. T5-10 continúa pendiente.

- **T6-10:** `kronrag apply` configura conexiones, bases, búsqueda, cuotas y claves de aplicación por manifiesto JSON, muestra un plan y no borra lo omitido. Secretos separados e identificador externo único de clave (migración 0011). El kit inicial usa el mismo motor. [Guía](docs/agente.md#configuración-declarativa-varios-recursos); [pruebas](tests/test_apply.py).

- **T4-09:** cuotas opcionales por clave y base, ritmo compartido de consultas y cargas, capacidad de documentos y originales, `429` con `Retry-After`. [Contrato](docs/integrar.md#cuotas-y-ritmo); [pruebas con dos procesos](tests/test_quotas.py). La migración 0010 no atribuye documentos antiguos a claves.

- **T5-11:** cola justa entre bases, turnos con PostgreSQL, métrica de espera sin etiquetas de cliente y cancelación transaccional de trabajos antes de ejecutarse. [Contrato](docs/integrar.md#cancelar-un-trabajo-en-cola); [pruebas](tests/test_jobs.py). La migración 0009 añade los turnos y el estado `cancelled`.

- **T3-14 (medición, no cierre):** [comparación real de OCR](docs/evaluacion.md#comparación-de-ocr-29-12-2026) en 40 páginas sintéticas. Tesseract tiene CER 0 % sin estructura de tablas; Docling conserva la forma de las 12 tablas con CER global 14,32 % (motor OCR no verificado en esa medición). [Segunda comparación](docs/evaluacion.md#segunda-comparación-de-ocr-y-estructura-29-12-2026): el preset EasyOCR de Docling baja a 4,92 % de CER global, pero conserva 15/16 formas; ningún candidato cumple R8. R8 sigue pendiente.

- **T6-24 (medición, no cierre):** [calibración con reordenador real](docs/evaluacion.md#calibración-con-reordenador-real-29-12-2026), 300 consultas y curvas reproducibles. El Recall@10 de prueba llega a 1,0 en los tres conjuntos, pero ninguno supera R7; continúa `unknown` sin calibración.

- **T8-05:** [compatibilidad probada](docs/evaluacion.md#compatibilidad-de-servidores-29-12-2026) con Ollama, Text Embeddings Inference y llama.cpp; guion reproducible y CI específica. No implica calidad de respuesta ni cumplimiento de R7.

- **T6-15:** estado de evidencia explícito y calibrado en búsqueda y contexto. [Medición real](docs/evaluacion.md#primera-calibración-29-12-2026): el modelo incluido no cumple R7; no se habilita calibración de fábrica. T6-24 conserva el requisito de abstención obligatorio.

- **T2-13:** recuperación de pasajes literales con métricas Recall@k y nDCG@k desde consola, API y CLI; las medidas históricas por documento se conservan. [Guía](docs/evaluacion.md#2-mide-y-compara).

- **T6-18:** tres conjuntos de aceptación en español (300 preguntas, 60 documentos, 20 % sin respuesta); CI mide por API el modelo real en ambas arquitecturas. [Línea de partida](docs/evaluacion.md#línea-de-partida-29-12-2026). P-04 confirmado: se mantienen los requisitos de la 1.0.0.

- **T3-13:** descarga del original de una cita con `version_id`, desde la API y la consola; distingue caducidad acreditada sin revelar versiones ajenas. [Prueba](tests/test_retention.py).

- **T1-22:** cambios atómicos de permisos y atributos de hasta 1000 documentos por identificador externo, sin reindexar. [Contrato](docs/integrar.md#cambiar-permisos-y-atributos-en-bloque); [pruebas](tests/test_document_batch.py).

- **Cargas en orden.** Con `source_version`, un número tuyo, una carga vieja que llega tarde ya no pisa a la nueva: da `409 stale_version`. `DELETE /knowledge-bases/{id}/documents?external_id=…&source_version=…` borra en orden, aunque llegue antes que la carga. [Cómo usarlo](docs/integrar.md#cargas-en-orden).

- **T6-16:** una clave `bases:manage` sin `admin` crea y borra sus propias bases. Alta idempotente por `external_id`, paginación de bases y claves, y recuentos por página sin consultas por base. [Cómo usarlo](docs/integrar.md#una-base-por-cliente); [pruebas](tests/test_bases.py).
- **T6-17:** `external_ids` permite seleccionar documentos por el identificador de tu aplicación en `/search`, `/context` y `/answers`, sin cambiar los permisos. [Cómo filtrar](docs/integrar.md#filtrar); [pruebas](tests/test_search.py).

### Seguridad

- **Volver a cargar un documento restringido sin repetir `allowed_principals` lo dejaba a la vista de toda la base.** Ahora conserva sus permisos, sus atributos y su `source_uri`, al cargar un archivo, un texto o una URL, también desde la consola. Afecta a todas las versiones anteriores: si tu aplicación recarga documentos restringidos, revisa que sigan estándolo.

### Cambiado

- Cargar sin `external_id` un contenido que ya está en un documento restringido devuelve ese documento, sin tocarlo, si la petición no habla de permisos. Antes daba `409 duplicate_with_other_access`, que queda para cuando pide otros.
- Cargar el mismo contenido con otro título crea una versión y responde `202`, no `200`.
- **Consola:** cada estado tiene su propio color de fondo. En oscuro, antes no se distinguía. La copia de KronDesignSystem es la 0.2.1.

### Corregido

- Si una versión sin título terminaba de procesarse después de llegar otra con título, la nueva se quedaba con el título de la vieja.
- Al cargar el mismo contenido con otro título, se seguía encontrando por el anterior. Además, ese título no pasaba por las reglas de datos sensibles de la base.
- Borrar un documento justo cuando empezaba a procesarse hacía fallar su trabajo, que se repetía sin necesidad.
- Los ejemplos con `curl` de la [guía para agentes](docs/agente.md) fallaban con `400` en Git Bash para Windows, por las tildes. Ahora valen igual en Windows, Linux y macOS.
- **Consola:** el texto de «Crear base» casi desaparecía al pasar el cursor.
- **Consola, en oscuro:** el menú y las pestañas no señalaban en qué pantalla estás, y los enlaces se leían peor que el resto del texto.

## 0.3.0

**Al actualizar desde la 0.2.0:** no hay migraciones ni hace falta reindexar. Si usas el kit, [repite `init`](docs/operacion.md#actualizar).

### Añadido

- **`kronrag init`**: la imagen da la carpeta que se copia a un proyecto, con los guiones y la guía de su misma versión. Ya no hay que descargar archivos sueltos.
- **`kronrag load`** deja una base con lo que hay en una carpeta, por la API: sube lo nuevo y lo cambiado, conserva permisos y atributos, y falla si algo falló. Con `--delete`, borra lo que ya no está. En el [kit](deploy/local), `kronrag.sh cargar docs`.

### Corregido

- Los trabajos que vencen a la misma hora se procesan por orden de llegada, y no en cualquiera.

## 0.2.0

**Al actualizar desde la 0.1.0:** haz una copia; las migraciones se aplican al arrancar y no se deshacen. Descarga también el `compose.yaml` nuevo. Reindexa las bases con códigos (RUT, contratos, SKU) para encontrarlos sin separadores. Nada más cambia hasta que lo configures: ni modelo incluido, ni reordenado, ni plazos.

### Añadido

- **Agentes:** [guía](docs/agente.md), [llms.txt](llms.txt) y un [kit](deploy/local) que arranca KronRAG y crea la base y su clave. Red `apps` en `compose.yaml` para tus aplicaciones en Docker.
- **Modelos:** uno de embeddings incluido, `multilingual-e5-small` (140 MB más de descarga), y reordenado opcional con `/rerank`.
- **Búsqueda:** los códigos (RUT, contratos, SKU, facturas) se encuentran sin puntos ni guiones, tras **reindexar**. Cada pasaje de `/context` y `/answers` lleva su `score`.
- **Calidad:** métricas de respuesta con un modelo juez, `facts` y `answerable` en las preguntas, y [resultados con modelos reales](docs/evaluacion.md#medido-con-modelos-reales).
- **Identidad y privacidad:** token de la persona comprobado con KronIAM, `KRONRAG_PRIVATE_IDENTITIES`, [datos sensibles](docs/seguridad.md#datos-sensibles) y plazos de borrado.
- **Operación:** originales en S3 y `kronrag move-files`, trazas de OpenTelemetry, alertas y panel en [deploy/observability](deploy/observability), [Kubernetes](deploy/kubernetes), y ensayo de copia y [recuperación](docs/operacion.md#copia-de-seguridad). Métricas `kronrag_retrieval_seconds{stage="total"}` y `kronrag_retrieval_results`.
- Los logotipos de KronRAG y de BLANDSKRON.

### Corregido

- **Al pasar de 10.000 fragmentos con un modelo de embeddings, dos workers construían a la vez el índice aproximado** y PostgreSQL los daba por interbloqueados. No se perdían documentos, pero la carga se arrastraba, los registros se llenaban de errores y la búsqueda seguía siendo exacta, más lenta. Afecta a la 0.1.0. Al actualizar, el índice se construye con la siguiente carga o al reindexar.
- Dos fragmentos con la misma puntuación por palabras podían salir en distinto orden de una consulta a otra. Ahora la misma consulta da siempre lo mismo.
- El primer fallo de un trabajo o de un modelo no se veía crecer en Prometheus: sus contadores nacían ya en 1. Ahora empiezan en cero.
- En Windows, cargar varios documentos a la vez podía rechazar alguno por una ruta que era correcta.

### Seguridad

- Un error de la base de datos ya no escribe en los registros valores de la sentencia, que podían ser texto de documentos o consultas.

## 0.1.0

Primera versión, con imagen en [Docker Hub](https://hub.docker.com/r/blandskron/kronrag): carga de documentos con versiones, búsqueda semántica, léxica e híbrida con permisos, respuestas con citas comprobadas, evaluación, consola y API con claves por alcance.
