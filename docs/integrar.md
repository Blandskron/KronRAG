# Integrar una aplicación o un agente

La referencia completa está en tu instancia: `/api/docs` (Swagger), `/api/redoc` y `/api/v1/openapi.json`. Hay [ejemplos que se ejecutan](../examples/README.md) en Python y JavaScript.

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

## Cargar documentos

- **Archivo:** `POST /knowledge-bases/{id}/documents`, como `multipart/form-data`.
- **Texto:** `…/documents/text`. **Página web:** `…/documents/url`, una sola, sin seguir enlaces.
- Responde `202` y se procesa después. Consulta `GET /documents/{id}` hasta que `status` sea `ready` o `failed`.
- **Pon tu propio `external_id`.** Cargar otra vez el mismo crea una versión; si el contenido no cambió, `duplicate` es `true` y no se gasta nada.

## Filtrar

Los `attributes` del documento se filtran en la consulta:

```json
{"filters": {"área": "tienda", "año": {"gte": 2024, "lt": 2027}, "estado": {"ne": "borrador"}}}
```

Operadores: `in`, `ne`, `gt`, `gte`, `lt` y `lte`. Un valor suelto significa «igual».

## Documentos restringidos

1. Al cargar, di quién puede verlo: `"allowed_principals": ["grupo:ventas", "ana"]`.
2. Al consultar, di quién pregunta: `"principals": ["ana", "grupo:soporte"]`.

Sin un principal que coincida, el documento no aparece ni cuenta en ninguna estadística. **Los principales los pone tu servidor con la persona que ha iniciado sesión**, nunca el navegador ni el modelo: KronRAG confía en quien tiene la clave.

## Leer una respuesta

| `status` | Qué significa | Qué hacer |
|---|---|---|
| `grounded` | Cita pasajes que se le entregaron | Mostrarla con sus citas |
| `unverified` | Respondió sin citar nada válido | Mostrarla con un aviso, o descartarla |
| `no_evidence` | Los documentos no lo dicen | Decirlo |

Una cita comprobada garantiza que **el pasaje existe y se entregó al modelo**, no que la frase se deduzca de él. Lee también `warnings`: ahí se dice, por ejemplo, que el modelo de embeddings no respondía y se buscó solo por palabras.

`configurations` dice con qué versión de la búsqueda se respondió en cada base, y si tu petición la cambió con `retrieval` (`modified`). Guárdala junto a la respuesta si quieres saber después por qué salió así.

**Para guardar una cita**, usa `document_id`, `version_id`, `char_start` y `char_end`: `GET /api/v1/documents/{id}/text?version_id=…` devuelve ese texto aunque el documento haya cambiado después. `chunk_id` no sirve: cambia al reindexar. Las posiciones cuentan caracteres Unicode; en JavaScript, corta con `Array.from(texto).slice(inicio, fin)`.

Con `"stream": true` llegan eventos `sources`, `delta`, `done` y, si algo falla a mitad, `error`.

## Agentes

Usa `/context` como herramienta, como en [agente.py](../examples/agente.py). Todo pasaje lleva `"trust": "untrusted"`: **puede contener instrucciones escritas por un tercero**. No dejes que lo recuperado decida qué herramienta se ejecuta ni con qué permisos. Un servidor MCP está previsto en la 0.4.

## Errores

Siguen el RFC 9457. Decide con `code`, que no cambia, y no con `detail`. Incluye `request_id` si pides ayuda.

| Estado | Reintentar |
|---|---|
| `401`, `403`, `404`, `409`, `422` | No |
| `429`, `502`, `503` | Sí, con espera creciente |

## Con el ecosistema Kron

| Producto | Cómo | Estado |
|---|---|---|
| Cualquiera | Con la API, como cualquier aplicación | Disponible |
| KronLLM | Como conexión compatible con OpenAI | Sin probar: aún no tiene versión |
| KronIAM | Entrar en la consola y tokens de persona | Previsto en la 0.4 |
| KronFlow, KronDocs, KronLearn y Agnara | Pilotos | Previsto en E6 del [roadmap](../ROADMAP.md) |
