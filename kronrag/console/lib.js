// Piezas comunes. Todo texto entra como texto: aquí no se usa innerHTML.

export function h(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name === "value") node.value = value;
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

export class ApiError extends Error {
  constructor(status, problem) {
    const fields = (problem.errors ?? []).map((e) => `${e.field}: ${e.message}`).join(" · ");
    super(fields || problem.detail || `Error ${status}`);
    this.status = status;
    this.code = problem.code;
  }
}

export async function request(method, path, body, options = {}) {
  const headers = { "X-KronRAG-Console": "1", ...options.headers };
  if (body !== undefined && !(body instanceof FormData)) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers,
      body: body === undefined || body instanceof FormData ? body : JSON.stringify(body),
      signal: options.signal,
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(0, { detail: "No se pudo conectar con KronRAG." });
  }
  if (!response.ok) throw new ApiError(response.status, await response.json().catch(() => ({})));
  if (options.raw) return response;
  return response.status === 204 ? null : response.json();
}

export const get = (path) => request("GET", path);
export const post = (path, body = {}) => request("POST", path, body);

let toastTimer;
export function say(message, status = "success") {
  const box = document.getElementById("live");
  box.replaceChildren(h("p", { class: "k-alert", "data-status": status }, message));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.replaceChildren(), 5000);
}

const STATES = {
  ready: ["Listo", "success"], active: ["Activo", "success"], succeeded: ["Hecho", "success"],
  grounded: ["Con citas", "success"], processing: ["En proceso", null], queued: ["En cola", null],
  running: ["En curso", null], building: ["Construyendo", null], superseded: ["Sustituida", null],
  cancelled: ["Cancelado", "warning"], failed: ["Falló", "error"], unverified: ["Sin citas", "warning"], no_evidence: ["Sin evidencia", "warning"],
};
export function state(name) {
  const [label, status] = STATES[name] ?? [name, null];
  return h("span", { class: "k-badge", "data-status": status }, label);
}

export const date = (value) => (value ? new Date(value).toLocaleString("es", { dateStyle: "medium", timeStyle: "short" }) : "—");
export const number = (value) => (value ?? 0).toLocaleString("es");

let fields = 0;
/** Campo con su etiqueta. `options` lo convierte en lista. */
export function field(label, name, { hint, options, type = "text", value, rows, ...rest } = {}) {
  const id = `f${++fields}`;
  const described = hint ? `${id}h` : undefined;
  const common = { id, name, class: "k-input", "aria-describedby": described, ...rest };
  let control;
  if (options) {
    control = h("select", common, options.map(([key, text]) => h("option", { value: key }, text)));
    control.value = value ?? options[0]?.[0] ?? "";
  } else if (rows) control = h("textarea", { ...common, rows, value: value ?? "" });
  else control = h("input", { ...common, type, value: value ?? "" });
  return h("div", { class: "k-field" }, h("label", { for: id }, label), control, hint && h("span", { id: described, class: "app-muted" }, hint));
}

export function check(label, name, checked = false, value = "on") {
  return h("label", { class: "app-check" }, h("input", { type: "checkbox", class: "k-check", name, value, checked }), h("span", {}, label));
}

/** Formulario que enseña su error junto al botón y no se envía dos veces. */
export function form(children, label, submit, { variant, extra } = {}) {
  const problem = h("p", { role: "alert", "data-status": "error" });
  const button = h("button", { class: "k-button", type: "submit", "data-variant": variant }, label);
  return h("form", {
    class: "app-stack",
    onsubmit: async (event) => {
      event.preventDefault();
      problem.replaceChildren();
      button.disabled = true;
      try {
        await submit(new FormData(event.target), event.target);
      } catch (error) {
        if (error.status === 401 && error.code === "session_expired") throw error;
        problem.replaceChildren(error.message);
      } finally {
        button.disabled = false;
      }
    },
  }, children, problem, h("div", { class: "k-row" }, button, extra));
}

export function table(caption, columns, rows, empty) {
  if (!rows.length) return h("p", { class: "app-muted" }, empty);
  return h("div", { class: "app-scroll", tabindex: "0", role: "region", "aria-label": caption },
    h("table", { class: "k-table" },
      h("thead", {}, h("tr", {}, columns.map((c) => h("th", { scope: "col" }, c)))),
      h("tbody", {}, rows.map((cells) => h("tr", {}, cells.map((cell) => h("td", {}, cell)))))));
}

export const card = (title, ...children) => h("section", { class: "k-card app-stack" }, title && h("h2", {}, title), children);

export function button(label, action, attributes = {}) {
  return h("button", {
    class: "k-button", type: "button", "data-variant": "secondary", "data-size": "small", ...attributes,
    onclick: async (event) => {
      const target = event.currentTarget;
      target.disabled = true;
      try { await action(); } catch (error) { say(error.message, "error"); } finally { target.disabled = false; }
    },
  }, label);
}

/** Confirma lo irreversible y dice qué se pierde. */
export function confirmed(title, detail, label, action) {
  return () => new Promise((resolve) => {
    const dialog = h("dialog", { class: "k-dialog", "aria-labelledby": "dt" },
      h("div", { class: "app-stack" }, h("h2", { id: "dt" }, title), h("p", {}, detail),
        h("div", { class: "k-row" },
          h("button", { class: "k-button", type: "button", "data-variant": "danger", onclick: () => dialog.close("yes") }, label),
          h("button", { class: "k-button", type: "button", "data-variant": "secondary", autofocus: true, onclick: () => dialog.close() }, "Cancelar"))));
    dialog.addEventListener("close", async () => {
      dialog.remove();
      try { if (dialog.returnValue === "yes") await action(); } catch (error) { say(error.message, "error"); }
      resolve();
    });
    document.body.append(dialog);
    dialog.showModal();
  });
}
