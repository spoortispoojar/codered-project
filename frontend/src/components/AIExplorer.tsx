import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api, ApiError } from "../api/client";
import type { AIIntent, AIQueryResponse, GraphNode } from "../api/types";

const EXAMPLE_QUESTIONS = [
  "Which programs call BILLCALC?",
  "What tables does FEEPOST write to?",
  "Explain the Billing & Fee Engine.",
  "Show upstream dependencies of BILLCALC.",
  "What components depend on this program?",
];

const OPERATION_LABELS: Record<AIIntent["operation"], string> = {
  search_nodes: "Search nodes",
  explore_node: "Explore node",
  find_upstream: "Find upstream dependencies",
  find_downstream: "Find downstream dependencies",
  impact_analysis: "Impact analysis",
  explain_node: "Explain node",
  find_relationships: "Find relationships",
  overview: "Graph overview",
  unsupported: "Unsupported request",
};

interface AIExplorerProps {
  contextNode: GraphNode | null;
  canReturnToOverview: boolean;
  onGraphResults: (result: AIQueryResponse) => void;
  onClear: () => void;
  onReturnToOverview: () => void;
  onSelectResultNode: (node: GraphNode) => void;
}

interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  text: string;
  response?: AIQueryResponse;
  isError?: boolean;
}

function intentDescription(intent: AIIntent): string {
  const subject =
    intent.target_node_name ??
    intent.search_term ??
    (intent.node_labels.length ? intent.node_labels.join(", ") : null);
  const relationshipFilters = intent.relationship_types.join(", ");
  const details = [subject, relationshipFilters, intent.direction, intent.depth ? `${intent.depth} hops` : null]
    .filter(Boolean)
    .join(" · ");
  return details ? `${OPERATION_LABELS[intent.operation]} · ${details}` : OPERATION_LABELS[intent.operation];
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 404) return "No graph node matched that name. Check the spelling or choose a node first.";
    if (error.status === 409) return "That name matches more than one node. Try a more specific name or ID.";
    if (error.status === 422) return error.message;
    if (error.status === 503) return error.message || "The AI service or graph connection is unavailable.";
    if (error.status === 504) return "The AI request timed out. Try again.";
  }
  return error instanceof Error ? error.message : "The AI graph query could not be completed.";
}

