import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import type {
  GraphNode,
  ImpactDepth,
  ImpactResponse,
} from "../api/types";
import { GraphCanvas, type LayoutName, type ThemeName } from "./GraphCanvas";
import {
  buildImpactGraph,
  parseImpactDepth,
  summarizeImpact,
} from "../impact/impactModel";

interface ImpactAnalysisProps {
  target: GraphNode;
  theme: ThemeName;
  onReturn: () => void;
}

const DEPTHS: ImpactDepth[] = [1, 2, 3, 4];

function nodeType(node: GraphNode): string {
  return node.labels[0] ?? node.level ?? "Node";
}

function impactErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) {
      return "This target node was not found. Return to the explorer and choose another node.";
    }
    if (error.status === 422) {
      return "The backend rejected this depth. Choose a value from 1 to 4 and try again.";
    }
    if (error.status === 503 || error.status === 401) {
      return error.message || "The graph backend is unavailable. Check the Neo4j connection.";
    }
    return error.message;
  }
  return error instanceof Error ? error.message : "Impact analysis could not be completed.";
}

function readProperty(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null || typeof value !== "object") return String(value);
  return JSON.stringify(value);
}

export function ImpactAnalysis({
  target,
  theme,
  onReturn,
}: ImpactAnalysisProps) {
  const [depth, setDepth] = useState<ImpactDepth>(2);
  const [impact, setImpact] = useState<ImpactResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showUpstream, setShowUpstream] = useState(true);
  const [showDownstream, setShowDownstream] = useState(true);
  const [selectedId, setSelectedId] = useState(target.id);
  const [layout, setLayout] = useState<LayoutName>("dagre");
  const [graphControls, setGraphControls] = useState<{
    fit: () => void;
    relayout: () => void;
  } | null>(null);
  const requestId = useRef(0);

  useEffect(() => {
    requestId.current += 1;
    setImpact(null);
    setError(null);
    setLoading(false);
    setSelectedId(target.id);
    setShowUpstream(true);
    setShowDownstream(true);
  }, [target.id]);

  useEffect(() => () => {
    requestId.current += 1;
  }, []);

  const graph = useMemo(
    () => impact
      ? buildImpactGraph(impact, showUpstream, showDownstream)
      : {
          nodes: [target],
          edges: [],
          presentation: {
            targetId: target.id,
            nodes: {
              [target.id]: {
                role: "target" as const,
                label: `${target.display_label}\nTARGET`,
              },
            },
            edgeDirections: {},
          },
        },
    [impact, showUpstream, showDownstream, target],
  );
  const metrics = useMemo(
    () => impact ? summarizeImpact(impact) : null,
    [impact],
  );

  useEffect(() => {
    if (!graph.nodes.some((node) => node.id === selectedId)) {
      setSelectedId(target.id);
    }
  }, [graph.nodes, selectedId, target.id]);

  const runAnalysis = useCallback(async () => {
    const activeRequestId = ++requestId.current;
    setLoading(true);
    setError(null);
    setImpact(null);
    setSelectedId(target.id);
    try {
      const result = await api.impact(target.id, depth);
      if (requestId.current === activeRequestId) setImpact(result);
    } catch (reason) {
      if (requestId.current === activeRequestId) {
        setError(impactErrorMessage(reason));
      }
    } finally {
      if (requestId.current === activeRequestId) setLoading(false);
    }
  }, [depth, target.id]);

  function changeDepth(value: string) {
    const candidate = Number(value);
    if (!parseImpactDepth(candidate)) return;
    requestId.current += 1;
    setDepth(candidate);
    setImpact(null);
    setError(null);
    setLoading(false);
    setSelectedId(target.id);
  }

  function clearAnalysis() {
    requestId.current += 1;
    setImpact(null);
    setError(null);
    setLoading(false);
    setSelectedId(target.id);
  }

  const selectedNode: GraphNode =
    selectedId === target.id
      ? impact?.target ?? target
      : impact?.upstream.nodes.find((node) => node.id === selectedId) ??
        impact?.downstream.nodes.find((node) => node.id === selectedId) ??
        impact?.target ??
        target;
  const upstreamNode = impact?.upstream.nodes.find((node) => node.id === selectedNode.id);
  const downstreamNode = impact?.downstream.nodes.find((node) => node.id === selectedNode.id);
  const nodeById = useMemo(() => {
    const map = new Map<string, GraphNode>([[target.id, impact?.target ?? target]]);
    impact?.upstream.nodes.forEach((node) => map.set(node.id, node));
    impact?.downstream.nodes.forEach((node) => map.set(node.id, node));
    return map;
  }, [impact, target]);
  const relatedEdges = useMemo(() => {
    if (!impact) return [];
    const byId = new Map([
      ...impact.upstream.edges,
      ...impact.downstream.edges,
    ].map((edge) => [edge.id, edge]));
    return [...byId.values()].filter(
      (edge) => edge.source === selectedNode.id || edge.target === selectedNode.id,
    );
  }, [impact, selectedNode.id]);
  const edgeSideById = useMemo(() => {
    const sides = new Map<string, Set<"upstream" | "downstream">>();
    impact?.upstream.edges.forEach((edge) => {
      const group = sides.get(edge.id) ?? new Set();
      group.add("upstream");
      sides.set(edge.id, group);
    });
    impact?.downstream.edges.forEach((edge) => {
      const group = sides.get(edge.id) ?? new Set();
      group.add("downstream");
      sides.set(edge.id, group);
    });
    return sides;
  }, [impact]);

  return (
    <section className="impact-workspace" aria-labelledby="impact-title">
      <div className="impact-page-heading">
        <div>
          <p className="eyebrow">DEPENDENCY ANALYSIS</p>
          <h1 id="impact-title">Visual impact analysis</h1>
          <p className="page-subtitle">
            Trace the dependencies around <strong>{target.display_label}</strong>.
          </p>
        </div>
        <button className="button button-quiet" type="button" onClick={onReturn}>
          <span aria-hidden="true">←</span> Back to explorer
        </button>
      </div>

      <div className="impact-controls">
        <div className="impact-target">
          <span className="impact-target-mark" aria-hidden="true">◎</span>
          <div>
            <span className="eyebrow">ANALYSIS TARGET</span>
            <strong>{target.display_label}</strong>
            <small>{nodeType(target)} · {target.id}</small>
          </div>
        </div>
        <div className="impact-depth-control">
          <label htmlFor="impact-depth">Dependency depth</label>
          <select
            id="impact-depth"
            value={depth}
            onChange={(event) => changeDepth(event.target.value)}
            disabled={loading}
          >
            {DEPTHS.map((value) => (
              <option value={value} key={value}>{value} {value === 1 ? "hop" : "hops"}</option>
            ))}
          </select>
        </div>
        <div className="impact-actions">
          <button
            className="button button-primary"
            type="button"
            onClick={() => void runAnalysis()}
            disabled={loading}
          >
            {loading ? "Analyzing…" : impact ? "Refresh analysis" : "Run impact analysis"}
          </button>
          <button
            className="button button-quiet"
            type="button"
            onClick={clearAnalysis}
            disabled={!impact && !error && !loading}
          >
            Clear analysis
          </button>
        </div>
      </div>

      {error && (
        <div className="impact-error" role="alert">
          <span>{error}</span>
          <button type="button" onClick={() => void runAnalysis()}>Try again</button>
        </div>
      )}
      {impact?.meta.truncated && (
        <div className="impact-warning" role="status">
          Results were limited by the backend ({impact.meta.result_limit} paths). Counts may be incomplete.
        </div>
      )}

      <div className="impact-summary" aria-label="Impact summary">
        <div>
          <span>UPSTREAM</span>
          <strong>{metrics ? metrics.upstreamCount : "—"}</strong>
          <small>affected nodes</small>
        </div>
        <div>
          <span>DOWNSTREAM</span>
          <strong>{metrics ? metrics.downstreamCount : "—"}</strong>
          <small>affected nodes</small>
        </div>
        <div>
          <span>UNIQUE TOTAL</span>
          <strong>{metrics ? metrics.uniqueAffectedCount : "—"}</strong>
          <small>distinct affected nodes</small>
        </div>
        <div>
          <span>DEEPEST OBSERVED</span>
          <strong>{metrics ? metrics.maxObservedHops : "—"}</strong>
          <small>hops from target</small>
        </div>
        <div>
          <span>RELATIONSHIPS</span>
          <strong>{metrics ? metrics.relationshipCount : "—"}</strong>
          <small>returned edges</small>
        </div>
      </div>

      <div className="impact-layout">
        <section className="impact-graph-panel">
          <div className="impact-graph-toolbar">
            <div className="impact-legend" aria-label="Impact direction legend">
              <span><i className="impact-key impact-key-target" />Target</span>
              <button
                type="button"
                className={`impact-visibility ${showUpstream ? "active" : ""}`}
                aria-pressed={showUpstream}
                onClick={() => setShowUpstream((visible) => !visible)}
              >
                <i className="impact-key impact-key-upstream" />Upstream
                {metrics && <small>{metrics.upstreamCount}</small>}
              </button>
              <button
                type="button"
                className={`impact-visibility ${showDownstream ? "active" : ""}`}
                aria-pressed={showDownstream}
                onClick={() => setShowDownstream((visible) => !visible)}
              >
                <i className="impact-key impact-key-downstream" />Downstream
                {metrics && <small>{metrics.downstreamCount}</small>}
              </button>
            </div>
            <div className="toolbar-controls">
              <label className="layout-control">
                <span>Layout</span>
                <select
                  value={layout}
                  onChange={(event) => setLayout(event.target.value as LayoutName)}
                  aria-label="Impact graph layout"
                >
                  <option value="dagre">Directional</option>
                  <option value="fcose">Force-directed</option>
                </select>
              </label>
              <button
                type="button"
                className="toolbar-button"
                onClick={() => graphControls?.relayout()}
              >
                Reset layout
              </button>
              <button
                type="button"
                className="toolbar-button fit-button"
                onClick={() => graphControls?.fit()}
              >
                Fit
              </button>
            </div>
          </div>
          <div className="impact-canvas-stage">
            <GraphCanvas
              nodes={graph.nodes}
              edges={graph.edges}
              selectedId={selectedId}
              theme={theme}
              layout={layout}
              impactPresentation={graph.presentation}
              onSelect={(node) => setSelectedId(node?.id ?? target.id)}
              onDrilldown={(node) => setSelectedId(node.id)}
              onReady={setGraphControls}
            />
            {loading && (
              <div className="impact-loading" role="status">
                <span className="loading-indicator" />
                <strong>Tracing dependencies</strong>
                <span>Asking the backend to follow paths up to {depth} {depth === 1 ? "hop" : "hops"}.</span>
              </div>
            )}
            {impact && metrics?.uniqueAffectedCount === 0 && !loading && (
              <div className="impact-empty-note" role="status">
                No upstream or downstream dependencies were returned within {impact.meta.requested_depth}{" "}
                {impact.meta.requested_depth === 1 ? "hop" : "hops"}. The target remains in view.
              </div>
            )}
            {!impact && !loading && !error && (
              <div className="impact-prompt">
                <span>Target centered · Directed paths will extend left and right</span>
              </div>
            )}
          </div>
          <div className="impact-graph-footer">
            <span>Arrows retain the original relationship direction.</span>
            {impact && <span>Backend query · {impact.meta.elapsed_ms.toFixed(1)} ms</span>}
          </div>
        </section>

        <aside className="impact-details-panel">
          <div className="details-heading">
            <p className="eyebrow">SELECTED ENTITY</p>
            {selectedNode.id === target.id && <span className="target-tag">TARGET</span>}
          </div>
          <div className="impact-node-details">
            <span className={`details-type node-${nodeType(selectedNode)}`}>
              {nodeType(selectedNode)}
            </span>
            <h2>{selectedNode.display_label}</h2>
            <p className="node-id">{selectedNode.id}</p>
            {selectedNode.id !== target.id && (
              <div className="impact-hop-list">
                {upstreamNode && (
                  <span className="hop-badge upstream-badge">
                    Upstream · {upstreamNode.hop_distance}{" "}
                    {upstreamNode.hop_distance === 1 ? "hop" : "hops"}
                  </span>
                )}
                {downstreamNode && (
                  <span className="hop-badge downstream-badge">
                    Downstream · {downstreamNode.hop_distance}{" "}
                    {downstreamNode.hop_distance === 1 ? "hop" : "hops"}
                  </span>
                )}
              </div>
            )}

            {relatedEdges.length > 0 && (
              <section className="impact-related">
                <h3>Related dependencies <span>{relatedEdges.length}</span></h3>
                {relatedEdges.map((edge) => {
                  const source = nodeById.get(edge.source);
                  const destination = nodeById.get(edge.target);
                  const sides = edgeSideById.get(edge.id);
                  return (
                    <div className="impact-edge-row" key={edge.id}>
                      <strong>{edge.type}</strong>
                      <span>
                        {source?.display_label ?? edge.source}
                        <i aria-hidden="true">→</i>
                        {destination?.display_label ?? edge.target}
                      </span>
                      <small>{sides ? [...sides].join(" + ") : "dependency"}</small>
                    </div>
                  );
                })}
              </section>
            )}

            <div className="property-list impact-properties">
              <h3>Properties <span>{Object.keys(selectedNode.properties).length}</span></h3>
              {Object.entries(selectedNode.properties).map(([key, value]) => (
                <div className="property-row" key={key}>
                  <span>{key}</span>
                  <strong title={readProperty(value)}>{readProperty(value)}</strong>
                </div>
              ))}
              {Object.keys(selectedNode.properties).length === 0 && (
                <p className="muted-copy">No properties were returned for this node.</p>
              )}
            </div>
          </div>
          <div className="impact-detail-foot">
            {upstreamNode || downstreamNode
              ? "Hop distance is the shortest path returned for this direction."
              : "Analyzed target · dependency paths originate from this node."}
          </div>
        </aside>
      </div>
    </section>
  );
}
