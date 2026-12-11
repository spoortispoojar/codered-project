import type {
  AIQueryRequest,
  AIQueryResponse,
  ConnectionRequest,
  ConnectionStatusResponse,
  GraphResponse,
  HealthResponse,
  ImpactDepth,
  ImpactResponse,
  SchemaSummary,
} from "./types";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000")
  .trim()
  .replace(/\/+$/, "");
const REQUEST_TIMEOUT_MS = 12_000;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      signal: controller.signal,
      headers: {
        Accept: "application/json",
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
    });
    if (!response.ok) {
      let message = `Request failed (${response.status})`;
      try {
        const body: unknown = await response.json();
        if (
          typeof body === "object" &&
          body !== null &&
          "detail" in body &&
          typeof body.detail === "string"
        ) {
          message = body.detail;
        }
      } catch {
        // Keep the HTTP status message when the server does not return JSON.
      }
      throw new ApiError(message, response.status);
    }
    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("The backend did not respond before the request timed out.");
    }
    if (error instanceof TypeError) {
      throw new ApiError("Could not reach the backend. Check that the API is running.");
    }
    throw error;
  } finally {
    window.clearTimeout(timeout);
  }
}

function queryString(params: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value) query.set(key, value);
  });
  const result = query.toString();
  return result ? `?${result}` : "";
}

export const api = {
  health: () => request<HealthResponse>("/api/v1/health"),
  schema: () => request<SchemaSummary>("/api/v1/connection/schema"),
  connect: (payload: ConnectionRequest) =>
    request<ConnectionStatusResponse>("/api/v1/connection/connect", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  overview: () =>
    request<GraphResponse>("/api/v1/graph/overview?limit=50"),
  drilldown: (nodeId: string) =>
    request<GraphResponse>(
      `/api/v1/graph/drilldown/${encodeURIComponent(nodeId)}?limit=50`,
    ),
  expand: (nodeId: string) =>
    request<GraphResponse>(
      `/api/v1/graph/expand/${encodeURIComponent(nodeId)}?limit=50`,
    ),
  search: (term: string) =>
    request<GraphResponse>(`/api/v1/graph/search${queryString({ q: term, limit: "50" })}`),
  impact: (nodeId: string, depth: ImpactDepth) =>
    request<ImpactResponse>(
      `/api/v1/graph/impact/${encodeURIComponent(nodeId)}${queryString({ depth: String(depth) })}`,
    ),
  aiQuery: (question: string, contextNodeId?: string) =>
    request<AIQueryResponse>("/api/v1/ai/query", {
      method: "POST",
      body: JSON.stringify({
        question,
        ...(contextNodeId ? { context_node_id: contextNodeId } : {}),
      } satisfies AIQueryRequest),
    }),
};
