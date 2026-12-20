import { FormEvent, useEffect, useState } from "react";
import ResultChart from "./ResultChart";
import ReportDashboards from "./ReportDashboards";

type Report = { id: string; title: string; artifact_id: string | null };
type Result = { columns: string[]; rows: unknown[][]; truncated: boolean; row_count: number };
type Props = {
  artifactId: string | null;
  api: (path: string, options?: RequestInit) => Promise<any>;
  download: (path: string, name: string) => Promise<void>;
};

export default function SavedReports({ artifactId, api, download }: Props) {
  const [reports, setReports] = useState<Report[]>([]);
  const [selected, setSelected] = useState<Report | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api("/reports").then(items => {
      if (active) setReports(items);
    }).catch(() => {
      if (active) setError("Saved reports could not be loaded.");
    }).finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [api]);

  async function open(report: Report) {
    setSelected(report);
    setResult(null);
    if (report.artifact_id) setResult(await api(`/artifacts/${report.artifact_id}?limit=30`));
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Report request failed."); }
    finally { setBusy(false); }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const title = String(new FormData(form).get("title") || "").trim();
    void run(async () => {
      const report = await api("/reports", { method: "POST", body: JSON.stringify({ title, artifact_id: artifactId }) });
      setReports(items => [report, ...items]);
      form.reset();
      await open(report);
    });
  }

  return <section aria-label="Saved reports">
    <h2>Saved reports</h2>
    {error && <p role="alert">{error}</p>}
    {artifactId && <form onSubmit={save}>
      <label>Report title <input name="title" required maxLength={150} /></label>
      <button disabled={busy}>Save report</button>
    </form>}
    {!busy && reports.length === 0 && <p>No saved reports yet.</p>}
    <ul>{reports.map(report => <li key={report.id}>
      <button type="button" disabled={busy} onClick={() => void run(() => open(report))}>{report.title}</button>{" "}
      {deleting === report.id ? <>
        <button type="button" disabled={busy} onClick={() => void run(async () => {
          await api(`/reports/${report.id}`, { method: "DELETE" });
          setReports(items => items.filter(item => item.id !== report.id));
          if (selected?.id === report.id) { setSelected(null); setResult(null); }
          setDeleting(null);
        })}>Confirm delete report</button>{" "}
        <button type="button" disabled={busy} onClick={() => setDeleting(null)}>Cancel</button>
      </> : <button type="button" disabled={busy} onClick={() => setDeleting(report.id)}>Delete report</button>}
    </li>)}</ul>
    {selected && <>
      <h3>{selected.title}</h3>
      <button type="button" disabled={busy} onClick={() => void run(async () => {
        const updated = await api(`/reports/${selected.id}/refresh`, { method: "POST" });
        setReports(items => items.map(item => item.id === updated.id ? updated : item));
        await open(updated);
      })}>Refresh report</button>
      {!result && !busy && <p>Refresh this report to generate current data.</p>}
      {result && <>
        <p>{result.row_count} saved rows{result.truncated ? " · Result truncated" : ""}</p>
        <table><thead><tr>{result.columns.map((column, index) => <th key={index}>{column}</th>)}</tr></thead>
          <tbody>{result.rows.map((row, index) => <tr key={index}>{row.map((cell, ordinal) =>
            <td key={ordinal}>{cell == null ? "" : String(cell)}</td>)}</tr>)}</tbody></table>
        <ResultChart key={selected.artifact_id} columns={result.columns} rows={result.rows} />
        <button type="button" onClick={() => void download(`/artifacts/${selected.artifact_id}/csv`, "report.csv")}>Download report CSV</button>
        <button type="button" onClick={() => void download(`/artifacts/${selected.artifact_id}/xlsx`, "report.xlsx")}>Download report Excel</button>
      </>}
    </>}
    <ReportDashboards reports={reports} api={api} />
  </section>;
}
