import { FormEvent, useEffect, useState } from "react";

type Note = { id: string; title: string; body: string; artifact_id: string | null };
type Props = {
  sourceId: string;
  artifactId: string | null;
  api: (path: string, options?: RequestInit) => Promise<unknown>;
};

export default function PersonalNotes({ sourceId, artifactId, api }: Props) {
  const [notes, setNotes] = useState<Note[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const base = `/sources/${sourceId}/notes`;

  useEffect(() => {
    let active = true;
    api(base).then(value => { if (active) setNotes(value as Note[]); })
      .catch(() => { if (active) setError("Notes could not be loaded."); });
    return () => { active = false; };
  }, [api, base]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const saved = await api(base, { method: "POST", body: JSON.stringify({
        title: data.get("title"), body: data.get("body"), artifact_id: artifactId,
      }) }) as Note;
      setNotes(current => [saved, ...current]);
      form.reset();
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Note could not be saved."); }
    finally { setBusy(false); }
  }

  async function remove(id: string) {
    setBusy(true);
    setError("");
    try {
      await api(`${base}/${id}`, { method: "DELETE" });
      setNotes(current => current.filter(note => note.id !== id));
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Note could not be removed."); }
    finally { setBusy(false); }
  }

  return <section aria-label="Personal notes">
    <h3>My notes</h3>
    {error && <p role="alert">{error}</p>}
    <form onSubmit={save}>
      <label>Note title <input name="title" maxLength={150} required /></label>
      <label>Note <textarea name="body" maxLength={2500} required /></label>
      {artifactId && <p>This note will reference the selected query result.</p>}
      <button disabled={busy}>Remember for me</button>
    </form>
    {notes.map(note => <article key={note.id}>
      <h4>{note.title}</h4><p>{note.body}</p>
      <button disabled={busy} onClick={() => remove(note.id)}>Remove note</button>
    </article>)}
  </section>;
}