export function AIExplorer({
  contextNode,
  canReturnToOverview,
  onGraphResults,
  onClear,
  onReturnToOverview,
  onSelectResultNode,
}: AIExplorerProps) {
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(false);
  const requestId = useRef(0);
  const nextMessageId = useRef(0);
  const historyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const historyElement = historyRef.current;
    if (historyElement) historyElement.scrollTop = historyElement.scrollHeight;
  }, [messages, loading]);

  function makeMessage(message: Omit<ChatMessage, "id">): ChatMessage {
    nextMessageId.current += 1;
    return { ...message, id: nextMessageId.current };
  }

  function startNewChat() {
    requestId.current += 1;
    setMessages([]);
    setDraft("");
    setLoading(false);
  }

  function clearConversation() {
    startNewChat();
    onClear();
  }

  async function ask(questionText: string) {
    const cleaned = questionText.trim();
    if (!cleaned || loading) return;

    const activeRequest = ++requestId.current;
    const userMessage = makeMessage({ role: "user", text: cleaned });
    setMessages((previous) => [...previous, userMessage]);
    setDraft("");
    setLoading(true);

    try {
      const result = await api.aiQuery(cleaned, contextNode?.id);
      if (requestId.current !== activeRequest) return;
      const assistantMessage = makeMessage({
        role: "assistant",
        text: result.explanation,
        response: result,
      });
      setMessages((previous) => [...previous, assistantMessage]);
      if (result.success) onGraphResults(result);
    } catch (reason) {
      if (requestId.current === activeRequest) {
        const assistantMessage = makeMessage({
          role: "assistant",
          text: errorMessage(reason),
          isError: true,
        });
        setMessages((previous) => [...previous, assistantMessage]);
      }
    } finally {
      if (requestId.current === activeRequest) setLoading(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void ask(draft);
  }

  function onComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  return (
    <section className="ai-explorer" aria-label="AI chat">
      <div className="ai-chat-toolbar">
        <div className="ai-context-note" aria-live="polite">
          {contextNode ? (
            <>
              Context <strong>{contextNode.display_label}</strong>
            </>
          ) : (
            "Ask about the connected knowledge graph"
          )}
        </div>
        <div className="ai-chat-actions">
          {canReturnToOverview && (
            <button className="button button-quiet" type="button" onClick={onReturnToOverview}>
              Return to graph
            </button>
          )}
          <button className="button button-quiet" type="button" onClick={startNewChat}>
            New chat
          </button>
          <button
            className="button button-quiet"
            type="button"
            onClick={clearConversation}
            disabled={messages.length === 0 && !loading}
          >
            Clear conversation
          </button>
        </div>
      </div>

      <div
        className="ai-chat-history"
        ref={historyRef}
        role="log"
        aria-label="Conversation history"
        aria-live="polite"
      >
        {messages.length === 0 ? (
          <div className="ai-chat-welcome">
            <p className="eyebrow">KNOWLEDGE GRAPH ASSISTANT</p>
            <h2>Explore the system in context.</h2>
            <p>Ask a question to trace components, relationships, and dependencies.</p>
            <div className="ai-suggestions" aria-label="Suggested questions">
              {EXAMPLE_QUESTIONS.map((example) => (
                <button
                  key={example}
                  type="button"
                  className="ai-suggestion"
                  onClick={() => void ask(example)}
                  disabled={loading}
                >
                  <span aria-hidden="true">↳</span>
                  {example}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((message) => (
            <article
              className={`chat-message chat-message-${message.role}${message.isError ? " is-error" : ""}`}
              key={message.id}
              aria-label={message.role === "user" ? "You" : "AI assistant"}
              role={message.isError ? "alert" : undefined}
            >
              <div className="chat-message-label">
                {message.role === "user" ? "YOU" : "CODE RED AI"}
                {message.response && (
                  <span>{intentDescription(message.response.interpreted_intent)}</span>
                )}
              </div>
              <p className="chat-message-text">{message.text}</p>
              {message.response && (
                <div className="chat-response-details">
                  {message.response.meta.truncated && (
                    <p className="chat-result-warning" role="status">
                      The graph result was limited; this answer may be incomplete.
                    </p>
                  )}
                  {message.response.nodes.length > 0 && (
                    <div className="chat-result-nodes" aria-label="Nodes in this answer">
                      <span className="eyebrow">NODES IN GRAPH</span>
                      {message.response.nodes.slice(0, 8).map((node) => (
                        <button
                          key={node.id}
                          className="chat-node-link"
                          type="button"
                          onClick={() => onSelectResultNode(node)}
                          title={node.id}
                        >
                          <span>{node.display_label}</span>
                          <small>{node.labels[0] ?? node.level ?? "Node"}</small>
                        </button>
                      ))}
                      {message.response.nodes.length > 8 && (
                        <span className="chat-node-overflow">
                          +{message.response.nodes.length - 8} more in graph
                        </span>
                      )}
                    </div>
                  )}
                  <div className="chat-result-meta" aria-label="Graph result counts">
                    <span>{message.response.meta.total_nodes} nodes</span>
                    <span>{message.response.meta.total_edges} relationships</span>
                    <span>{message.response.meta.elapsed_ms.toFixed(0)} ms</span>
                  </div>
                  {message.response.suggested_follow_up_questions.length > 0 && (
                    <div className="chat-follow-ups" aria-label="Suggested follow-up questions">
                      {message.response.suggested_follow_up_questions.map((suggestion) => (
                        <button
                          type="button"
                          className="chat-follow-up"
                          key={`${message.id}-${suggestion}`}
                          onClick={() => void ask(suggestion)}
                          disabled={loading}
                        >
                          {suggestion} <span aria-hidden="true">→</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </article>
          ))
        )}
        {loading && (
          <div className="chat-typing" role="status">
            <span className="loading-indicator" />
            <span>Tracing the graph…</span>
          </div>
        )}
      </div>

      <form className="ai-chat-composer" onSubmit={submit}>
        <label className="sr-only" htmlFor="ai-chat-input">Message the graph assistant</label>
        <textarea
          id="ai-chat-input"
          value={draft}
          maxLength={500}
          rows={2}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onComposerKeyDown}
          placeholder="Ask a question about this graph…"
          disabled={loading}
        />
        <div className="ai-composer-footer">
          <span>Enter to send · Shift+Enter for a new line</span>
          <button
            className="button button-primary"
            type="submit"
            disabled={loading || !draft.trim()}
            aria-label="Send message"
          >
            Send <span aria-hidden="true">↗</span>
          </button>
        </div>
      </form>
    </section>
  );
}
