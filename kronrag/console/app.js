import { ApiError, button, card, check, confirmed, date, field, form, get, h, number, post, request, say, state, table } from "./lib.js";

const main = document.getElementById("main");
const nav = document.getElementById("nav");
const go = (path) => { if (location.hash === `#${path}`) route(); else location.hash = path; };

const LANGUAGES = [["spanish", "Español"], ["english", "Inglés"], ["portuguese", "Portugués"], ["french", "Francés"], ["german", "Alemán"], ["italian", "Italiano"], ["dutch", "Neerlandés"], ["simple", "Otro o varios"]];
const STRATEGIES = [["structure", "Por estructura (recomendado)"], ["recursive", "Recursivo"], ["fixed", "Tamaño fijo"]];
const MODES = [["hybrid", "Híbrida"], ["semantic", "Semántica"], ["lexical", "Léxica"]];
const SCOPES = [["search", "Buscar y obtener contexto"], ["answers", "Generar respuestas"], ["documents:read", "Leer documentos"], ["documents:write", "Cargar y eliminar documentos"], ["bases:manage", "Crear y borrar sus propias bases"], ["admin", "Administrar"]];

const KINDS = [["email", "Correos"], ["rut", "RUT"], ["card", "Tarjetas"], ["iban", "IBAN"]];
const ACTIONS = [["off", "No buscar"], ["warn", "Avisar"], ["mask", "Enmascarar"], ["reject", "Rechazar el documento"]];

const days = (value) => (value === "" ? null : Number(value));
const daysField = (label, name, value, hint) => field(label, name, { type: "number", min: 1, max: 36500, value: value ?? "", hint });
const heading = (title, ...actions) => h("div", { class: "app-between" }, h("h1", { tabindex: "-1" }, title), actions.length > 0 && h("div", { class: "k-row" }, actions));
const link = (href, text) => h("a", { href: `#${href}` }, text);
const pageLinks = (path, offset, size, total) => total > size && h("div", { class: "k-row" },
  offset > 0 && link(`${path}/page/${offset / size - 1}`, "Anteriores"),
  offset + size < total && link(`${path}/page/${offset / size + 1}`, "Siguientes"));
async function allPages(path) {
  const size = 200, items = [];
  let total;
  do {
    const page = await get(`${path}?limit=${size}&offset=${items.length}`);
    total = page.total;
    if (!page.items.length) break;
    items.push(...page.items);
  } while (items.length < total);
  return { items, total };
}

// --- Entrar ------------------------------------------------------------------------------

async function setupPage(code = "") {
  if (!(await get("/setup")).needed) return go("/login");
  return h("div", { class: "app-narrow app-stack" }, heading("Crea el propietario"),
    h("p", {}, "Es la primera cuenta y administra todo. El código está en la salida del contenedor al arrancar."),
    form([
      field("Código de instalación", "code", { value: code, required: true, autocomplete: "off" }),
      field("Organización", "organization", { required: true, maxlength: 120 }),
      field("Tu nombre", "name", { required: true, autocomplete: "name", maxlength: 120 }),
      field("Correo", "email", { type: "email", required: true, autocomplete: "username" }),
      field("Contraseña", "password", { type: "password", required: true, minlength: 12, autocomplete: "new-password", hint: "12 caracteres o más." }),
    ], "Crear y entrar", async (data) => { await post("/setup", Object.fromEntries(data)); await start(); go("/"); }));
}

async function loginPage() {
  if ((await get("/setup")).needed) return go("/setup");
  return h("div", { class: "app-narrow app-stack" }, heading("Entrar"),
    form([
      field("Correo", "email", { type: "email", required: true, autocomplete: "username" }),
      field("Contraseña", "password", { type: "password", required: true, autocomplete: "current-password" }),
    ], "Entrar", async (data) => { await post("/session", Object.fromEntries(data)); await start(); go("/"); }));
}

// --- Inicio ------------------------------------------------------------------------------

async function homePage() {
  const [overview, bases, models, keys] = await Promise.all([get("/overview"), get("/knowledge-bases"), get("/connections"), allPages("/api-keys")]);
  const documents = Object.values(overview.documents).reduce((a, b) => a + b, 0);
  const steps = [
    [models.items.some((m) => m.kind === "embedding"), "/models", "Conecta un modelo de embeddings", "Opcional: sin él, la búsqueda es solo por palabras."],
    [bases.total > 0, "/bases/new", "Crea una base de conocimiento"],
    [documents > 0, bases.total ? `/bases/${bases.items[0].id}` : "/bases/new", "Carga un documento"],
    [overview.queries > 0, bases.total ? `/bases/${bases.items[0].id}/try` : "/bases/new", "Haz tu primera consulta"],
    [keys.items.some((k) => !k.revoked_at), "/keys", "Crea una clave para tu aplicación"],
  ];
  const stat = (label, value, note) => h("div", { class: "k-card app-tight" }, h("span", { class: "app-muted" }, label), h("span", { class: "app-stat" }, value), note && h("span", { class: "app-muted" }, note));
  const failed = overview.jobs.failed ?? 0;
  return h("div", { class: "app-stack" }, heading("Inicio"),
    steps.some(([done]) => !done) && card("Primeros pasos", h("ol", { class: "app-steps" }, steps.map(([done, href, text, note]) =>
      h("li", {}, h("span", { class: "k-badge", "data-status": done ? "success" : null }, done ? "Hecho" : "Falta"), h("span", {}, link(href, text), note && h("span", { class: "app-muted" }, ` ${note}`)))))),
    h("div", { class: "k-grid" },
      stat("Documentos listos", number(overview.documents.ready), documents !== (overview.documents.ready ?? 0) ? `${number(documents)} en total` : null),
      stat("Fragmentos", number(overview.chunks)),
      stat("Consultas, 24 h", number(overview.queries), overview.no_evidence ? `${number(overview.no_evidence)} sin evidencia` : null),
      stat("Latencia p95, 24 h", overview.p95_milliseconds === null ? "—" : `${number(overview.p95_milliseconds)} ms`, overview.median_milliseconds === null ? null : `mediana ${number(overview.median_milliseconds)} ms`)),
    failed > 0 && h("p", { class: "k-alert", "data-status": "warning" }, `${number(failed)} trabajos fallidos. `, link("/jobs", "Ver trabajos")));
}

// --- Bases -------------------------------------------------------------------------------

async function basesPage(page = "0") {
  const size = 50, offset = Number(page) * size;
  const { items, total } = await get(`/knowledge-bases?limit=${size}&offset=${offset}`);
  return h("div", { class: "app-stack" }, heading("Bases de conocimiento", h("a", { class: "k-button", href: "#/bases/new" }, "Crear base")),
    table("Bases de conocimiento", ["Nombre", "Documentos", "Fragmentos", "Búsqueda"], items.map((b) => [
      [link(`/bases/${b.id}`, b.name), b.identity_id && [" ", h("span", { class: "k-badge" }, "Con token")]], number(b.documents), number(b.chunks),
      [b.embedding_id ? "Híbrida" : "Léxica", b.needs_reindex && h("span", { class: "k-badge", "data-status": "warning" }, "Por reindexar")],
    ]), "Todavía no hay ninguna."), pageLinks("/bases", offset, size, total));
}

