"""Unit tests for the Module 2 enterprise knowledge graph seeder."""

from typing import Any, Callable, Optional

import pytest
from neo4j import READ_ACCESS, WRITE_ACCESS

from app.config import Settings
from app.seed.seed_enterprise import (
    NODE_LABELS,
    RELATIONSHIP_TYPES,
    build_enterprise_dataset,
    seed_enterprise_graph,
    validate_dataset_integrity,
)


class _FakeCounters:
    def __init__(
        self,
        nodes_created: int = 0,
        relationships_created: int = 0,
        properties_set: int = 0,
        constraints_added: int = 0,
    ) -> None:
        self.nodes_created = nodes_created
        self.relationships_created = relationships_created
        self.properties_set = properties_set
        self.constraints_added = constraints_added


class _FakeSummary:
    def __init__(self, counters: _FakeCounters) -> None:
        self.counters = counters


class _FakeResult:
    def __init__(
        self,
        single_row: Optional[dict[str, Any]] = None,
        counters: Optional[_FakeCounters] = None,
    ) -> None:
        self._single_row = single_row
        self._summary = _FakeSummary(counters or _FakeCounters())

    def single(self) -> Optional[dict[str, Any]]:
        return self._single_row

    def consume(self) -> _FakeSummary:
        return self._summary


class _InMemoryGraphStore:
    """Minimal stateful in-memory store simulating idempotent MERGE and rollback."""

    def __init__(self) -> None:
        self.constraints: set[str] = set()
        self.nodes: dict[tuple[str, str], dict[str, Any]] = {}
        self.rels: dict[str, dict[str, Any]] = {}

    def clone(self) -> "_InMemoryGraphStore":
        copy = _InMemoryGraphStore()
        copy.constraints = set(self.constraints)
        copy.nodes = {k: dict(v) for k, v in self.nodes.items()}
        copy.rels = {k: dict(v) for k, v in self.rels.items()}
        return copy

    def restore(self, snapshot: "_InMemoryGraphStore") -> None:
        self.constraints = snapshot.constraints
        self.nodes = snapshot.nodes
        self.rels = snapshot.rels


class _FakeSeedTx:
    def __init__(self, store: _InMemoryGraphStore, fail_on_rel: Optional[str] = None) -> None:
        self._store = store
        self._fail_on_rel = fail_on_rel

    def run(self, cypher: str, parameters: Optional[dict[str, Any]] = None) -> _FakeResult:
        params = parameters or {}
        if cypher.startswith("CREATE CONSTRAINT"):
            added = 0 if cypher in self._store.constraints else 1
            self._store.constraints.add(cypher)
            return _FakeResult(counters=_FakeCounters(constraints_added=added))

        if "MERGE (n:" in cypher:
            label = cypher.split("MERGE (n:`")[1].split("`")[0]
            created = 0
            props_set = 0
            for row in params.get("rows", []):
                key = (label, row["id"])
                if key not in self._store.nodes:
                    self._store.nodes[key] = {"id": row["id"]}
                    created += 1
                self._store.nodes[key].update(row["props"])
                props_set += len(row["props"]) + 1
            return _FakeResult(
                counters=_FakeCounters(nodes_created=created, properties_set=props_set)
            )

        if "MERGE (a)-[r:" in cypher:
            rel_type = cypher.split("MERGE (a)-[r:`")[1].split("`")[0]
            if self._fail_on_rel and rel_type == self._fail_on_rel:
                raise RuntimeError(f"Simulated mid-transaction failure on {rel_type}")
            created = 0
            props_set = 0
            rows = params.get("rows", [])
            for row in rows:
                rel_id = row["id"]
                if rel_id not in self._store.rels:
                    self._store.rels[rel_id] = {
                        "type": rel_type,
                        "source_id": row["source_id"],
                        "target_id": row["target_id"],
                    }
                    created += 1
                self._store.rels[rel_id].update(row["props"])
                props_set += len(row["props"]) + 1
            return _FakeResult(
                single_row={"merged_count": len(rows)},
                counters=_FakeCounters(
                    relationships_created=created, properties_set=props_set
                ),
            )

        if cypher.startswith("MATCH (n:`"):
            label = cypher.split("MATCH (n:`")[1].split("`")[0]
            cnt = sum(1 for (lbl, _) in self._store.nodes if lbl == label)
            return _FakeResult(single_row={"cnt": cnt})

        if cypher.startswith("MATCH ()-[r:`"):
            rel_type = cypher.split("MATCH ()-[r:`")[1].split("`")[0]
            cnt = sum(1 for r in self._store.rels.values() if r["type"] == rel_type)
            return _FakeResult(single_row={"cnt": cnt})

        return _FakeResult()


