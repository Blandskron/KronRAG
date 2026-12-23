// Una respuesta con citas, según se escribe.
const { KRONRAG_URL = "http://localhost:8060", KRONRAG_API_KEY, KRONRAG_BASE } = process.env;

const response = await fetch(`${KRONRAG_URL}/api/v1/answers`, {
  method: "POST",
  headers: { Authorization: `Bearer ${KRONRAG_API_KEY}`, "Content-Type": "application/json" },
  body: JSON.stringify({
    query: process.argv[2] ?? "¿Cuál es el plazo de devolución?",
    knowledge_base_ids: [KRONRAG_BASE],
    stream: true,
  }),
});
if (!response.ok) throw new Error((await response.json()).detail);

let pending = "";
for await (const part of response.body.pipeThrough(new TextDecoderStream())) {
  pending += part;
  const events = pending.split("\n\n");
  pending = events.pop();
  for (const event of events) {
    const [name, data] = event.split("\n").map((line) => line.slice(line.indexOf(": ") + 2));
    const value = JSON.parse(data);
    if (name === "delta") process.stdout.write(value.text);
    if (name === "error") throw new Error(value.detail);
    if (name === "done") {
      // «grounded»: cita lo recuperado. «no_evidence»: los documentos no lo dicen.
      console.log(`\n\nEstado: ${value.status}`);
      for (const c of value.citations) console.log(`[${c.number}] ${c.title}`);
    }
  }
}