async function baseFields(base = null) {
  const { items } = await get("/connections");
  const pick = (kind, empty) => [["", empty], ...items.filter((m) => m.kind === kind && (kind !== "embedding" || m.dimensions)).map((m) => [m.id, `${m.name} · ${m.model}${m.boundary === "external" ? " · externo" : ""}`])];
  const chunking = base?.chunking ?? { strategy: "structure", size: 1200, overlap: 150 };
  return [
    field("Nombre", "name", { value: base?.name, required: true, maxlength: 120 }),
    !base && field("Identificador propio", "external_id", { maxlength: 500, hint: "Opcional, único en la organización. No cambia al volver a crear." }),
    field("Descripción", "description", { value: base?.description, maxlength: 2000 }),
    h("div", { class: "k-grid" },
      field("Idioma", "language", { options: LANGUAGES, value: base?.language, hint: "Para la búsqueda por palabras." }),
      field("Modelo de embeddings", "embedding_id", { options: pick("embedding", "Ninguno: solo palabras"), value: base?.embedding_id ?? "", hint: "Aparecen los que ya has probado." }),
      field("Modelo de respuestas", "chat_id", { options: pick("chat", "Ninguno: solo recuperar"), value: base?.chat_id ?? "" }),
      items.some((m) => m.kind === "rerank") && field("Modelo para reordenar", "rerank_id", { options: pick("rerank", "Ninguno"), value: base?.rerank_id ?? "", hint: "Recibe la pregunta y los fragmentos. Cuántos, se elige en Búsqueda." })),
    h("div", { class: "k-grid" },
      field("Fragmentación", "strategy", { options: STRATEGIES, value: chunking.strategy }),
      field("Tamaño", "size", { type: "number", min: 200, max: 8000, value: chunking.size, hint: "En caracteres." }),
      field("Solape", "overlap", { type: "number", min: 0, max: 2000, value: chunking.overlap, hint: "En caracteres." })),
    field("Indicaciones para las respuestas", "instructions", { rows: 3, value: base?.instructions, maxlength: 4000 }),
  ];
}

function baseBody(data) {
  const text = (name) => (data.get(name) ?? "").trim();
  return {
    name: text("name"), description: text("description"), language: text("language"),
    ...(data.has("external_id") ? { external_id: data.get("external_id") || null } : {}),
    embedding_id: text("embedding_id") || null, chat_id: text("chat_id") || null, rerank_id: text("rerank_id") || null, instructions: text("instructions"),
    chunking: { strategy: text("strategy"), size: Number(text("size")), overlap: Number(text("overlap")) },
  };
}

async function newBasePage() {
  return h("div", { class: "app-stack" }, heading("Crear base de conocimiento"),
    form(await baseFields(), "Crear base", async (data) => { const base = await post("/knowledge-bases", baseBody(data)); go(`/bases/${base.id}`); }));
}

function tabs(base, current) {
  const items = [["", "Documentos"], ["/try", "Probar"], ["/evaluate", "Evaluar"], ["/settings", "Configuración"]];
  return h("nav", { class: "k-nav", "aria-label": "De la base" }, items.map(([path, text]) => h("a", { href: `#/bases/${base.id}${path}`, "aria-current": path === current ? "page" : null }, text)));
}

async function documentsPage(id, page = "0") {
  const size = 50, offset = Number(page) * size;
  const [base, list] = await Promise.all([get(`/knowledge-bases/${id}`), get(`/knowledge-bases/${id}/documents?limit=${size}&offset=${offset}`)]);
  if (list.items.some((d) => d.status === "processing")) again(3000);
  const accepted = (result) => { say(result.duplicate ? "Ese contenido ya estaba." : "Recibido. Se está procesando."); route(); };
  const access = field("Restringir a", "principals", { hint: "Opcional. Identidades separadas por comas. Solo lo recupera una consulta que presente alguna.", placeholder: "grupo:ventas, ana" });
  const principals = (data) => { const values = data.get("principals").split(",").map((v) => v.trim()).filter(Boolean); return values.length ? values : null; };
  const upload = form([
    field("Archivos", "file", { type: "file", multiple: true, required: true, accept: ".pdf,.docx,.xlsx,.pptx,.txt,.log,.md,.markdown,.html,.htm,.csv,.tsv,.json,.xml", hint: "PDF, Word, Excel, PowerPoint, texto, Markdown, HTML, CSV, JSON o XML." }), access,
  ], "Cargar", async (data) => {
    let last;
    for (const file of data.getAll("file")) {
      const body = new FormData();
      body.append("file", file);
      if (principals(data)) body.append("allowed_principals", JSON.stringify(principals(data)));
      try { last = await post(`/knowledge-bases/${id}/documents`, body); } catch (error) { throw new Error(`${file.name}: ${error.message}`); }
    }
    accepted(last);
  });
  const web = form([field("Dirección", "url", { type: "url", required: true, placeholder: "https://", hint: "Una sola página. No sigue enlaces." })], "Cargar página", async (data) => accepted(await post(`/knowledge-bases/${id}/documents/url`, { url: data.get("url") })));
  return h("div", { class: "app-stack" }, heading(base.name), base.description && h("p", { class: "app-muted" }, base.description), tabs(base, ""),
    h("div", { class: "k-grid" }, card("Cargar archivos", upload), card("Cargar una página web", web)),
    h("section", { class: "app-stack" }, h("h2", {}, `Documentos (${number(list.total)})`),
      table("Documentos", ["Título", "Estado", "Origen", "Acceso", "Actualizado"], list.items.map((d) => [
        link(`/documents/${d.id}`, d.title), state(d.status), { file: "Archivo", text: "Texto", url: "Página web" }[d.source] ?? d.source,
        d.allowed_principals ? h("span", { class: "k-badge" }, "Restringido") : "Toda la base", date(d.updated_at),
      ]), "Todavía no hay ninguno."),
      list.total > size && h("div", { class: "k-row" }, offset > 0 && link(`/bases/${id}/page/${Number(page) - 1}`, "Anteriores"), offset + size < list.total && link(`/bases/${id}/page/${Number(page) + 1}`, "Siguientes"))));
}

const publishSearch = (base, changes) => request("PATCH", `/knowledge-bases/${base.id}`, { retrieval: { ...base.retrieval, ...changes } });

function searchText(c) {
  const decimal = (value) => value.toLocaleString("es");
  const weights = c.mode === "hybrid" ? `, pesos ${decimal(c.semantic_weight)} y ${decimal(c.lexical_weight)}` : "";
  const least = c.min_similarity === null ? "" : `, similitud desde ${decimal(c.min_similarity)}`;
  const again = c.rerank ? `, reordena ${c.rerank}` : "";
  return `${Object.fromEntries(MODES)[c.mode]}, ${c.top_k} resultados de ${c.candidates} candidatos${weights}${least}${again}`;
}

/** Quién pregunta, qué se oculta y cuánto dura. */
function privacyCard(base, identities) {
  return card("Privacidad", form([
    field("Quién pregunta", "identity_id", { options: [["", "Lo dice la aplicación, con su clave"], ...identities.map((i) => [i.id, `Se exige el token de la persona: ${i.name}`])], value: base.identity_id ?? "", hint: identities.length ? "Con token, los principales salen de él y la aplicación no puede afirmarlos." : "Para exigir el token de la persona, registra antes un KronIAM en Privacidad." }),
    h("fieldset", { class: "app-tight" }, h("legend", {}, "Datos sensibles"), h("span", { class: "app-muted" }, "Se buscan antes de indexar. Enmascarar quita el valor del texto, los fragmentos y lo que recibe el modelo. El archivo original no cambia."),
      h("div", { class: "k-grid" }, KINDS.map(([kind, label]) => field(label, kind, { options: ACTIONS, value: base.sensitive[kind] })))),
    h("div", { class: "k-grid" },
      daysField("Días que dura un documento", "documents_days", base.documents_days, "Desde su última carga. Vacío: no caduca."),
      daysField("Días que dura una versión sustituida", "versions_days", base.versions_days, "Desde que se sustituye. Vacío: hasta borrar el documento.")),
    h("p", { class: "app-muted" }, "Los plazos se aplican una vez al día y lo borrado no se recupera."),
  ], "Guardar privacidad", async (data) => {
    await request("PATCH", `/knowledge-bases/${base.id}`, {
      identity_id: data.get("identity_id") || null, sensitive: Object.fromEntries(KINDS.map(([kind]) => [kind, data.get(kind)])),
      documents_days: days(data.get("documents_days")), versions_days: days(data.get("versions_days")),
    });
    say("Guardado."); route();
  }));
}

