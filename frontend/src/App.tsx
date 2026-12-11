import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api/client";
import {
  type AIQueryResponse,
  NODE_LABELS,
  RELATIONSHIP_TYPES,
  type ConnectionRequest,
  type GraphEdge,
  type GraphNode,
  type GraphResponse,
  type HealthResponse,
  type SchemaSummary,
} from "./api/types";
import { AIExplorer } from "./components/AIExplorer";
import { ConnectionDialog } from "./components/ConnectionDialog";
import { GraphCanvas, type LayoutName, type ThemeName } from "./components/GraphCanvas";
import { ImpactAnalysis } from "./components/ImpactAnalysis";

interface GraphView {
  title: string;
  graph: GraphResponse;
}

type AssistantTab = "inspect" | "chat";

const EMPTY_GRAPH: GraphResponse = {
  nodes: [],
  edges: [],
  meta: {
    total_nodes: 0,
    total_edges: 0,
    truncated: false,
    has_more: false,
    limit: 50,
    elapsed_ms: 0,
  },
};

function readTheme(): ThemeName {
  try {
    return localStorage.getItem("codered-theme") === "dark" ? "dark" : "light";
  } catch {
    return "light";
  }
}

function pretty(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null || typeof value !== "object") return String(value);
  return JSON.stringify(value);
}

function mergeGraphs(current: GraphResponse, incoming: GraphResponse): GraphResponse {
  const nodes = new Map(current.nodes.map((node) => [node.id, node]));
  incoming.nodes.forEach((node) => nodes.set(node.id, node));
  const edges = new Map(current.edges.map((edge) => [edge.id, edge]));
  incoming.edges.forEach((edge) => edges.set(edge.id, edge));
  return {
    nodes: [...nodes.values()],
    edges: [...edges.values()],
    meta: {
      ...incoming.meta,
      total_nodes: nodes.size,
      total_edges: edges.size,
      truncated: current.meta.truncated || incoming.meta.truncated,
      has_more: current.meta.has_more || incoming.meta.has_more,
    },
  };
}

function typeLabel(node: GraphNode): string {
  return node.labels[0] ?? node.level ?? "Node";
}

