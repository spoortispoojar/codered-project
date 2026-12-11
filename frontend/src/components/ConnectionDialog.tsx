import { useState, type FormEvent } from "react";
import type {
  ConnectionRequest,
  ConnectionStatusResponse,
  HealthResponse,
  SchemaSummary,
} from "../api/types";

interface ConnectionDialogProps {
  health: HealthResponse | null;
  schema: SchemaSummary | null;
  onClose: () => void;
  onConnect: (request: ConnectionRequest) => Promise<ConnectionStatusResponse>;
}

export function ConnectionDialog({
  health,
  schema,
  onClose,
  onConnect,
}: ConnectionDialogProps) {
  const [uri, setUri] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [database, setDatabase] = useState("");
  const [readonlyUsername, setReadonlyUsername] = useState("");
  const [readonlyPassword, setReadonlyPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await onConnect({
        uri,
        username,
        password,
        ...(database.trim() ? { database: database.trim() } : {}),
        ...(readonlyUsername.trim()
          ? { readonly_username: readonlyUsername.trim() }
          : {}),
        ...(readonlyPassword ? { readonly_password: readonlyPassword } : {}),
      });
      setPassword("");
      setReadonlyPassword("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The connection could not be established.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop" role="presentation" onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <section
        className="connection-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="connection-title"
      >
        <div className="dialog-heading">
          <div>
            <p className="eyebrow">BACKEND CONNECTION</p>
            <h2 id="connection-title">Connection details</h2>
          </div>
          <button className="icon-button" type="button" aria-label="Close dialog" onClick={onClose}>
            ×
          </button>
        </div>
        <div className={`connection-summary ${health?.neo4j_connected ? "is-online" : "is-offline"}`}>
          <span className="status-dot" />
          <div>
            <strong>{health?.neo4j_connected ? "Neo4j connected" : "Neo4j unavailable"}</strong>
            <span>
              {health?.database
                ? `Database · ${health.database}`
                : "Connection status is reported by the backend"}
            </span>
          </div>
        </div>
        {schema && health?.neo4j_connected && (
          <p className="schema-note">
            Schema available · {schema.labels.length} labels ·{" "}
            {schema.relationship_types.length} relationship types
          </p>
        )}
        {error && <p className="form-error" role="alert">{error}</p>}
        <form className="connection-form" onSubmit={submit}>
          <label>
            Neo4j URI
            <input
              required
              value={uri}
              onChange={(event) => setUri(event.target.value)}
              placeholder="neo4j+s://your-instance.databases.neo4j.io"
              autoComplete="url"
            />
          </label>
          <div className="form-row">
            <label>
              Username
              <input
                required
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                autoComplete="username"
              />
            </label>
            <label>
              Database <span className="optional-label">optional</span>
              <input
                value={database}
                onChange={(event) => setDatabase(event.target.value)}
                autoComplete="off"
              />
            </label>
          </div>
          <label>
            Password
            <input
              required
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="new-password"
            />
          </label>
          <details className="readonly-fields">
            <summary>Use dedicated read-only credentials</summary>
            <div className="form-row">
              <label>
                Read-only username
                <input
                  value={readonlyUsername}
                  onChange={(event) => setReadonlyUsername(event.target.value)}
                  autoComplete="off"
                />
              </label>
              <label>
                Read-only password
                <input
                  type="password"
                  value={readonlyPassword}
                  onChange={(event) => setReadonlyPassword(event.target.value)}
                  autoComplete="new-password"
                />
              </label>
            </div>
          </details>
          <p className="privacy-note">
            Credentials are sent directly to your backend for this request and are not saved in this browser.
          </p>
          <div className="dialog-actions">
            <button type="button" className="button button-quiet" onClick={onClose}>Close</button>
            <button type="submit" className="button button-primary" disabled={busy}>
              {busy ? "Connecting…" : "Connect to Neo4j"}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
