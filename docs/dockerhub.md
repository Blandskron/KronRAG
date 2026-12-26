# KronRAG by BLANDSKRON

KronRAG es un producto de BLANDSKRON.

**Tus documentos, consultados por API con citas que se pueden comprobar.** Plataforma RAG de código abierto y autohospedable, con consola de administración. Funciona sin ningún modelo, buscando por palabras; trae uno pequeño para buscar por significado, y para responder conecta OpenAI, Azure OpenAI, Ollama, vLLM o cualquiera compatible.

[Código](https://github.com/Blandskron/KronRAG) · [Integrar](https://github.com/Blandskron/KronRAG/blob/main/docs/integrar.md) · [Operar](https://github.com/Blandskron/KronRAG/blob/main/docs/operacion.md) · [Registro de cambios](https://github.com/Blandskron/KronRAG/blob/main/CHANGELOG.md)

> **La 0.1.0 aún no trae el modelo incluido:** sin conectar otro, busca por palabras. Llega con la 0.2.0.

> **Es una 0.x.** Su calidad está [medida con modelos reales](https://github.com/Blandskron/KronRAG/blob/main/docs/evaluacion.md#medido-con-modelos-reales), en pruebas pequeñas, y nadie ajeno al proyecto ha revisado su seguridad. Lee los [límites](https://github.com/Blandskron/KronRAG/blob/main/docs/seguridad.md#límites-conocidos).

## Añadirlo a tu proyecto con un agente

Con Docker en marcha, abre tu proyecto en tu agente de código y pégale esto:

```text
Añade a este proyecto búsqueda en documentos con KronRAG. Lee entera esta guía y síguela:
https://raw.githubusercontent.com/Blandskron/KronRAG/main/docs/agente.md
Mi correo de administrador es: tu@correo.org
Los documentos están en: (una carpeta, una tabla, unas páginas…)
```

## Probarlo

Necesita PostgreSQL con pgvector. El Compose del proyecto ya lo trae:

```bash
mkdir kronrag && cd kronrag
curl -O https://raw.githubusercontent.com/Blandskron/KronRAG/main/compose.yaml
echo "KRONRAG_DB_PASSWORD=$(openssl rand -hex 24)" > .env
docker compose up -d --wait
docker compose logs kronrag
```

Abre el enlace que aparece y crea tu cuenta. No hay usuario ni contraseña por defecto.

## Qué etiqueta usar

| Etiqueta | Para qué |
|---|---|
| Un número, como `0.1.0` | Instalar. No se sobrescribe |
| `latest` | Probar. Es la última versión publicada |

Las dos sirven para `linux/amd64` y `linux/arm64`. Las que acaban en `-amd64` y `-arm64` son sus piezas.

## Cómo está hecha

- Corre sin privilegios, con el usuario `10001`, y admite el sistema de archivos en solo lectura.
- No lleva claves ni contraseñas: cada instalación genera las suyas en `/data`. **Haz copia de ese volumen y de la base de datos.**
- Se publica exactamente la imagen que pasó las pruebas, con la procedencia firmada:

```bash
gh attestation verify oci://docker.io/blandskron/kronrag:0.1.0 --owner Blandskron
```

Licencia [Apache-2.0](https://github.com/Blandskron/KronRAG/blob/main/LICENSE).