function App() {
  const [theme, setTheme] = useState<ThemeName>(readTheme);
  const [view, setView] = useState<GraphView>({ title: "Overview", graph: EMPTY_GRAPH });
  const [history, setHistory] = useState<GraphView[]>([]);
  const [historyIndex, setHistoryIndex] = useState(0);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthChecked, setHealthChecked] = useState(false);
  const [schema, setSchema] = useState<SchemaSummary | null>(null);
  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const [assistantTab, setAssistantTab] = useState<AssistantTab>("inspect");
  const [assistantCollapsed, setAssistantCollapsed] = useState(false);
  const [impactTarget, setImpactTarget] = useState<GraphNode | null>(null);
  const [showImpactAnalysis, setShowImpactAnalysis] = useState(false);
  const [nodeFilters, setNodeFilters] = useState<string[]>([]);
  const [edgeFilters, setEdgeFilters] = useState<string[]>([]);
  const [searchText, setSearchText] = useState("");
  const [searchResults, setSearchResults] = useState<GraphNode[]>([]);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [loadingGraph, setLoadingGraph] = useState(true);
  const [graphError, setGraphError] = useState<string | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [layout, setLayout] = useState<LayoutName>("dagre");
  const [graphControls, setGraphControls] = useState<{
    fit: () => void;
    relayout: () => void;
  } | null>(null);
  const [busyNodeAction, setBusyNodeAction] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [aiFitKey, setAiFitKey] = useState(0);

  const refresh = useCallback(async () => {
    setLoadingGraph(true);
    setGraphError(null);
    const healthRequest = api.health().then((result) => {
      setHealth(result);
      setHealthChecked(true);
      return result;
    }).catch((error: unknown) => {
      setHealth(null);
      setHealthChecked(true);
      setGraphError(error instanceof Error ? error.message : "Backend health could not be checked.");
      return null;
    });
    const graphRequest = api.overview().then((result) => {
      setView({ title: "Overview", graph: result });
      setHistory([]);
      setHistoryIndex(0);
      setSelectedNode(null);
    }).catch((error: unknown) => {
      setView({ title: "Overview", graph: EMPTY_GRAPH });
      setGraphError(error instanceof Error ? error.message : "The graph could not be loaded.");
    });
    const [healthResult] = await Promise.all([healthRequest, graphRequest]);
    if (healthResult?.neo4j_connected) {
      try {
        setSchema(await api.schema());
      } catch {
        setSchema(null);
      }
    } else {
      setSchema(null);
    }
    setLoadingGraph(false);
  }, []);

  useEffect(() => {
    void refresh();
    const interval = window.setInterval(() => {
      api.health().then((result) => {
        setHealth(result);
        setHealthChecked(true);
      }).catch(() => {
        setHealth(null);
        setHealthChecked(true);
      });
    }, 20_000);
    return () => window.clearInterval(interval);
  }, [refresh]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("codered-theme", theme);
    } catch {
      // Theme selection still works in privacy modes that disable local storage.
    }
  }, [theme]);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const compactLayout = window.matchMedia("(max-width: 820px)");
    const collapseOnSmallScreens = () => {
      if (compactLayout.matches) setAssistantCollapsed(true);
    };
    collapseOnSmallScreens();
    compactLayout.addEventListener("change", collapseOnSmallScreens);
    return () => compactLayout.removeEventListener("change", collapseOnSmallScreens);
  }, []);

  useEffect(() => {
    const term = searchText.trim();
    if (term.length < 2) {
      setSearchResults([]);
      setSearchError(null);
      return;
    }
    let active = true;
    const timeout = window.setTimeout(() => {
      api.search(term).then((result) => {
        if (active) {
          setSearchResults(result.nodes);
          setSearchError(null);
        }
      }).catch((error: unknown) => {
        if (active) {
          setSearchResults([]);
          setSearchError(error instanceof Error ? error.message : "Search failed.");
        }
      });
    }, 300);
    return () => {
      active = false;
      window.clearTimeout(timeout);
    };
  }, [searchText]);

  const visibleGraph = useMemo(() => {
    const permittedNodes = view.graph.nodes.filter(
      (node) => nodeFilters.length === 0 || node.labels.some((label) => nodeFilters.includes(label)),
    );
    const permittedIds = new Set(permittedNodes.map((node) => node.id));
    const permittedEdges = view.graph.edges.filter(
      (edge) =>
        permittedIds.has(edge.source) &&
        permittedIds.has(edge.target) &&
        (edgeFilters.length === 0 || edgeFilters.includes(edge.type)),
    );
    return { nodes: permittedNodes, edges: permittedEdges };
  }, [view.graph, nodeFilters, edgeFilters]);

  const currentSelectedNode = selectedNode;

  const navigateDrilldown = useCallback(async (node: GraphNode) => {
    setAssistantTab("inspect");
    setBusyNodeAction(true);
    setActionError(null);
    try {
      const graph = await api.drilldown(node.id);
      const next = { title: node.display_label, graph };
      setHistory((previous) => [...previous.slice(0, historyIndex), view]);
      setHistoryIndex(historyIndex + 1);
      setView(next);
      setSelectedNode(graph.nodes.find((item) => item.id === node.id) ?? node);
      setNodeFilters([]);
      setEdgeFilters([]);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not open this graph level.");
    } finally {
      setBusyNodeAction(false);
    }
  }, [historyIndex, view]);

  const expandSelected = useCallback(async () => {
    if (!selectedNode) return;
    setBusyNodeAction(true);
    setActionError(null);
    try {
      const expanded = await api.expand(selectedNode.id);
      setView((previous) => ({
        ...previous,
        graph: mergeGraphs(previous.graph, expanded),
      }));
      const updatedNode = expanded.nodes.find((node) => node.id === selectedNode.id);
      if (updatedNode) setSelectedNode(updatedNode);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Could not expand this node.");
    } finally {
      setBusyNodeAction(false);
    }
  }, [selectedNode]);

  const connect = useCallback(async (request: ConnectionRequest) => {
    const result = await api.connect(request);
    const updatedHealth = await api.health();
    setHealth(updatedHealth);
    setSchema(result.schema_summary);
    setDialogOpen(false);
    await refresh();
    return result;
  }, [refresh]);

  function restoreHistory(index: number) {
    if (index < 0 || index >= history.length) return;
    const target = history[index];
    setHistoryIndex(index);
    setView(target);
    setSelectedNode(null);
    setActionError(null);
  }

  function toggleFilter(current: string[], setCurrent: (next: string[]) => void, value: string) {
    setCurrent(current.includes(value) ? current.filter((entry) => entry !== value) : [...current, value]);
  }

  function pickSearchResult(node: GraphNode) {
    setSelectedNode(node);
    setAssistantTab("inspect");
    setActionError(null);
  }

  function selectGraphNode(node: GraphNode | null) {
    setSelectedNode(node);
    if (node) setAssistantTab("inspect");
  }

  function openImpactAnalysis(node: GraphNode) {
    setImpactTarget(node);
    setShowImpactAnalysis(true);
  }

  function returnToExplorer() {
    setShowImpactAnalysis(false);
    if (impactTarget) setSelectedNode(impactTarget);
  }

  function showAIResults(result: AIQueryResponse) {
    const focalName =
      result.interpreted_intent.target_node_name ??
      result.interpreted_intent.search_term;
    const focalNode = focalName
      ? result.nodes.find(
          (node) =>
            node.id.toLowerCase() === focalName.toLowerCase() ||
            node.display_label.toLowerCase() === focalName.toLowerCase(),
        ) ??
        result.nodes.find((node) =>
          node.display_label.toLowerCase().includes(focalName.toLowerCase()),
        )
      : null;
    const graph: GraphResponse = {
      nodes: result.nodes,
      edges: result.edges,
      meta: {
        total_nodes: result.meta.total_nodes,
        total_edges: result.meta.total_edges,
        truncated: result.meta.truncated,
        has_more: result.meta.truncated,
        limit: null,
        elapsed_ms: result.meta.graph_elapsed_ms,
      },
    };
    setHistory((previous) => [...previous.slice(0, historyIndex), view]);
    setHistoryIndex(historyIndex + 1);
    setView({
      title: `AI · ${result.original_question.slice(0, 48)}`,
      graph,
    });
    setSelectedNode(focalNode ?? null);
    setNodeFilters([]);
    setEdgeFilters([]);
    setActionError(null);
    setAiFitKey((current) => current + 1);
  }

  function returnFromAIResults() {
    if (historyIndex > 0) restoreHistory(0);
    else void refresh();
  }

  function clearAIResults() {
    if (view.title.startsWith("AI ·")) returnFromAIResults();
  }

  const hasFilters = nodeFilters.length > 0 || edgeFilters.length > 0;
  const visibleEdgeCounts = useMemo(
    () => new Set(visibleGraph.edges.map((edge: GraphEdge) => edge.id)).size,
    [visibleGraph.edges],
  );

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true">CR</span>
          <span className="brand-name">CODE RED</span>
          <span className="brand-divider" />
          <span className="product-name">Knowledge Graph Explorer</span>
        </div>
        <div className="topbar-actions">
          <button className="connection-pill" type="button" onClick={() => setDialogOpen(true)}>
            <span className={`status-dot ${health?.neo4j_connected ? "online" : "offline"}`} />
            {health?.neo4j_connected
              ? "Neo4j connected"
              : health
                ? "Neo4j disconnected"
                : healthChecked
                  ? "Backend unavailable"
                  : "Checking connection"}
            <span className="pill-chevron">⌄</span>
          </button>
          <button
            className="icon-button theme-toggle"
            type="button"
            onClick={() => setTheme((current) => current === "light" ? "dark" : "light")}
            aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
            title={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
          >
            {theme === "light" ? "◐" : "☼"}
          </button>
          <button
            className="button button-quiet refresh-button"
            type="button"
            onClick={() => void refresh()}
            disabled={loadingGraph}
          >
            <span aria-hidden="true">↻</span> Refresh graph
          </button>
        </div>
      </header>

      <div className={`workspace${assistantCollapsed && !(showImpactAnalysis && impactTarget) ? " workspace--assistant-collapsed" : ""}`}>
        {showImpactAnalysis && impactTarget ? (
          <ImpactAnalysis
            key={impactTarget.id}
            target={impactTarget}
            theme={theme}
            onReturn={returnToExplorer}
          />
        ) : (
          <>
        <aside className="sidebar">
          <section className="sidebar-section search-section">
            <div className="section-heading">
              <p className="eyebrow">FIND IN YOUR GRAPH</p>
            </div>
            <label className="search-field">
              <span aria-hidden="true">⌕</span>
              <input
                type="search"
                value={searchText}
                onChange={(event) => setSearchText(event.target.value)}
                placeholder="Search nodes…"
                aria-label="Search nodes"
              />
              {searchText && (
                <button type="button" aria-label="Clear search" onClick={() => setSearchText("")}>×</button>
              )}
            </label>
            {searchText.trim().length > 0 && searchText.trim().length < 2 && (
              <p className="search-hint">Enter at least 2 characters</p>
            )}
            {searchError && <p className="inline-error" role="alert">{searchError}</p>}
            {searchResults.length > 0 && (
              <div className="search-results" role="listbox" aria-label="Search results">
                <div className="results-caption">{searchResults.length} matches</div>
                {searchResults.map((node) => (
                  <button
                    className={`result-row ${selectedNode?.id === node.id ? "is-selected" : ""}`}
                    key={node.id}
                    type="button"
                    onClick={() => pickSearchResult(node)}
                    role="option"
                    aria-selected={selectedNode?.id === node.id}
                  >
                    <span className={`mini-node node-${typeLabel(node)}`} />
                    <span className="result-copy">
                      <strong>{node.display_label}</strong>
                      <small>{typeLabel(node)}</small>
                    </span>
                    <span className="result-arrow">›</span>
                  </button>
                ))}
              </div>
            )}
            {searchText.trim().length >= 2 && !searchError && searchResults.length === 0 && (
              <p className="search-hint">No matching nodes found.</p>
            )}
          </section>

          <section className="sidebar-section filter-section">
            <div className="filter-title-row">
              <p className="eyebrow">NODE TYPES</p>
              {nodeFilters.length > 0 && <span className="filter-count">{nodeFilters.length}</span>}
            </div>
            <div className="filter-list">
              {NODE_LABELS.map((label) => (
                <label className="filter-option" key={label}>
                  <input
                    type="checkbox"
                    checked={nodeFilters.includes(label)}
                    onChange={() => toggleFilter(nodeFilters, setNodeFilters, label)}
                  />
                  <span className={`legend-dot node-${label}`} />
                  <span>{label === "DatabaseTable" ? "Database table" : label}</span>
                  <span className="filter-total">
                    {view.graph.nodes.filter((node) => node.labels.includes(label)).length || ""}
                  </span>
                </label>
              ))}
            </div>
          </section>

          <section className="sidebar-section filter-section relationship-section">
            <div className="filter-title-row">
              <p className="eyebrow">RELATIONSHIPS</p>
              {edgeFilters.length > 0 && <span className="filter-count">{edgeFilters.length}</span>}
            </div>
            <div className="relationship-chips">
              {RELATIONSHIP_TYPES.map((type) => (
                <button
                  key={type}
                  type="button"
                  className={`relationship-chip ${edgeFilters.includes(type) ? "active" : ""}`}
                  onClick={() => toggleFilter(edgeFilters, setEdgeFilters, type)}
                  aria-pressed={edgeFilters.includes(type)}
                >
                  {type}
                </button>
              ))}
            </div>
            {hasFilters && (
              <button
                className="clear-filters"
                type="button"
                onClick={() => { setNodeFilters([]); setEdgeFilters([]); }}
              >
                Clear all filters
              </button>
            )}
          </section>

          <section className="sidebar-footer">
            <span className="footer-rule" />
            <p>READ-ONLY EXPLORATION</p>
            <span>Graph data is never modified from this view.</span>
          </section>
        </aside>

        <section className="main-content">
          <div className="page-heading">
            <div>
              <p className="eyebrow">APPLICATION LANDSCAPE</p>
              <h1>Knowledge Graph Explorer</h1>
              <p className="page-subtitle">Follow the connections across your application estate.</p>
            </div>
            <div className="graph-summary" aria-label="Displayed graph counts">
              <div><strong>{visibleGraph.nodes.length}</strong><span>nodes shown</span></div>
              <span className="summary-divider" />
              <div><strong>{visibleEdgeCounts}</strong><span>relationships</span></div>
            </div>
          </div>

          <nav className="breadcrumbs" aria-label="Graph navigation">
            <button
              type="button"
              className={`breadcrumb ${historyIndex === 0 ? "current" : ""}`}
              onClick={() => {
                if (history.length) restoreHistory(0);
                else void refresh();
              }}
            >
              Overview
            </button>
            {history.slice(1, historyIndex).map((item, index) => (
              <span className="breadcrumb-segment" key={`${item.title}-${index}`}>
                <span aria-hidden="true">/</span>
                <button
                  type="button"
                  className="breadcrumb"
                  onClick={() => restoreHistory(index + 1)}
                >
                  {item.title}
                </button>
              </span>
            ))}
            {historyIndex > 0 && (
              <span className="breadcrumb-segment">
                <span aria-hidden="true">/</span>
                <span className="breadcrumb current">{view.title}</span>
              </span>
            )}
            {view.graph.meta.has_more && <span className="bounded-note">Showing a bounded result</span>}
          </nav>

          {graphError && (
            <div className="error-banner" role="alert">
              <span>{graphError}</span>
              <button type="button" onClick={() => void refresh()}>Try again</button>
            </div>
          )}

          <div className="graph-layout">
            <section className="graph-panel">
              <div className="graph-toolbar">
                <div className="canvas-title">
                  <span className="canvas-marker" />
                  <span>{view.title}</span>
                  {loadingGraph && <span className="loading-label">Loading</span>}
                </div>
                <div className="toolbar-controls">
                  <label className="layout-control">
                    <span>Layout</span>
                    <select
                      value={layout}
                      onChange={(event) => setLayout(event.target.value as LayoutName)}
                      aria-label="Graph layout"
                    >
                      <option value="dagre">Hierarchical</option>
                      <option value="fcose">Force-directed</option>
                    </select>
                  </label>
                  <button
                    type="button"
                    className="toolbar-button"
                    onClick={() => graphControls?.relayout()}
                    disabled={visibleGraph.nodes.length === 0}
                  >
                    Reset layout
                  </button>
                  <button
                    type="button"
                    className="toolbar-button fit-button"
                    onClick={() => graphControls?.fit()}
                    disabled={visibleGraph.nodes.length === 0}
                  >
                    Fit
                  </button>
                </div>
              </div>
              <div className="canvas-stage">
                <GraphCanvas
                  nodes={visibleGraph.nodes}
                  edges={visibleGraph.edges}
                  selectedId={selectedNode?.id ?? null}
                  theme={theme}
                  layout={layout}
                  onSelect={selectGraphNode}
                  onDrilldown={navigateDrilldown}
                  onReady={setGraphControls}
                  fitKey={view.title.startsWith("AI ·") ? aiFitKey : undefined}
                />
                {!loadingGraph && visibleGraph.nodes.length === 0 && (
                  <div className="empty-state">
                    <div className="empty-mark">∅</div>
                    <h2>{hasFilters ? "No nodes match these filters" : "No graph to display"}</h2>
                    <p>
                      {hasFilters
                        ? "Clear or adjust the selected filters to see more of the graph."
                        : view.title.startsWith("AI ·")
                          ? "The question returned no graph nodes. Try an example or refine the name."
                          : graphError
                          ? "Check the backend connection, then try loading the graph again."
                          : "This overview returned no nodes. Connect a populated Neo4j database to begin."}
                    </p>
                    {hasFilters ? (
                      <button className="button button-quiet" onClick={() => { setNodeFilters([]); setEdgeFilters([]); }}>
                        Clear filters
                      </button>
                    ) : (
                      <button className="button button-primary" onClick={() => void refresh()}>
                        Reload overview
                      </button>
                    )}
                  </div>
                )}
                <div className="canvas-help">Scroll to zoom · Drag to pan · Double-click a node to open</div>
              </div>
              <div className="graph-legend">
                <span className="eyebrow">ENTITY KEY</span>
                {NODE_LABELS.slice(0, 5).map((label) => (
                  <span className="legend-item" key={label}>
                    <i className={`legend-dot node-${label}`} />{label === "DatabaseTable" ? "Table" : label}
                  </span>
                ))}
                <span className="legend-item">
                  <i className="edge-key" />Relationship
                </span>
              </div>
            </section>

          </div>
        </section>
        <aside
          className={`assistant-panel${assistantCollapsed ? " is-collapsed" : ""}`}
          aria-label="Assistant panel"
        >
          <div className="assistant-expanded-content" hidden={assistantCollapsed}>
            <div className="assistant-panel-heading">
              <div>
                <p className="eyebrow">WORKBENCH</p>
                <h2>Assistant</h2>
              </div>
              <button
                className="icon-button assistant-collapse-button"
                type="button"
                onClick={() => setAssistantCollapsed(true)}
                aria-label="Collapse assistant panel"
                title="Collapse assistant panel"
              >
                ›
              </button>
            </div>
            <div className="assistant-tabs" role="tablist" aria-label="Assistant views">
              <button
                id="assistant-tab-inspect"
                className={`assistant-tab${assistantTab === "inspect" ? " is-active" : ""}`}
                type="button"
                role="tab"
                aria-selected={assistantTab === "inspect"}
                aria-controls="assistant-panel-inspect"
                onClick={() => setAssistantTab("inspect")}
              >
                Inspect
              </button>
              <button
                id="assistant-tab-chat"
                className={`assistant-tab${assistantTab === "chat" ? " is-active" : ""}`}
                type="button"
                role="tab"
                aria-selected={assistantTab === "chat"}
                aria-controls="assistant-panel-chat"
                onClick={() => setAssistantTab("chat")}
              >
                AI Chat
              </button>
            </div>
            <div
              className="assistant-tab-panel"
              id="assistant-panel-inspect"
              role="tabpanel"
              aria-labelledby="assistant-tab-inspect"
              hidden={assistantTab !== "inspect"}
            >
              <div className="details-panel">
                <div className="details-heading">
                  <p className="eyebrow">SELECTED ENTITY</p>
                  <span className="details-index">{selectedNode ? "01" : "—"}</span>
                </div>
                {currentSelectedNode ? (
                  <div className="node-details">
                    <span className={`details-type node-${typeLabel(currentSelectedNode)}`}>
                      {typeLabel(currentSelectedNode)}
                    </span>
                    <h2>{currentSelectedNode.display_label}</h2>
                    <p className="node-id">{currentSelectedNode.id}</p>
                    <div className="detail-actions">
                      <button
                        className="button button-primary"
                        type="button"
                        disabled={busyNodeAction}
                        onClick={() => void expandSelected()}
                      >
                        {busyNodeAction ? "Working…" : "Expand connections"}
                      </button>
                      <button
                        className="button button-quiet"
                        type="button"
                        disabled={busyNodeAction}
                        onClick={() => void navigateDrilldown(currentSelectedNode)}
                      >
                        Open next level
                      </button>
                      <button
                        className="button button-quiet"
                        type="button"
                        onClick={() => openImpactAnalysis(currentSelectedNode)}
                      >
                        Analyze impact
                      </button>
                    </div>
                    {actionError && <p className="inline-error" role="alert">{actionError}</p>}
                    {!view.graph.nodes.some((node) => node.id === currentSelectedNode.id) && (
                      <p className="detail-notice">
                        This search result is outside the current view. Open next level to inspect its returned connections.
                      </p>
                    )}
                    <div className="property-list">
                      <h3>Properties <span>{Object.keys(currentSelectedNode.properties).length}</span></h3>
                      {Object.entries(currentSelectedNode.properties).map(([key, value]) => (
                        <div className="property-row" key={key}>
                          <span>{key}</span>
                          <strong title={pretty(value)}>{pretty(value)}</strong>
                        </div>
                      ))}
                      {Object.keys(currentSelectedNode.properties).length === 0 && (
                        <p className="muted-copy">No properties were returned for this node.</p>
                      )}
                    </div>
                    <div className="node-metadata">
                      <div><span>Entity label</span><strong>{currentSelectedNode.labels.join(", ") || "—"}</strong></div>
                      <div><span>Abstraction level</span><strong>{currentSelectedNode.abstraction_level}</strong></div>
                      <div><span>Identifier source</span><strong>{currentSelectedNode.source_id_type}</strong></div>
                    </div>
                  </div>
                ) : (
                  <div className="details-empty">
                    <span className="details-empty-mark">◌</span>
                    <h2>Select a node</h2>
                    <p>Choose an entity in the graph to inspect its properties and connections.</p>
                    <span className="details-tip">Tip · Double-click a node to explore its next level.</span>
                  </div>
                )}
                <div className="details-footer">
                  <span>DISPLAYED GRAPH</span>
                  <strong>{visibleGraph.nodes.length} nodes · {visibleEdgeCounts} relationships</strong>
                  {view.graph.meta.has_more && <small>The backend returned a bounded result set.</small>}
                </div>
              </div>
            </div>
            <div
              className="assistant-tab-panel chat-tab-panel"
              id="assistant-panel-chat"
              role="tabpanel"
              aria-labelledby="assistant-tab-chat"
              hidden={assistantTab !== "chat"}
            >
              <AIExplorer
                contextNode={selectedNode}
                canReturnToOverview={view.title.startsWith("AI ·") && historyIndex > 0}
                onGraphResults={showAIResults}
                onClear={clearAIResults}
                onReturnToOverview={returnFromAIResults}
                onSelectResultNode={(node) => {
                  setSelectedNode(node);
                  setAssistantTab("inspect");
                  setActionError(null);
                }}
              />
            </div>
          </div>
          {assistantCollapsed && (
            <button
              className="assistant-expand-button"
              type="button"
              onClick={() => setAssistantCollapsed(false)}
              aria-label="Expand assistant panel"
              title="Expand assistant panel"
            >
              <span aria-hidden="true">‹</span>
              <span className="assistant-expand-label">Assistant</span>
            </button>
          )}
        </aside>
          </>
        )}
      </div>
      {dialogOpen && (
        <ConnectionDialog
          health={health}
          schema={schema}
          onClose={() => setDialogOpen(false)}
          onConnect={connect}
        />
      )}
    </main>
  );
}

export default App;
