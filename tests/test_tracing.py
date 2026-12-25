"""Una consulta se sigue desde la aplicación que llama hasta PostgreSQL, sin su contenido."""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from kronrag.core import tracing
from kronrag.core.config import settings

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
CALLER = "00f067aa0ba902b7"
HEADERS = {"traceparent": f"00-{TRACE}-{CALLER}-01"}
TEXT = "# Título zafiro\n\nLa garantía esmeralda dura tres años y la firma Ximena Topacio."
QUESTION = "¿Cuánto dura la garantía esmeralda de Obsidiana?"
SECRETS = ("zafiro", "esmeralda", "Topacio", "Obsidiana", "krag_", "una-clave-de-modelo")


class Collector:
    """Recibe OTLP como lo haría un recolector de verdad, y guarda los bytes."""

    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.headers: list[dict[str, str]] = []
        self.status = 200

    def spans(self) -> list:
        found = []
        for body in self.bodies:
            for resource in ExportTraceServiceRequest.FromString(body).resource_spans:
                for scope in resource.scope_spans:
                    found += scope.spans
        return found

    def tree(self, trace: str = TRACE) -> dict[str, list[str]]:
        """Nombre de cada tramo de una traza, con el camino de sus padres."""
        mine = {s.span_id: s for s in self.spans() if s.trace_id.hex() == trace}
        paths: dict[str, list[str]] = {}
        for span in mine.values():
            path, above = [], span.parent_span_id
            while above in mine:
                path.append(mine[above].name)
                above = mine[above].parent_span_id
            paths.setdefault(span.name, path)
        return paths


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch) -> Iterator[Collector]:
    fake = Collector()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            fake.headers.append({**self.headers, "path": self.path})
            fake.bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(fake.status)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings(), "otlp_endpoint", f"http://127.0.0.1:{server.server_port}")
    tracing.start()
    yield fake
    tracing.stop()
    server.shutdown()
    server.server_close()


def attributes(span) -> dict:
    kinds = {"string_value", "int_value", "bool_value", "double_value"}
    return {
        item.key: getattr(item.value, item.value.WhichOneof("value"))
        for item in span.attributes
        if item.value.WhichOneof("value") in kinds
    }


@pytest.fixture
def ready(api, provider, work):
    embeddings = api.connection(provider, api_key="una-clave-de-modelo")
    chat, rerank = api.connection(provider, "chat"), api.connection(provider, "rerank")
    base = api.base(embedding_id=embeddings, chat_id=chat, rerank_id=rerank)
    api.text(base, TEXT, external_id="topacio-1")
    work()
    return base


def test_a_question_is_followed_from_the_caller_to_postgresql(api, ready, collector):
    body = {"query": QUESTION, "knowledge_base_ids": [ready], "retrieval": {"rerank": 5}}
    found = api("POST", "/answers", json=body, headers=HEADERS)
    assert found["status"] == "grounded"
    tracing.stop()

    tree = collector.tree()
    request = "POST /api/v1/answers"
    assert tree[request] == []
    assert tree["retrieval"] == [request]
    assert tree["embeddings falso"] == ["embedding", "retrieval", request]
    assert tree["rerank falso"] == ["rerank", "retrieval", request]
    assert tree["chat falso"] == [request]
    # Hasta la base de datos: la búsqueda de cada etapa es una sentencia con su nombre.
    under = [path for name, path in tree.items() if name.startswith("SELECT")]
    spans = {s.span_id: s for s in collector.spans()}
    statements = [s for s in spans.values() if attributes(s).get("db.system.name")]
    parents = {spans[s.parent_span_id].name for s in statements if s.parent_span_id in spans}
    assert {"semantic", "lexical", "retrieval"} <= parents
    assert under

    by_name = {span.name: span for span in spans.values()}
    # El tramo de quien llamó es el padre: su traza y la nuestra son la misma.
    assert by_name[request].parent_span_id.hex() == CALLER
    retrieval = attributes(by_name["retrieval"])
    assert retrieval["gen_ai.operation.name"] == "retrieval"
    assert retrieval["kronrag.retrieval.results"] == 1
    listed = {item.key: item.value for item in by_name["retrieval"].attributes}
    assert [v.int_value for v in listed["kronrag.configuration.versions"].array_value.values] == [1]
    document = listed["gen_ai.retrieval.documents"].array_value.values[0].kvlist_value.values
    shown = {item.key: item.value for item in document}
    assert shown["id"].string_value == found["citations"][0]["chunk_ids"][0]
    assert attributes(by_name["chat falso"])["gen_ai.usage.input_tokens"] == 50
    assert attributes(by_name[request])["http.response.status_code"] == 200


