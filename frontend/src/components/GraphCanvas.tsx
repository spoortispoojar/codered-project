import { useEffect, useRef } from "react";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import dagre from "cytoscape-dagre";
import fcose from "cytoscape-fcose";
import type { GraphEdge, GraphNode } from "../api/types";
import type { ImpactGraphPresentation } from "../impact/impactModel";

cytoscape.use(dagre);
cytoscape.use(fcose);

export type LayoutName = "dagre" | "fcose";
export type ThemeName = "light" | "dark";

interface GraphCanvasProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedId: string | null;
  theme: ThemeName;
  layout: LayoutName;
  onSelect: (node: GraphNode | null) => void;
  onDrilldown: (node: GraphNode) => void;
  onReady?: (controls: { fit: () => void; relayout: () => void }) => void;
  impactPresentation?: ImpactGraphPresentation;
  fitKey?: number;
}

const NODE_COLORS: Record<string, string> = {
  Application: "#8A4960",
  Program: "#B77D88",
  Function: "#C49A6C",
  Variable: "#7E9187",
  DatabaseTable: "#78899C",
  Field: "#78899C",
  BusinessRule: "#A18A70",
};

function nodeColor(node: GraphNode): string {
  const label = node.labels.find((item) => item in NODE_COLORS);
  return (label && NODE_COLORS[label]) || "#8A4960";
}

function graphStyle(theme: ThemeName): cytoscape.StylesheetJson {
  const dark = theme === "dark";
  const text = dark ? "#F3EDE7" : "#292625";
  const muted = dark ? "#BEB0B0" : "#746B67";
  const border = dark ? "#211D1F" : "#FCFAF7";
  const edge = dark ? "#9A878B" : "#8E817A";
  const highlight = dark ? "#F0C1CC" : "#722F43";
  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "background-color": "data(color)",
        color: text,
        "font-family": "Arial, sans-serif",
        "font-size": "11px",
        "font-weight": "bold",
        "text-wrap": "wrap",
        "text-max-width": "110px",
        "text-valign": "bottom",
        "text-margin-y": 8,
        width: 38,
        height: 38,
        "border-width": 2,
        "border-color": border,
        "overlay-opacity": 0,
      },
    },
    {
      selector: "node:selected",
      style: {
        "border-width": 4,
        "border-color": highlight,
        "underlay-color": highlight,
        "underlay-opacity": 0.17,
        "underlay-padding": 10,
        "z-index": 10,
      },
    },
    {
      selector: 'node[impactRole = "target"]',
      style: {
        width: 58,
        height: 58,
        "border-width": 5,
        "border-color": "#C49A6C",
        "underlay-opacity": 0,
        "z-index": 12,
      },
    },
    {
      selector: 'node[impactRole = "upstream"]',
      style: {
        "border-width": 4,
        "border-color": "#78899C",
        "border-style": "dashed",
      },
    },
    {
      selector: 'node[impactRole = "downstream"]',
      style: {
        "border-width": 4,
        "border-color": "#B77D88",
      },
    },
    {
      selector: 'node[impactRole = "both"]',
      style: {
        "border-width": 4,
        "border-color": "#C49A6C",
        "border-style": "dashed",
      },
    },
    {
      selector: "node.dimmed",
      style: { opacity: 0.2 },
    },
    {
      selector: "node.neighbor",
      style: { "border-width": 3, "border-color": highlight, "underlay-color": highlight, "underlay-opacity": 0.18 },
    },
    {
      selector: 'node.neighbor[impactRole = "upstream"]',
      style: {
        "border-color": "#78899C",
        "border-style": "dashed",
        "underlay-opacity": 0,
      },
    },
    {
      selector: 'node.neighbor[impactRole = "target"]',
      style: {
        "border-width": 5,
        "border-color": "#C49A6C",
        "underlay-opacity": 0,
      },
    },
    {
      selector: 'node.neighbor[impactRole = "downstream"]',
      style: { "border-color": "#B77D88", "underlay-opacity": 0 },
    },
    {
      selector: 'node.neighbor[impactRole = "both"]',
      style: {
        "border-color": "#C49A6C",
        "border-style": "dashed",
        "underlay-opacity": 0,
      },
    },
    {
      selector: "edge",
      style: {
        width: "1.5px",
        "line-color": edge,
        "target-arrow-color": edge,
        "target-arrow-shape": "triangle",
        "curve-style": "bezier",
        label: "data(label)",
        color: muted,
        "font-size": "8px",
        "text-rotation": "autorotate",
        "text-background-color": dark ? "#393034" : "#FCFAF7",
        "text-background-opacity": 0.9,
        "text-background-padding": "2px",
        "arrow-scale": 0.8,
      },
    },
    {
      selector: "edge.dimmed",
      style: { opacity: 0.12 },
    },
    {
      selector: 'edge[impactDirection = "upstream"]',
      style: {
        "line-color": "#78899C",
        "target-arrow-color": "#78899C",
        "line-style": "dashed",
        width: 2,
      },
    },
    {
      selector: 'edge[impactDirection = "downstream"]',
      style: {
        "line-color": "#B77D88",
        "target-arrow-color": "#B77D88",
        "line-style": "solid",
        width: 2,
      },
    },
    {
      selector: 'edge[impactDirection = "both"]',
      style: {
        "line-color": "#C49A6C",
        "target-arrow-color": "#C49A6C",
        "line-style": "dashed",
        width: 2.5,
      },
    },
    {
      selector: "edge.highlighted",
      style: {
        width: 2.6,
        "line-color": highlight,
        "target-arrow-color": highlight,
        color: text,
        "z-index": 5,
      },
    },
    {
      selector: 'edge.highlighted[impactDirection = "upstream"]',
      style: {
        "line-color": "#78899C",
        "target-arrow-color": "#78899C",
        "line-style": "dashed",
      },
    },
    {
      selector: 'edge.highlighted[impactDirection = "downstream"]',
      style: {
        "line-color": "#B77D88",
        "target-arrow-color": "#B77D88",
        "line-style": "solid",
      },
    },
    {
      selector: 'edge.highlighted[impactDirection = "both"]',
      style: {
        "line-color": "#C49A6C",
        "target-arrow-color": "#C49A6C",
        "line-style": "dashed",
      },
    },
  ];
}

