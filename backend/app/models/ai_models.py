"""Strict request, intent, and response models for natural-language graph exploration."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.graph_models import GraphEdge, GraphNode

AIIntentOperation = Literal[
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

NodeLabel = Literal[
    "Application",
    "Program",
    "Function",
    "Variable",
    "DatabaseTable",
    "Field",
    "BusinessRule",
]

RelationshipType = Literal[
    "CONTAINS",
    "CALLS",
    "READS",
    "WRITES",
    "DEPENDS_ON",
    "IMPLEMENTS",
    "USES",
]

ImpactDirection = Literal["upstream", "downstream", "both"]


class AIIntent(BaseModel):
    """Allowlisted graph operation extracted from a natural-language question."""

    model_config = ConfigDict(extra="forbid")

    operation: AIIntentOperation
    target_node_name: str | None = Field(default=None, max_length=200)
    search_term: str | None = Field(default=None, max_length=200)
    node_labels: list[NodeLabel] = Field(default_factory=list, max_length=7)
    relationship_types: list[RelationshipType] = Field(default_factory=list, max_length=7)
    direction: Literal["incoming", "outgoing", "both"] | None = None
    depth: int | None = Field(default=None, ge=1, le=4)

    @field_validator("target_node_name", "search_term", mode="before")
    @classmethod
    def clean_optional_text(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            return value
        return value.strip() or None

    @field_validator("node_labels", "relationship_types")
    @classmethod
    def deduplicate_filters(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def validate_operation_fields(self) -> "AIIntent":
        target_operations = {
            "explore_node",
            "find_upstream",
            "find_downstream",
            "impact_analysis",
            "explain_node",
            "find_relationships",
        }
        depth_operations = {"find_upstream", "find_downstream", "impact_analysis"}

        if self.operation == "search_nodes":
            if not self.search_term:
                raise ValueError("search_nodes requires a search_term.")
        elif self.search_term is not None:
            raise ValueError("search_term is only valid for search_nodes.")

        if self.operation not in target_operations and self.target_node_name is not None:
            raise ValueError("target_node_name is not valid for this operation.")
        if self.operation not in {"search_nodes", "find_relationships"} and self.node_labels:
            raise ValueError("node_labels are not valid for this operation.")
        if self.operation != "find_relationships" and (
            self.relationship_types or self.direction is not None
        ):
            raise ValueError("Relationship filters are only valid for find_relationships.")
        if self.operation not in depth_operations and self.depth is not None:
            raise ValueError("depth is only valid for impact operations.")
        return self


class AIQueryRequest(BaseModel):
    """Question submitted to the AI-assisted graph explorer."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    context_node_id: str | None = Field(default=None, max_length=256)

    @field_validator("question")
    @classmethod
    def strip_question(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Question cannot be blank.")
        return cleaned

    @field_validator("context_node_id")
    @classmethod
    def strip_context_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AIExplanation(BaseModel):
    """Grounded explanation and bounded follow-up prompts returned by Gemini."""

    model_config = ConfigDict(extra="forbid")

    explanation: str = Field(min_length=1, max_length=1200)
    suggested_follow_up_questions: list[str] = Field(default_factory=list, max_length=3)

    @field_validator("explanation")
    @classmethod
    def clean_explanation(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Explanation cannot be blank.")
        return cleaned

    @field_validator("suggested_follow_up_questions")
    @classmethod
    def clean_follow_ups(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if any(len(value) > 200 for value in cleaned):
            raise ValueError("Follow-up questions must not exceed 200 characters.")
        return list(dict.fromkeys(cleaned))[:3]


class AIResultNode(GraphNode):
    """Normalized node with optional direction and hop information for impact results."""

    model_config = ConfigDict(extra="forbid")

    hop_distance: int | None = Field(default=None, ge=1, le=4)
    impact_direction: ImpactDirection | None = None
    upstream_hop_distance: int | None = Field(default=None, ge=1, le=4)
    downstream_hop_distance: int | None = Field(default=None, ge=1, le=4)


class AIQueryMeta(BaseModel):
    """Bounded execution metadata for an AI-assisted graph query."""

    operation: AIIntentOperation
    total_nodes: int = Field(ge=0)
    total_edges: int = Field(ge=0)
    truncated: bool = False
    requested_depth: int | None = Field(default=None, ge=1, le=4)
    graph_elapsed_ms: float = Field(ge=0)
    elapsed_ms: float = Field(ge=0)


class AIQueryResponse(BaseModel):
    """Natural-language query result, including the graph data used for its explanation."""

    success: bool
    original_question: str
    interpreted_intent: AIIntent
    explanation: str
    nodes: list[AIResultNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    meta: AIQueryMeta
    suggested_follow_up_questions: list[str] = Field(default_factory=list, max_length=3)
