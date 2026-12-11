"""Mocked API and service tests for safe natural-language graph exploration."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from google.genai.errors import APIError
from pydantic import ValidationError

from app.config import Settings
from app.main import create_app
from app.models.ai_models import (
    AIExplanation,
    AIIntent,
)
from app.models.graph_models import (
    GraphEdge,
    GraphMeta,
    GraphNode,
    GraphResponse,
    ImpactGroup,
    ImpactMeta,
    ImpactNode,
    ImpactResponse,
    ImpactSummary,
)
from app.services.ai_service import (
    AIConfigurationError,
    AIProviderRateLimitError,
    AIProviderResponseError,
    AIProviderTimeoutError,
    AIService,
    GeminiGateway,
    ModelGateway,
)


def graph_node(node_id: str, name: str, label: str = "Program") -> GraphNode:
    level = {
        "Application": "application",
        "Program": "program",
        "DatabaseTable": "database",
    }[label]
    return GraphNode(
        id=node_id,
        source_id_type="domain",
        labels=[label],
        display_label=name,
        properties={"id": node_id, "name": name, "description": f"About {name}."},
        abstraction_level=1 if label == "Application" else 2,
        level=level,
    )


TARGET = graph_node("prog:BILLCALC", "BILLCALC")
CALLER = graph_node("prog:FEEPOST", "FEEPOST")
TABLE = graph_node("tbl:INVOICE_HEADER", "INVOICE_HEADER", "DatabaseTable")
CALL_EDGE = GraphEdge(
    id="feepost-calls-billcalc",
    source=CALLER.id,
    target=TARGET.id,
    type="CALLS",
    category="dependency",
    properties={},
)
WRITE_EDGE = GraphEdge(
    id="billcalc-writes-invoice",
    source=TARGET.id,
    target=TABLE.id,
    type="WRITES",
    category="dependency",
    properties={},
)


def graph_response(nodes: list[GraphNode], edges: list[GraphEdge]) -> GraphResponse:
    return GraphResponse(
        nodes=nodes,
        edges=edges,
        meta=GraphMeta(
            total_nodes=len(nodes),
            total_edges=len(edges),
            truncated=False,
            has_more=False,
            limit=100,
            elapsed_ms=1.5,
        ),
    )


class FakeNeo4jService:
    is_connected = True


class FakeGraphService:
    def __init__(self) -> None:
        self.nodes = [TARGET, CALLER, TABLE]
        self.edges = [CALL_EDGE, WRITE_EDGE]
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def search(self, query: str, limit: int, labels: list[str] | None = None) -> GraphResponse:
        self.calls.append(("search", (query, limit), {"labels": labels}))
        query_lower = query.casefold()
        nodes = [
            node
            for node in self.nodes
            if query_lower in node.display_label.casefold()
            and (labels is None or any(label in node.labels for label in labels))
        ][:limit]
        return graph_response(nodes, [])

    def overview(self, limit: int) -> GraphResponse:
        self.calls.append(("overview", (limit,), {}))
        return graph_response(self.nodes[:limit], self.edges[:limit])

    def drilldown(self, node_id: str, limit: int) -> GraphResponse | None:
        self.calls.append(("drilldown", (node_id, limit), {}))
        return self._around(node_id, limit)

    def expand(
        self,
        node_id: str,
        limit: int,
        labels: list[str] | None = None,
        relationship_types: list[str] | None = None,
        direction: str | None = None,
    ) -> GraphResponse | None:
        self.calls.append(
            (
                "expand",
                (node_id, limit),
                {
                    "labels": labels,
                    "relationship_types": relationship_types,
                    "direction": direction,
                },
            )
        )
        graph = self._around(node_id, limit)
        if graph is None:
            return None
        edges = [
            edge
            for edge in graph.edges
            if (relationship_types is None or edge.type in relationship_types)
            and (
                direction is None
                or (direction == "incoming" and edge.target == node_id)
                or (direction == "outgoing" and edge.source == node_id)
            )
        ]
        node_ids = {node_id}
        node_ids.update(edge.source for edge in edges)
        node_ids.update(edge.target for edge in edges)
        nodes = [
            node
            for node in graph.nodes
            if node.id in node_ids
            and (node.id == node_id or labels is None or any(label in node.labels for label in labels))
        ]
        return graph_response(nodes, edges)

    def _around(self, node_id: str, limit: int) -> GraphResponse | None:
        target = next((node for node in self.nodes if node.id == node_id), None)
        if target is None:
            return None
        edges = [
            edge for edge in self.edges if edge.source == node_id or edge.target == node_id
        ][:limit]
        node_ids = {node_id}
        node_ids.update(edge.source for edge in edges)
        node_ids.update(edge.target for edge in edges)
        nodes = [node for node in self.nodes if node.id in node_ids]
        for edge in edges:
            edge.direction = "outgoing" if edge.source == node_id else "incoming"
        return graph_response(nodes, edges)


class FakeImpactService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def analyze(self, node_id: str, depth: int) -> ImpactResponse | None:
        self.calls.append((node_id, depth))
        if node_id != TARGET.id:
            return None
        upstream = ImpactNode(**CALLER.model_dump(), hop_distance=1, impact_direction="upstream")
        downstream = ImpactNode(**TABLE.model_dump(), hop_distance=2, impact_direction="downstream")
        return ImpactResponse(
            target=TARGET,
            upstream=ImpactGroup(nodes=[upstream], edges=[CALL_EDGE]),
            downstream=ImpactGroup(nodes=[downstream], edges=[WRITE_EDGE]),
            summary=ImpactSummary(
                upstream_count=1,
                downstream_count=1,
                total_affected_nodes=2,
                max_depth=depth,
            ),
            meta=ImpactMeta(
                requested_depth=depth,
                truncated=False,
                result_limit=100,
                elapsed_ms=2.0,
            ),
        )


class FakeGateway:
    def __init__(
        self,
        intent: AIIntent,
        explanation: AIExplanation | None = None,
        error: Exception | None = None,
    ) -> None:
        self.intent = intent
        self.explanation = explanation or AIExplanation(
            explanation="FEEPOST calls BILLCALC.",
            suggested_follow_up_questions=["Show downstream dependencies of BILLCALC"],
        )
        self.error = error
        self.closed = False
        self.explain_calls = 0

    def interpret(self, question: str, selected_node: GraphNode | None) -> AIIntent:
        if self.error:
            raise self.error
        return self.intent

    def explain(self, question, intent, nodes, edges, truncated) -> AIExplanation:
        self.explain_calls += 1
        return self.explanation

    def close(self) -> None:
        self.closed = True


def make_service(
    intent: AIIntent,
    *,
    api_key: str = "test-key",
    gateway: ModelGateway | None = None,
) -> tuple[AIService, FakeGraphService, FakeImpactService, ModelGateway]:
    graph_service = FakeGraphService()
    impact_service = FakeImpactService()
    selected_gateway = gateway or FakeGateway(intent)
    service = AIService(
        Settings(_env_file=None, GEMINI_API_KEY=api_key, MAX_QUERY_LIMIT=25),
        FakeNeo4jService(),  # type: ignore[arg-type]
        model_gateway_factory=lambda _settings: selected_gateway,
        graph_service=graph_service,  # type: ignore[arg-type]
        impact_service=impact_service,  # type: ignore[arg-type]
    )
    return service, graph_service, impact_service, selected_gateway


def api_client(service: AIService) -> TestClient:
    app = create_app(
        settings=Settings(_env_file=None, GEMINI_API_KEY="test-key"),
        neo4j_service=FakeNeo4jService(),  # type: ignore[arg-type]
        ai_service=service,
    )
    return TestClient(app)


def test_search_intent_returns_normalized_graph_and_calls_explainer() -> None:
    intent = AIIntent(operation="search_nodes", search_term="BILLCALC")
    service, graph, _impact, gateway = make_service(intent)

    result = service.query("Find BILLCALC")

    assert result.success is True
    assert [node.id for node in result.nodes] == [TARGET.id]
    assert result.explanation == "FEEPOST calls BILLCALC."
    assert result.meta.operation == "search_nodes"
    assert graph.calls[0][0] == "search"
    assert gateway.explain_calls == 1
    assert gateway.closed is True


@pytest.mark.parametrize(
    ("intent", "expected_operation"),
    [
        (AIIntent(operation="explore_node", target_node_name="BILLCALC"), "drilldown"),
        (AIIntent(operation="explain_node", target_node_name="BILLCALC"), "expand"),
    ],
)
def test_node_intents_resolve_names_to_actual_database_nodes(
    intent: AIIntent, expected_operation: str
) -> None:
    service, graph, _impact, _gateway = make_service(intent)

    result = service.query("Explore BILLCALC")

    assert result.interpreted_intent.target_node_name == TARGET.display_label
    assert result.nodes[0].id == TARGET.id
    assert any(call[0] == expected_operation for call in graph.calls)


@pytest.mark.parametrize(
    ("operation", "expected_direction", "expected_edge"),
    [
        ("find_upstream", "upstream", CALL_EDGE.id),
        ("find_downstream", "downstream", WRITE_EDGE.id),
    ],
)
def test_directional_impact_uses_existing_impact_service(
    operation: str,
    expected_direction: str,
    expected_edge: str,
) -> None:
    service, _graph, impact, _gateway = make_service(
        AIIntent(operation=operation, target_node_name="BILLCALC", depth=3)
    )

    result = service.query("Show dependencies of BILLCALC")

    assert impact.calls == [(TARGET.id, 3)]
    assert result.meta.requested_depth == 3
    assert {edge.id for edge in result.edges} == {expected_edge}
    assert all(
        node.impact_direction in (expected_direction, None)
        for node in result.nodes
    )


def test_impact_analysis_deduplicates_and_preserves_direction_and_hops() -> None:
    service, _graph, _impact, _gateway = make_service(
        AIIntent(operation="impact_analysis", target_node_name="BILLCALC", depth=4)
    )

    result = service.query("What is affected if BILLCALC changes?")

    assert len({node.id for node in result.nodes}) == len(result.nodes)
    assert result.nodes[0].id == TARGET.id
    assert next(node for node in result.nodes if node.id == CALLER.id).impact_direction == "upstream"
    assert next(node for node in result.nodes if node.id == TABLE.id).hop_distance == 2
    assert {(edge.source, edge.target) for edge in result.edges} == {
        (CALL_EDGE.source, CALL_EDGE.target),
        (WRITE_EDGE.source, WRITE_EDGE.target),
    }


def test_relationship_intent_filters_allowlisted_types_and_direction() -> None:
    service, graph, _impact, _gateway = make_service(
        AIIntent(
            operation="find_relationships",
            target_node_name="BILLCALC",
            node_labels=["DatabaseTable"],
            relationship_types=["WRITES"],
            direction="outgoing",
        )
    )

    result = service.query("What tables does BILLCALC write to?")

    assert [edge.type for edge in result.edges] == ["WRITES"]
    expand_call = next(call for call in graph.calls if call[0] == "expand")
    assert expand_call[2] == {
        "labels": ["DatabaseTable"],
        "relationship_types": ["WRITES"],
        "direction": "outgoing",
    }


def test_selected_node_context_resolves_pronoun_target() -> None:
    intent = AIIntent(operation="find_upstream")
    service, graph, impact, _gateway = make_service(intent)

    result = service.query("What depends on this program?", context_node_id=TARGET.id)

    assert result.interpreted_intent.target_node_name == TARGET.display_label
    assert impact.calls == [(TARGET.id, 2)]
    assert any(call[0] == "expand" for call in graph.calls)


def test_unsupported_question_does_not_execute_graph_operation() -> None:
    service, graph, _impact, gateway = make_service(AIIntent(operation="unsupported"))

    result = service.query("Run arbitrary Cypher")

    assert result.success is False
    assert result.nodes == []
    assert "supported graph exploration" in result.explanation
    assert graph.calls == []
    assert gateway.explain_calls == 0


def test_empty_graph_results_are_explained_without_fabrication() -> None:
    service, _graph, _impact, gateway = make_service(
        AIIntent(operation="search_nodes", search_term="NO_MATCH")
    )

    result = service.query("Find NO_MATCH")

    assert result.success is True
    assert result.nodes == []
    assert result.edges == []
    assert result.explanation == "No matching graph information was found for this question."
    assert gateway.explain_calls == 0


def test_missing_key_and_invalid_node_names_fail_explicitly() -> None:
    intent = AIIntent(operation="find_upstream", target_node_name="missing-node")
    service, _graph, _impact, _gateway = make_service(intent, api_key="")
    with pytest.raises(AIConfigurationError, match="GEMINI_API_KEY"):
        service.query("What depends on missing-node?")

    service, _graph, _impact, _gateway = make_service(intent)
    response = api_client(service).post(
        "/api/v1/ai/query",
        json={"question": "What depends on missing-node?"},
    )
    assert response.status_code == 404
    assert "exactly matched" in response.json()["detail"]


def test_question_validation_and_allowlisted_intents_reject_unsafe_fields() -> None:
    service, _graph, _impact, _gateway = make_service(AIIntent(operation="unsupported"))
    client = api_client(service)

    assert client.post("/api/v1/ai/query", json={"question": "  "}).status_code == 422
    assert client.post("/api/v1/ai/query", json={"question": "hi", "cypher": "MATCH (n)"}).status_code == 422
    with pytest.raises(ValidationError):
        AIIntent.model_validate(
            {"operation": "search_nodes", "search_term": "x", "cypher": "MATCH (n)"}
        )
    with pytest.raises(ValidationError):
        AIIntent.model_validate(
            {"operation": "impact_analysis", "target_node_name": "BILLCALC", "depth": 5}
        )


@pytest.mark.parametrize(
    ("provider_error", "status_code"),
    [
        (AIProviderRateLimitError("rate"), 503),
        (AIProviderTimeoutError("timeout"), 504),
        (AIProviderResponseError("malformed"), 502),
    ],
)
def test_provider_failures_are_returned_as_safe_http_errors(
    provider_error: Exception,
    status_code: int,
) -> None:
    gateway = FakeGateway(
        AIIntent(operation="unsupported"),
        error=provider_error,
    )
    service, _graph, _impact, _gateway = make_service(
        AIIntent(operation="unsupported"),
        gateway=gateway,
    )

    response = api_client(service).post(
        "/api/v1/ai/query",
        json={"question": "Ask something"},
    )

    assert response.status_code == status_code
    assert response.json()["detail"] in {
        "rate",
        "timeout",
        "malformed",
    }


class FakeSDKResponse:
    def __init__(
        self,
        parsed: Any = None,
        text: Any = None,
        candidates: list[Any] | None = None,
    ) -> None:
        self.parsed = parsed
        self.text = text
        self.candidates = candidates


class FakeSDKModels:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeSDKClient:
    def __init__(self, responses: list[Any]) -> None:
        self.models = FakeSDKModels(responses)
        self.closed = False

    def close(self) -> None:
        self.closed = True


def contains_unsupported_schema_keyword(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            key in {"additionalProperties", "additional_properties"}
            or contains_unsupported_schema_keyword(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(contains_unsupported_schema_keyword(item) for item in value)
    return False


def test_gemini_gateway_uses_structured_responses_and_rejects_malformed_intent() -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-key")
    client = FakeSDKClient(
        [
            FakeSDKResponse(parsed={"operation": "search_nodes", "search_term": "BILLCALC"}),
            FakeSDKResponse(text='{"operation":"impact_analysis","depth":99}'),
        ]
    )
    gateway = GeminiGateway(settings, client=client)

    intent = gateway.interpret("Find BILLCALC", None)
    assert intent.operation == "search_nodes"
    config = client.models.calls[0]["config"]
    assert config.response_mime_type == "application/json"
    intent_schema = config.response_schema
    assert isinstance(intent_schema, dict)
    assert not contains_unsupported_schema_keyword(intent_schema)
    assert intent_schema["required"] == ["operation"]
    assert intent_schema["properties"]["operation"]["enum"] == [
        "search_nodes",
        "explore_node",
        "find_upstream",
        "find_downstream",
        "impact_analysis",
        "explain_node",
        "find_relationships",
        "overview",
        "unsupported",
    ]
    assert intent_schema["properties"]["depth"]["anyOf"][0]["minimum"] == 1
    assert intent_schema["properties"]["depth"]["anyOf"][0]["maximum"] == 4

    with pytest.raises(AIProviderResponseError, match="required schema"):
        gateway.interpret("Bad response", None)

    gateway.close()
    assert client.closed is True


def test_gemini_gateway_sanitizes_nested_schema_keywords_and_preserves_constraints() -> None:
    nested_schema = {
        "properties": {
            "nested": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "items": [
                        {
                            "type": "array",
                            "additional_properties": False,
                            "items": {"enum": ["CALLS", "READS"], "type": "string"},
                        }
                    ]
                },
            }
        }
    }

    sanitized = GeminiGateway._sanitize_schema_value(nested_schema)

    assert not contains_unsupported_schema_keyword(sanitized)
    assert sanitized["properties"]["nested"]["properties"]["items"][0]["items"] == {
        "enum": ["CALLS", "READS"],
        "type": "string",
    }
    assert nested_schema["properties"]["nested"]["additionalProperties"] is False


def test_gemini_gateway_sends_sanitized_explanation_schema() -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-key")
    explanation = AIExplanation(
        explanation="BILLCALC writes to INVOICE_HEADER.",
        suggested_follow_up_questions=[],
    )
    client = FakeSDKClient([FakeSDKResponse(parsed=explanation)])
    gateway = GeminiGateway(settings, client=client)

    result = gateway.explain(
        "Explain BILLCALC",
        AIIntent(operation="unsupported"),
        [],
        [],
        truncated=False,
    )

    assert result == explanation
    explanation_schema = client.models.calls[0]["config"].response_schema
    assert isinstance(explanation_schema, dict)
    assert not contains_unsupported_schema_keyword(explanation_schema)
    assert explanation_schema["required"] == ["explanation"]
    assert explanation_schema["properties"]["explanation"]["minLength"] == 1
    assert explanation_schema["properties"]["explanation"]["maxLength"] == 1200
    assert explanation_schema["properties"]["suggested_follow_up_questions"]["maxItems"] == 3


def test_gemini_gateway_parses_fenced_json_and_falls_back_to_text() -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-key")
    client = FakeSDKClient(
        [
            FakeSDKResponse(
                parsed={"operation": "not_allowlisted"},
                text='```json\n{"operation":"search_nodes","search_term":"BILLCALC"}\n```',
            )
        ]
    )
    gateway = GeminiGateway(settings, client=client)

    intent = gateway.interpret("Find BILLCALC", None)

    assert intent == AIIntent(operation="search_nodes", search_term="BILLCALC")


def test_gemini_gateway_extracts_text_from_response_candidate_parts() -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-key")
    text = '{"operation":"search_nodes","search_term":"BILLCALC"}'
    response = FakeSDKResponse(
        candidates=[
            SimpleNamespace(
                content=SimpleNamespace(
                    parts=[SimpleNamespace(text=text, thought=False)]
                )
            )
        ]
    )
    gateway = GeminiGateway(settings, client=FakeSDKClient([response]))

    intent = gateway.interpret("Find BILLCALC", None)

    assert intent == AIIntent(operation="search_nodes", search_term="BILLCALC")


def test_gemini_gateway_parses_fenced_explanation_text() -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-key")
    response = FakeSDKResponse(
        text=(
            "```JSON\n"
            '{"explanation":"BILLCALC writes to INVOICE_HEADER.",'
            '"suggested_follow_up_questions":["Show upstream dependencies"]}'
            "\n```"
        )
    )
    gateway = GeminiGateway(settings, client=FakeSDKClient([response]))

    explanation = gateway.explain(
        "Explain BILLCALC",
        AIIntent(operation="unsupported"),
        [],
        [],
        truncated=False,
    )

    assert explanation.explanation == "BILLCALC writes to INVOICE_HEADER."
    assert explanation.suggested_follow_up_questions == ["Show upstream dependencies"]


@pytest.mark.parametrize(
    ("text", "location", "error_type"),
    [
        ('{"search_term":"BILLCALC"}', "operation", "missing"),
        ('{"operation":"run_cypher"}', "operation", "literal_error"),
        ('{"operation":"search_nodes"}', "<root>", "value_error"),
        ('{"operation":"unsupported","cypher":"MATCH (n)"}', "<unexpected-field>", "extra_forbidden"),
    ],
)
def test_gemini_gateway_logs_validation_location_without_response_values(
    caplog: pytest.LogCaptureFixture,
    text: str,
    location: str,
    error_type: str,
) -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-key")
    gateway = GeminiGateway(
        settings,
        client=FakeSDKClient([FakeSDKResponse(text=text)]),
    )

    with caplog.at_level(logging.WARNING, logger="app.services.ai_service"):
        with pytest.raises(AIProviderResponseError, match="required schema"):
            gateway.interpret("Find BILLCALC", None)

    assert "Gemini response failed Pydantic validation" in caplog.text
    assert f"{location} [{error_type}]" in caplog.text
    assert "Find BILLCALC" not in caplog.text
    assert "MATCH (n)" not in caplog.text


@pytest.mark.parametrize(
    ("response", "expected_detail", "expected_log"),
    [
        (
            FakeSDKResponse(text="```json\n{not json}\n```"),
            "Gemini returned malformed JSON.",
            "Gemini response contained malformed JSON",
        ),
        (
            FakeSDKResponse(),
            "Gemini returned an empty response.",
            "Gemini returned no structured text",
        ),
        (
            FakeSDKResponse(text=42),
            "Gemini returned an empty response.",
            "Gemini returned no structured text",
        ),
    ],
)
def test_gemini_gateway_handles_malformed_empty_and_unexpected_responses(
    caplog: pytest.LogCaptureFixture,
    response: FakeSDKResponse,
    expected_detail: str,
    expected_log: str,
) -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-key")
    gateway = GeminiGateway(settings, client=FakeSDKClient([response]))

    with caplog.at_level(logging.WARNING, logger="app.services.ai_service"):
        with pytest.raises(AIProviderResponseError, match=expected_detail):
            gateway.interpret("Find BILLCALC", None)

    assert expected_log in caplog.text
    assert "Find BILLCALC" not in caplog.text


@pytest.mark.parametrize(
    (
        "http_status",
        "error_code",
        "message",
        "logged_message",
        "category",
        "response_status",
    ),
    [
        (
            401,
            "UNAUTHENTICATED",
            "API key test-gemini-secret was rejected; Authorization: Bearer header-secret",
            "API key [REDACTED] was rejected; Authorization: [REDACTED]",
            "authentication",
            502,
        ),
        (
            403,
            "PERMISSION_DENIED",
            "Permission denied for this model",
            "Permission denied for this model",
            "permission",
            502,
        ),
        (
            404,
            "NOT_FOUND",
            "Requested model was not found",
            "Requested model was not found",
            "invalid_model",
            503,
        ),
        (
            429,
            "RESOURCE_EXHAUSTED",
            "Quota exceeded",
            "Quota exceeded",
            "quota_or_rate_limit",
            503,
        ),
        (
            503,
            "UNAVAILABLE",
            "Gemini service temporarily unavailable",
            "Gemini service temporarily unavailable",
            "service_unavailable",
            503,
        ),
        (
            400,
            "INVALID_ARGUMENT",
            "Invalid request payload",
            "Invalid request payload",
            "invalid_request",
            502,
        ),
    ],
)
def test_gemini_sdk_errors_are_logged_safely_and_return_generic_api_errors(
    caplog: pytest.LogCaptureFixture,
    http_status: int,
    error_code: str,
    message: str,
    logged_message: str,
    category: str,
    response_status: int,
) -> None:
    settings = Settings(_env_file=None, GEMINI_API_KEY="test-gemini-secret")
    provider_error = APIError(
        http_status,
        {
            "error": {
                "code": http_status,
                "status": error_code,
                "message": message,
            }
        },
    )
    gateway = GeminiGateway(settings, client=FakeSDKClient([provider_error]))
    service = AIService(
        settings,
        FakeNeo4jService(),  # type: ignore[arg-type]
        model_gateway_factory=lambda _settings: gateway,
        graph_service=FakeGraphService(),  # type: ignore[arg-type]
        impact_service=FakeImpactService(),  # type: ignore[arg-type]
    )

    with caplog.at_level(logging.WARNING, logger="app.services.ai_service"):
        response = api_client(service).post(
            "/api/v1/ai/query",
            json={"question": "Find BILLCALC"},
        )

    assert response.status_code == response_status
    expected_detail = (
        "The configured Gemini model is unavailable. Check GEMINI_MODEL."
        if category == "invalid_model"
        else (
            "Gemini is rate-limiting requests. Wait briefly and try again."
            if category == "quota_or_rate_limit"
            else (
                "Gemini is temporarily unavailable. Try again later."
                if category == "service_unavailable"
                else "The Gemini request could not be completed."
            )
        )
    )
    assert response.json() == {"detail": expected_detail}
    assert f"category={category}" in caplog.text
    assert f"http_status={http_status}" in caplog.text
    assert f"error_code={error_code}" in caplog.text
    assert f"message={logged_message}" in caplog.text
    assert "test-gemini-secret" not in caplog.text
    assert "header-secret" not in caplog.text
    assert "test-gemini-secret" not in response.text
    assert "header-secret" not in response.text
