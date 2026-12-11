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

## Natural-language graph exploration

The AI explorer adds a backend-only Gemini layer:

1. The FastAPI service sends the question to Gemini for structured intent
   extraction. The schema allows only bounded graph operations and allowlisted
   node labels and relationship types; Gemini cannot submit or execute Cypher.
2. The backend resolves named targets against Neo4j and calls the existing
   read-only graph or impact services.
3. Gemini receives a bounded set of normalized graph facts and produces a
   concise explanation and suggested follow-up questions. Node descriptions
   are treated as untrusted data and are never treated as instructions.
4. The frontend displays that explanation and replaces the existing Cytoscape
   graph view with the returned nodes and directed edges. Selecting a result
   uses the existing node-inspection panel; the breadcrumb and return action
   restore the previous graph view.

The API key is read only by the backend and must never be added to frontend
configuration. Copy the root `.env.example` to `.env` and set `GEMINI_API_KEY`
there. The `.env` file is ignored by Git. Configure `GEMINI_MODEL` if needed;
the default is `gemini-2.5-flash`. `GEMINI_TIMEOUT_SECONDS` defaults to 12.

Install backend dependencies and start FastAPI from the `backend/` directory:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

In another terminal, start the frontend from `frontend/`:

```powershell
npm install
npm run dev
```

The natural-language endpoint is `POST /api/v1/ai/query`:

```json
{
  "question": "Which programs call BILLCALC?",
  "context_node_id": "prog:BILLCALC"
}
```

`context_node_id` is optional and is checked against the connected graph before
it is used. Responses contain `success`, `original_question`,
`interpreted_intent`, `explanation`, normalized `nodes` and directed `edges`,
execution `meta`, and `suggested_follow_up_questions`. Unsupported questions
return a structured explanation without executing a graph operation. Missing
targets, ambiguous names, disconnected Neo4j, missing Gemini configuration,
provider timeouts, rate limits, and malformed model responses return explicit
HTTP errors.

Example questions:

- Which programs call BILLCALC?
- What database tables does FEEPOST write to?
- Show the upstream dependencies of BILLCALC.
- What components are affected if BILLCALC changes?
- Explain the purpose of the Billing & Fee Engine application.
- Which business rules are connected to this application?
- Show the functions belonging to BILLCALC.

Run the backend and frontend tests with:

```powershell
# From backend/
.\.venv\Scripts\python.exe -m pytest -q

# From frontend/
npm test
npm run typecheck
npm run build
```

Backend AI tests mock Gemini and do not require a key or consume API quota.
