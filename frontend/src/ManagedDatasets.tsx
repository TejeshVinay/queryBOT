import { FormEvent, useEffect, useState } from "react";

type Dataset = { id: string; display_name: string; row_count: number; sha256: string };
type Props = {
  api: (path: string, options?: RequestInit) => Promise<any>;
  onChange: (id?: string) => Promise<void>;
};

export default function ManagedDatasets({ api, onChange }: Props) {
  const [items, setItems] = useState<Dataset[]>([]);
  const [enabled, setEnabled] = useState(false);
  const [remove, setRemove] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api("/datasets").then(response => {
      if (active) { setEnabled(response.enabled); setItems(response.datasets); }
    }).catch(() => {
      if (active) setError("Analytical file imports could not be loaded.");
    }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [api]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const file = fields.get("dataset");
    if (!(file instanceof File) || !file.size) return;
    const excel = file.name.toLowerCase().endsWith(".xlsx");
    const sheet = String(fields.get("sheet") || "").trim();
    const params = new URLSearchParams({ name: String(fields.get("name") || "").trim() });
    if (excel && sheet) params.set("sheet", sheet);
    setBusy(true);
    setError("");
    try {
      const dataset = await api(`/datasets?${params}`, {
        method: "POST", body: file, headers: {
          "Content-Type": excel ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" : "text/csv",
        },
      }) as Dataset;
      setItems(current => [dataset, ...current]);
      form.reset();
      await onChange(dataset.id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Analytical file import failed.");
    } finally { setBusy(false); }
  }

  async function deleteDataset(id: string) {
    setBusy(true);
    setError("");
    try {
      await api(`/datasets/${id}`, { method: "DELETE" });
      setItems(items => items.filter(item => item.id !== id));
      setRemove(null);
      await onChange();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Dataset removal failed.");
    } finally { setBusy(false); }
  }

  return <section aria-label="Analytical files">
    <h2>Analytical files</h2>
    {error && <p role="alert">{error}</p>}
    {!busy && !enabled && <p>File imports require a configured isolated runtime.</p>}
    {enabled && <form onSubmit={submit}>
      <label>Dataset name <input name="name" maxLength={150} required /></label>
      <label>CSV or Excel file <input type="file" name="dataset" accept=".csv,.xlsx" required /></label>
      <label>Excel worksheet name <input name="sheet" maxLength={31} /></label>
      <button disabled={busy}>Import analytical file</button>
    </form>}
    <ul>{items.map(item => <li key={item.id}>
      {item.display_name} · {item.row_count} rows{" "}
      <button type="button" disabled={busy} onClick={() => void onChange(item.id)}>Investigate {item.display_name}</button>{" "}
      {remove === item.id ? <>
        <button type="button" disabled={busy} onClick={() => void deleteDataset(item.id)}>Confirm delete dataset</button>{" "}
        <button type="button" disabled={busy} onClick={() => setRemove(null)}>Cancel</button>
      </> : <button type="button" disabled={busy} onClick={() => setRemove(item.id)}>Delete {item.display_name}</button>}
    </li>)}</ul>
  </section>;
}
