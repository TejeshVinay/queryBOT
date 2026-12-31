import { FormEvent, useEffect, useState } from "react";
import type { WorkbookRule } from "./GroupingWorkbench";

const spreadsheetType = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
type Entry = { id: string; row_count: number; created_at?: string };
type RuleRow = { sheet: string; row: number; fields: Record<string, string> };
type Detail = Entry & { rows: RuleRow[]; next_offset: number | null };
type Props = {
  api: (path: string, options?: RequestInit) => Promise<unknown>;
  onInvestigate: (message: string) => void;
  onDraft: (rule: WorkbookRule) => void;
  onDownloadExample: () => void;
};

export default function RuleImports({ api, onInvestigate, onDraft, onDownloadExample }: Props) {
  const [history, setHistory] = useState<Entry[]>([]);
  const [selected, setSelected] = useState<Detail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    api("/rule-imports").then(value => {
      if (active) setHistory(value as Entry[]);
    }).catch(() => {
      if (active) setError("Import history could not be loaded.");
    });
    return () => { active = false; };
  }, [api]);

  async function open(id: string, offset = 0) {
    const detail = await api(`/rule-imports/${id}?offset=${offset}`) as Detail;
    setSelected(previous => offset && previous?.id === id
      ? { ...detail, rows: [...previous.rows, ...detail.rows] }
      : detail);
  }

  async function load(id: string, offset = 0) {
    setBusy(true);
    setError("");
    try { await open(id, offset); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Import could not be opened."); }
    finally { setBusy(false); }
  }

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const file = new FormData(form).get("workbook");
    if (!(file instanceof File) || !file.size) return;
    setBusy(true);
    setError("");
    try {
      const imported = await api("/rule-imports", { method: "POST", headers: { "Content-Type": spreadsheetType },
        body: file }) as Entry;
      setHistory(current => [imported, ...current.filter(entry => entry.id !== imported.id)]);
      await open(imported.id);
      form.reset();
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Workbook could not be imported."); }
    finally { setBusy(false); }
  }

  return <section aria-label="Grouping workbooks">
    <h2>Grouping workbooks</h2>
    <button type="button" disabled={busy} onClick={onDownloadExample}>Download example workbook</button>
    {error && <p role="alert">{error}</p>}
    <form onSubmit={upload}>
      <label>Excel rule configuration <input type="file" name="workbook" accept=".xlsx" required /></label>
      <button disabled={busy}>Import workbook</button>
    </form>
    {history.length > 0 && <ul>{history.map((entry, index) => <li key={entry.id}>
      <button disabled={busy} onClick={() => load(entry.id)}>
        {entry.created_at ? new Date(entry.created_at).toLocaleString() : `Import ${history.length - index}`} · {entry.row_count} rules
      </button>
    </li>)}</ul>}
    {selected && <>
      <h3>Imported rules</h3>
      {selected.rows.map((row, index) => <article key={`${row.sheet}-${row.row}`}>
        <h4>{row.fields.grouping_id}</h4>
        <p>{row.fields.natural_language_grouping_rule}</p>
        {row.fields.relevant_data_fields && <p>Fields · {row.fields.relevant_data_fields}</p>}
        {row.fields.expected_grouping_outcome && <p>Expected · {row.fields.expected_grouping_outcome}</p>}
        {row.fields.quantitative_attribute && <p>{row.fields.quantitative_attribute} {row.fields.comparison} {row.fields.threshold}</p>}
        {row.fields.membership_points && <p>Membership · {row.fields.membership_points} · Cutoff {row.fields.membership_threshold}</p>}
        <button disabled={busy} onClick={() => onInvestigate(
          `Investigate rule position ${index + 1} in workbook import ${selected.id}. Map the business attributes to the authorized schema and ask for clarification if any conditions are ambiguous. Otherwise propose and preview a grouping rule with its rationale and workbook reference.`
        )}>Investigate rule</button>
        <button disabled={busy} onClick={() => onDraft({ importId: selected.id, position: index + 1,
          key: row.fields.grouping_id, description: row.fields.natural_language_grouping_rule, fields: row.fields
        })}>Start rule draft</button>
      </article>)}
      {selected.next_offset != null && <button disabled={busy} onClick={() => load(selected.id, selected.next_offset!)}>
        Load more rules
      </button>}
    </>}
  </section>;
}
