export interface GraphNode {
  id: string;
  neo4j_element_id?: string | null;
  source_id_type: "domain" | "composite" | "element_id";
  labels: string[];
  display_label: string;
  properties: Record<string, unknown>;
  abstraction_level: number;
  level:
    | "application"
    | "program"
    | "function"
    | "variable"
    | "database"
    | "field"
    | "business_rule"
    | null;
}

export interface GraphEdge {
  id: string;
  neo4j_element_id?: string | null;
  source: string;
  target: string;
  type: string;
  category: "hierarchy" | "dependency";
  properties: Record<string, unknown>;
  direction?: "incoming" | "outgoing" | null;
}

export interface GraphMeta {
  total_nodes: number;
  total_edges: number;
  truncated: boolean;
  has_more: boolean;
  limit: number | null;
  elapsed_ms: number;
}

export interface GraphResponse {
  nodes: GraphNode[];
  edges: GraphEdge[];
  meta: GraphMeta;
}

export interface HealthResponse {
  status: "ok";
  neo4j_connected: boolean;
  database: string | null;
  dedicated_readonly_credentials: boolean;
  schema_cached: boolean;
}

export interface SchemaSummary {
  labels: string[];
  relationship_types: string[];
  node_properties: Record<string, string[]>;
  relationship_properties: Record<string, string[]>;
  relationship_patterns: Array<{
    type: string;
    from_labels: string[];
    to_labels: string[];
  }>;
  label_counts: Record<string, number>;
  is_empty: boolean;
  introspection_tier: "schema_procedures" | "bounded_sample" | "minimal";
  warnings: string[];
  elapsed_ms: number;
}

export interface ConnectionStatusResponse {
  connected: boolean;
  database: string | null;
  empty_database: boolean;
  read_only_mode: boolean;
  dedicated_readonly_credentials: boolean;
  schema_summary: SchemaSummary;
  elapsed_ms: number;
}

export interface ConnectionRequest {
  uri: string;
  username: string;
  password: string;
  database?: string;
  readonly_username?: string;
  readonly_password?: string;
}

export const NODE_LABELS = [
  "Application",
  "Program",
  "Function",
  "Variable",
  "DatabaseTable",
  "Field",
  "BusinessRule",
] as const;

export const RELATIONSHIP_TYPES = [
  "CONTAINS",
  "CALLS",
  "READS",
  "WRITES",
  "DEPENDS_ON",
  "IMPLEMENTS",
  "USES",
] as const;
