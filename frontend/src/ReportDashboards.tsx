import { FormEvent, useEffect, useState } from "react";
import ResultChart from "./ResultChart";

type Dashboard = { id: string; title: string };
type Report = { id: string; title: string; artifact_id: string | null };
type Result = { columns: string[]; rows: unknown[][]; row_count: number; truncated: boolean };
type Props = { reports: Report[]; api: (path: string, options?: RequestInit) => Promise<any> };

export default function ReportDashboards({ reports, api }: Props) {
  const [items, setItems] = useState<Dashboard[]>([]);
  const [selected, setSelected] = useState<Dashboard | null>(null);
  const [cards, setCards] = useState<{ report: Report; result: Result | null }[]>([]);
  const [unavailable, setUnavailable] = useState(0);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api("/dashboards").then(data => { if (active) setItems(data); })
      .catch(() => { if (active) setError("Dashboards could not be loaded."); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [api]);

  async function open(id: string) {
    const detail = await api(`/dashboards/${id}`) as Dashboard & { reports: Report[]; unavailable_reports: number };
    const entries = await Promise.all(detail.reports.map(async report => {
      const result = report.artifact_id ? await api(`/artifacts/${report.artifact_id}?limit=12`).catch(() => null) : null;
      return { report, result };
    }));
    setSelected(detail);
    setCards(entries);
    setUnavailable(detail.unavailable_reports);
    setConfirm(false);
  }

  async function interact(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Dashboard request failed."); }
    finally { setBusy(false); }
  }

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const selectedReports = fields.getAll("report");
    if (!selectedReports.length || selectedReports.length > 12) {
      setError("Choose between 1 and 12 saved reports.");
      return;
    }
    void interact(async () => {
      const item = await api("/dashboards", { method: "POST", body: JSON.stringify({
        title: fields.get("title"), report_ids: selectedReports,
      }) });
      setItems(current => [item, ...current]);
      form.reset();
      await open(item.id);
    });
  }

  return <section aria-label="Report dashboards">
    <h3>Report dashboards</h3>
    {error && <p role="alert">{error}</p>}
    <ul>{items.map(item => <li key={item.id}>
      <button type="button" disabled={busy} onClick={() => void interact(() => open(item.id))}>{item.title}</button>
    </li>)}</ul>
    {selected && <>
      <h4>{selected.title}</h4>
      {confirm ? <>
        <button type="button" disabled={busy} onClick={() => void interact(async () => {
          await api(`/dashboards/${selected.id}`, { method: "DELETE" });
          setItems(current => current.filter(item => item.id !== selected.id));
          setSelected(null); setCards([]); setConfirm(false);
        })}>Confirm delete dashboard</button>{" "}
        <button type="button" onClick={() => setConfirm(false)}>Cancel</button>
      </> : <button type="button" onClick={() => setConfirm(true)}>Delete dashboard</button>}
      {unavailable > 0 && <p>{unavailable} source reports are unavailable.</p>}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 22rem), 1fr))", gap: "1.5rem" }}>
        {cards.map(({ report, result }) => <article key={report.id}>
          <h5>{report.title}</h5>
          {result ? <>
            <p>{result.row_count} saved rows{result.truncated ? " · Result truncated" : ""}</p>
            <table><thead><tr>{result.columns.map((column, index) => <th key={index}>{column}</th>)}</tr></thead>
              <tbody>{result.rows.map((row, index) => <tr key={index}>{row.map((value, ordinal) =>
                <td key={ordinal}>{value == null ? "" : String(value)}</td>)}</tr>)}</tbody></table>
            <ResultChart columns={result.columns} rows={result.rows} />
          </> : <p>Refresh this saved report to show current data.</p>}
        </article>)}
      </div>
    </>}
    {reports.length > 0 && <form onSubmit={create}>
      <label>Dashboard title <input name="title" required maxLength={150} /></label>
      <fieldset>
        <legend>Saved reports to include</legend>
        {reports.map(report => <label key={report.id}><input type="checkbox" name="report" value={report.id} /> {report.title}</label>)}
      </fieldset>
      <button disabled={busy}>Create dashboard</button>
    </form>}
  </section>;
}
