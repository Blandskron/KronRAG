# Medir la recuperación y las respuestas

Antes de cambiar el chunking, el modelo o el modo, mide. Bastan entre 30 y 50 preguntas reales.

## 1. Escribe las preguntas

Un archivo JSON por líneas, con los `external_id` de los documentos que contienen la respuesta:

```json
{"query": "¿Cuántos días tengo para devolver algo?", "relevant": ["politica-devoluciones"]}
{"query": "garantía de la lavadora", "relevant": ["garantias"], "filters": {"año": 2026}}
```

Admite también `principals`, para los documentos restringidos. Vale aunque la base exija el token de la persona: se mide como si preguntara ella.

## 2. Mide y compara

En la consola, abre la base y entra en **Evaluar**: importa el archivo, elige las búsquedas y pulsa **Medir**. Importar otra vez con el mismo nombre publica una versión nueva; lo ya medido conserva la suya.

Para comparar dos fragmentaciones o dos modelos, mide, reindexa y vuelve a medir: cada ejecución guarda con qué índice se hizo. Después, **Comparar** enseña qué preguntas mejoran y cuáles empeoran.

Si la búsqueda que has medido no es la publicada, la ejecución ofrece **Publicar**. En **Configuración** están todas las versiones y se vuelve a cualquiera sin reindexar.

- **Intervalo del 95 %:** si incluye el cero, no hay diferencia clara. Con menos de 30 preguntas no se saca ninguna conclusión.
- **El costo** son los tokens de embeddings que declara el proveedor, no un precio.
- **Si el modelo falla, la ejecución falla:** no se da nota a media configuración.
- Las preguntas se guardan en la base de datos. No incluyas datos personales.

Lo mismo está en la API, en «Evaluación», con el alcance `admin`.

| Métrica | Pregunta que responde |
|---|---|
| Recall@k | ¿Qué parte de los documentos correctos aparece? **Empieza por esta** |
| Precision@k | ¿Cuántos de los que aparecen son correctos? |
| MRR | ¿A qué altura sale el primero correcto? |
| nDCG@k | ¿Están ordenados los correctos arriba? |

Se cuenta por documento: varios fragmentos del mismo cuentan una vez.

## 3. Que no empeore

`kronrag evaluate` mide desde fuera, con una clave de alcance `search`, y sirve en tu CI:

```bash
export KRONRAG_API_KEY=krag_…
uv run kronrag evaluate preguntas.jsonl --knowledge-base <id> -k 5 --output referencia.json
uv run kronrag evaluate preguntas.jsonl --knowledge-base <id> -k 5 --baseline referencia.json
```

La segunda termina con error si recall o nDCG bajan más de 0,02 en algún modo (`--max-drop`). También hay mínimos fijos: `--min-recall` y `--min-ndcg`.

El propio KronRAG hace esto en cada cambio con [40 preguntas en español](../tests/regression/preguntas.jsonl): la búsqueda por palabras obtiene recall@5 de 0,96 y nDCG@5 de 0,91. Con [14 búsquedas de códigos casi iguales](../tests/regression/codigos.json) y un documento que intenta salir siempre, recall@10 y nDCG@10 son 1. Son 15 documentos cortos e inventados: vigila que nada se rompa, no predice tu resultado.

## 4. Mide las respuestas

Al medir, elige un **juez**: otra conexión de respuestas. KronRAG contesta cada pregunta con el modelo de la base, y el juez comprueba cada frase contra los pasajes. Son **dos llamadas o más por pregunta**, y el juez recibe los pasajes: si es externo, salen de tu infraestructura.

Añade a tus preguntas lo que la respuesta tiene que decir, y alguna que la base no pueda contestar:

```json
{"query": "¿Cuántos días tengo para devolver algo?", "relevant": ["politica-devoluciones"], "facts": ["30 días naturales"]}
{"query": "¿Tenéis tienda en Marte?", "answerable": false}
```

| Métrica | Pregunta que responde |
|---|---|
| Fidelidad | ¿Qué parte de lo que afirma está en los pasajes? |
| Citas exactas | ¿Qué parte cita solo pasajes que lo dicen? Una frase sin cita no cuenta |
| Relevancia | ¿Contesta la pregunta? 1, 0,5 o 0 |
| Cobertura | ¿Cuántos de los `facts` dice? |
| Acierta al callar | ¿Responde cuando puede y calla cuando no? No depende del juez |

**El juez también se equivoca.** Tiende a aprobar lo que escribiría él: usa un modelo distinto del que responde. Cada ejecución lo prueba con frases ciertas y falsas conocidas y enseña cuántas acierta; por debajo del 90 %, no te fíes de sus notas. Son pruebas fáciles: revisa además una muestra a mano. El porqué, en [ADR-21](decisiones.md#adr-21).

Las respuestas quedan guardadas con la ejecución hasta que la borres.

## Qué no se ha medido

**KronRAG no se ha medido aún con un modelo real, tampoco el juez, ni con un conjunto público.** Las pruebas usan uno simulado: comprueban el cálculo, no la calidad.
