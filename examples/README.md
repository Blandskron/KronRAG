# Ejemplos

Sin dependencias. Las pruebas los ejecutan contra una instancia en cada cambio.

| Archivo | Qué enseña |
|---|---|
| [recorrido.py](recorrido.py) | Cargar un documento, esperar a que esté listo y buscar. Python 3.11 o posterior |
| [respuesta.mjs](respuesta.mjs) | Una respuesta con citas, en streaming. Node 20 o posterior |
| [agente.py](agente.py) | KronRAG como herramienta de un agente, con cualquier modelo que admita llamadas a herramientas |

Todos leen `KRONRAG_URL`, `KRONRAG_API_KEY` y `KRONRAG_BASE`, el identificador de la base. La clave se crea en la consola, en **Claves de API**. `recorrido.py` necesita los alcances de búsqueda, lectura y carga; `respuesta.mjs`, el de respuestas y una base con modelo; `agente.py`, solo el de búsqueda.