async function settingsPage(id) {
  const [base, indexes, versions, identities] = await Promise.all([get(`/knowledge-bases/${id}`), get(`/knowledge-bases/${id}/indexes`), get(`/knowledge-bases/${id}/retrieval-versions`), get("/identities")]);
  const building = indexes.items.some((i) => i.status === "building");
  if (building) again(3000);
  return h("div", { class: "app-stack" }, heading(base.name), tabs(base, "/settings"),
    base.needs_reindex && !building && h("div", { class: "k-alert app-stack", "data-status": "warning" }, h("p", {}, "La configuración cambió y el índice todavía usa la anterior."),
      h("div", {}, button("Reindexar", async () => { await post(`/knowledge-bases/${id}/reindex`); say("Reindexando. La base sigue respondiendo."); route(); }))),
    base.needs_reprocess && h("div", { class: "k-alert app-stack", "data-status": "warning" }, h("p", {}, "Hay documentos leídos con otras reglas de datos sensibles: siguen como estaban."),
      h("div", {}, button("Procesarlos de nuevo", async () => { const r = await post(`/knowledge-bases/${id}/reprocess`); say(`Procesando ${number(r.documents)} documentos.`); go("/jobs"); }))),
    card("Configuración", form(await baseFields(base), "Guardar", async (data) => { await request("PATCH", `/knowledge-bases/${id}`, baseBody(data)); say("Guardado."); route(); })),
    privacyCard(base, identities.items),
    card("Búsqueda", h("p", {}, "Al guardar se publica una versión, que vale desde la siguiente consulta. No hace falta reindexar."),
      form([
        h("div", { class: "k-grid" },
          field("Tipo", "mode", { options: MODES, value: base.retrieval.mode, hint: base.embedding_id ? "" : "Sin modelo de embeddings solo se busca por palabras." }),
          field("Resultados", "top_k", { type: "number", min: 1, max: 50, value: base.retrieval.top_k, required: true }),
          field("Candidatos por señal", "candidates", { type: "number", min: 1, max: 200, value: base.retrieval.candidates, required: true })),
        h("div", { class: "k-grid" },
          field("Peso semántico", "semantic_weight", { type: "number", min: 0, max: 10, step: "any", value: base.retrieval.semantic_weight, required: true }),
          field("Peso léxico", "lexical_weight", { type: "number", min: 0, max: 10, step: "any", value: base.retrieval.lexical_weight, required: true }),
          field("Similitud mínima", "min_similarity", { type: "number", min: -1, max: 1, step: "any", value: base.retrieval.min_similarity ?? "", hint: "Opcional. Depende del modelo: elígela midiendo." }),
          base.rerank_id && field("Reordenar los primeros", "rerank", { type: "number", min: 0, max: 100, value: base.retrieval.rerank, required: true, hint: "Con 0 no se reordena. Cada uno suma espera." })),
      ], "Publicar", async (data) => {
        const numbers = Object.fromEntries(["top_k", "candidates", "semantic_weight", "lexical_weight", ...(base.rerank_id ? ["rerank"] : [])].map((name) => [name, Number(data.get(name))]));
        const least = data.get("min_similarity");
        const saved = await publishSearch(base, { ...numbers, mode: data.get("mode"), min_similarity: least === "" ? null : Number(least) });
        say(saved.retrieval_version === base.retrieval_version ? "No había cambios." : `Publicada la versión ${saved.retrieval_version}.`); route();
      }),
      h("h3", {}, "Versiones"),
      table("Versiones de la búsqueda", ["Versión", "Configuración", "Publicada por", "Fecha", "Acciones"], versions.items.map((v) => [
        v.number, searchText(v.config), v.created_by, date(v.created_at),
        v.active ? h("span", { class: "k-badge", "data-status": "success" }, "En uso") : button(`Volver a la ${v.number}`, async () => { await post(`/knowledge-bases/${id}/retrieval-versions/${v.number}/activate`); say(`En uso la versión ${v.number}.`); route(); }, { "data-variant": "secondary" }),
      ]), "")),
    card("Índices", table("Índices", ["N.º", "Estado", "Modelo", "Dimensiones", "Fragmentación", "Búsqueda", "Creado"], indexes.items.map((i) => [
      i.number, [state(i.status), i.error && h("p", { class: "app-muted" }, i.error)], i.model ?? "Ninguno", i.dimensions ?? "—", `${i.chunking.strategy}, ${i.chunking.size}/${i.chunking.overlap}`, i.approximate ? "HNSW" : "Exacta", date(i.created_at),
    ]), ""),
      h("div", { class: "k-row" }, button("Reindexar todo", async () => { await post(`/knowledge-bases/${id}/reindex`); route(); }, { disabled: building }),
        button("Eliminar base", confirmed(`¿Eliminar «${base.name}»?`, `Se borran sus ${number(base.documents)} documentos, con sus archivos e índices. No se puede deshacer.`, "Eliminar base", async () => { await request("DELETE", `/knowledge-bases/${id}`); go("/bases"); }), { "data-variant": "danger" }))));
}

// --- Probar ------------------------------------------------------------------------------

function passage(source, cited) {
  const names = { semantic: "similitud", lexical: "BM25", fusion: "fusión", rerank: "reordenado" };
  const signals = Object.entries(source.signals ?? {}).map(([name, s]) => `${names[name] ?? name} ${s.score.toFixed(3)} (${s.rank}.º)`);
  return h("article", { class: "k-card app-passage app-tight", "data-cited": cited },
    h("h3", {}, source.number && `[${source.number}] `, link(`/documents/${source.document_id}`, source.location ?? [...new Set([source.title, ...source.headings])].join(" › "))),
    h("p", { class: "app-muted" }, [source.page_start && `p. ${source.page_start}`, `caracteres ${number(source.char_start)}–${number(source.char_end)}`, ...signals, cited && "citado"].filter(Boolean).join(" · ")),
    h("p", { class: "app-text" }, source.text));
}

const usedText = (used) => used.map((c) => `Configuración de búsqueda v${c.version}${c.modified ? ", con cambios solo para esta consulta" : ""}.`).join(" ");

