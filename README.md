# CODE RED

AI-assisted Neo4j knowledge graph visualization with natural-language exploration,
multiple abstraction levels, and upstream/downstream impact analysis.

## Graph navigation API

Module 3 exposes bounded, read-only endpoints under `/api/v1/graph`:

- `GET /overview` returns Applications and immediate `CONTAINS` hierarchy (and
  application dependencies). Optional parameters: `application_id`, `labels`,
  `relationship_types`, and `limit`.
- `GET /drilldown/{node_id}` returns a node and its immediate, label-appropriate
  hierarchy and dependency connections.
- `GET /expand/{node_id}` returns one-hop incoming and outgoing relationships.
- `GET /search?q=...` searches node property values case-insensitively; optional
  `labels` limits the matching node labels.

All endpoints return the shared normalized graph response (`nodes`, `edges`,
and `meta`). The default page limit is 50; the configured `MAX_QUERY_LIMIT`
(default 100) is the maximum. Label and relationship filters accept comma-separated
values from the seven seeded node labels and seven seeded relationship types.
