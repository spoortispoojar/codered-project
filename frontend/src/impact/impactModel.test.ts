import { describe, expect, it } from "vitest";
import type {
  GraphEdge,
  GraphNode,
  ImpactNode,
  ImpactResponse,
} from "../api/types";
import {
  buildImpactGraph,
  parseImpactDepth,
  summarizeImpact,
} from "./impactModel";

function graphNode(id: string, label: string): GraphNode {
  return {
    id,
    source_id_type: "domain",
    labels: ["Program"],
    display_label: label,
    properties: { id, name: label },
    abstraction_level: 2,
    level: "program",
  };
}

function affected(
  id: string,
  label: string,
  direction: "upstream" | "downstream",
  hopDistance: number,
): ImpactNode {
  return {
    ...graphNode(id, label),
    hop_distance: hopDistance,
    impact_direction: direction,
  };
}

function edge(id: string, source: string, target: string): GraphEdge {
  return {
    id,
    source,
    target,
    type: "CALLS",
    category: "dependency",
    properties: {},
  };
}

function response(
  upstreamNodes: ImpactNode[] = [],
  downstreamNodes: ImpactNode[] = [],
  upstreamEdges: GraphEdge[] = [],
  downstreamEdges: GraphEdge[] = [],
): ImpactResponse {
  return {
    target: graphNode("target", "Target"),
    upstream: { nodes: upstreamNodes, edges: upstreamEdges },
    downstream: { nodes: downstreamNodes, edges: downstreamEdges },
    summary: {
      upstream_count: upstreamNodes.length,
      downstream_count: downstreamNodes.length,
      total_affected_nodes: new Set(
        [...upstreamNodes, ...downstreamNodes].map((node) => node.id),
      ).size,
      max_depth: 2,
    },
    meta: {
      requested_depth: 2,
      truncated: false,
      result_limit: 100,
      elapsed_ms: 2,
    },
  };
}

describe("buildImpactGraph", () => {
  it("deduplicates overlapping nodes and edges without reversing relationship endpoints", () => {
    const shared = affected("shared", "Shared", "upstream", 2);
    const input = response(
      [affected("up", "Upstream", "upstream", 1), shared],
      [affected("down", "Downstream", "downstream", 1), affected("shared", "Shared", "downstream", 1)],
      [edge("in", "up", "target"), edge("shared-in", "shared", "target")],
      [edge("out", "target", "down"), edge("shared-in", "shared", "target")],
    );

    const graph = buildImpactGraph(input);
    expect(graph.nodes.map((node) => node.id)).toEqual(["target", "up", "shared", "down"]);
    expect(graph.edges).toHaveLength(3);
    expect(graph.edges.find((item) => item.id === "in")).toMatchObject({
      source: "up",
      target: "target",
    });
    expect(graph.presentation.nodes.shared).toMatchObject({
      role: "both",
      hopDistance: 1,
      upstreamHopDistance: 2,
      downstreamHopDistance: 1,
    });
    expect(graph.presentation.edgeDirections["shared-in"]).toBe("both");
  });

  it("filters upstream and downstream paths independently while retaining the target", () => {
    const input = response(
      [affected("up", "Upstream", "upstream", 1)],
      [affected("down", "Downstream", "downstream", 1)],
      [edge("in", "up", "target")],
      [edge("out", "target", "down")],
    );

    const graph = buildImpactGraph(input, false, true);
    expect(graph.nodes.map((node) => node.id)).toEqual(["target", "down"]);
    expect(graph.edges.map((item) => item.id)).toEqual(["out"]);
  });

  it("uses the visible side when a node belongs to both directions", () => {
    const input = response(
      [affected("shared", "Shared", "upstream", 2)],
      [affected("shared", "Shared", "downstream", 1)],
    );

    const graph = buildImpactGraph(input, false, true);
    expect(graph.presentation.nodes.shared).toMatchObject({
      role: "downstream",
      hopDistance: 1,
      label: "Shared\nDOWN · 1 hop",
    });
  });

  it("keeps an isolated target as a valid graph", () => {
    const graph = buildImpactGraph(response());
    expect(graph.nodes.map((node) => node.id)).toEqual(["target"]);
    expect(graph.edges).toEqual([]);
  });
});

describe("summarizeImpact", () => {
  it("counts unique affected nodes, unique relationships, observed hops, and truncation", () => {
    const result = response(
      [affected("shared", "Shared", "upstream", 3)],
      [
        affected("shared", "Shared", "downstream", 1),
        affected("other", "Other", "downstream", 2),
      ],
      [edge("same", "shared", "target")],
      [edge("same", "shared", "target"), edge("other-edge", "target", "other")],
    );
    result.meta.truncated = true;

    expect(summarizeImpact(result)).toEqual({
      upstreamCount: 1,
      downstreamCount: 2,
      uniqueAffectedCount: 2,
      relationshipCount: 2,
      maxObservedHops: 3,
      truncated: true,
    });
  });

  describe("impact depth selection", () => {
    it.each([1, 2, 3, 4])("accepts depth %i", (depth) => {
      expect(parseImpactDepth(depth)).toBe(true);
    });

    it.each([0, 5, -1])("rejects unsupported depth %i", (depth) => {
      expect(parseImpactDepth(depth)).toBe(false);
    });
  });

  it("returns zero counts for an isolated node", () => {
    expect(summarizeImpact(response())).toEqual({
      upstreamCount: 0,
      downstreamCount: 0,
      uniqueAffectedCount: 0,
      relationshipCount: 0,
      maxObservedHops: 0,
      truncated: false,
    });
  });
});
