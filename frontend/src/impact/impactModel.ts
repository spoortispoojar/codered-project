import type {
  GraphEdge,
  GraphNode,
  ImpactDirection,
  ImpactNode,
  ImpactResponse,
} from "../api/types";

export type ImpactRole = "target" | ImpactDirection | "both";

export interface ImpactNodePresentation {
  role: ImpactRole;
  label: string;
  hopDistance?: number;
  upstreamHopDistance?: number;
  downstreamHopDistance?: number;
}

export interface ImpactGraphPresentation {
  targetId: string;
  nodes: Record<string, ImpactNodePresentation>;
  edgeDirections: Record<string, ImpactRole>;
}

export interface ImpactGraphModel {
  nodes: GraphNode[];
  edges: GraphEdge[];
  presentation: ImpactGraphPresentation;
}

export interface ImpactMetrics {
  upstreamCount: number;
  downstreamCount: number;
  uniqueAffectedCount: number;
  relationshipCount: number;
  maxObservedHops: number;
  truncated: boolean;
}

export function parseImpactDepth(value: number): value is 1 | 2 | 3 | 4 {
  return value === 1 || value === 2 || value === 3 || value === 4;
}

interface AffectedNode {
  node: ImpactNode;
  upstreamHopDistance?: number;
  downstreamHopDistance?: number;
}

function nodeLabel(
  node: GraphNode,
  direction: ImpactRole,
  upstreamHopDistance?: number,
  downstreamHopDistance?: number,
): string {
  if (direction === "target") return `${node.display_label}\nTARGET`;
  if (direction === "both") {
    return `${node.display_label}\nBOTH · ${upstreamHopDistance}/${downstreamHopDistance} hops`;
  }
  const hopDistance =
    direction === "upstream" ? upstreamHopDistance : downstreamHopDistance;
  return `${node.display_label}\n${direction === "upstream" ? "UP" : "DOWN"} · ${hopDistance} ${hopDistance === 1 ? "hop" : "hops"}`;
}

export function buildImpactGraph(
  response: ImpactResponse,
  showUpstream = true,
  showDownstream = true,
): ImpactGraphModel {
  const affected = new Map<string, AffectedNode>();
  response.upstream.nodes.forEach((node) => {
    if (node.id === response.target.id) return;
    const previous = affected.get(node.id);
    affected.set(node.id, {
      node: previous?.node ?? node,
      upstreamHopDistance: Math.min(
        previous?.upstreamHopDistance ?? Number.POSITIVE_INFINITY,
        node.hop_distance,
      ),
      downstreamHopDistance: previous?.downstreamHopDistance,
    });
  });
  response.downstream.nodes.forEach((node) => {
    if (node.id === response.target.id) return;
    const previous = affected.get(node.id);
    affected.set(node.id, {
      node: previous?.node ?? node,
      upstreamHopDistance: previous?.upstreamHopDistance,
      downstreamHopDistance: Math.min(
        previous?.downstreamHopDistance ?? Number.POSITIVE_INFINITY,
        node.hop_distance,
      ),
    });
  });

  const includedNodes = new Map<string, GraphNode>([[response.target.id, response.target]]);
  const nodePresentation: Record<string, ImpactNodePresentation> = {
    [response.target.id]: {
      role: "target",
      label: nodeLabel(response.target, "target"),
    },
  };
  affected.forEach(({ node, upstreamHopDistance, downstreamHopDistance }, id) => {
    const isUpstream = upstreamHopDistance !== undefined;
    const isDownstream = downstreamHopDistance !== undefined;
    const showNodeUpstream = isUpstream && showUpstream;
    const showNodeDownstream = isDownstream && showDownstream;
    if (!showNodeUpstream && !showNodeDownstream) return;

    const role: ImpactRole =
      showNodeUpstream && showNodeDownstream
        ? "both"
        : showNodeUpstream
          ? "upstream"
          : "downstream";
    const hopDistance = Math.min(
      upstreamHopDistance ?? Number.POSITIVE_INFINITY,
      downstreamHopDistance ?? Number.POSITIVE_INFINITY,
    );
    includedNodes.set(id, node);
    nodePresentation[id] = {
      role,
      label: nodeLabel(
        node,
        role,
        showNodeUpstream ? upstreamHopDistance : undefined,
        showNodeDownstream ? downstreamHopDistance : undefined,
      ),
      hopDistance,
      upstreamHopDistance,
      downstreamHopDistance,
    };
  });

  const edgeMap = new Map<string, GraphEdge>();
  const edgeSides = new Map<string, Set<ImpactDirection>>();
  const addGroupEdges = (direction: ImpactDirection, visible: boolean, edges: GraphEdge[]) => {
    if (!visible) return;
    edges.forEach((edge) => {
      if (!includedNodes.has(edge.source) || !includedNodes.has(edge.target)) return;
      edgeMap.set(edge.id, edge);
      const sides = edgeSides.get(edge.id) ?? new Set<ImpactDirection>();
      sides.add(direction);
      edgeSides.set(edge.id, sides);
    });
  };
  addGroupEdges("upstream", showUpstream, response.upstream.edges);
  addGroupEdges("downstream", showDownstream, response.downstream.edges);

  const edgeDirections: Record<string, ImpactRole> = {};
  edgeSides.forEach((sides, id) => {
    edgeDirections[id] =
      sides.size > 1 ? "both" : sides.values().next().value ?? "upstream";
  });

  return {
    nodes: [...includedNodes.values()],
    edges: [...edgeMap.values()],
    presentation: {
      targetId: response.target.id,
      nodes: nodePresentation,
      edgeDirections,
    },
  };
}

export function summarizeImpact(response: ImpactResponse): ImpactMetrics {
  const uniqueIds = new Set<string>();
  let maxObservedHops = 0;
  [...response.upstream.nodes, ...response.downstream.nodes].forEach((node) => {
    if (node.id !== response.target.id) uniqueIds.add(node.id);
    maxObservedHops = Math.max(maxObservedHops, node.hop_distance);
  });
  const edgeIds = new Set([
    ...response.upstream.edges.map((edge) => edge.id),
    ...response.downstream.edges.map((edge) => edge.id),
  ]);
  return {
    upstreamCount: response.upstream.nodes.filter((node) => node.id !== response.target.id).length,
    downstreamCount: response.downstream.nodes.filter((node) => node.id !== response.target.id).length,
    uniqueAffectedCount: uniqueIds.size,
    relationshipCount: edgeIds.size,
    maxObservedHops,
    truncated: response.meta.truncated,
  };
}
