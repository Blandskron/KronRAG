# Medir la recuperación

Antes de cambiar el chunking, el modelo o el modo, mide. Bastan entre 30 y 50 preguntas reales.

## 1. Escribe las preguntas

Un archivo JSON por líneas, con los `external_id` de los documentos que contienen la respuesta:

```json
{"query": "¿Cuántos días tengo para devolver algo?", "relevant": ["politica-devoluciones"]}
{"query": "garantía de la lavadora", "relevant": ["garantias"], "filters": {"año": 2026}}
```

Admite también `principals`, para los documentos restringidos.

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

El propio KronRAG hace esto en cada cambio con [40 preguntas en español](../tests/regression/preguntas.jsonl): la búsqueda por palabras obtiene recall@5 de 0,96 y nDCG@5 de 0,91. Son 15 documentos cortos e inventados: vigila que nada se rompa, no predice tu resultado.

## Qué no mide todavía

La fidelidad y la relevancia de las respuestas: es la tarea T2-04 del [roadmap](../ROADMAP.md). **KronRAG no se ha medido aún con un modelo real ni con un conjunto público.**
