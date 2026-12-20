import { useEffect, useState } from "react";

type Discovery = { evidence_id: string; observed_at: string; freshness: string; row_count: number;
  kind: string | null; table: string | null; column: string | null; verification: string | null };

export default function VerifiedDiscoveries({ sourceId, api, download }: { sourceId: string;
  api: (path: string, options?: RequestInit) => Promise<Discovery[]>;
  download: (path: string, filename: string) => void }) {
  const [records, setRecords] = useState<Discovery[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api(`/sources/${sourceId}/discoveries`, { signal: controller.signal }).then(items => {
      if (!controller.signal.aborted) setRecords(items);
    }).catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [api, sourceId]);
  return <section className="module-section" aria-label="Verified discoveries">
    <h2>Evidence-backed discoveries</h2>
    <p className="quiet">Observations from your saved query evidence. A partial observation is not a verified finding.</p>
    {error ? <p role="alert">Discoveries could not be loaded.</p> : !records ? <p>Loading discoveries…</p> :
      records.length ? <div className="table-scroll" tabIndex={0}><table><thead><tr>
        <th scope="col">Observation</th><th scope="col">Verification</th><th scope="col">Last observed</th><th scope="col">Evidence</th>
      </tr></thead><tbody>{records.map(item => <tr key={item.evidence_id}>
        <td>{item.kind?.replaceAll("_", " ") || "Query observation"}<br /><code>{[item.table, item.column].filter(Boolean).join(".")}</code></td>
        <td>{item.verification?.replaceAll("_", " ") || "Not verified"}<br /><small>Private · {item.freshness}</small></td>
        <td>{new Date(item.observed_at).toLocaleString()}</td>
        <td><button type="button" onClick={() => download(`/artifacts/${item.evidence_id}/csv`, "discovery-evidence.csv")}>Download {item.row_count} stored rows</button></td>
      </tr>)}</tbody></table></div> : <p>No retained discoveries for this source yet.</p>}
  </section>;
}
