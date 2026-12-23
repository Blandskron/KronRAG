# Medir la recuperación

Antes de cambiar el chunking, el modelo o el modo, mide. Bastan entre 30 y 50 preguntas reales.

## 1. Escribe las preguntas

Un archivo JSON por líneas, con los `external_id` de los documentos que contienen la respuesta:

```json
{"query": "¿Cuántos días tengo para devolver algo?", "relevant": ["politica-devoluciones"]}
{"query": "garantía de la lavadora", "relevant": ["garantias"], "filters": {"año": 2026}}
```

Admite también `principals`, para los documentos restringidos.

## 2. Mide

```bash
export KRONRAG_API_KEY=krag_…   # con alcance «search»
uv run kronrag evaluate preguntas.jsonl --knowledge-base <id> -k 5
```

Compara los modos `lexical`, `semantic` y `hybrid`, y enseña las preguntas que fallan. `--mode` elige uno.

| Métrica | Pregunta que responde |
|---|---|
| Recall@k | ¿Qué parte de los documentos correctos aparece? **Empieza por esta** |
| Precision@k | ¿Cuántos de los que aparecen son correctos? |
| MRR | ¿A qué altura sale el primero correcto? |
| nDCG@k | ¿Están ordenados los correctos arriba? |

Se cuenta por documento: varios fragmentos del mismo cuentan una vez.

## 3. Que no empeore

`--min-recall 0.85` termina con error si algún modo baja de ahí. Sirve en tu CI.

## Qué no mide todavía

La fidelidad y la relevancia de las respuestas, ni comparaciones guardadas en la consola: son la etapa E2 del [roadmap](../ROADMAP.md). **KronRAG no se ha medido aún con un modelo real ni con un conjunto público.**
