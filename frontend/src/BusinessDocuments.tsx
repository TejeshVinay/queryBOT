import { FormEvent, useEffect, useState } from "react";

type Entry = { id: string; title: string; provenance: string; status: string };
type Part = { position: number; text: string };
type OpenDocument = Entry & { parts: Part[]; next_offset: number | null };
type Props = { sourceId: string; api: (path: string, options?: RequestInit) => Promise<any> };

export default function BusinessDocuments({ sourceId, api }: Props) {
  const [items, setItems] = useState<Entry[]>([]);
  const [selected, setSelected] = useState<OpenDocument | null>(null);
  const [owner, setOwner] = useState(false);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const base = `/sources/${sourceId}/business-documents`;

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const me = await api("/me");
        const isOwner = me.roles.some((role: string) => role === "owner" || role === "data_owner");
        const entries = await api(isOwner ? `${base}?drafts=true` : base);
        if (active) { setOwner(isOwner); setItems(entries); }
      } catch (failure) {
        if (active) setError(failure instanceof Error ? failure.message : "Business documents could not be loaded.");
      } finally { if (active) setBusy(false); }
    })();
    return () => { active = false; };
  }, [api, base]);

  async function interact(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Document request failed."); }
    finally { setBusy(false); }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    void interact(async () => {
      const file = data.get("file");
      const uploaded = file instanceof File && file.size > 0;
      if (uploaded && file.size > 600_000) throw new Error("Choose a text file smaller than 600 KB.");
      const text = uploaded ? await file.text() : String(data.get("text") || "");
      const created = await api(base, { method: "POST", body: JSON.stringify({
        title: data.get("title"), provenance: data.get("provenance"), text,
      }) });
      setItems(items => [created, ...items]);
      form.reset();
    });
  }

  function open(id: string, offset = 0) {
    void interact(async () => {
      const updated = await api(`${base}/${id}?drafts=${owner}&offset=${offset}`) as OpenDocument;
      setSelected(prior => prior?.id === id && offset > 0 ? { ...updated, parts: [...prior.parts, ...updated.parts] } : updated);
    });
  }

  function changeStatus(id: string, action: "publish" | "retire") {
    void interact(async () => {
      const updated = await api(`${base}/${id}/${action}`, { method: "POST" });
      setItems(items => items.map(item => item.id === id ? updated : item));
      setSelected(prior => prior?.id === id ? { ...prior, status: updated.status } : prior);
    });
  }

  return <section aria-label="Business documents">
    <h3>Business documents</h3>
    {error && <p role="alert">{error}</p>}
    {!busy && !items.length && <p>No business documents available.</p>}
    <ul>{items.map(item => <li key={item.id}>
      <button type="button" disabled={busy} onClick={() => open(item.id)}>{item.title}</button>{" "}
      {owner && <span>{item.status}{" "}</span>}
      {owner && item.status === "draft" &&
        <button type="button" disabled={busy} onClick={() => changeStatus(item.id, "publish")}>Publish {item.title}</button>}
      {owner && item.status === "published" &&
        <button type="button" disabled={busy} onClick={() => changeStatus(item.id, "retire")}>Retire {item.title}</button>}
    </li>)}</ul>
    {selected && <article>
      <h4>{selected.title}</h4>
      <p>{selected.provenance}</p>
      {selected.parts.map(part => <p key={part.position} style={{ whiteSpace: "pre-wrap" }}>{part.text}</p>)}
      {selected.next_offset != null && <button type="button" disabled={busy}
        onClick={() => open(selected.id, selected.next_offset!)}>Load more text</button>}
    </article>}
    {owner && <form onSubmit={save}>
      <label>Document title <input name="title" required maxLength={200} /></label>
      <label>Document provenance <input name="provenance" required maxLength={400} /></label>
      <label>Text or Markdown file <input type="file" name="file" accept=".txt,.md,text/plain,text/markdown" /></label>
      <label>Document text <textarea name="text" maxLength={150000} /></label>
      <button disabled={busy}>Save document draft</button>
    </form>}
  </section>;
}
