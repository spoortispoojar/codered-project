"""Pydantic models for Neo4j connection, schema introspection, and normalized graphs."""

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, SecretStr, field_validator


class ConnectionRequest(BaseModel):
    """Payload to connect dynamically to a live Neo4j instance."""

    uri: str = Field(..., min_length=1, description="Bolt URI (e.g., neo4j+s://<id>.databases.neo4j.io)")
    username: str = Field(..., min_length=1)
    password: SecretStr = Field(..., min_length=1)
    database: Optional[str] = Field(
        default=None,
        description="Optional database name; omit or leave blank to use server/AuraDB default.",
    )
    readonly_username: Optional[str] = Field(default=None)
    readonly_password: Optional[SecretStr] = Field(default=None)

    @field_validator("uri", "username")
    @classmethod
    def strip_required_strings(cls, value: str) -> str:
        """Trim surrounding whitespace and reject blank values."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Value cannot be blank.")
        return cleaned

    @field_validator("database", "readonly_username", mode="before")
    @classmethod
    def normalize_optional_strings(cls, value: Any) -> Optional[str]:
        """Normalize empty optional strings to None."""
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    def resolve_effective_auth(self) -> tuple[str, str, bool]:
        """Prefer dedicated read-only credentials when both username and password are supplied."""
        if self.readonly_username and self.readonly_password:
            ro_pw = self.readonly_password.get_secret_value()
            if ro_pw:
                return self.readonly_username, ro_pw, True
        return self.username, self.password.get_secret_value(), False


class RelationshipPattern(BaseModel):
    """Observed endpoint label combinations for a relationship type."""

    type: str
    from_labels: list[str] = Field(default_factory=list)
    to_labels: list[str] = Field(default_factory=list)


class SchemaSummary(BaseModel):
    """Introspected Neo4j schema metadata across fallback tiers."""

    labels: list[str] = Field(default_factory=list)
    relationship_types: list[str] = Field(default_factory=list)
    node_properties: dict[str, list[str]] = Field(default_factory=dict)
    relationship_properties: dict[str, list[str]] = Field(default_factory=dict)
    relationship_patterns: list[RelationshipPattern] = Field(default_factory=list)
    label_counts: dict[str, int] = Field(default_factory=dict)
    is_empty: bool = False
    introspection_tier: Literal["schema_procedures", "bounded_sample", "minimal"]
    warnings: list[str] = Field(default_factory=list)
    elapsed_ms: float = 0.0


class ConnectionStatusResponse(BaseModel):
    """Result of establishing and introspecting a Neo4j connection."""

    connected: bool
    database: Optional[str] = None
    empty_database: bool = False
    read_only_mode: bool = True
    dedicated_readonly_credentials: bool = False
    schema_summary: SchemaSummary
    elapsed_ms: float


class HealthResponse(BaseModel):
    """Backend service health and Neo4j connectivity status."""

    status: Literal["ok"] = "ok"
    neo4j_connected: bool
    database: Optional[str] = None
    dedicated_readonly_credentials: bool = False
    schema_cached: bool = False


class GraphNode(BaseModel):
    """Normalized graph node ready for visualization and state deduplication."""

    id: str
    neo4j_element_id: Optional[str] = None
    source_id_type: Literal["domain", "composite", "element_id"]
    labels: list[str] = Field(default_factory=list)
    display_label: str
    properties: dict[str, Any] = Field(default_factory=dict)
    abstraction_level: int = Field(default=2, ge=1, le=3)
    level: Optional[
        Literal[
            "application",
            "program",
            "function",
            "variable",
            "database",
            "field",
            "business_rule",
        ]
    ] = None


class GraphEdge(BaseModel):
    """Normalized directed graph relationship with hierarchy/dependency classification."""

    id: str
    neo4j_element_id: Optional[str] = None
    source: str
    target: str
    type: str
    category: Literal["hierarchy", "dependency"]
    properties: dict[str, Any] = Field(default_factory=dict)
    direction: Optional[Literal["incoming", "outgoing"]] = None


class GraphMeta(BaseModel):
    """Execution metadata returned with normalized graph payloads."""

    total_nodes: int
    total_edges: int
    truncated: bool = False
    has_more: bool = False
    limit: Optional[int] = None
    elapsed_ms: float = 0.0


class GraphResponse(BaseModel):
    """Standardized graph response envelope."""

    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    meta: GraphMeta


class ImpactNode(GraphNode):
    """Normalized affected node annotated with shortest distance and impact side."""

    hop_distance: int = Field(ge=1, le=4)
    impact_direction: Literal["upstream", "downstream"]


class ImpactGroup(BaseModel):
    """Affected nodes and original directed relationships for one impact direction."""

    nodes: list[ImpactNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


class ImpactSummary(BaseModel):
    """Unique affected-node counts for an impact response."""

    upstream_count: int
    downstream_count: int
    total_affected_nodes: int
    max_depth: int = Field(ge=1, le=4)


class ImpactMeta(BaseModel):
    """Traversal parameters and truncation metadata."""

    requested_depth: int = Field(ge=1, le=4)
    truncated: bool = False
    result_limit: int
    elapsed_ms: float = 0.0


class ImpactResponse(BaseModel):
    """Upstream/downstream impact analysis around one selected target."""

    target: GraphNode
    upstream: ImpactGroup
    downstream: ImpactGroup
    summary: ImpactSummary
    meta: ImpactMeta