async function tryPage(id) {
  const base = await get(`/knowledge-bases/${id}`);
  const output = h("div", { class: "app-stack", "aria-live": "polite" });
  const notes = (warnings) => warnings.map((w) => h("p", { class: "k-alert", "data-status": "warning" }, w));
  const answering = async (body, options) => {
    const text = h("p", { class: "app-text" }), sources = h("div", { class: "app-stack" }), status = h("div", { class: "k-row" }, h("span", { class: "k-spinner", "aria-hidden": "true" }), "Respondiendo…");
    output.replaceChildren(card("Respuesta", status, text), sources);
    const response = await request("POST", "/answers", { ...body, stream: true }, { ...options, raw: true });
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      pending += value;
      const events = pending.split("\n\n");
      pending = events.pop();
      for (const event of events) {
        const [first, second] = event.split("\n");
        const name = first.slice(7), data = JSON.parse(second.slice(6));
        if (name === "delta") text.append(data.text);
        else if (name === "error") throw new Error(data.detail);
        else if (name === "done") {
          const cited = new Set(data.citations.map((c) => c.number));
          text.replaceChildren(data.answer || "Los documentos no contienen la respuesta.");
          status.replaceChildren(state(data.status), h("span", { class: "app-muted" }, `${number(data.milliseconds)} ms. ${usedText(data.configurations)}`));
          sources.replaceChildren(...notes(data.warnings), h("h2", {}, "Pasajes entregados al modelo"), ...data.sources.map((s) => passage(s, cited.has(s.number))));
        }
      }
    }
  };
  const searching = async (body, options) => {
    const found = await request("POST", "/search", body, options);
    output.replaceChildren(...notes(found.warnings), h("h2", {}, `${found.results.length} resultados en ${number(found.milliseconds)} ms`), h("p", { class: "app-muted" }, usedText(found.configurations)), ...found.results.map((r) => passage(r)));
    if (found.evidence) {
      const labels = { sufficient: "Evidencia suficiente según el umbral", insufficient: "Evidencia insuficiente", unknown: "Evidencia no determinada" };
      output.prepend(h("p", { class: "k-alert", "data-status": found.evidence.status === "sufficient" ? "success" : "warning" }, labels[found.evidence.status]));
    }
    if (!found.results.length) output.append(h("p", {}, "Nada coincide con esa consulta."));
  };
  return h("div", { class: "app-stack" }, heading(base.name), tabs(base, "/try"),
    form([
      field("Consulta", "query", { rows: 2, required: true, maxlength: 8000 }),
      h("div", { class: "k-grid" },
        field("Qué obtener", "kind", { options: [["search", "Fragmentos"], ...(base.chat_id ? [["answer", "Respuesta con citas"]] : [])] }),
        field("Búsqueda", "mode", { options: base.embedding_id ? MODES : [["lexical", "Léxica"]], value: base.embedding_id ? base.retrieval.mode : "lexical" }),
        field("Resultados", "top_k", { type: "number", min: 1, max: 50, value: base.retrieval.top_k }),
        base.identity_id
          ? field("Token de la persona", "token", { type: "password", required: true, autocomplete: "off", hint: "Esta base lo exige. Un token de acceso de KronIAM: dura 10 minutos y no se guarda." })
          : field("En nombre de", "principals", { hint: "Identidades separadas por comas, para los documentos restringidos." })),
    ], "Consultar", async (data) => {
      const body = {
        query: data.get("query"), knowledge_base_ids: [id], principals: (data.get("principals") ?? "").split(",").map((v) => v.trim()).filter(Boolean),
        retrieval: { mode: data.get("mode"), top_k: Number(data.get("top_k")) },
      };
      const options = base.identity_id ? { headers: { "X-KronRAG-User-Token": data.get("token").trim() } } : {};
      output.replaceChildren();
      try { await (data.get("kind") === "answer" ? answering : searching)(body, options); } catch (error) { output.replaceChildren(); throw error; }
    }), output);
}

// --- Evaluar -----------------------------------------------------------------------------

const METRICS = [["recall", "Recall"], ["precision", "Precision"], ["mrr", "MRR"], ["ndcg", "nDCG"], ["passage_recall", "Recall de pasaje"], ["passage_ndcg", "nDCG de pasaje"]];
const ANSWERS = [["fidelity", "Fidelidad"], ["citations", "Citas exactas"], ["relevance", "Relevancia"], ["coverage", "Cobertura"], ["abstention", "Acierta al callar"]];
const score = (value) => (value === undefined || value === null ? "—" : value.toLocaleString("es", { minimumFractionDigits: 3, maximumFractionDigits: 3 }));
const signed = (value) => (value > 0 ? "+" : "") + score(value);
const modeName = (run) => Object.fromEntries(MODES)[run.retrieval.mode] + (run.retrieval.rerank ? ` y reordena ${run.retrieval.rerank}` : "");
const runName = (run) => run.label || `${modeName(run)}, índice ${run.index.number}`;
const measured = (run) => `${runName(run)} · ${date(run.created_at)}`;

/** Un archivo JSON por líneas. El error dice en cuál. */
async function readCases(file) {
  const cases = [];
  for (const [index, line] of (await file.text()).replace(/^\uFEFF/, "").split(/\r?\n/).entries()) {
    if (!line.trim()) continue;
    try { const value = JSON.parse(line); delete value.id; delete value.split; cases.push(value); } catch { throw new Error(`Línea ${index + 1}: no es JSON válido.`); }
  }
  if (!cases.length) throw new Error("El archivo no tiene preguntas.");
  return cases;
}

async function evaluatePage(id) {
  const [base, sets, runs, connections] = await Promise.all([get(`/knowledge-bases/${id}`), get(`/knowledge-bases/${id}/evaluation-sets`), get(`/knowledge-bases/${id}/evaluation-runs?limit=100`), get("/connections")]);
  const judges = base.chat_id ? connections.items.filter((m) => m.kind === "chat") : [];
  const answered = runs.items.some((r) => r.answers);
  if (runs.items.some((r) => ["queued", "running"].includes(r.status))) again(2000);
  const modes = base.embedding_id ? MODES : [["lexical", "Léxica"]];
  const example = '{"query": "¿Cuántos días tengo para devolver algo?", "relevant": ["politica-devoluciones"]}';
  return h("div", { class: "app-stack" }, heading(base.name), tabs(base, "/evaluate"),
    sets.total > 0 && card("Medir", form([
      h("div", { class: "k-grid" },
        field("Conjunto", "set", { options: sets.items.map((s) => [s.id, `${s.name} · v${s.version} · ${number(s.size)} preguntas`]) }),
        field("Resultados que cuentan (k)", "k", { type: "number", min: 1, max: 50, value: 5, required: true }),
        field("Etiqueta", "label", { maxlength: 120, placeholder: "Fragmentos de 600", hint: "Opcional. Para reconocerla después." }),
        base.rerank_id && field("Reordenar los primeros", "rerank", { type: "number", min: 0, max: 100, value: base.retrieval.rerank, required: true, hint: "Mide también con 0 para comparar." }),
        judges.length > 0 && field("Respuestas", "judge", { options: [["", "No medirlas"], ...judges.map((m) => [m.id, `Juez: ${m.name} · ${m.model}${m.boundary === "external" ? " · externo" : ""}`])], hint: "Responde a cada pregunta y otro modelo la juzga: dos llamadas o más por pregunta. Mejor un juez distinto del que responde." })),
      h("fieldset", { class: "app-tight" }, h("legend", {}, "Búsqueda"), modes.map(([value, text]) => check(text, "modes", value === (base.embedding_id ? base.retrieval.mode : "lexical"), value))),
    ], "Medir", async (data) => {
      if (!data.getAll("modes").length) throw new Error("Elige al menos una búsqueda.");
      for (const mode of data.getAll("modes")) await post(`/evaluation-sets/${data.get("set")}/runs`, { k: Number(data.get("k")), label: data.get("label"), retrieval: { mode, rerank: Number(data.get("rerank") ?? 0) }, judge_id: data.get("judge") || null });
      say("Midiendo."); route();
    })),
    sets.total > 0 && h("section", { class: "app-stack" }, h("h2", {}, "Ejecuciones"),
      table("Ejecuciones", ["Ejecución", "Conjunto", "Búsqueda", "Índice", "Estado", "Recall", "nDCG", ...(answered ? ["Fidelidad"] : []), "p95"], runs.items.map((r) => [
        link(`/runs/${r.id}`, runName(r)), `${r.set_name} · v${r.version} · k=${r.k}`, modeName(r), r.index.number, r.status === "running" ? `${number(r.done)} de ${number(r.total)}` : state(r.status),
        score(r.metrics.recall), score(r.metrics.ndcg), ...(answered ? [score(r.metrics.fidelity)] : []), r.metrics.p95_milliseconds === undefined ? "—" : `${number(r.metrics.p95_milliseconds)} ms`,
      ]), "Todavía no hay ninguna.")),
    card("Preguntas", h("p", {}, "Preguntas reales con los documentos que las responden. Con 30 o más ya se puede decidir algo."),
      sets.total > 0 && table("Conjuntos", ["Nombre", "Versión", "Preguntas", "Acciones"], sets.items.map((s) => [
        s.name, s.version, number(s.size), button("Eliminar", confirmed(`¿Eliminar «${s.name}»?`, "Se borran también sus versiones y todo lo medido con él.", "Eliminar conjunto", async () => { await request("DELETE", `/evaluation-sets/${s.id}`); route(); }), { "data-variant": "danger" }),
      ]), ""),
      form([
        h("div", { class: "k-grid" }, field("Nombre", "name", { required: true, maxlength: 120, hint: "Si ya existe, se publica otra versión." }),
          field("Archivo", "cases", { type: "file", required: true, accept: ".jsonl,.ndjson,.json,.txt", hint: "Una pregunta por línea, en JSON." })),
        h("pre", { class: "app-code", tabindex: "0", "aria-label": "Ejemplo de línea" }, example),
        h("p", { class: "app-muted" }, "En «relevant» van los identificadores propios de los documentos, o los de KronRAG. Para medir pasajes, incluye «passages» con identificador, texto literal y posiciones. Para medir respuestas, añade «facts» con lo que tienen que decir, y «answerable»: false si la base no la responde. Las preguntas se guardan: no incluyas datos personales."),
      ], "Importar", async (data) => {
        const name = data.get("name").trim(), cases = await readCases(data.get("cases"));
        const existing = sets.items.find((s) => s.name === name);
        await (existing ? post(`/evaluation-sets/${existing.id}/versions`, { cases }) : post(`/knowledge-bases/${id}/evaluation-sets`, { name, cases }));
        say("Importado."); route();
      })));
}