function layoutOptions(layout: LayoutName): cytoscape.LayoutOptions {
  if (layout === "dagre") {
    return {
      name: "dagre",
      rankDir: "LR",
      nodeSep: 36,
      rankSep: 92,
      edgeSep: 12,
      padding: 48,
      animate: false,
    } as cytoscape.LayoutOptions;
  }
  return {
    name: "fcose",
    quality: "default",
    randomize: true,
    animate: false,
    nodeRepulsion: 6500,
    idealEdgeLength: 100,
    edgeElasticity: 0.25,
    gravity: 0.2,
    numIter: 700,
    padding: 48,
  } as cytoscape.LayoutOptions;
}

export function GraphCanvas({
  nodes,
  edges,
  selectedId,
  theme,
  layout,
  onSelect,
  onDrilldown,
  onReady,
  impactPresentation,
  fitKey,
}: GraphCanvasProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const cyRef = useRef<Core | null>(null);
  const nodesRef = useRef(nodes);
  const selectRef = useRef(onSelect);
  const drilldownRef = useRef(onDrilldown);
  const layoutRef = useRef(layout);
  nodesRef.current = nodes;
  selectRef.current = onSelect;
  drilldownRef.current = onDrilldown;
  layoutRef.current = layout;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const cy = cytoscape({
      container: host,
      elements: [],
      style: graphStyle(theme),
      minZoom: 0.15,
      maxZoom: 3,
      selectionType: "single",
      boxSelectionEnabled: false,
    });
    cyRef.current = cy;
    const selectNode = (event: cytoscape.EventObject) => {
      const current = nodesRef.current.find((item) => item.id === event.target.id());
      if (current) selectRef.current(current);
    };
    const clearSelection = (event: cytoscape.EventObject) => {
      if (event.target === cy) selectRef.current(null);
    };
    const openNode = (event: cytoscape.EventObject) => {
      const current = nodesRef.current.find((item) => item.id === event.target.id());
      if (current) drilldownRef.current(current);
    };
    cy.on("tap", "node", selectNode);
    cy.on("tap", clearSelection);
    cy.on("dbltap", "node", openNode);
    onReady?.({
      fit: () => cy.fit(undefined, 52),
      relayout: () => cy.layout(layoutOptions(layoutRef.current)).run(),
    });
    const resizeObserver = new ResizeObserver(() => cy.resize());
    resizeObserver.observe(host);
    return () => {
      resizeObserver.disconnect();
      cy.removeAllListeners();
      cy.destroy();
      cyRef.current = null;
    };
  }, []);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.style(graphStyle(theme)).update();
  }, [theme]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    const nodeById = new Map(nodes.map((node) => [node.id, node]));
    const edgeById = new Map(edges.map((edge) => [edge.id, edge]));
    cy.batch(() => {
      cy.edges().forEach((edge) => {
        if (!edgeById.has(edge.id())) edge.remove();
      });
      cy.nodes().forEach((node) => {
        if (!nodeById.has(node.id())) node.remove();
      });

      nodes.forEach((node) => {
        const existing = cy.getElementById(node.id);
        const impactNode = impactPresentation?.nodes[node.id];
        const data = {
          id: node.id,
          label: impactNode?.label ?? node.display_label,
          color: nodeColor(node),
          ...(impactNode ? { impactRole: impactNode.role } : {}),
        };
        if (existing.length) existing.data(data);
        else cy.add({ group: "nodes", data });
      });

      edges.forEach((edge) => {
        if (!cy.getElementById(edge.id).empty()) return;
        if (!cy.getElementById(edge.source).length || !cy.getElementById(edge.target).length) return;
        const impactDirection = impactPresentation?.edgeDirections[edge.id];
        const element: ElementDefinition = {
          group: "edges",
          data: {
            id: edge.id,
            source: edge.source,
            target: edge.target,
            label: edge.type,
            ...(impactDirection ? { impactDirection } : {}),
          },
        };
        cy.add(element);
      });
    });
    if (nodes.length) {
      const graphLayout = cy.layout(layoutOptions(layout));
      if (fitKey !== undefined) {
        graphLayout.one("layoutstop", () => cy.fit(undefined, 52));
      }
      graphLayout.run();
    } else cy.elements().remove();
  }, [nodes, edges, layout, impactPresentation, fitKey]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    cy.nodes().unselect();
    if (selectedId && cy.getElementById(selectedId).length) {
      const selected = cy.getElementById(selectedId);
      selected.select();
      const neighborhood = selected.closedNeighborhood();
      cy.elements().removeClass("dimmed neighbor highlighted");
      cy.elements()
        .not(neighborhood)
        .not(selected)
        .addClass("dimmed");
      neighborhood.nodes().not(selected).addClass("neighbor");
      neighborhood.edges().addClass("highlighted");
    } else {
      cy.elements().removeClass("dimmed neighbor highlighted");
    }
  }, [selectedId, nodes, edges]);

  return <div className="graph-canvas" ref={hostRef} aria-label="Interactive knowledge graph" />;
}
