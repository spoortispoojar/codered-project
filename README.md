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
- `GET /impact/{node_id}?depth=2` returns bounded upstream and downstream
  dependency paths; the allowed depth is 1-4 hops.

All endpoints return the shared normalized graph response (`nodes`, `edges`,
and `meta`). The default page limit is 50; the configured `MAX_QUERY_LIMIT`
(default 100) is the maximum. Label and relationship filters accept comma-separated
values from the seven seeded node labels and seven seeded relationship types.

### Impact direction semantics

Impact traversal follows only `CALLS`, `READS`, `WRITES`, `DEPENDS_ON`,
`IMPLEMENTS`, and `USES`; `CONTAINS` is excluded because containment alone does
not establish dependency propagation. For a stored edge `A -[TYPE]-> B`,
downstream traversal follows `A` to `B`, while upstream traversal walks the edge
in reverse to find entities that reference or act on `B`. Returned edges always
retain their original `source`, `target`, and relationship type. These are
dependency-impact paths, not a guarantee of runtime causality; in particular,
`READS` describes an input dependency and `WRITES` an output relationship.

## Frontend

The React/Vite knowledge graph explorer is in `frontend/`. It calls the
read-only graph endpoints and backend health/connection endpoints; Neo4j
credentials are entered only when initiating a connection and are not persisted
in the browser.

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local
npm run dev
```

Set `VITE_API_BASE_URL` in `frontend/.env.local` when the FastAPI API is not at
`http://localhost:8000`. The backend allows the default Vite origins; configure
`CORS_ORIGINS` in the backend environment if serving the frontend from another
origin. The frontend build and strict TypeScript check are available through
`npm run build` and `npm run typecheck`.