const documentsCell = (names, relevant) => (names.length ? names.map((n) => h("div", {}, relevant.includes(n) ? h("strong", {}, `${n} ✓`) : n)) : "Ninguno");

/** Lo que el juez no dio por bueno, frase a frase. */
function answersSection(run) {
  const { model, judge, same_model: same, controls, unjudged } = run.answers;
  const percent = (value) => value.toLocaleString("es", { style: "percent", maximumFractionDigits: 0 });
  const doubtful = run.results.filter((r) => r.abstention === 0 || r.judged === false || [r.fidelity, r.citations, r.relevance, r.coverage].some((v) => v !== null && v < 1));
  const fault = (s) => (!s.claim ? null : !s.supported.length ? "sin respaldo" : !s.cited.length ? "sin cita" : s.cited.some((n) => !s.supported.includes(n)) ? "cita otro pasaje" : null);
  const text = (r) => (r.status === "no_evidence" ? "No respondió" : r.sentences.length ? r.sentences.map((s) => h("div", {}, s.text, fault(s) && [" ", h("span", { class: "k-badge", "data-status": s.supported.length ? "warning" : "error" }, fault(s))])) : r.answer);
  const why = (r) => [r.abstention === 0 && (r.status === "no_evidence" ? "Tenía respuesta" : "Debía callar"), r.judged === false && "Sin veredicto", r.relevance !== null && r.relevance < 1 && "No contesta del todo", r.coverage !== null && r.coverage < 1 && "Faltan hechos"].filter(Boolean).map((reason) => h("div", {}, reason));
  return h("section", { class: "app-stack" }, h("h2", {}, "Respuestas"),
    h("div", { class: "k-grid" }, ANSWERS.map(([name, label]) => h("div", { class: "k-card app-tight" }, h("span", { class: "app-muted" }, label), h("span", { class: "app-stat" }, score(run.metrics[name]))))),
    h("p", {}, `Respondió ${model} y juzgó ${judge}. `, controls?.questions ? `En ${number(controls.questions)} pruebas de resultado conocido, el juez aceptó el ${percent(controls.accepts_true)} de las frases ciertas y rechazó el ${percent(controls.rejects_false)} de las falsas.` : "No hubo pasajes suficientes para comprobar al juez."),
    same && h("p", { class: "k-alert", "data-status": "warning" }, "El juez es el mismo modelo que responde: tiende a aprobarse."),
    controls?.questions > 0 && Math.min(controls.accepts_true, controls.rejects_false) < 0.9 && h("p", { class: "k-alert", "data-status": "error" }, "El juez falla demasiado en las pruebas: no te fíes de estas notas."),
    unjudged > 0 && h("p", { class: "k-alert", "data-status": "warning" }, `${number(unjudged)} respuestas sin veredicto: no cuentan en la media.`),
    table("Respuestas que revisar", ["Pregunta", "Respuesta", "Motivo"], doubtful.map((r) => [r.query, text(r), why(r)]), "Nada que revisar."));
}

async function runPage(id) {
  const run = await get(`/evaluation-runs/${id}`);
  const busy = ["queued", "running"].includes(run.status);
  if (busy) again(2000);
  const { items } = await get(`/knowledge-bases/${run.knowledge_base_id}/evaluation-runs?limit=200`);
  const others = items.filter((r) => r.id !== run.id && r.status === "succeeded" && r.set_id === run.set_id && r.version === run.version && r.k === run.k);
  const missed = run.results.filter((r) => r.recall !== null && r.recall < 1);
  const stat = (label, value) => h("div", { class: "k-card app-tight" }, h("span", { class: "app-muted" }, label), h("span", { class: "app-stat" }, value));
  return h("div", { class: "app-stack" }, heading(runName(run), button("Eliminar", confirmed("¿Eliminar esta ejecución?", "Se pierden sus resultados.", "Eliminar ejecución", async () => { await request("DELETE", `/evaluation-runs/${id}`); go(`/bases/${run.knowledge_base_id}/evaluate`); }), { "data-variant": "danger" })),
    h("p", {}, link(`/bases/${run.knowledge_base_id}/evaluate`, "← Evaluaciones de la base")),
    busy && h("p", { class: "k-alert" }, `Midiendo: ${number(run.done)} de ${number(run.total)} preguntas.`),
    run.error && h("p", { class: "k-alert", "data-status": "error" }, run.error),
    run.unknown.length > 0 && h("p", { class: "k-alert", "data-status": "warning" }, `No están en la base y bajan la nota: ${run.unknown.slice(0, 10).join(", ")}${run.unknown.length > 10 ? "…" : ""}`),
    run.status === "succeeded" && h("div", { class: "k-grid" }, METRICS.filter(([name]) => name in run.metrics).map(([name, text]) => stat(`${text}@${run.k}`, score(run.metrics[name])))),
    run.status === "succeeded" && run.answers && answersSection(run),
    others.length > 0 && run.status === "succeeded" && card("Comparar", form([field("Con la referencia", "baseline", { options: others.map((r) => [r.id, measured(r)]) })], "Comparar", async (data) => go(`/runs/${id}/vs/${data.get("baseline")}`), { variant: "secondary" })),
    run.status === "succeeded" && !run.retrieval_version && card("Publicar esta búsqueda", h("p", {}, "La base usará esta configuración desde la siguiente consulta. El número de resultados no cambia, y puedes volver a la anterior en Configuración."),
      h("div", {}, button("Publicar", async () => {
        const base = await get(`/knowledge-bases/${run.knowledge_base_id}`);
        const saved = await publishSearch(base, { ...run.retrieval, top_k: base.retrieval.top_k });
        say(`Publicada la versión ${saved.retrieval_version}.`); go(`/bases/${base.id}/settings`);
      }, { "data-variant": "secondary" }))),
    card("Con qué se midió", h("dl", { class: "app-facts" }, [
      ["Conjunto", `${run.set_name}, versión ${run.version}, ${number(run.total)} preguntas`], ["Búsqueda", `${modeName(run)}. ${run.retrieval_version ? `Configuración publicada, v${run.retrieval_version}` : "Sin publicar"}`], ["Índice", `N.º ${run.index.number}: ${run.index.chunking.strategy}, ${run.index.chunking.size}/${run.index.chunking.overlap}`],
      ["Modelo", run.index.model ?? "Ninguno"], ["Latencia", run.metrics.p50_milliseconds === undefined ? "—" : `mediana ${number(run.metrics.p50_milliseconds)} ms, p95 ${number(run.metrics.p95_milliseconds)} ms`], ["Tokens de embeddings", number(run.usage.embedding_tokens)],
      ...(run.answers ? [["Tokens de respuestas", number((run.usage.input_tokens ?? 0) + (run.usage.output_tokens ?? 0))], ["Tokens del juez", number((run.usage.judge_input_tokens ?? 0) + (run.usage.judge_output_tokens ?? 0))]] : []),
    ].map(([name, value]) => [h("dt", {}, name), h("dd", {}, value)]))),
    run.status === "succeeded" && h("section", { class: "app-stack" }, h("h2", {}, `Preguntas a las que les falta algún documento (${number(missed.length)})`),
      table("Preguntas incompletas", ["Pregunta", "Esperado", "Encontrado"], missed.map((r) => [r.query, documentsCell(r.relevant, []), documentsCell(r.found, r.relevant)]), "Ninguna.")));
}

