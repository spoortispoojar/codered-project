import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./client";
import type { ImpactResponse } from "./types";

const emptyImpact: ImpactResponse = {
  target: {
    id: "app:ledger",
    source_id_type: "domain",
    labels: ["Application"],
    display_label: "Ledger",
    properties: { name: "Ledger" },
    abstraction_level: 1,
    level: "application",
  },
  upstream: { nodes: [], edges: [] },
  downstream: { nodes: [], edges: [] },
  summary: {
    upstream_count: 0,
    downstream_count: 0,
    total_affected_nodes: 0,
    max_depth: 2,
  },
  meta: {
    requested_depth: 2,
    truncated: false,
    result_limit: 100,
    elapsed_ms: 1,
  },
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("impact API client", () => {
  it("requests the selected node and depth and returns the backend response", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => emptyImpact,
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await api.impact("app:ledger", 3);

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/graph/impact/app%3Aledger?depth=3",
      expect.objectContaining({
        headers: { Accept: "application/json" },
        signal: expect.any(AbortSignal),
      }),
    );
    expect(result).toEqual(emptyImpact);
  });

  it.each([
    [404, "Graph node not found."],
    [422, "depth must be between 1 and 4"],
    [503, "Neo4j is temporarily unavailable."],
  ])("preserves backend error %i and its detail", async (status, detail) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false,
      status,
      json: async () => ({ detail }),
    }));

    const request = api.impact("missing", 2);
    await expect(request).rejects.toBeInstanceOf(ApiError);
    await expect(request).rejects.toMatchObject({ status, message: detail });
  });
});
