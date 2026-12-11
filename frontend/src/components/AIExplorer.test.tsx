import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "../api/client";
import type { AIQueryResponse, GraphNode } from "../api/types";
import { AIExplorer } from "./AIExplorer";

const target: GraphNode = {
  id: "prog:BILLCALC",
  source_id_type: "domain",
  labels: ["Program"],
  display_label: "BILLCALC",
  properties: { id: "prog:BILLCALC", name: "BILLCALC" },
  abstraction_level: 2,
  level: "program",
};

const result: AIQueryResponse = {
  success: true,
  original_question: "Which programs call BILLCALC?",
  interpreted_intent: {
    operation: "find_relationships",
    target_node_name: "BILLCALC",
    search_term: null,
    node_labels: ["Program"],
    relationship_types: ["CALLS"],
    direction: "incoming",
    depth: null,
  },
  explanation: "FEEPOST calls BILLCALC.",
  nodes: [
    { ...target },
    {
      ...target,
      id: "prog:FEEPOST",
      display_label: "FEEPOST",
      properties: { id: "prog:FEEPOST", name: "FEEPOST" },
    },
  ],
  edges: [
    {
      id: "feepost-calls-billcalc",
      source: "prog:FEEPOST",
      target: "prog:BILLCALC",
      type: "CALLS",
      category: "dependency",
      properties: {},
    },
  ],
  meta: {
    operation: "find_relationships",
    total_nodes: 2,
    total_edges: 1,
    truncated: false,
    requested_depth: null,
    graph_elapsed_ms: 2,
    elapsed_ms: 20,
  },
  suggested_follow_up_questions: ["Show downstream dependencies of BILLCALC"],
};

function renderExplorer(
  onGraphResults = vi.fn(),
  canReturnToOverview = false,
  onClear = vi.fn(),
  onSelectResultNode = vi.fn(),
) {
  return render(
    <AIExplorer
      contextNode={target}
      canReturnToOverview={canReturnToOverview}
      onGraphResults={onGraphResults}
      onClear={onClear}
      onReturnToOverview={vi.fn()}
      onSelectResultNode={onSelectResultNode}
    />,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("AIExplorer", () => {
  it("submits a suggested question with selected-node context and integrates returned graph data", async () => {
    let resolveRequest!: (response: AIQueryResponse) => void;
    vi.spyOn(api, "aiQuery").mockImplementation(
      () => new Promise((resolve) => { resolveRequest = resolve; }),
    );
    const onGraphResults = vi.fn();
    const onSelectResultNode = vi.fn();
    renderExplorer(onGraphResults, false, vi.fn(), onSelectResultNode);

    fireEvent.click(screen.getByRole("button", { name: /Which programs call BILLCALC/ }));

    expect(screen.getByRole("status").textContent).toContain("Tracing the graph");
    expect(api.aiQuery).toHaveBeenCalledWith(
      "Which programs call BILLCALC?",
      "prog:BILLCALC",
    );

    resolveRequest(result);
    expect(await screen.findByText("FEEPOST calls BILLCALC.")).toBeTruthy();
    expect(screen.getByText("Find relationships · BILLCALC · CALLS · incoming")).toBeTruthy();
    expect(screen.getByLabelText("Graph result counts").textContent).toContain("2 nodes");
    expect(onGraphResults).toHaveBeenCalledWith(result);

    fireEvent.click(screen.getByRole("button", { name: /FEEPOST/ }));
    expect(onSelectResultNode).toHaveBeenCalledWith(result.nodes[1]);
  });

  it("keeps follow-up questions in the conversation and allows a new chat", async () => {
    const query = vi.spyOn(api, "aiQuery")
      .mockResolvedValueOnce(result)
      .mockResolvedValueOnce({ ...result, explanation: "Downstream results are empty.", nodes: [], edges: [] });
    renderExplorer();

    fireEvent.click(screen.getByRole("button", { name: /Which programs call BILLCALC/ }));
    await screen.findByText("FEEPOST calls BILLCALC.");
    fireEvent.click(screen.getByRole("button", { name: /Show downstream dependencies/ }));

    expect(await screen.findByText("Downstream results are empty.")).toBeTruthy();
    expect(query).toHaveBeenLastCalledWith(
      "Show downstream dependencies of BILLCALC",
      "prog:BILLCALC",
    );
    expect(screen.getAllByLabelText("AI assistant")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    expect(screen.getByText("Explore the system in context.")).toBeTruthy();
  });

  it("displays backend errors and offers a return-to-graph action", async () => {
    vi.spyOn(api, "aiQuery").mockRejectedValue(
      new ApiError("Gemini is not configured.", 503),
    );
    const onReturnToOverview = vi.fn();
    render(
      <AIExplorer
        contextNode={target}
        canReturnToOverview
        onGraphResults={vi.fn()}
        onClear={vi.fn()}
        onReturnToOverview={onReturnToOverview}
        onSelectResultNode={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByRole("textbox", { name: "Message the graph assistant" }), {
      target: { value: "Explain BILLCALC" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("Gemini is not configured");
    fireEvent.click(screen.getByRole("button", { name: "Return to graph" }));
    expect(onReturnToOverview).toHaveBeenCalledOnce();
  });

  it("clears the conversation and graph result through the existing callback", async () => {
    vi.spyOn(api, "aiQuery").mockResolvedValue(result);
    const onClear = vi.fn();
    renderExplorer(vi.fn(), false, onClear);

    fireEvent.click(screen.getByRole("button", { name: /Which programs call BILLCALC/ }));
    await screen.findByText("FEEPOST calls BILLCALC.");
    fireEvent.click(screen.getByRole("button", { name: "Clear conversation" }));

    expect(onClear).toHaveBeenCalledOnce();
    expect(screen.getByText("Explore the system in context.")).toBeTruthy();
  });

  it("retains the chat surface under both persisted theme values", () => {
    const { container } = renderExplorer();
    for (const theme of ["light", "dark"]) {
      document.documentElement.dataset.theme = theme;
      expect(container.querySelector(".ai-explorer")).toBeTruthy();
      expect(document.documentElement.dataset.theme).toBe(theme);
    }
    delete document.documentElement.dataset.theme;
  });
});
