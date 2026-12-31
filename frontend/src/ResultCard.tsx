import { lazy, Suspense, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Code2, Download, Maximize2, Search, Table2, X } from "lucide-react";
const ResultChart = lazy(() => import("./ResultChart"));

export type Artifact = {
  id: string; source_id: string; sql: string; columns: string[]; rows: unknown[][];
  truncated: boolean; next_offset: number | null; row_count?: number; total_matching_rows?: number | null;
  duration_ms?: number; truncation_reason?: string | null;
  dataset_manifest?: { format: string; byte_size: number; completeness: string; row_count: number };
};

const cell = (value: unknown) => value == null ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
const pageSize = 10;

export default function ResultCard({ artifact: a, index, busy, loadMore, download, reference, remember, report }: {
  artifact: Artifact; index: number; busy: boolean;
  loadMore: () => void; download: (format: "csv" | "xlsx") => void; reference: () => void; remember: () => void; report: () => void;
}) {
  const [tab, setTab] = useState("Table");
  const [filter, setFilter] = useState("");
  const [page, setPage] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const [copyStatus, setCopyStatus] = useState("Copy SQL");
  const [sort, setSort] = useState<{ col: number; dir: number } | null>(null);
  const rows = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const filtered = a.rows.filter(row => !needle || row.some(value => cell(value).toLowerCase().includes(needle)));
    return sort ? filtered.sort((left, right) => {
      const x = left[sort.col], y = right[sort.col];
      return sort.dir * (typeof x === "number" && typeof y === "number" ? x - y : cell(x).localeCompare(cell(y), undefined, { numeric: true }));
    }) : filtered;
  }, [a.rows, filter, sort]);
  const lastPage = Math.max(0, Math.ceil(rows.length / pageSize) - 1);
  const current = Math.min(page, lastPage), start = current * pageSize;
  const title = `Query ${String(index + 1).padStart(2, "0")}`;
  const contents = <>
    <header className="result-head">
      <div><h3><Table2 size={16} /> {a.dataset_manifest ? `Analytical dataset ${String(index + 1).padStart(2, "0")}` : title}</h3><p>{(a.row_count ?? a.rows.length).toLocaleString()} stored rows
        {a.total_matching_rows != null ? ` / ${a.total_matching_rows.toLocaleString()} matching query rows` : a.truncated ? " / total unknown" : ""}
        {a.duration_ms != null ? ` · ${a.duration_ms.toLocaleString()} ms` : ""}</p></div>
      {expanded ? <button type="button" className="icon-button" aria-label="Close expanded result" onClick={() => setExpanded(false)}><X size={17} /></button>
        : <button type="button" className="icon-button" aria-label="Expand result" onClick={() => setExpanded(true)}><Maximize2 size={16} /></button>}
    </header>
    {a.truncated && <p className="result-notice">Truncated result. Exports contain stored rows only.</p>}
    {a.dataset_manifest && <p className="result-notice">Parquet snapshot · {(a.dataset_manifest.byte_size / 1024).toFixed(1)} KiB · {a.dataset_manifest.completeness.replaceAll("_", " ")}</p>}
    <div className="view-switch result-switch" aria-label="Result view">
      {["Table", "Chart", "SQL"].map(item => <button type="button" key={item} aria-pressed={tab === item} onClick={() => setTab(item)}>{item}</button>)}
    </div>
    {tab === "Table" && <>
      <label className="result-filter"><Search size={15} /><input aria-label="Filter loaded rows" value={filter} placeholder="Filter loaded rows" onChange={e => { setFilter(e.target.value); setPage(0); }} /></label>
      <div className="table-scroll" tabIndex={0} aria-label={`${title} data`}>
        <table><thead><tr>{a.columns.map((name, col) => <th scope="col" key={col} aria-sort={sort?.col === col ? sort.dir === 1 ? "ascending" : "descending" : "none"}>
          <button type="button" onClick={() => { setPage(0); setSort({ col, dir: sort?.col === col ? -sort.dir : 1 }); }}>{name}
            {sort?.col === col && (sort.dir === 1 ? <ArrowUp size={13} /> : <ArrowDown size={13} />)}</button>
        </th>)}</tr></thead><tbody>{rows.slice(start, start + pageSize).map((row, i) => <tr key={i}>{a.columns.map((_, j) => <td key={j}>{cell(row[j])}</td>)}</tr>)}</tbody></table>
      </div>
      {!rows.length && <p className="result-notice">{filter ? "No loaded rows match this filter." : "This query returned no rows."}</p>}
      <div className="result-pagination"><span>{rows.length ? `${start + 1}–${Math.min(start + pageSize, rows.length)} of ${rows.length} ${filter ? "matching loaded" : "loaded"} rows` : "0 rows"}</span>
        {a.next_offset != null && <button type="button" className="subtle-button" disabled={busy} onClick={loadMore}>Load more rows</button>}
        <button type="button" className="icon-button" aria-label="Previous page" disabled={current === 0} onClick={() => setPage(current - 1)}><ChevronLeft size={16} /></button>
        <button type="button" className="icon-button" aria-label="Next page" disabled={current >= lastPage} onClick={() => setPage(current + 1)}><ChevronRight size={16} /></button>
      </div>
    </>}
    {tab === "Chart" && <div className="result-content">{a.rows.some(row => row.some(value => typeof value === "number")) ? <Suspense fallback={<p>Loading chart…</p>}><ResultChart columns={a.columns} rows={a.rows} /></Suspense> : <p>No numeric values are available to chart.</p>}</div>}
    {tab === "SQL" && <div className="result-content">
      <button type="button" className="subtle-button" onClick={async () => {
        try { await navigator.clipboard.writeText(a.sql); setCopyStatus("Copied"); }
        catch { setCopyStatus("Select SQL to copy"); }
      }}><Code2 size={16} />{copyStatus}</button>
      <pre>{a.sql}</pre><details><summary>Evidence reference</summary><code>{a.id}</code></details></div>}
    <footer className="result-actions">
      <button type="button" className="subtle-button" onClick={() => download("csv")}><Download size={14} /> Download CSV</button>
      <button type="button" className="subtle-button" onClick={() => download("xlsx")}>Download Excel</button>
      <button type="button" className="subtle-button" disabled={busy} onClick={() => { setExpanded(false); reference(); }}>Use in follow-up</button>
      <button type="button" className="subtle-button" onClick={() => { setExpanded(false); remember(); }}>Remember result</button>
      <button type="button" className="subtle-button" onClick={() => { setExpanded(false); report(); }}>Save as report</button>
    </footer>
  </>;
  return <section className="result-card" id={`result-${a.id}`} aria-label={title}>
    {expanded ? <dialog className="result-card result-dialog" ref={node => { if (node && !node.open) node.showModal(); }} onClose={() => setExpanded(false)} aria-label={title}>{contents}</dialog> : contents}
  </section>;
}
