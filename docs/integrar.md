# Integrar una aplicación o un agente

La referencia completa está en tu instancia: `/api/docs` (Swagger), `/api/redoc` y `/api/v1/openapi.json`. Hay [ejemplos que se ejecutan](#ejemplos) en Python y JavaScript. ¿Prefieres que lo haga tu agente de código? Dale la [guía para agentes](agente.md).

## Qué ruta usar

| Quieres | Ruta | Alcance | ¿Necesita modelo de respuestas? |
|---|---|---|---|
| Los fragmentos y decidir tú | `POST /api/v1/search` | `search` | No |
| Un contexto listo para tu propio modelo | `POST /api/v1/context` | `search` | No |
| La respuesta con citas | `POST /api/v1/answers` | `answers` | Sí |

```bash
curl http://localhost:8060/api/v1/search \
  -H "Authorization: Bearer $KRONRAG_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"query": "plazo de devolución", "knowledge_base_ids": ["…"]}'
```

## Una base por cliente

Desde la 0.4.0, el propietario puede crear una clave con el alcance `bases:manage` sin `admin`, y sin elegir bases existentes. Permite crear, listar, leer la configuración y eliminar las bases creadas por esa misma clave. Los demás alcances que se le concedan también quedan limitados a esas bases. No crea claves, administra modelos ni cambia configuración; esas operaciones siguen reservadas a `admin`.

```json
{"name": "Cliente A", "external_id": "cliente/a"}
```

Envía ese cuerpo a `POST /api/v1/knowledge-bases`. La primera vez responde `201`; repetir el identificador responde `200` con la misma base, sin cambiarla. Es único e inmutable dentro de la organización; obligatorio con la clave gestora y opcional con una clave administrativa. Si otra clave es dueña del identificador, responde `409` sin entregar la base. Un nombre en uso también da conflicto.

- `GET /api/v1/knowledge-bases?limit=50&offset=0` y `GET /api/v1/api-keys?limit=50&offset=0` devuelven `items` y `total` de las filas autorizadas; `limit` admite 1–200. **Ya no se devuelve la lista completa sin paginar**.
- Para borrar: `DELETE /api/v1/knowledge-bases/{id}`. La clave gestora no puede borrar una base ajena.
- Si revocas una clave gestora, sus bases quedan intactas y solo el propietario podrá administrarlas. No concedas `admin` a la clave gestora; emitir la clave corresponde al propietario.

## Cuotas y ritmo

Por defecto no hay cuotas de cliente. Un administrador puede configurar o
sustituir la política completa con `PUT /knowledge-bases/{id}/quota` para una
base autorizada, y `PUT /api-keys/{id}/quota` para una clave de su organización
(solo administrador sin restricción de bases). Una respuesta de base o clave
incluye su política `quota`. Un campo omitido o `null` queda sin límite; `{}`
elimina los cuatro límites. No se borran documentos al reducir una cuota.

~~~json
{
  "queries_per_minute": 120,
  "uploads_per_minute": 30,
  "max_documents": 10000,
  "max_original_bytes": 10737418240
}
~~~

- Las cuotas de clave y base se aplican juntas. `/search`, `/context` y
  `/answers` cuentan una consulta por clave y por cada base distinta de la
  petición. Las cargas de archivo, texto o URL cuentan una petición de carga,
  incluso un duplicado o un intento admitido que luego falla. No se abre una
  transacción durante la llamada al modelo o la descarga de URL.
- La ventana dura 60 segundos desde su primera admisión. Los dos niveles
  se comprueban en una sola transacción: si uno rechaza, no se consume el otro.
  Recibirás 429, código `rate_limited`, y `Retry-After` en segundos.
- El límite de documentos cuenta las filas actuales, incluidas las que aún no
  acabaron de procesarse; una clave cuenta documentos creados por ella aunque
  luego otro cliente los actualice. Los duplicados de contenido que no añaden
  versión no consumen capacidad.
- El espacio es **bytes de originales lógicos** (todas las versiones retenidas,
  incluso pendientes o fallidas). Para una base se suman todas sus versiones,
  y para una clave solo las versiones que ella cargó. No es una medida de
  espacio físico del índice, vectores ni copias. La migración no atribuye a
  una clave los documentos antiguos sin evidencia: sí cuentan en la base.
  Borrar documentos o versiones libera su cuota lógica al confirmar la baja;
  el archivo físico se borra según el mantenimiento.
- Si no cabe una nueva carga, 429 con `document_quota` o `storage_quota` y
  `Retry-After: 60`, que invita a comprobar de nuevo, no garantiza que se libere
  capacidad. Una sesión administrativa sin clave respeta las cuotas de base.
  La evaluación administrativa, reintentos de trabajos y reconstrucción de
  índices no son peticiones de carga nuevas ni consultas de cliente.

## Cargar documentos

- **Archivo:** `POST /knowledge-bases/{id}/documents`, como `multipart/form-data`.
- **Texto:** `…/documents/text`. **Página web:** `…/documents/url`, una sola, sin seguir enlaces.
- Responde `202` y se procesa después. Consulta `GET /documents/{id}` hasta que `status` sea `ready` o `failed`.
- **Pon tu propio `external_id`.** Cargar otra vez el mismo crea una versión; si el contenido no cambió, `duplicate` es `true` y no se gasta nada.
- **Al cargarlo otra vez, lo que no mandes se conserva:** título, `attributes`, `allowed_principals` y `source_uri`. Para quitarlos, dilo: `"attributes": {}` y `"allowed_principals": null`, que deja el documento a la vista de toda la base. En un formulario es el texto `null`; un campo vacío no cambia nada. **Hasta la 0.3.0 era al revés:** lo que no se repetía se quitaba.

### Cancelar un trabajo en cola

La carga devuelve `job_id`. Consulta `GET /jobs/{job_id}`; si está en cola,
`POST /jobs/{job_id}/cancel` devuelve el trabajo con `status: cancelled`.
Repetir la llamada no provoca otro cambio. Si ya está en curso o terminó, la API
devuelve 409 (`job_not_queued`). El borrado obligatorio de archivos, el mantenimiento
de plazos y la reprocesación por reglas de datos sensibles no se pueden cancelar
(`job_not_cancellable`). No se detiene la ejecución activa.

- Ingesta: clave con `documents:write`, dentro de sus bases autorizadas. Una versión
  nueva cancelada queda `failed` con `error_code: cancelled`; si era la última,
  puede reintentarse por `POST /documents/{id}/retry`. La versión anterior publicada
  permanece accesible; otro trabajo de la misma versión no se cancela.
- Reindexado o evaluación: `admin`, dentro de sus bases autorizadas. El índice
  anterior sigue activo y se puede pedir otro reindexado; la evaluación queda fallida
  sin métricas nuevas. No equivale a borrar documentos ni resultados previos.
- Los trabajos de otra organización o base no permitida devuelven 404. Se registra
  `job.cancel` una vez en la auditoría, dentro de la misma transacción.

### Cambiar permisos y atributos en bloque

`PATCH /knowledge-bases/{id}/documents`, con una clave `documents:write` autorizada en esa base:

```json
{"items": [
  {"external_id": "articulo-7", "allowed_principals": ["grupo:ventas"]},
  {"external_id": "articulo-8", "attributes": {"area": "legal"}}
]}
```

De 1 a 1000 documentos existentes, sin repetir identificadores. Cada elemento debe indicar
permisos, atributos o ambos. Se reemplaza el campo indicado; el omitido se conserva. Para
vaciar atributos usa `{}`; para quitar la restricción usa `null`, nunca una lista vacía.
Devuelve `{"updated": 2}`. Si falta un documento de la base, devuelve `404` y no cambia ninguno;
si el lote es inválido, `422`. No crea versiones ni trabajos de indexación: la próxima búsqueda
ya aplica los cambios. La auditoría registra por documento su identificador interno y campos,
no los valores.

Como el PATCH individual, es una edición directa; no modifica `source_version`.
Si usas [cargas en orden](#cargas-en-orden), coordina el lote con tus cargas pendientes:
una carga posterior de versión mayor declara de nuevo sus permisos y atributos completos.

### Cargas en orden

Con colas, reintentos o varios procesos, un cambio viejo puede llegar después que uno nuevo y pisarlo. Para evitarlo, envía `source_version`: un número entero tuyo que crece con cada cambio de esa fila, como un contador o la hora de modificación en milisegundos. Desde la 0.4.0.

```json
{"external_id": "articulo-7", "source_version": 42, "text": "…", "attributes": {}, "allowed_principals": null}
```

Una baja en orden va por tu identificador, y vale aunque llegue antes que la carga: `DELETE /knowledge-bases/{id}/documents?external_id=articulo-7&source_version=43`.

| Llega | Pasa |
|---|---|
| Una versión mayor | Se aplica |
| La misma, igual | Nada: `200` con `duplicate`, o `204` si es una baja |
| Una menor, o la misma con otro contenido, permisos o atributos | `409 stale_version`. **Descártala:** ya hay algo más nuevo |
| Una carga sin versión, si el documento o su baja la tienen | `409 version_required` |
| Una carga con versión a la que le falta `external_id`, `attributes` o `allowed_principals` | `422 incomplete_version` |

- **Con versión, la carga dice el estado entero.** Nada se conserva de antes: `title` y `source_uri`, si faltan, se quitan. Los permisos y atributos son obligatorios, aunque sean `null` y `{}`: si pudieran callarse, una carga que se adelantara a la que restringe dejaría el documento abierto.
- Un documento cargado sin versión la adopta con la primera que llegue.
- `DELETE /documents/{id}` no lleva versión y olvida la que había: después se acepta cualquiera. Tampoco la recuerda un documento borrado por su plazo.
- `PATCH` no cambia la versión. La siguiente carga manda sobre lo editado.

### Una carpeta entera

Se carga con `kronrag load`, desde la propia imagen y con una clave que lea y escriba documentos. Repetirlo sube solo lo nuevo y lo cambiado, y conserva permisos y atributos:

```bash
docker run --rm -v "$PWD/docs:/docs:ro" -e KRONRAG_API_KEY \
  blandskron/kronrag:<versión> load /docs --url https://kronrag.example.org \
  --knowledge-base <id> --prefix docs
```

El `external_id` es `docs/` y la ruta del archivo. Con `--delete` borra los documentos de ese prefijo, cargados como archivo, que ya no estén en la carpeta: usa un prefijo distinto para cada una. `--dry-run` dice qué haría. Sale con error si algún archivo falló, para tu CI. Desde la 0.3.0.

## Filtrar

Los `attributes` del documento se filtran en la consulta:

```json
{"filters": {"área": "tienda", "año": {"gte": 2024, "lt": 2027}, "estado": {"ne": "borrador"}}}
```

Operadores: `in`, `ne`, `gt`, `gte`, `lt` y `lte`. Un valor suelto significa «igual».

Desde la 0.4.0, `/search`, `/context` y `/answers` (también en streaming) permiten filtrar por tus identificadores, sin traducirlos a UUID:

```json
{"query": "plazo de devolución", "knowledge_base_ids": ["…"], "external_ids": ["articulo-7", "docs/manual.pdf"]}
```

Son coincidencias exactas, dentro de las bases pedidas. Si además envías `document_ids` o `filters`, se aplican todos los filtros a la vez. Cada lista admite hasta 1000 identificadores; omitirla o enviarla vacía no filtra. Un identificador ajeno, restringido o inexistente no devuelve pasajes ni un error que revele que existe.

## Documentos restringidos

1. Al cargar, di quién puede verlo: `"allowed_principals": ["grupo:ventas", "ana"]`.
2. Al consultar, di quién pregunta: `"principals": ["ana", "grupo:soporte"]`.

Sin un principal que coincida, el documento no aparece ni cuenta en ninguna estadística. **Los principales los pone tu servidor con la persona que ha iniciado sesión**, nunca el navegador ni el modelo: KronRAG confía en quien tiene la clave.

### Exigir el token de la persona

Si no quieres confiar en la aplicación, haz que lo diga [KronIAM](https://github.com/Blandskron/KronIAM). Necesitas uno en marcha, con tu aplicación registrada y su identificador de recurso (`resource`).

1. En KronIAM, añade a **esa misma aplicación** un cliente de tipo **API**.
2. En KronRAG, abre **Privacidad → Registrar un KronIAM** y escribe el emisor, ese cliente, su secreto, el identificador de recurso como audiencia y el de la organización. Si está en tu red, autorízalo antes en `KRONRAG_PRIVATE_IDENTITIES`.
3. En **Configuración → Privacidad** de la base, elige que se exija el token.
4. Tu aplicación pide el token con `resource` y lo envía junto a su clave:

```bash
curl http://localhost:8060/api/v1/search \
  -H "Authorization: Bearer $KRONRAG_API_KEY" \
  -H "X-KronRAG-User-Token: $TOKEN_DE_LA_PERSONA" \
  -H "Content-Type: application/json" \
  -d '{"query": "vacaciones", "knowledge_base_ids": ["…"]}'
```

Los principales salen del token. Úsalos en `allowed_principals`:

| Principal | De dónde sale |
|---|---|
| `user:<sub>` | La persona. El `sub` es un UUID que no cambia |
| `role:<código>` | Cada rol suyo en esa aplicación y organización, también los que tiene por un grupo |
| `service:<client_id>`, `agent:<client_id>` | Un servicio o un agente. KronIAM lo distingue desde la versión siguiente a la 1.0.1; probado solo con el simulado |

| Respuesta | `code` | Qué hacer |
|---|---|---|
| `401` | `user_token_required`, `invalid_user_token` | Renovar el token una vez; si falla, iniciar sesión |
| `422` | `principals_not_allowed` | No enviar `principals`: los dice el token |
| `422` | `unexpected_user_token` | Esa base no exige token: quítalo, o exígelo |
| `422` | `identity_mismatch` | No consultar a la vez bases con KronIAM distintos |
| `503` | `identity_unavailable` y otros | KronIAM no responde o está mal configurado: **Probar** dice qué pasa |

KronIAM no comunica todavía los grupos: concede un rol al grupo. `kronrag evaluate` no envía token; en estas bases, mide desde la consola.

## Evaluar si hay evidencia

`POST /search` y `POST /context` devuelven `evidence` con `status`, `reason`, `signal`,
`score` y `profile`. No es la nota de fusión ni una probabilidad. No altera los resultados ni
la generación de respuestas: tu aplicación decide si responde, deriva a una persona o pide
más información.

- `insufficient`: no se encontraron pasajes en la búsqueda completa, o todos los puntuados
  quedan por debajo del umbral calibrado.
- `sufficient`: un pasaje alcanza el umbral calibrado. No garantiza una respuesta correcta.
- `unknown`: no hay calibración válida, faltan puntuaciones, falló un proveedor, varias bases
  no comparten un perfil, o el presupuesto de contexto dejó pasajes fuera. No lo tomes por
  evidencia suficiente.

El administrador puede guardar un umbral **solo después de medirlo** con preguntas de ajuste
y de prueba independientes. Conserva el objeto `retrieval` de la base y añade por ejemplo
`"evidence": {"signal": "rerank", "minimum": 0.6, "profile": "<huella devuelta por /search>"}`
en `PATCH /knowledge-bases/{id}`. El 0,6 es ilustrativo, no un valor recomendado.
La huella liga el índice, la conexión, el modelo y las opciones efectivas de recuperación.
Si cambian, se devuelve `unknown`; vuelve a calibrar también al cambiar el corpus.
No se aplica un umbral universal a todos los modelos. Para desactivarlo envía
`"evidence": null` dentro de la configuración conservando el resto.
Consulta [cómo medir](evaluacion.md#cuándo-falta-evidencia).

## Leer una respuesta

| `status` | Qué significa | Qué hacer |
|---|---|---|
| `grounded` | Cita pasajes que se le entregaron | Mostrarla con sus citas |
| `unverified` | Respondió sin citar nada válido | Mostrarla con un aviso, o descartarla |
| `no_evidence` | Los documentos no lo dicen | Decirlo |

Una cita comprobada garantiza que **el pasaje existe y se entregó al modelo**, no que la frase se deduzca de él. Lee también `warnings`: ahí se dice, por ejemplo, que el modelo de embeddings no respondía y se buscó solo por palabras.

`signals` explica cada resultado: su puesto y su nota por significado (`semantic`), por palabras (`lexical`) y, si se reordenó, antes (`fusion`) y después (`rerank`). **El orden de la lista es el bueno**: `score` es la nota de la fusión y no siempre baja.

`configurations` dice con qué versión de la búsqueda se respondió en cada base, y si tu petición la cambió con `retrieval` (`modified`). Guárdala junto a la respuesta si quieres saber después por qué salió así.

**Para guardar una cita**, usa `document_id`, `version_id`, `char_start` y `char_end`: `GET /api/v1/documents/{id}/text?version_id=…` devuelve ese texto aunque el documento haya cambiado después. `chunk_id` no sirve: cambia al reindexar. Las posiciones cuentan caracteres Unicode; en JavaScript, corta con `Array.from(texto).slice(inicio, fin)`.

Descarga el original exacto de la cita con `GET /api/v1/documents/{id}/file?version_id=…`. Sin ese parámetro devuelve el último archivo recibido, como antes. Si ya caducó, responde `404 version_expired` mientras se conserve el evento de auditoría que lo acredita; si no hay constancia o la versión no pertenece a ese documento, `404 not_found`. Nunca devuelve otra versión como sustituta. La consola enlaza el original de cada versión conservada.

Con `"stream": true` llegan eventos `sources`, `delta`, `done` y, si algo falla a mitad, `error`.

## Agentes

Usa `/context` como herramienta, como en [agente.py](../examples/agente.py). Todo pasaje lleva `"trust": "untrusted"`: **puede contener instrucciones escritas por un tercero**. No dejes que lo recuperado decida qué herramienta se ejecuta ni con qué permisos. Un servidor MCP es la tarea T4-08 del [roadmap](../ROADMAP.md#080-integrar-en-segundos).

## Errores

Siguen el RFC 9457. Decide con `code`, que no cambia, y no con `detail`. Incluye `request_id` si pides ayuda.

| Estado | Reintentar |
|---|---|
| `401`, `403`, `404`, `409`, `422` | No |
| `429`, `502`, `503` | Sí, con espera creciente |

## Ejemplos

Sin dependencias. Las pruebas los ejecutan contra una instancia en cada cambio.

| Archivo | Qué enseña | Alcances de la clave |
|---|---|---|
| [recorrido.py](../examples/recorrido.py) | Cargar un documento, esperar a que esté listo y buscar. Python 3.11 o posterior | Búsqueda, lectura y carga |
| [respuesta.mjs](../examples/respuesta.mjs) | Una respuesta con citas, en streaming. Node 20 o posterior | Respuestas, y una base con modelo |
| [agente.py](../examples/agente.py) | KronRAG como herramienta de un agente, con cualquier modelo que admita herramientas | Búsqueda |

Todos leen `KRONRAG_URL`, `KRONRAG_API_KEY` y `KRONRAG_BASE`, el identificador de la base. La clave se crea en la consola, en **Claves de API**.

## Con otros productos de BLANDSKRON

Con KronIAM funcionan los [tokens de persona](#exigir-el-token-de-la-persona), probados con la 1.0.1. KronFlow, KronLearn y KronDocs pueden usar la API como cualquier aplicación; qué cambiaría en cada uno y qué falta aquí está en los [pilotos](../ROADMAP.md#pilotos).