def test_neither_the_question_nor_the_text_leave(api, provider, work, collector):
    embeddings = api.connection(provider, api_key="una-clave-de-modelo")
    chat = api.connection(provider, "chat")
    base = api.base(embedding_id=embeddings, chat_id=chat)
    api.text(base, TEXT, external_id="topacio-1", attributes={"área": "Topacio"})
    work()
    body = {"query": QUESTION, "knowledge_base_ids": [base], "filters": {"área": "Topacio"}}
    api("POST", "/answers", json=body, headers=HEADERS)
    # Un fallo no cuenta más de la cuenta: los mensajes de error pueden citar contenido.
    provider.failures = [500] * 3
    api("POST", "/answers", 502, json=body, headers=HEADERS)
    api("GET", "/documents/Obsidiana?esmeralda=1", 422, headers=HEADERS)
    tracing.stop()

    everything = b"".join(collector.bodies)
    assert len(collector.spans()) > 20
    for secret in SECRETS:
        assert secret.encode() not in everything, secret


def test_a_document_is_followed_to_its_ingestion(api, work, collector):
    base = api.base()
    body = {"text": TEXT, "format": "markdown"}
    path = f"/knowledge-bases/{base}/documents/text"
    accepted = api("POST", path, 202, json=body, headers=HEADERS)
    assert "traceparent" not in str(api("GET", "/jobs")["items"])
    work()
    tracing.stop()

    job = next(span for span in collector.spans() if span.name == "ingest")
    # Es otra traza, enlazada: puede empezar mucho después de responder.
    assert job.trace_id.hex() != TRACE
    assert [link.trace_id.hex() for link in job.links] == [TRACE]
    described = attributes(job)
    assert described["kronrag.document_version.id"]
    assert described["kronrag.job.attempt"] == 1
    tree = collector.tree(job.trace_id.hex())
    assert tree["extract"] == tree["chunk"] == tree["publish"] == ["ingest"]
    assert tree["INSERT chunk"] == ["publish", "ingest"]
    assert api("GET", f"/documents/{accepted['document']['id']}")["status"] == "ready"


def test_a_broken_collector_does_not_break_anything(api, ready, collector, caplog):
    collector.status = 503
    assert api.search(ready, QUESTION)
    tracing.stop()
    (warning,) = [record for record in caplog.records if record.name == "kronrag.tracing"]
    assert warning.reason == "HTTP 503"


def test_the_error_says_its_code_and_nothing_else(api, ready, provider, collector):
    provider.failures = [401] * 2
    body = {"query": QUESTION, "knowledge_base_ids": [ready], "retrieval": {"mode": "semantic"}}
    api("POST", "/search", 502, json=body, headers=HEADERS)
    tracing.stop()
    span = next(span for span in collector.spans() if span.name == "retrieval")
    assert span.status.code == 2
    assert span.status.message == ""
    assert attributes(span)["error.type"] == "provider_error"
    assert not span.events


def test_probes_and_an_idle_queue_leave_no_trace(client, work, collector):
    client.get("/health/live")
    client.get("/health/ready")
    work()
    tracing.stop()
    assert collector.spans() == []


def test_without_a_collector_there_are_no_traces(api, ready):
    tracing.start()
    assert api.search(ready, QUESTION)
    assert tracing.carrier() is None
    assert tracing.trace_id() == ""


def test_the_collector_may_be_private_and_nothing_else(monkeypatch):
    import httpx

    from kronrag.core import net
    from kronrag.core.errors import BlockedAddress

    monkeypatch.setattr(settings(), "otlp_endpoint", "http://127.0.0.1:4318")
    assert net.resolve(httpx.URL("http://127.0.0.1:4318/v1/traces"), "telemetry") == "127.0.0.1"
    for other in ("http://127.0.0.1:5432/", "http://10.0.0.1:4318/"):
        with pytest.raises(BlockedAddress):
            net.resolve(httpx.URL(other), "telemetry")
    # Ni aunque alguien la configure: son las credenciales de la máquina.
    monkeypatch.setattr(settings(), "otlp_endpoint", "http://169.254.169.254")
    with pytest.raises(BlockedAddress):
        net.resolve(httpx.URL("http://169.254.169.254/v1/traces"), "telemetry")


def test_the_logs_carry_the_trace(api, ready, collector):
    import json
    import logging

    from kronrag.core.logs import JsonFormatter

    with tracing.span("x"):
        record = logging.makeLogRecord({"msg": "hola"})
        line = json.loads(JsonFormatter().format(record))
        assert line["trace_id"] == tracing.trace_id() != ""