async function comparisonPage(id, baseline) {
  const c = await get(`/evaluation-runs/${id}/comparison?baseline=${baseline}`);
  const verdict = (d) => (!c.enough || d.questions < 30 ? "Faltan preguntas" : d.low > 0 ? h("span", { class: "k-badge", "data-status": "success" }, "Mejora") : d.high < 0 ? h("span", { class: "k-badge", "data-status": "error" }, "Empeora") : "Sin diferencia clara");
  const cases = (title, items) => h("section", { class: "app-stack" }, h("h2", {}, `${title} (${number(items.length)})`),
    table(title, ["Pregunta", "Referencia", "Candidata", "nDCG"], items.map((i) => [i.query, documentsCell(i.baseline, i.relevant), documentsCell(i.candidate, i.relevant), signed(i.change)]), "Ninguna."));
  const latency = (run) => `${number(run.metrics.p95_milliseconds)} ms`;
  return h("div", { class: "app-stack" }, heading("Comparación"), h("p", {}, link(`/runs/${id}`, "← Volver a la ejecución")),
    h("dl", { class: "app-facts" }, h("dt", {}, "Referencia"), h("dd", {}, link(`/runs/${c.baseline.id}`, measured(c.baseline))), h("dt", {}, "Candidata"), h("dd", {}, link(`/runs/${c.candidate.id}`, measured(c.candidate)))),
    !c.enough && h("p", { class: "k-alert", "data-status": "warning" }, `Con ${number(c.candidate.total)} preguntas la diferencia puede ser casualidad. Usa 30 o más.`),
    c.warnings.map((text) => h("p", { class: "k-alert", "data-status": "warning" }, text)),
    table("Métricas", ["Métrica", "Referencia", "Candidata", "Diferencia", "Intervalo del 95 %", "Conclusión"], [
      ...[...METRICS.map(([name, text]) => [name, `${text}@${c.candidate.k}`]), ...ANSWERS].filter(([name]) => c.metrics[name]).map(([name, text]) => { const d = c.metrics[name]; return [text, score(d.baseline), score(d.candidate), signed(d.change), `${signed(d.low)} a ${signed(d.high)}`, verdict(d)]; }),
      ["Latencia p95", latency(c.baseline), latency(c.candidate), "", "", ""],
      ["Tokens de embeddings", number(c.baseline.usage.embedding_tokens), number(c.candidate.usage.embedding_tokens), "", "", ""],
    ], ""),
    cases("Mejoran", c.improved), cases("Empeoran", c.worsened));
}

// --- Documento ---------------------------------------------------------------------------

async function documentPage(id, page = "0") {
  const size = 50, offset = Number(page) * size;
  const [doc, chunks] = await Promise.all([get(`/documents/${id}`), get(`/documents/${id}/chunks?limit=${size}&offset=${offset}`)]);
  if (doc.versions.some((v) => ["queued", "processing"].includes(v.status))) again(2000);
  const latest = doc.versions[0];
  return h("div", { class: "app-stack" }, heading(doc.title, h("a", { class: "k-button", "data-variant": "secondary", href: `/api/v1/documents/${id}/file`, download: "" }, "Descargar original")),
    h("p", {}, link(`/bases/${doc.knowledge_base_id}`, "← Documentos de la base")),
    latest.error && h("div", { class: "k-alert app-stack", "data-status": "error" }, h("p", {}, latest.error), h("div", {}, button("Reintentar", async () => { await post(`/documents/${id}/retry`); route(); }))),
    (latest.warnings ?? []).map((w) => h("p", { class: "k-alert", "data-status": "warning" }, w)),
    card(null, h("dl", { class: "app-facts" }, [
      ["Estado", state(doc.status)], ["Identificador propio", doc.external_id ?? "—"], ["Dirección", doc.source_uri ?? "—"], ["Tipo", latest.media_type],
      ["Tamaño", `${number(Math.ceil(latest.size / 1024))} KB`], ["Páginas", latest.pages ?? "—"], ["Atributos", Object.keys(doc.attributes).length ? h("code", {}, JSON.stringify(doc.attributes)) : "—"], ["SHA-256", h("code", {}, latest.sha256)],
    ].map(([name, value]) => [h("dt", {}, name), h("dd", {}, value)])),
      form([field("Restringido a", "principals", { value: (doc.allowed_principals ?? []).join(", "), hint: "Identidades separadas por comas. Vacío: toda la base. Vale al momento." })], "Guardar acceso", async (data) => {
        const values = data.get("principals").split(",").map((v) => v.trim()).filter(Boolean);
        await request("PATCH", `/documents/${id}`, { allowed_principals: values.length ? values : null });
        say("Acceso guardado.");
      }, { variant: "secondary", extra: h("button", { class: "k-button", type: "button", "data-variant": "danger", onclick: confirmed(`¿Eliminar «${doc.title}»?`, "Deja de recuperarse al momento y se borra el archivo. No se puede deshacer.", "Eliminar documento", async () => { await request("DELETE", `/documents/${id}`); go(`/bases/${doc.knowledge_base_id}`); }) }, "Eliminar documento") })),
    doc.versions.length > 1 && card("Versiones", table("Versiones", ["N.º", "Estado", "Archivo", "Fecha"], doc.versions.map((v) => [v.number, state(v.status), h("a", { href: `/api/v1/documents/${id}/file?version_id=${v.id}`, download: "" }, v.filename), date(v.created_at)]), "")),
    h("section", { class: "app-stack" }, h("h2", {}, `Fragmentos (${number(chunks.total)})`), chunks.items.map((c) => h("article", { class: "k-card app-passage app-tight" },
      h("h3", {}, `#${c.ordinal + 1} `, c.headings.join(" › ")), h("p", { class: "app-muted" }, [c.page_start && `p. ${c.page_start}`, `caracteres ${number(c.char_start)}–${number(c.char_end)}`].filter(Boolean).join(" · ")),
      c.context && h("p", { class: "app-muted app-text" }, `Contexto añadido: ${c.context}`), h("p", { class: "app-text" }, c.text))),
      chunks.total > size && h("div", { class: "k-row" }, offset > 0 && link(`/documents/${id}/page/${Number(page) - 1}`, "Anteriores"), offset + size < chunks.total && link(`/documents/${id}/page/${Number(page) + 1}`, "Siguientes"))));
}

// --- Modelos, claves, trabajos y actividad -----------------------------------------------

