import { FormEvent, useEffect, useState } from "react";

type Entry = {
  id: string;
  name: string;
  definition: string;
  status: "draft" | "published";
  target: { table: string; column: string | null; values: Record<string, string>;
    relationship?: { left_columns: string[]; target_schema: string | null; target_table: string; right_columns: string[];
      observed_cardinality: string; matched_keys: number | string };
    pattern?: { attributes: string[]; support: number; eligible: number; qualifying_patterns: number } };
  provenance: string;
};

type Props = {
  sourceId: string;
  api: (path: string, options?: RequestInit) => Promise<any>;
};

export default function BusinessGlossary({ sourceId, api }: Props) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [owner, setOwner] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [kind, setKind] = useState("term");
  const [importStatus, setImportStatus] = useState("");
  const base = `/sources/${sourceId}/semantics`;
  const needsEvidence = ["verified_relationship", "verified_discovery", "exploratory_pattern"].includes(kind);
  const usesColumn = !["table_annotation", "verified_relationship", "exploratory_pattern"].includes(kind);

  useEffect(() => {
    let closed = false;
    (async () => {
      try {
        const identity = await api("/me");
        const canPublish = identity.roles.some((role: string) => role === "owner" || role === "data_owner");
        const items = await api(canPublish ? `${base}?drafts=true` : base);
        if (!closed) { setOwner(canPublish); setEntries(items); }
      } catch (failure) {
        if (!closed) setError(failure instanceof Error ? failure.message : "Glossary could not be loaded.");
      } finally {
        if (!closed) setBusy(false);
      }
    })();
    return () => { closed = true; };
  }, [api, base]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const column = String(fields.get("column") || "").trim();
      let values: Record<string, string> = {};
      if (kind === "value_mapping") {
        const decoded = JSON.parse(String(fields.get("mapping") || ""));
        if (!decoded || typeof decoded !== "object" || Array.isArray(decoded) ||
            !Object.keys(decoded).length || Object.values(decoded).some(value => typeof value !== "string")) {
          throw new Error("Enter a JSON object that maps each stored value to a text description.");
        }
        values = decoded;
      }
      const entry = await api(base, { method: "POST", body: JSON.stringify({
        kind,
        name: fields.get("name"),
        definition: fields.get("definition"),
        table: fields.get("table"),
        schema_name: String(fields.get("schema") || "").trim() || null,
        column: column || null,
        evidence_id: String(fields.get("evidence") || "").trim() || null,
        values,
        synonyms: String(fields.get("synonyms") || "").split(",").map(item => item.trim()).filter(Boolean),
        provenance: fields.get("provenance"),
      }) });
      setEntries(current => [...current, entry]);
      form.reset();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Draft could not be saved.");
    } finally { setBusy(false); }
  }

  async function publish(id: string) {
    setBusy(true);
    setError("");
    try {
      const updated = await api(`${base}/${id}/publish`, { method: "POST" });
      setEntries(current => current.map(entry => entry.id === id ? updated : entry));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Entry could not be published.");
    } finally { setBusy(false); }
  }

  return <section aria-label="Business glossary">
    <h3>Business glossary</h3>
    {owner && <details>
      <summary>Import table and column definitions</summary>
      <p>Use a JSON array. Add schema_name for tables with the same name in different schemas.</p>
      <pre>{JSON.stringify([{ table: "Orders", definition: "One row per order", columns: { OrderDate: "Date the order was placed" } }], null, 2)}</pre>
      <form onSubmit={async event => {
        event.preventDefault();
        const file = new FormData(event.currentTarget).get("dictionary") as File;
        setBusy(true); setError(""); setImportStatus("");
        try {
          const body = await file.text();
          JSON.parse(body);
          const result = await api(`/sources/${sourceId}/definitions`, { method: "POST", body });
          setEntries(await api(`${base}?drafts=true`));
          setImportStatus(`Published ${result.published} definitions. ${result.unchanged} already matched.`);
        } catch (failure) {
          setError(failure instanceof Error ? failure.message : "Could not import the dictionary.");
        } finally { setBusy(false); }
      }}>
        <label>Dictionary file<input type="file" name="dictionary" accept=".json" required /></label>
        <button disabled={busy}>Publish definitions</button>
      </form>
      {importStatus && <p role="status">{importStatus}</p>}
    </details>}
    {error && <p role="alert">{error}</p>}
    {!busy && entries.length === 0 && <p>No glossary entries yet.</p>}
    {entries.map(entry => <article key={entry.id}>
      <h4>{entry.name}</h4>
      <p>{entry.definition}</p>
      <p>{entry.target.table}{entry.target.column ? `.${entry.target.column}` : ""}</p>
      {entry.target.relationship && <p>
        {entry.target.relationship.left_columns.join(", ")} → {entry.target.relationship.target_table}
        ({entry.target.relationship.right_columns.join(", ")}) · {entry.target.relationship.matched_keys} matching keys ·{" "}
        {entry.target.relationship.observed_cardinality.replaceAll("_", " ")}
      </p>}
      {entry.target.pattern && <p>
        {entry.target.pattern.attributes.join(", ")} · {entry.target.pattern.support} of {entry.target.pattern.eligible} eligible records
        {" · "}{entry.target.pattern.qualifying_patterns} qualifying patterns
      </p>}
      {entry.status === "published" && (entry.target.pattern || entry.target.relationship) &&
        <details><summary>Glossary entry ID</summary><code>{entry.id}</code></details>}
      <p>Source: {entry.provenance}</p>
      {Object.keys(entry.target.values).length > 0 && <dl>
        {Object.entries(entry.target.values).map(([value, meaning]) =>
          <div key={value}><dt>{value}</dt><dd>{meaning}</dd></div>)}
      </dl>}
      {owner && entry.status === "draft" && <>
        <p>Draft</p>
        <button disabled={busy} onClick={() => publish(entry.id)}>Publish {entry.name}</button>
      </>}
    </article>)}
    {owner && <form onSubmit={save}>
      <label>Glossary entry type <select value={kind} onChange={event => setKind(event.target.value)}>
        <option value="term">Business term</option>
        <option value="table_annotation">Table annotation</option>
        <option value="column_annotation">Column annotation</option>
        <option value="value_mapping">Categorical value mapping</option>
        <option value="verified_relationship">Verified relationship</option>
        <option value="verified_discovery">Verified discovery</option>
        <option value="exploratory_pattern">Exploratory pattern</option>
      </select></label>
      <label>Name <input name="name" required maxLength={255} /></label>
      <label>Definition <textarea name="definition" required maxLength={1000} /></label>
      <label>Table <input name="table" required maxLength={255} /></label>
      <label>Schema <input name="schema" maxLength={255} /></label>
      {usesColumn && <label>Column <input name="column" maxLength={255}
        required={kind === "column_annotation" || kind === "value_mapping"} /></label>}
      {needsEvidence && <label>Evidence artifact ID <input name="evidence" required maxLength={36} /></label>}
      {kind === "value_mapping" && <label>Stored values and meanings as JSON <textarea name="mapping"
        placeholder='{"A":"Payments","B":"Authentication"}' required /></label>}
      <label>Synonyms, separated by commas <input name="synonyms" /></label>
      <label>Source of definition <input name="provenance" required maxLength={1000} /></label>
      <button disabled={busy}>Save draft</button>
    </form>}
  </section>;
}
