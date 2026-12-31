import { useState, type FormEvent } from "react";

type Props = {
  api: (path: string, options: RequestInit) => Promise<{ id: string }>;
  onConnected: (id: string) => Promise<void>;
};

export default function ConnectDatabase({ api, onConnected }: Props) {
  const [kind, setKind] = useState("sqlite");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const name = String(form.get("name")).trim();
    setSaving(true);
    setError("");
    try {
      const result = kind === "oracle"
        ? await api("/connections/oracle", {
          method: "POST", body: JSON.stringify({
            ...Object.fromEntries(form), name, port: Number(form.get("port")),
            schema_name: form.get("schema_name") || null,
          }),
        })
        : await api("/connections/file?" + new URLSearchParams({ name, kind }), {
          method: "POST", body: form.get("file") as File,
          headers: { "Content-Type": "application/octet-stream" },
        });
      await onConnected(result.id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not connect to this database.");
    } finally {
      setSaving(false);
    }
  }

  return <form className="module-section connect-database" onSubmit={connect}>
    <fieldset disabled={saving}>
      <label>Database type<select value={kind} onChange={event => { setKind(event.target.value); setError(""); }}>
        <option value="sqlite">SQLite file</option>
        <option value="duckdb">DuckDB file</option>
        <option value="oracle">Oracle server</option>
      </select></label>
      <label>Display name<input name="name" required maxLength={100} placeholder="AdventureWorks" /></label>
      {kind === "oracle" ? <>
        <label>Host<input name="host" required /></label>
        <label>Port<input name="port" required type="number" min={1} max={65535} defaultValue={1521} /></label>
        <label>Service name<input name="service_name" required /></label>
        <label>Protocol<select name="protocol"><option value="tcps">TCPS</option><option value="tcp">TCP</option></select></label>
        <label>Username<input name="user" autoComplete="username" required /></label>
        <label>Password<input type="password" name="password" autoComplete="off" required /></label>
        <label>Schema<input name="schema_name" placeholder="Defaults to username" /></label>
        <p>Credentials stay in memory. After a restart, reconnect using the same display name.</p>
      </> : <>
        <label>Database file<input key={kind} type="file" name="file" required
          accept={kind === "sqlite" ? ".db,.sqlite,.sqlite3,.db3" : ".duckdb,.db"} /></label>
        <p>QueryBOT copies the file and opens it read-only.</p>
      </>}
      <button type="submit" className="primary">{saving ? "Checking connection…" : "Connect"}</button>
    </fieldset>
    {error && <p role="alert">{error}</p>}
  </form>;
}
