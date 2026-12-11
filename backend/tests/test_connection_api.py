"""API and Neo4jService tests covering connection, fallback tiers, and error handling."""

from pathlib import Path
from typing import Any, Callable, Optional

from fastapi.testclient import TestClient
from neo4j import READ_ACCESS
from neo4j.exceptions import AuthError, ClientError, ServiceUnavailable

from app.config import Settings
from app.main import create_app
from app.services.neo4j_service import Neo4jService


class FakeRecord:
    """Minimal Neo4j Record double supporting .get()."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)


class FakeTx:
    """Minimal transaction double matching Neo4j 5.28 ManagedTransaction.run()."""

    def __init__(
        self,
        handler: Callable[[str, dict[str, Any]], list[FakeRecord]],
        captured_queries: list[str],
    ) -> None:
        self._handler = handler
        self._captured_queries = captured_queries

    def run(self, query: str, parameters: Optional[dict[str, Any]] = None) -> list[FakeRecord]:
        # Enforce Neo4j 5.28 ManagedTransaction restriction: Query objects are rejected in tx.run.
        if not isinstance(query, str):
            raise ValueError("Query object is only supported for session.run")
        self._captured_queries.append(query)
        return self._handler(query, parameters or {})


class FakeSession:
    """Minimal Neo4j session double recording access mode, timeout metadata, and queries."""

    def __init__(
        self,
        handler: Callable[[str, dict[str, Any]], list[FakeRecord]],
        captured_queries: list[str],
        captured_timeouts: list[Optional[float]],
        access_mode: Any,
        database: Optional[str],
    ) -> None:
        self._handler = handler
        self._captured_queries = captured_queries
        self._captured_timeouts = captured_timeouts
        self.access_mode = access_mode
        self.database = database

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute_read(self, work: Callable[[FakeTx], Any]) -> Any:
        self._captured_timeouts.append(getattr(work, "timeout", None))
        tx = FakeTx(self._handler, self._captured_queries)
        return work(tx)


class FakeDriver:
    """Minimal Neo4j driver double with configurable connectivity and query behavior."""

    def __init__(
        self,
        handler: Callable[[str, dict[str, Any]], list[FakeRecord]],
        verify_exc: Optional[Exception] = None,
    ) -> None:
        self._handler = handler
        self._verify_exc = verify_exc
        self.closed = False
        self.captured_queries: list[str] = []
        self.captured_timeouts: list[Optional[float]] = []
        self.session_modes: list[Any] = []
        self.session_databases: list[Optional[str]] = []

    def verify_connectivity(self) -> None:
        if self._verify_exc is not None:
            raise self._verify_exc

    def session(
        self, database: Optional[str] = None, default_access_mode: Any = None
    ) -> FakeSession:
        self.session_modes.append(default_access_mode)
        self.session_databases.append(database)
        return FakeSession(
            self._handler,
            self.captured_queries,
            self.captured_timeouts,
            default_access_mode,
            database,
        )

    def close(self) -> None:
        self.closed = True


def _make_settings() -> Settings:
    return Settings(
        _env_file=None,
        NEO4J_URI="",
        NEO4J_USERNAME="",
        NEO4J_PASSWORD="",
        NEO4J_DATABASE="",
        NEO4J_READONLY_USERNAME="",
        NEO4J_READONLY_PASSWORD="",
        QUERY_TIMEOUT_SECONDS=4.0,
    )


def test_settings_prefers_dedicated_readonly_credentials() -> None:
    settings = Settings(
        _env_file=None,
        NEO4J_URI="neo4j://localhost:7687",
        NEO4J_USERNAME="neo4j",
        NEO4J_PASSWORD="admin-secret",
        NEO4J_READONLY_USERNAME="kg_reader",
        NEO4J_READONLY_PASSWORD="ro-secret",
    )
    resolved = settings.resolve_effective_auth()
    assert resolved == ("kg_reader", "ro-secret", True)
    assert settings.neo4j_database is None


def test_settings_merges_multiple_env_files_without_blank_override(tmp_path: Path) -> None:
    root_env = tmp_path / "root.env"
    backend_env = tmp_path / "backend.env"
    root_env.write_text(
        "NEO4J_URI=neo4j+s://example.databases.neo4j.io\n"
        "NEO4J_USERNAME=neo4j\n"
        "NEO4J_PASSWORD=root-secret\n"
        "NEO4J_DATABASE=\n",
        encoding="utf-8",
    )
    backend_env.write_text(
        "NEO4J_URI=\n"
        "NEO4J_USERNAME=\n"
        "NEO4J_PASSWORD=\n"
        "NEO4J_READONLY_USERNAME=ro_reader\n"
        "NEO4J_READONLY_PASSWORD=ro-secret\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=(root_env, backend_env))
    assert settings.neo4j_uri == "neo4j+s://example.databases.neo4j.io"
    assert settings.neo4j_username == "neo4j"
    assert settings.neo4j_password.get_secret_value() == "root-secret"
    assert settings.neo4j_database is None
    assert settings.resolve_effective_auth() == ("ro_reader", "ro-secret", True)


def test_health_and_openapi_docs_when_disconnected() -> None:
    service = Neo4jService(_make_settings())
    app = create_app(settings=_make_settings(), neo4j_service=service)

    with TestClient(app) as client:
        health_resp = client.get("/api/v1/health")
        assert health_resp.status_code == 200
        assert health_resp.json() == {
            "status": "ok",
            "neo4j_connected": False,
            "database": None,
            "dedicated_readonly_credentials": False,
            "schema_cached": False,
        }

        schema_resp = client.get("/api/v1/connection/schema")
        assert schema_resp.status_code == 503

        docs_resp = client.get("/docs")
        assert docs_resp.status_code == 200


def test_connect_success_with_dedicated_readonly_credentials_and_tier1_schema() -> None:
    recorded_auth: dict[str, Any] = {}
    fake_driver: Optional[FakeDriver] = None

    def query_handler(cypher: str, _params: dict[str, Any]) -> list[FakeRecord]:
        if cypher == "RETURN 1 AS ok":
            return [FakeRecord({"ok": 1})]
        if "CALL db.labels()" in cypher:
            return [FakeRecord({"labels": ["Application", "Program"]})]
        if "CALL db.relationshipTypes()" in cypher:
            return [FakeRecord({"rels": ["CONTAINS", "CALLS"]})]
        if "CALL db.schema.nodeTypeProperties()" in cypher:
            return [
                FakeRecord({"nodeLabels": ["Application"], "propertyName": "id"}),
                FakeRecord({"nodeLabels": ["Application"], "propertyName": "name"}),
                FakeRecord({"nodeLabels": ["Program"], "propertyName": "language"}),
            ]
        if "CALL db.schema.relTypeProperties()" in cypher:
            return [
                FakeRecord({"relType": ":`CALLS`", "propertyName": "call_type"}),
            ]
        if "RETURN count(n) AS cnt" in cypher:
            return [FakeRecord({"cnt": 5})]
        if "RETURN collect(DISTINCT [from_l, to_l]) AS patterns" in cypher:
            return [FakeRecord({"patterns": [[["Program"], ["Program"]]]})]
        return []

    def driver_factory(uri: str, auth: tuple[str, str], connection_timeout: float) -> FakeDriver:
        nonlocal fake_driver
        recorded_auth["uri"] = uri
        recorded_auth["auth"] = auth
        recorded_auth["timeout"] = connection_timeout
        fake_driver = FakeDriver(query_handler)
        return fake_driver

    service = Neo4jService(_make_settings(), driver_factory=driver_factory)
    app = create_app(settings=_make_settings(), neo4j_service=service)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/connection/connect",
            json={
                "uri": "neo4j+s://example.databases.neo4j.io",
                "username": "neo4j",
                "password": "primary-secret-password",
                "database": "",
                "readonly_username": "ro_user",
                "readonly_password": "readonly-secret-password",
            },
        )
        assert resp.status_code == 200
        body = resp.json()

        assert recorded_auth["auth"] == ("ro_user", "readonly-secret-password")
        assert body["connected"] is True
        assert body["database"] is None
        assert body["empty_database"] is False
        assert body["read_only_mode"] is True
        assert body["dedicated_readonly_credentials"] is True
        assert body["elapsed_ms"] >= 0.0

        schema = body["schema_summary"]
        assert schema["introspection_tier"] == "schema_procedures"
        assert schema["is_empty"] is False
        assert schema["labels"] == ["Application", "Program"]
        assert schema["relationship_types"] == ["CALLS", "CONTAINS"]
        assert schema["node_properties"]["Application"] == ["id", "name"]
        assert schema["relationship_properties"]["CALLS"] == ["call_type"]

        # Secrets must never appear in response payload.
        assert "primary-secret-password" not in resp.text
        assert "readonly-secret-password" not in resp.text

        # Verify read access mode, default database=None, and @unit_of_work timeout.
        assert fake_driver is not None
        assert all(mode == READ_ACCESS for mode in fake_driver.session_modes)
        assert all(db is None for db in fake_driver.session_databases)
        assert all(t == 4.0 for t in fake_driver.captured_timeouts)

        health = client.get("/api/v1/health").json()
        assert health["neo4j_connected"] is True
        assert health["dedicated_readonly_credentials"] is True
        assert health["schema_cached"] is True


def test_connect_empty_database_distinct_from_fallback() -> None:
    def query_handler(cypher: str, _params: dict[str, Any]) -> list[FakeRecord]:
        if cypher == "RETURN 1 AS ok":
            return [FakeRecord({"ok": 1})]
        if "CALL db.labels()" in cypher:
            return [FakeRecord({"labels": []})]
        if "CALL db.relationshipTypes()" in cypher:
            return [FakeRecord({"rels": []})]
        if "CALL db.schema.nodeTypeProperties()" in cypher:
            return []
        if "CALL db.schema.relTypeProperties()" in cypher:
            return []
        return []

    service = Neo4jService(
        _make_settings(),
        driver_factory=lambda *a, **kw: FakeDriver(query_handler),
    )
    app = create_app(settings=_make_settings(), neo4j_service=service)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/connection/connect",
            json={
                "uri": "neo4j+s://example.databases.neo4j.io",
                "username": "neo4j",
                "password": "secret",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["connected"] is True
        assert body["empty_database"] is True
        assert body["schema_summary"]["is_empty"] is True
        assert body["schema_summary"]["introspection_tier"] == "schema_procedures"
        assert body["schema_summary"]["warnings"] == []


def test_database_not_found_returns_404_never_schema_fallback() -> None:
    def query_handler(_cypher: str, _params: dict[str, Any]) -> list[FakeRecord]:
        err = ClientError("Unable to get a routing table for database 'neo4j' because this database does not exist")
        err.code = "Neo.ClientError.Database.DatabaseNotFound"
        raise err

    service = Neo4jService(
        _make_settings(),
        driver_factory=lambda *a, **kw: FakeDriver(query_handler),
    )
    app = create_app(settings=_make_settings(), neo4j_service=service)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/connection/connect",
            json={
                "uri": "neo4j+s://example.databases.neo4j.io",
                "username": "neo4j",
                "password": "secret",
                "database": "neo4j",
            },
        )
        assert resp.status_code == 404
        assert "was not found" in resp.json()["detail"]
        assert service.is_connected is False


def test_schema_introspection_tier2_bounded_sample_fallback() -> None:
    call_counter = {"count": 0}

    def query_handler(cypher: str, _params: dict[str, Any]) -> list[FakeRecord]:
        call_counter["count"] += 1
        if cypher == "RETURN 1 AS ok":
            return [FakeRecord({"ok": 1})]
        if "CALL db.labels()" in cypher:
            return [FakeRecord({"labels": ["Program", "DatabaseTable"]})]
        if "CALL db.relationshipTypes()" in cypher:
            return [FakeRecord({"rels": ["READS"]})]
        if "CALL db.schema.nodeTypeProperties()" in cypher:
            err = ClientError("Procedure not found: db.schema.nodeTypeProperties")
            err.code = "Neo.ClientError.Procedure.ProcedureNotFound"
            raise err
        if "MATCH (n:`Program`) WITH n LIMIT 25" in cypher:
            return [FakeRecord({"props": ["id", "name", "language"]})]
        if "MATCH (n:`DatabaseTable`) WITH n LIMIT 25" in cypher:
            return [FakeRecord({"props": ["id", "name", "schema_name"]})]
        if "MATCH (a)-[r:`READS`]->(b)" in cypher:
            return [
                FakeRecord(
                    {
                        "prop_lists": [["operation"]],
                        "patterns": [[["Program"], ["DatabaseTable"]]],
                    }
                )
            ]
        if "RETURN count(n) AS cnt" in cypher:
            return [FakeRecord({"cnt": 12})]
        return []

    service = Neo4jService(
        _make_settings(),
        driver_factory=lambda *a, **kw: FakeDriver(query_handler),
    )
    app = create_app(settings=_make_settings(), neo4j_service=service)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/connection/connect",
            json={
                "uri": "neo4j://localhost:7687",
                "username": "neo4j",
                "password": "secret",
            },
        )
        assert resp.status_code == 200
        schema = resp.json()["schema_summary"]
        assert schema["introspection_tier"] == "bounded_sample"
        assert schema["is_empty"] is False
        assert schema["node_properties"]["Program"] == ["id", "language", "name"]
        assert schema["relationship_properties"]["READS"] == ["operation"]
        assert schema["relationship_patterns"] == [
            {"type": "READS", "from_labels": ["Program"], "to_labels": ["DatabaseTable"]}
        ]
        assert any("bounded sampling" in w.lower() for w in schema["warnings"])

        before = call_counter["count"]
        cached_resp = client.get("/api/v1/connection/schema")
        assert cached_resp.status_code == 200
        assert call_counter["count"] == before

        refresh_resp = client.get("/api/v1/connection/schema?refresh=true")
        assert refresh_resp.status_code == 200
        assert call_counter["count"] > before


def test_schema_introspection_tier3_minimal_fallback() -> None:
    def query_handler(cypher: str, _params: dict[str, Any]) -> list[FakeRecord]:
        if cypher == "RETURN 1 AS ok":
            return [FakeRecord({"ok": 1})]
        if "CALL db." in cypher:
            err = ClientError("Forbidden procedure")
            err.code = "Neo.ClientError.Security.Forbidden"
            raise err
        if "UNWIND lbls AS l" in cypher:
            return [FakeRecord({"labels": ["BusinessRule"]})]
        if "WITH type(r) AS t LIMIT 500" in cypher:
            return [FakeRecord({"rels": ["GOVERNS"]})]
        if "LIMIT 25" in cypher or "count(n)" in cypher:
            err = ClientError("Property access restricted")
            err.code = "Neo.ClientError.Security.Forbidden"
            raise err
        return []

    service = Neo4jService(
        _make_settings(),
        driver_factory=lambda *a, **kw: FakeDriver(query_handler),
    )
    app = create_app(settings=_make_settings(), neo4j_service=service)

    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/connection/connect",
            json={
                "uri": "neo4j://localhost:7687",
                "username": "ro_limited",
                "password": "secret",
            },
        )
        assert resp.status_code == 200
        schema = resp.json()["schema_summary"]
        assert schema["introspection_tier"] == "minimal"
        assert schema["labels"] == ["BusinessRule"]
        assert schema["relationship_types"] == ["GOVERNS"]
        assert schema["node_properties"] == {"BusinessRule": []}
        assert any("minimal" in w.lower() for w in schema["warnings"])


def test_connect_auth_failure_and_unavailable_database() -> None:
    def auth_fail_factory(*_args: Any, **_kwargs: Any) -> FakeDriver:
        return FakeDriver(lambda *_a: [], verify_exc=AuthError("Invalid credentials"))

    service_auth = Neo4jService(_make_settings(), driver_factory=auth_fail_factory)
    app_auth = create_app(settings=_make_settings(), neo4j_service=service_auth)
    with TestClient(app_auth) as client:
        resp = client.post(
            "/api/v1/connection/connect",
            json={
                "uri": "neo4j://localhost:7687",
                "username": "neo4j",
                "password": "wrong-password-123",
            },
        )
        assert resp.status_code == 401
        assert "wrong-password-123" not in resp.text
        assert "Authentication failed" in resp.json()["detail"]

    def unavailable_factory(*_args: Any, **_kwargs: Any) -> FakeDriver:
        return FakeDriver(lambda *_a: [], verify_exc=ServiceUnavailable("Connection refused"))

    service_down = Neo4jService(_make_settings(), driver_factory=unavailable_factory)
    app_down = create_app(settings=_make_settings(), neo4j_service=service_down)
    with TestClient(app_down) as client:
        resp = client.post(
            "/api/v1/connection/connect",
            json={
                "uri": "neo4j://unreachable:7687",
                "username": "neo4j",
                "password": "secret",
            },
        )
        assert resp.status_code == 503
        assert "Unable to reach the Neo4j database" in resp.json()["detail"]
