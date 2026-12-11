"""Neo4j driver lifecycle, read-only query execution, and 3-tier schema introspection."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Optional

from neo4j import Driver, GraphDatabase, READ_ACCESS, unit_of_work
from neo4j.exceptions import (
    AuthError,
    ClientError,
    DriverError,
    Neo4jError,
    ServiceUnavailable,
    SessionExpired,
)

from app.config import Settings
from app.models.graph_models import RelationshipPattern, SchemaSummary

logger = logging.getLogger(__name__)

DATABASE_NOT_FOUND_CODE = "Neo.ClientError.Database.DatabaseNotFound"


class Neo4jServiceError(Exception):
    """Base exception for Neo4j service failures safe to surface to API callers."""


class Neo4jNotConnectedError(Neo4jServiceError):
    """Raised when an operation requires an active Neo4j connection."""


class Neo4jAuthError(Neo4jServiceError):
    """Raised when Neo4j rejects the supplied credentials."""


class Neo4jUnavailableError(Neo4jServiceError):
    """Raised when the Neo4j server cannot be reached or the connection drops."""


class Neo4jDatabaseNotFoundError(Neo4jServiceError):
    """Raised when the requested Neo4j database name does not exist."""


class Neo4jQueryError(Neo4jServiceError):
    """Raised when a Cypher query fails or exceeds its timeout."""


def _escape_cypher_identifier(identifier: str) -> str:
    """Safely quote a dynamic Neo4j label or relationship type with backticks."""
    return f"`{identifier.replace('`', '``')}`"


def _strip_rel_type_syntax(raw_rel_type: str) -> str:
    """Normalize Neo4j schema procedure relType strings such as ':`CALLS`' -> 'CALLS'."""
    cleaned = raw_rel_type.strip()
    if cleaned.startswith(":"):
        cleaned = cleaned[1:]
    if cleaned.startswith("`") and cleaned.endswith("`") and len(cleaned) >= 2:
        cleaned = cleaned[1:-1].replace("``", "`")
    return cleaned


def _is_database_not_found(exc: Neo4jError) -> bool:
    """Return True if a Neo4jError represents a missing target database."""
    code = getattr(exc, "code", None) or ""
    return code == DATABASE_NOT_FOUND_CODE or "DatabaseNotFound" in code


class Neo4jService:
    """Manages Neo4j Bolt connectivity, read-only query execution, and schema caching."""

    def __init__(
        self,
        settings: Settings,
        driver_factory: Callable[..., Driver] = GraphDatabase.driver,
    ) -> None:
        self._settings = settings
        self._driver_factory = driver_factory
        self._lock = threading.RLock()
        self._driver: Optional[Driver] = None
        self._database: Optional[str] = None
        self._dedicated_readonly: bool = False
        self._schema_cache: Optional[SchemaSummary] = None

    @property
    def is_connected(self) -> bool:
        """Return True if a verified Neo4j driver is currently active."""
        with self._lock:
            return self._driver is not None

    @property
    def database(self) -> Optional[str]:
        """Return the active Neo4j database name, or None for server default."""
        with self._lock:
            return self._database

    @property
    def dedicated_readonly_credentials(self) -> bool:
        """Return True if connected using explicit dedicated read-only credentials."""
        with self._lock:
            return self._dedicated_readonly

    @property
    def has_cached_schema(self) -> bool:
        """Return True if an introspected schema is currently cached."""
        with self._lock:
            return self._schema_cache is not None

    def connect(
        self,
        uri: str,
        username: str,
        password: str,
        database: Optional[str] = None,
        dedicated_readonly: bool = False,
    ) -> SchemaSummary:
        """Connect to Neo4j, verify database accessibility, introspect schema, and cache driver."""
        started = time.perf_counter()
        target_db = database.strip() if database and database.strip() else None
        new_driver: Optional[Driver] = None
        try:
            new_driver = self._driver_factory(
                uri,
                auth=(username, password),
                connection_timeout=self._settings.query_timeout_seconds,
            )
            new_driver.verify_connectivity()
            # Verify that the requested database (or server default when None) actually exists.
            self._run_read_on_driver(
                new_driver,
                target_db,
                "RETURN 1 AS ok",
                params=None,
                timeout_seconds=self._settings.query_timeout_seconds,
            )
        except Neo4jDatabaseNotFoundError:
            if new_driver is not None:
                new_driver.close()
            raise
        except AuthError as exc:
            if new_driver is not None:
                new_driver.close()
            logger.warning("Neo4j authentication failed for database '%s'.", target_db or "default")
            raise Neo4jAuthError(
                "Authentication failed for the Neo4j database. Check your credentials."
            ) from exc
        except Neo4jAuthError:
            if new_driver is not None:
                new_driver.close()
            raise
        except (ServiceUnavailable, SessionExpired, DriverError, OSError, ValueError) as exc:
            if new_driver is not None:
                new_driver.close()
            logger.warning(
                "Unable to connect to Neo4j database '%s': %s",
                target_db or "default",
                type(exc).__name__,
            )
            raise Neo4jUnavailableError(
                "Unable to reach the Neo4j database. Verify the URI and that the server is running."
            ) from exc
        except Neo4jUnavailableError:
            if new_driver is not None:
                new_driver.close()
            raise

        with self._lock:
            old_driver = self._driver
            self._driver = new_driver
            self._database = target_db
            self._dedicated_readonly = dedicated_readonly
            self._schema_cache = None

        if old_driver is not None:
            try:
                old_driver.close()
            except Exception:
                logger.debug("Ignored error while closing previous Neo4j driver.")

        try:
            schema = self.introspect_schema(refresh=True)
        except Exception:
            self.close()
            raise

        schema.elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return schema

    def connect_from_settings(self) -> bool:
        """Attempt startup connection using configured environment variables."""
        auth_info = self._settings.resolve_effective_auth()
        if auth_info is None:
            return False
        username, password, is_ro = auth_info
        try:
            self.connect(
                uri=self._settings.neo4j_uri,
                username=username,
                password=password,
                database=self._settings.neo4j_database,
                dedicated_readonly=is_ro,
            )
            return True
        except Neo4jServiceError as exc:
            logger.warning("Startup Neo4j connection skipped: %s", exc)
            return False

    def close(self) -> None:
        """Close the active Neo4j driver and clear cached state."""
        with self._lock:
            driver = self._driver
            self._driver = None
            self._database = None
            self._dedicated_readonly = False
            self._schema_cache = None
        if driver is not None:
            try:
                driver.close()
            except Exception:
                logger.debug("Ignored error while closing Neo4j driver.")

    def _run_read_on_driver(
        self,
        driver: Driver,
        database: Optional[str],
        cypher: str,
        params: Optional[dict[str, Any]],
        timeout_seconds: float,
    ) -> tuple[list[Any], float]:
        """Execute a read transaction with @unit_of_work timeout and measure elapsed ms."""
        query_params = params or {}
        started = time.perf_counter()

        @unit_of_work(timeout=timeout_seconds)
        def _run_read(tx: Any) -> list[Any]:
            return list(tx.run(cypher, query_params))

        try:
            with driver.session(database=database, default_access_mode=READ_ACCESS) as session:
                records = session.execute_read(_run_read)
        except AuthError as exc:
            raise Neo4jAuthError("Neo4j authorization failed during query execution.") from exc
        except (ServiceUnavailable, SessionExpired) as exc:
            raise Neo4jUnavailableError(
                "Neo4j connection became unavailable during query execution."
            ) from exc
        except ClientError as exc:
            if _is_database_not_found(exc):
                db_label = database or "default"
                raise Neo4jDatabaseNotFoundError(
                    f"Neo4j database '{db_label}' was not found. "
                    "Leave the database field blank to use the server default database."
                ) from exc
            raise Neo4jQueryError(f"Neo4j query error ({exc.code or type(exc).__name__}).") from exc
        except (Neo4jError, DriverError, ValueError) as exc:
            if isinstance(exc, Neo4jError) and _is_database_not_found(exc):
                db_label = database or "default"
                raise Neo4jDatabaseNotFoundError(
                    f"Neo4j database '{db_label}' was not found. "
                    "Leave the database field blank to use the server default database."
                ) from exc
            raise Neo4jQueryError(
                f"Neo4j query error ({getattr(exc, 'code', None) or type(exc).__name__})."
            ) from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return records, elapsed_ms

    def execute_read(
        self,
        cypher: str,
        params: Optional[dict[str, Any]] = None,
        timeout_seconds: Optional[float] = None,
    ) -> tuple[list[Any], float]:
        """Execute a read-only Cypher query with timeout and return (records, elapsed_ms)."""
        with self._lock:
            driver = self._driver
            database = self._database
        if driver is None:
            raise Neo4jNotConnectedError("No active Neo4j connection. Connect first.")

        effective_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self._settings.query_timeout_seconds
        )
        return self._run_read_on_driver(driver, database, cypher, params, effective_timeout)

    def introspect_schema(self, refresh: bool = False) -> SchemaSummary:
        """Introspect Neo4j schema using a 3-tier fallback chain and cache the result."""
        with self._lock:
            if not self.is_connected:
                raise Neo4jNotConnectedError("No active Neo4j connection. Connect first.")
            if not refresh and self._schema_cache is not None:
                return self._schema_cache

        started = time.perf_counter()
        warnings: list[str] = []

        labels, rel_types = self._discover_labels_and_rel_types(warnings)
        node_properties: dict[str, list[str]] = {lbl: [] for lbl in labels}
        relationship_properties: dict[str, list[str]] = {rt: [] for rt in rel_types}
        relationship_patterns: list[RelationshipPattern] = []
        label_counts: dict[str, int] = {}
        is_empty = len(labels) == 0 and len(rel_types) == 0

        # Tier 1: Built-in schema procedures
        tier1_ok = self._try_tier1_schema_procedures(
            node_properties, relationship_properties, warnings
        )
        if tier1_ok:
            if not is_empty:
                label_counts = self._collect_label_counts(labels, warnings)
                self._try_sample_relationship_patterns(rel_types, relationship_patterns, warnings)
            summary = SchemaSummary(
                labels=labels,
                relationship_types=rel_types,
                node_properties=node_properties,
                relationship_properties=relationship_properties,
                relationship_patterns=relationship_patterns,
                label_counts=label_counts,
                is_empty=is_empty,
                introspection_tier="schema_procedures",
                warnings=warnings,
                elapsed_ms=round((time.perf_counter() - started) * 1000.0, 2),
            )
            with self._lock:
                self._schema_cache = summary
            return summary

        # Tier 2: Bounded property & pattern sampling
        tier2_ok = self._try_tier2_bounded_sampling(
            labels,
            rel_types,
            node_properties,
            relationship_properties,
            relationship_patterns,
            warnings,
        )
        if not is_empty:
            label_counts = self._collect_label_counts(labels, warnings)
        tier_name = "bounded_sample" if tier2_ok else "minimal"
        if not tier2_ok:
            warnings.append(
                "Property sampling was unavailable; returning minimal label and relationship-type schema."
            )

        summary = SchemaSummary(
            labels=labels,
            relationship_types=rel_types,
            node_properties=node_properties,
            relationship_properties=relationship_properties,
            relationship_patterns=relationship_patterns,
            label_counts=label_counts,
            is_empty=is_empty,
            introspection_tier=tier_name,
            warnings=warnings,
            elapsed_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )
        with self._lock:
            self._schema_cache = summary
        return summary

    def _discover_labels_and_rel_types(self, warnings: list[str]) -> tuple[list[str], list[str]]:
        """Discover labels and relationship types with bounded scan fallback if procedures fail."""
        labels: list[str] = []
        rel_types: list[str] = []

        try:
            records, _ = self.execute_read("CALL db.labels() YIELD label RETURN collect(label) AS labels")
            if records:
                labels = sorted(str(lbl) for lbl in (records[0].get("labels") or []) if lbl)
        except Neo4jQueryError:
            warnings.append("db.labels() procedure unavailable; discovered labels via bounded scan.")
            try:
                records, _ = self.execute_read(
                    "MATCH (n) WITH labels(n) AS lbls LIMIT 500 UNWIND lbls AS l "
                    "RETURN collect(DISTINCT l) AS labels"
                )
                if records:
                    labels = sorted(str(lbl) for lbl in (records[0].get("labels") or []) if lbl)
            except Neo4jQueryError:
                warnings.append("Unable to list node labels from the database.")

        try:
            records, _ = self.execute_read(
                "CALL db.relationshipTypes() YIELD relationshipType "
                "RETURN collect(relationshipType) AS rels"
            )
            if records:
                rel_types = sorted(str(rt) for rt in (records[0].get("rels") or []) if rt)
        except Neo4jQueryError:
            warnings.append(
                "db.relationshipTypes() procedure unavailable; discovered types via bounded scan."
            )
            try:
                records, _ = self.execute_read(
                    "MATCH ()-[r]->() WITH type(r) AS t LIMIT 500 "
                    "RETURN collect(DISTINCT t) AS rels"
                )
                if records:
                    rel_types = sorted(str(rt) for rt in (records[0].get("rels") or []) if rt)
            except Neo4jQueryError:
                warnings.append("Unable to list relationship types from the database.")

        return labels, rel_types

    def _try_tier1_schema_procedures(
        self,
        node_properties: dict[str, list[str]],
        relationship_properties: dict[str, list[str]],
        warnings: list[str],
    ) -> bool:
        """Try Tier 1 built-in schema procedures; return False if unavailable or restricted."""
        try:
            node_records, _ = self.execute_read(
                "CALL db.schema.nodeTypeProperties() YIELD nodeLabels, propertyName "
                "RETURN nodeLabels, propertyName"
            )
            rel_records, _ = self.execute_read(
                "CALL db.schema.relTypeProperties() YIELD relType, propertyName "
                "RETURN relType, propertyName"
            )
        except Neo4jQueryError:
            warnings.append(
                "Built-in schema procedures (db.schema.*) unavailable; falling back to bounded sampling."
            )
            return False

        for record in node_records:
            rec_labels = record.get("nodeLabels") or []
            prop_name = record.get("propertyName")
            for lbl in rec_labels:
                lbl_str = str(lbl)
                props = node_properties.setdefault(lbl_str, [])
                if prop_name and str(prop_name) not in props:
                    props.append(str(prop_name))

        for record in rel_records:
            raw_rel = record.get("relType")
            prop_name = record.get("propertyName")
            if not raw_rel:
                continue
            rel_name = _strip_rel_type_syntax(str(raw_rel))
            props = relationship_properties.setdefault(rel_name, [])
            if prop_name and str(prop_name) not in props:
                props.append(str(prop_name))

        for props in node_properties.values():
            props.sort()
        for props in relationship_properties.values():
            props.sort()
        return True

    def _try_tier2_bounded_sampling(
        self,
        labels: list[str],
        rel_types: list[str],
        node_properties: dict[str, list[str]],
        relationship_properties: dict[str, list[str]],
        relationship_patterns: list[RelationshipPattern],
        warnings: list[str],
    ) -> bool:
        """Tier 2 fallback: sample bounded subsets of nodes and relationships for properties."""
        if not labels and not rel_types:
            return True

        any_succeeded = False

        for lbl in labels[:50]:
            escaped = _escape_cypher_identifier(lbl)
            try:
                records, _ = self.execute_read(
                    f"MATCH (n:{escaped}) WITH n LIMIT 25 "
                    "UNWIND keys(n) AS k RETURN collect(DISTINCT k) AS props"
                )
                any_succeeded = True
                if records:
                    props = sorted(str(p) for p in (records[0].get("props") or []) if p)
                    node_properties[lbl] = props
            except Neo4jQueryError:
                warnings.append(f"Property sampling failed for label '{lbl}'.")

        for rel_type in rel_types[:50]:
            escaped = _escape_cypher_identifier(rel_type)
            try:
                records, _ = self.execute_read(
                    f"MATCH (a)-[r:{escaped}]->(b) "
                    "WITH keys(r) AS rkeys, labels(a) AS from_l, labels(b) AS to_l LIMIT 25 "
                    "RETURN collect(rkeys) AS prop_lists, collect(DISTINCT [from_l, to_l]) AS patterns"
                )
                any_succeeded = True
                if records:
                    prop_set: set[str] = set()
                    for plist in records[0].get("prop_lists") or []:
                        for prop in plist or []:
                            prop_set.add(str(prop))
                    relationship_properties[rel_type] = sorted(prop_set)

                    for pair in records[0].get("patterns") or []:
                        if isinstance(pair, (list, tuple)) and len(pair) == 2:
                            from_lbls = sorted(str(x) for x in (pair[0] or []))
                            to_lbls = sorted(str(x) for x in (pair[1] or []))
                            relationship_patterns.append(
                                RelationshipPattern(
                                    type=rel_type,
                                    from_labels=from_lbls,
                                    to_labels=to_lbls,
                                )
                            )
            except Neo4jQueryError:
                warnings.append(f"Property sampling failed for relationship '{rel_type}'.")

        return any_succeeded

    def _try_sample_relationship_patterns(
        self,
        rel_types: list[str],
        relationship_patterns: list[RelationshipPattern],
        warnings: list[str],
    ) -> None:
        """Optionally gather endpoint label patterns without downgrading Tier 1."""
        for rel_type in rel_types[:50]:
            escaped = _escape_cypher_identifier(rel_type)
            try:
                records, _ = self.execute_read(
                    f"MATCH (a)-[r:{escaped}]->(b) "
                    "WITH labels(a) AS from_l, labels(b) AS to_l LIMIT 25 "
                    "RETURN collect(DISTINCT [from_l, to_l]) AS patterns"
                )
                if records:
                    for pair in records[0].get("patterns") or []:
                        if isinstance(pair, (list, tuple)) and len(pair) == 2:
                            relationship_patterns.append(
                                RelationshipPattern(
                                    type=rel_type,
                                    from_labels=sorted(str(x) for x in (pair[0] or [])),
                                    to_labels=sorted(str(x) for x in (pair[1] or [])),
                                )
                            )
            except Neo4jQueryError:
                warnings.append(f"Pattern sampling skipped for relationship '{rel_type}'.")

    def _collect_label_counts(self, labels: list[str], warnings: list[str]) -> dict[str, int]:
        """Collect per-label node counts gracefully."""
        counts: dict[str, int] = {}
        for lbl in labels[:50]:
            escaped = _escape_cypher_identifier(lbl)
            try:
                records, _ = self.execute_read(f"MATCH (n:{escaped}) RETURN count(n) AS cnt")
                if records:
                    counts[lbl] = int(records[0].get("cnt") or 0)
            except Neo4jQueryError:
                warnings.append(f"Count query unavailable for label '{lbl}'.")
        return counts