class _FakeSeedSession:
    def __init__(
        self,
        store: _InMemoryGraphStore,
        access_mode: Any,
        fail_on_rel: Optional[str] = None,
    ) -> None:
        self._store = store
        self._access_mode = access_mode
        self._fail_on_rel = fail_on_rel

    def __enter__(self) -> "_FakeSeedSession":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def run(self, cypher: str, parameters: Optional[dict[str, Any]] = None) -> _FakeResult:
        return _FakeSeedTx(self._store, self._fail_on_rel).run(cypher, parameters)

    def execute_write(self, work: Callable[..., Any], *args: Any) -> Any:
        assert self._access_mode == WRITE_ACCESS
        snapshot = self._store.clone()
        try:
            tx = _FakeSeedTx(self._store, self._fail_on_rel)
            return work(tx, *args)
        except Exception:
            self._store.restore(snapshot)
            raise

    def execute_read(self, work: Callable[..., Any], *args: Any) -> Any:
        assert self._access_mode == READ_ACCESS
        tx = _FakeSeedTx(self._store)
        return work(tx, *args)


class _FakeSeedDriver:
    def __init__(self, store: _InMemoryGraphStore, fail_on_rel: Optional[str] = None) -> None:
        self._store = store
        self._fail_on_rel = fail_on_rel
        self.auth_used: Optional[tuple[str, str]] = None

    def verify_connectivity(self) -> None:
        return None

    def session(self, database: Optional[str] = None, default_access_mode: Any = None) -> _FakeSeedSession:
        return _FakeSeedSession(self._store, default_access_mode, self._fail_on_rel)

    def close(self) -> None:
        return None


def _make_primary_settings() -> Settings:
    return Settings(
        _env_file=None,
        NEO4J_URI="neo4j+s://example.databases.neo4j.io",
        NEO4J_USERNAME="primary_writer",
        NEO4J_PASSWORD="writer-secret",
        NEO4J_READONLY_USERNAME="ro_user",
        NEO4J_READONLY_PASSWORD="ro-secret",
    )


def test_dataset_integrity_size_and_coverage() -> None:
    nodes, rels = build_enterprise_dataset()
    validate_dataset_integrity(nodes, rels)

    assert 60 <= len(nodes) <= 90
    assert {n.label for n in nodes} == set(NODE_LABELS)
    assert {r.rel_type for r in rels} == set(RELATIONSHIP_TYPES)


def test_seeder_uses_primary_credentials_and_is_idempotent() -> None:
    store = _InMemoryGraphStore()
    used_auth: list[tuple[str, str]] = []

    def driver_factory(_uri: str, auth: tuple[str, str], **_kwargs: Any) -> _FakeSeedDriver:
        used_auth.append(auth)
        return _FakeSeedDriver(store)

    settings = _make_primary_settings()
    first = seed_enterprise_graph(settings=settings, driver_factory=driver_factory)

    # Seeder must use primary write credentials, NOT read-only credentials.
    assert used_auth[0] == ("primary_writer", "writer-secret")
    assert first.constraints_added == len(NODE_LABELS)
    assert first.nodes_created == first.nodes_total_spec
    assert first.nodes_matched == 0
    assert first.relationships_created == first.relationships_total_spec
    assert first.relationships_matched == 0
    assert sum(first.node_counts_by_label.values()) == first.nodes_total_spec
    assert sum(first.relationship_counts_by_type.values()) == first.relationships_total_spec

    # Second run must create 0 new nodes/relationships and match all existing ones.
    second = seed_enterprise_graph(settings=settings, driver_factory=driver_factory)
    assert second.constraints_added == 0
    assert second.nodes_created == 0
    assert second.nodes_matched == second.nodes_total_spec
    assert second.relationships_created == 0
    assert second.relationships_matched == second.relationships_total_spec
    assert second.node_counts_by_label == first.node_counts_by_label
    assert second.relationship_counts_by_type == first.relationship_counts_by_type


def test_seeder_rolls_back_atomically_on_mid_transaction_error() -> None:
    store = _InMemoryGraphStore()
    settings = _make_primary_settings()

    with pytest.raises(RuntimeError, match="Simulated mid-transaction failure"):
        seed_enterprise_graph(
            settings=settings,
            driver_factory=lambda *_a, **_kw: _FakeSeedDriver(store, fail_on_rel="CALLS"),
        )

    # Atomic write transaction must leave zero partial nodes or relationships.
    assert len(store.nodes) == 0
    assert len(store.rels) == 0


def test_seeder_requires_primary_credentials() -> None:
    empty_settings = Settings(_env_file=None, NEO4J_URI="", NEO4J_USERNAME="", NEO4J_PASSWORD="")
    with pytest.raises(RuntimeError, match="Primary Neo4j write credentials"):
        seed_enterprise_graph(settings=empty_settings)