async function modelsPage() {
  const { items } = await get("/connections");
  const probe = async (id) => { const r = await post(`/connections/${id}/test`); say(r.dimensions ? `Funciona: ${r.dimensions} dimensiones.` : r.reply === null ? "Funciona." : `Funciona. Respondió: ${r.reply || "(vacío)"}`); };
  return h("div", { class: "app-stack" }, heading("Modelos"),
    h("p", { class: "app-muted" }, "Cualquier servicio compatible con la API de OpenAI: OpenAI, Azure OpenAI, Ollama, vLLM o LM Studio."),
    table("Modelos", ["Nombre", "Uso", "Modelo", "Dirección", "Datos", "Acciones"], items.map((m) => [
      m.name, m.kind === "chat" ? "Respuestas" : m.kind === "rerank" ? "Reordenar" : ["Embeddings", h("span", { class: "app-muted" }, m.dimensions ? ` ${m.dimensions} dim.` : " sin probar")], h("code", {}, m.model), m.base_url === "builtin" ? "En KronRAG" : h("code", {}, m.base_url),
      h("span", { class: "k-badge", "data-status": m.boundary === "external" ? "warning" : null }, m.boundary === "external" ? "Salen fuera" : "Locales"),
      h("div", { class: "k-row" }, button("Probar", async () => { await probe(m.id); route(); }), button("Eliminar", confirmed(`¿Eliminar «${m.name}»?`, "Se borra también su credencial.", "Eliminar conexión", async () => { await request("DELETE", `/connections/${m.id}`); route(); }), { "data-variant": "danger" })),
    ]), "Todavía no hay ninguno."),
    !items.some((m) => m.base_url === "builtin") && h("div", { class: "k-alert app-stack" }, h("p", {}, "KronRAG trae un modelo de embeddings pequeño que funciona aquí mismo, sin cuenta ni servicio aparte. Otro mayor encuentra mejor."),
      h("div", {}, button("Usar el modelo incluido", async () => {
        const created = await post("/connections", { name: "Modelo incluido", kind: "embedding", base_url: "builtin", model: "multilingual-e5-small", boundary: "local" });
        try { await probe(created.id); } catch (error) { await request("DELETE", `/connections/${created.id}`); throw error; }
        route();
      }))),
    card("Conectar un modelo", form([
      h("div", { class: "k-grid" },
        field("Nombre", "name", { required: true, maxlength: 120 }), field("Uso", "kind", { options: [["embedding", "Embeddings"], ["chat", "Respuestas"], ["rerank", "Reordenar"]], hint: "Para reordenar hace falta que tenga /rerank, como llama.cpp, vLLM, Jina o Cohere." }),
        field("Dirección", "base_url", { type: "url", required: true, placeholder: "https://api.openai.com/v1", hint: "En Ollama, http://ollama:11434/v1." }), field("Modelo", "model", { required: true, placeholder: "text-embedding-3-small" }),
        field("Clave", "api_key", { type: "password", autocomplete: "off", hint: "Se guarda cifrada y no se vuelve a enseñar." }), field("El contenido", "boundary", { options: [["external", "Sale a un servicio externo"], ["local", "Se queda en mi infraestructura"]] })),
      h("details", {}, h("summary", {}, "Opciones de embeddings"), h("div", { class: "k-grid" }, field("Prefijo de consulta", "query_prefix", { placeholder: "query: ", hint: "Algunos modelos lo exigen, como E5." }), field("Prefijo de documento", "document_prefix", { placeholder: "passage: " }))),
    ], "Conectar y probar", async (data) => {
      const { query_prefix, document_prefix, api_key, ...rest } = Object.fromEntries(data);
      const created = await post("/connections", { ...rest, api_key: api_key || null, options: { query_prefix, document_prefix } });
      try { await probe(created.id); } catch (error) { say(`Guardado, pero la prueba falló: ${error.message}`, "error"); }
      route();
    })));
}

async function keysPage(page = "0") {
  const size = 50, offset = Number(page) * size;
  const [keys, bases] = await Promise.all([get(`/api-keys?limit=${size}&offset=${offset}`), allPages("/knowledge-bases")]);
  const shown = h("div", { class: "app-stack" }), list = h("div", { class: "app-stack" });
  const fill = ({ items, total }) => list.replaceChildren(table("Claves de API", ["Nombre", "Clave", "Alcances", "Bases", "Último uso", "Acciones"], items.map((k) => [
      k.name, h("code", {}, `${k.prefix}_…`), k.scopes.join(", "), k.scopes.includes("bases:manage") && !k.scopes.includes("admin") ? "Propias" : k.knowledge_base_ids ? k.knowledge_base_ids.length : "Todas", date(k.last_used_at),
      k.revoked_at ? h("span", { class: "k-badge" }, "Revocada") : button("Revocar", confirmed(`¿Revocar «${k.name}»?`, "Las aplicaciones que la usan dejarán de funcionar al momento.", "Revocar clave", async () => { await request("DELETE", `/api-keys/${k.id}`); route(); }), { "data-variant": "danger" }),
    ]), "Todavía no hay ninguna."), pageLinks("/keys", offset, size, total));
  fill(keys);
  return h("div", { class: "app-stack" }, heading("Claves de API"), shown, list,
    card("Crear una clave", form([
      field("Nombre", "name", { required: true, maxlength: 120, placeholder: "Web de soporte" }),
      h("fieldset", { class: "app-tight" }, h("legend", {}, "Puede"), SCOPES.map(([value, text]) => check(text, "scopes", value === "search", value))),
      bases.total > 0 && h("fieldset", { class: "app-tight" }, h("legend", {}, "Solo en estas bases"), h("span", { class: "app-muted" }, "Ninguna marcada: todas, también las que se creen después. Si tiene bases:manage sin admin, solo las que cree esa clave; no marques ninguna."), bases.items.map((b) => check(b.name, "bases", false, b.id))),
    ], "Crear clave", async (data, element) => {
      const limited = data.getAll("bases");
      const created = await post("/api-keys", { name: data.get("name"), scopes: data.getAll("scopes"), knowledge_base_ids: limited.length ? limited : null });
      element.reset();
      const example = `curl ${location.origin}/api/v1/search \\\n  -H "Authorization: Bearer $KRONRAG_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{"query": "…", "knowledge_base_ids": ["${limited[0] ?? bases.items[0]?.id ?? "…"}"]}'`;
      shown.replaceChildren(h("div", { class: "k-alert app-stack", "data-status": "success" }, h("p", {}, "Copia la clave ahora: no se vuelve a enseñar."), h("code", { class: "app-code" }, created.secret),
        h("div", {}, button("Copiar", async () => { await navigator.clipboard.writeText(created.secret); say("Copiada."); })), h("pre", { class: "app-code", tabindex: "0" }, example)));
      shown.scrollIntoView();
      fill(await get(`/api-keys?limit=${size}&offset=${offset}`));
    })));
}

async function privacyPage() {
  const [identities, kept] = await Promise.all([get("/identities"), get("/retention")]);
  return h("div", { class: "app-stack" }, heading("Privacidad"),
    card("Cuánto se guardan los registros", form([
      h("div", { class: "k-grid" },
        daysField("Días de consultas, trabajos y evaluaciones", "activity_days", kept.activity_days, "Vacío: siempre."),
        daysField("Días de actividad", "audit_days", kept.audit_days, "Quién cambió qué. Vacío: siempre.")),
      h("p", { class: "app-muted" }, "Se aplica una vez al día y lo borrado no se recupera. Los documentos tienen su plazo en la configuración de cada base."),
    ], "Guardar plazos", async (data) => {
      await request("PUT", "/retention", { activity_days: days(data.get("activity_days")), audit_days: days(data.get("audit_days")) });
      say("Guardado."); route();
    })),
    h("section", { class: "app-stack" }, h("h2", {}, "Quién pregunta"),
      h("p", { class: "app-muted" }, "Un KronIAM que comprueba el token de cada persona. Después, elige en la configuración de la base que lo exija."),
      table("Fuentes de identidad", ["Nombre", "Emisor", "Audiencia", "Acciones"], identities.items.map((i) => [
        i.name, h("code", {}, i.issuer), h("code", {}, i.audience),
        h("div", { class: "k-row" }, button("Probar", async () => { await post(`/identities/${i.id}/test`); say("KronIAM responde y acepta el cliente."); }),
          button("Eliminar", confirmed(`¿Eliminar «${i.name}»?`, "Se borra también su secreto.", "Eliminar", async () => { await request("DELETE", `/identities/${i.id}`); route(); }), { "data-variant": "danger" })),
      ]), "Todavía no hay ninguna.")),
    card("Registrar un KronIAM", form([
      h("div", { class: "k-grid" },
        field("Nombre", "name", { required: true, maxlength: 120 }), field("Emisor", "issuer", { type: "url", required: true, placeholder: "https://id.example.org", hint: "La URL pública de KronIAM." }),
        field("Dirección interna", "server_url", { type: "url", placeholder: "http://kroniam:8000", hint: "Opcional. Por dónde lo alcanza KronRAG, si no es la pública." })),
      h("div", { class: "k-grid" },
        field("Identificador del cliente", "client_id", { required: true, autocomplete: "off", hint: "Un cliente de tipo API, en la misma aplicación que inicia la sesión." }), field("Secreto del cliente", "client_secret", { type: "password", required: true, autocomplete: "off", hint: "Se guarda cifrado y no se vuelve a enseñar." })),
      h("div", { class: "k-grid" },
        field("Audiencia", "audience", { required: true, hint: "El identificador de recurso de esa aplicación." }), field("Organización", "tenant", { required: true, hint: "Su identificador en KronIAM. A las personas de otra no se les responde." })),
    ], "Registrar y probar", async (data) => {
      const { server_url, ...rest } = Object.fromEntries(data);
      const created = await post("/identities", { ...rest, server_url: server_url || null });
      try { await post(`/identities/${created.id}/test`); say("KronIAM responde y acepta el cliente."); } catch (error) { say(`Guardado, pero la prueba falló: ${error.message}`, "error"); }
      route();
    })));
}

async function jobsPage() {
  const { items } = await get("/jobs?limit=100");
  if (items.some((j) => ["queued", "running"].includes(j.status))) again(3000);
  const kinds = { ingest: "Procesar documento", reindex: "Reindexar", purge: "Borrar archivos", evaluate: "Evaluar", retain: "Borrar lo vencido" };
  return h("div", { class: "app-stack" }, heading("Trabajos"),
    table("Trabajos", ["Trabajo", "Estado", "Intentos", "Creado", "Detalle", "Acción"], items.map((j) => [
      kinds[j.kind] ?? j.kind, state(j.status), j.attempts, date(j.created_at),
      j.error ?? (j.progress.documents ? `${number(j.progress.documents)} documentos` : ""),
      j.status === "queued" && ["ingest", "reindex", "evaluate"].includes(j.kind) && !j.payload.reprocess
        ? button("Cancelar", confirmed("¿Cancelar este trabajo?", "No se ejecutará; si ya empezó, no se puede interrumpir.", "Cancelar trabajo", async () => {
          await post(`/jobs/${j.id}/cancel`); say("Trabajo cancelado."); route();
        }), { "data-variant": "danger" }) : "—",
    ]), "Todavía no hay ninguno."));
}

async function auditPage() {
  const { items } = await get("/audit?limit=200");
  return h("div", { class: "app-stack" }, heading("Actividad"), h("p", { class: "app-muted" }, "Los últimos 200 cambios."),
    table("Actividad", ["Fecha", "Acción", "Quién", "Sobre", "Detalle"], items.map((e) => [date(e.created_at), h("code", {}, e.action), h("code", {}, e.actor), h("code", {}, e.target), h("code", {}, Object.keys(e.detail).length ? JSON.stringify(e.detail) : "")]), "Todavía no hay cambios."));
}

// --- Rutas -------------------------------------------------------------------------------

const ROUTES = [
  [/^\/setup(?:\/([\w-]+))?$/, setupPage, true], [/^\/login$/, loginPage, true], [/^\/$/, homePage],
  [/^\/bases$/, basesPage], [/^\/bases\/page\/(\d+)$/, basesPage], [/^\/bases\/new$/, newBasePage], [/^\/bases\/([\w-]+)$/, documentsPage], [/^\/bases\/([\w-]+)\/page\/(\d+)$/, documentsPage],
  [/^\/bases\/([\w-]+)\/try$/, tryPage], [/^\/bases\/([\w-]+)\/settings$/, settingsPage], [/^\/bases\/([\w-]+)\/evaluate$/, evaluatePage], [/^\/runs\/([\w-]+)$/, runPage], [/^\/runs\/([\w-]+)\/vs\/([\w-]+)$/, comparisonPage],
  [/^\/documents\/([\w-]+)$/, documentPage], [/^\/documents\/([\w-]+)\/page\/(\d+)$/, documentPage],
  [/^\/models$/, modelsPage], [/^\/keys$/, keysPage], [/^\/keys\/page\/(\d+)$/, keysPage], [/^\/privacy$/, privacyPage], [/^\/jobs$/, jobsPage], [/^\/audit$/, auditPage],
];
const MENU = [["/", "Inicio"], ["/bases", "Bases"], ["/models", "Modelos"], ["/keys", "Claves de API"], ["/privacy", "Privacidad"], ["/jobs", "Trabajos"], ["/audit", "Actividad"]];

let me = null, timer = null, visit = 0;
/** Vuelve a cargar la página cuando algo está en marcha, salvo que se esté escribiendo. */
function again(milliseconds) {
  const current = visit;
  timer = setTimeout(() => {
    if (current !== visit) return;
    const busy = document.querySelector("dialog[open]") || [...main.querySelectorAll("input, textarea")].some((i) => i === document.activeElement || (i.type === "file" && i.files.length));
    if (busy) again(milliseconds); else route({ quiet: true });
  }, milliseconds);
}

async function start() {
  me = await get("/me").catch((error) => { if (error.status === 401) return null; throw error; });
  const theme = button("Cambiar tema", () => { const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = next; localStorage.setItem("theme", next); });
  document.getElementById("account").replaceChildren(...[
    me && h("span", { class: "app-muted" }, `${me.name} · ${me.organization}`), theme,
    me && button("Salir", async () => { await request("DELETE", "/session"); me = null; await start(); go("/login"); }),
  ].filter(Boolean));
}

async function route({ quiet = false } = {}) {
  clearTimeout(timer);
  const current = ++visit;
  const path = location.hash.slice(1) || "/";
  const found = ROUTES.map(([pattern, page, open]) => [path.match(pattern), page, open]).find(([match]) => match);
  if (!found) return go("/");
  const [match, page, open] = found;
  if (!me && !open) return go("/login");
  nav.hidden = !me;
  document.getElementById("shell").toggleAttribute("data-alone", !me);
  nav.replaceChildren(...MENU.map(([href, text]) => h("a", { href: `#${href}`, "aria-current": (href === "/" ? path === "/" : path.startsWith(href)) ? "page" : null }, text)), h("a", { href: "/api/docs", target: "_blank", rel: "noopener" }, "API"));
  if (!quiet) main.setAttribute("aria-busy", "true");
  let content;
  try {
    content = await page(...match.slice(1).filter((part) => part !== undefined));
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) { me = null; await start(); return go("/login"); }
    content = h("div", { class: "app-stack" }, heading("No se pudo cargar"), h("p", { class: "k-alert", "data-status": "error" }, error.message), h("div", {}, button("Reintentar", () => route())));
  }
  main.removeAttribute("aria-busy");
  // Otra navegación llegó antes: esta ya no interesa.
  if (current !== visit || !content) return;
  main.replaceChildren(content);
  const title = main.querySelector("h1");
  document.title = `${title?.textContent ?? "KronRAG"} · KronRAG`;
  if (!quiet) { title?.focus({ preventScroll: true }); scrollTo(0, 0); }
}

document.getElementById("skip").addEventListener("click", (event) => { event.preventDefault(); main.focus(); });
addEventListener("hashchange", () => route());
await start();
await route();
