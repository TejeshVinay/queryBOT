import { FormEvent, useEffect, useState } from "react";

export type WorkbookRule = { importId: string; position: number; key: string; description: string; fields?: Record<string, string> };
type Source = { id: string; alias: string; display_name: string | null };
type Scalar = string | number | boolean | null;
type Parameter = { name: string; choices: Exclude<Scalar, null>[] };
type Validation = { eligible: number; grouped: number; coverage: number | null; sql: string;
  binds?: Record<string, Scalar>; samples?: unknown[]; unmatched_samples?: unknown[]; limitations?: string;
  membership_sha256?: string; input_sha256?: string; validated_at?: string; group_count?: number;
  expected_outcome?: { status: string; checks: Record<string, unknown>; description?: string };
  variants?: { eligible: number; grouped: number; coverage: number | null; parameters: Record<string, Scalar> }[] };
type Condition = { column: string; equals: Scalar; comparison?: string; parameter?: string | null };
type Specification = {
  timestamp_column?: string | null; requirement?: string | null; rationale?: string | null;
  investigation_id?: string | null; evidence_ids?: string[]; revision_of?: string;
  membership?: { column: string; points: [number, number][]; threshold: number } | null;
  workbook_confirmed?: boolean; outcome_explanation?: string | null;
  output_fields?: Record<string, string> | null;
  rule_key: string; description: string; table: string; record_id: string; keys: string[];
  schema_name?: string | null;
  eligibility: Condition[];
  null_keys: "exclude" | "group"; minimum_size: number; import_id?: string; import_position?: number;
  minimum_coverage_percent?: number | null;
  feedback_run_id?: string | null;
  discovery_id?: string | null;
  validation_artifact_id?: string | null;
  window?: { column: string; anchor: string; seconds: number } | null;
  text_match?: { column: string; threshold_percent: number; linkage: "connected_components" } | null;
  semantic_match?: { vector_column: string; provenance: string; dimensions: number; threshold_percent: number;
    linkage: "connected_components" } | null;
  parameter?: Parameter | null;
  lookup?: { relationship_id: string; keys: string[] } | null;
};
type CandidatePreview = { status: "previewed" | "preview_failed"; code?: string; variants?: (Validation & {
  group_count: number; unmatched: number; parameters: Record<string, Scalar> })[] };
export type RuleProposal = { source_id: string; draft: Specification; exact_preview?: CandidatePreview };
type Rule = {
  id: string; rule_key: string; version: number; status: string; validation: Validation | null;
  specification: Specification;
  submission?: { actor: string; reason: string; time: string; comments?: Audit[]; digest?: string } | null;
  approval?: Audit | null;
  evidence?: { requirement?: string; rationale?: string; investigation_id?: string; conversation_id?: string;
    workbook?: Record<string, string>;
    discovery_questions?: { investigation_id: string; question: string }[];
    historical_references?: unknown[]; holdout?: unknown; revision_of?: { version: number; decision: Audit };
    queries: { id: string; method: string; sql: string; binds: unknown; analysis: unknown; columns: string[];
      rows: unknown[][]; row_count: number; observed_at: string }[] };
};
type TimeRange = { start: string; end: string; timestamp_column: string };
type Member = { id: string; value: unknown; membership?: number; membership_value?: number };
type Unmatched = Member & { reason: "missing_key" | "missing_text" | "missing_embedding" | "below_minimum" | "removed_in_review" | "missing_membership_value" | "below_membership_threshold" };
type Group = { id: string; key: [string, unknown][]; members: Member[]; member_count: number;
  next_member_offset: number | null };
type Audit = { action: string; reason: string; actor: string; time: string };
type Run = {
  id: string; status: string; groups: Group[]; original: { groups: Group[]; range?: TimeRange }; audit: Audit[]; rule: Rule;
  coverage: number | null; eligible: number; grouped: number;
  unmatched: number; unmatched_records: Unmatched[];
  submitted: boolean;
  next_group_offset: number | null; next_unmatched_offset: number | null;
};
type ReviewPolicy = { version: number; reviewers: string[]; approvers: string[]; separate_approval: boolean };
type Permissions = { draft: boolean; review: boolean; approve: boolean; submit: boolean;
  manage: boolean; submission_required: boolean; policy?: ReviewPolicy | null };
type RunSummary = { id: string; status: string; created_at: string };
type BatchResult = { batch_id: string; status: string; eligible_in_any_rule: number; unmatched_in_all_rules: number;
  range?: TimeRange; overlap_preview?: { member_id: string; candidates: { rule_id: string; group_id: string }[] }[];
  overlapping_memberships: number; runs: { run_id: string; rule_id: string; rule_version: number }[] };
type Props = {
  sources: Source[];
  workbookRule: WorkbookRule | null;
  proposal: RuleProposal | null;
  api: (path: string, options?: RequestInit) => Promise<unknown>;
  onInvestigate: (message: string) => void;
  mode?: "rules" | "reviews";
};

function percent(value: number | null) {
  return value == null ? "—" : new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 }).format(value);
}

const unmatchedReason: Record<Unmatched["reason"], string> = {
  missing_key: "Missing grouping value",
  missing_text: "Missing usable matching text",
  missing_embedding: "Missing approved embedding",
  missing_membership_value: "Missing numeric value",
  below_membership_threshold: "Below the membership threshold",
  below_minimum: "Below minimum group size",
  removed_in_review: "Removed in review",
};

function ReviewDetails({ rule }: { rule: Rule }) {
  const { evidence, validation, specification: spec, submission, approval } = rule;
  const history = [
    ...(submission ? [{ ...submission, action: "Submitted" }] : []),
    ...(submission?.comments || []).map(comment => ({ ...comment, action: "Comment" })),
    ...(approval ? [{ ...approval, action: rule.status.replaceAll("_", " ") }] : []),
  ];
  return <>
    <div className="rule-review">
      <div>
        <h4>Business requirement</h4>
        <p>{evidence?.requirement || "No original requirement supplied"}</p>
        {evidence?.discovery_questions?.filter(entry => entry.question !== evidence.requirement).map(entry =>
          <p key={entry.investigation_id}>{entry.question} · Investigation {entry.investigation_id}</p>)}
        <h4>Pattern</h4><p>{spec.description}</p>
        <h4>Rationale</h4><p>{evidence?.rationale || "No rationale supplied"}</p>
        {evidence?.workbook && <details><summary>Workbook requirements</summary><pre>{JSON.stringify(evidence.workbook, null, 2)}</pre></details>}
        <h4>Candidate rule</h4>
        <p>{[spec.schema_name, spec.table].filter(Boolean).join(".")} · {spec.record_id} · {spec.keys.join(", ")}</p>
        <p>Minimum {spec.minimum_size} alerts per group · {spec.null_keys === "exclude" ? "Exclude missing keys" : "Group missing keys"}</p>
        <pre>{JSON.stringify(spec, null, 2)}</pre>
        {evidence?.revision_of && <p>Revision of version {evidence.revision_of.version} · {evidence.revision_of.decision.reason}</p>}
      </div>
      <div>
        <h4>Validation evidence</h4>
        {validation && <>
          <p>{validation.grouped} of {validation.eligible} eligible alerts grouped · {percent(validation.coverage)} coverage</p>
          <p>{validation.group_count} groups · {validation.eligible - validation.grouped} unmatched</p>
          <p>{validation.limitations}</p>
          {validation.expected_outcome && <><h4>Expected outcome</h4>
            <pre>{JSON.stringify(validation.expected_outcome, null, 2)}</pre>
            <p>{spec.outcome_explanation}</p></>}
          <h4>Sample alerts</h4>
          <pre>{JSON.stringify({ grouped: validation.samples, unmatched: validation.unmatched_samples }, null, 2)}</pre>
          <h4>Validation SQL</h4><pre>{validation.sql}</pre>
          <pre>{JSON.stringify(validation.binds)}</pre>
          <details><summary>Validation record</summary><pre>{JSON.stringify(validation, null, 2)}</pre></details>
        </>}
        {evidence?.queries.map(query => <div key={query.id}>
          <h4>{query.method.replaceAll("_", " ")}</h4>
          <p>{query.row_count} result rows · {query.observed_at}</p>
          <pre>{query.sql}</pre><pre>{JSON.stringify(query.binds)}</pre>
          <pre>{JSON.stringify([query.columns, ...query.rows], null, 2)}</pre>
          <details><summary>Method and parameters</summary><pre>{JSON.stringify(query.analysis, null, 2)}</pre></details>
          <p>Artifact {query.id}</p>
        </div>)}
        {!!evidence?.holdout && <details><summary>Holdout evidence</summary><pre>{JSON.stringify(evidence.holdout, null, 2)}</pre></details>}
        {evidence?.investigation_id && <p>Investigation {evidence.investigation_id} · Conversation {evidence.conversation_id}</p>}
        {!!evidence?.historical_references?.length && <pre>{JSON.stringify(evidence.historical_references, null, 2)}</pre>}
      </div>
    </div>
    <h4>Review history</h4>
    <ol>{history.map((entry, index) => <li key={index}>{entry.action} · {entry.time} · {entry.actor}<p>{entry.reason}</p></li>)}</ol>
  </>;
}

export default function GroupingWorkbench({ sources, workbookRule, proposal, api, onInvestigate, mode = "rules" }: Props) {
  const [source, setSource] = useState(proposal?.source_id || (sources.length === 1 ? sources[0].id : ""));
  const [rules, setRules] = useState<Rule[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selected, setSelected] = useState<Run | null>(null);
  const [removal, setRemoval] = useState<{ groupId: string; memberId: string } | null>(null);
  const [reason, setReason] = useState("");
  const [decision, setDecision] = useState<"reject" | "remove" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [permissions, setPermissions] = useState<Permissions | null>(null);
  const [feedback, setFeedback] = useState<Run | null>(null);
  const [batchResult, setBatchResult] = useState<BatchResult | null>(null);
  const [revision, setRevision] = useState<Rule | null>(null);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [timestamp, setTimestamp] = useState("");
  const previous = revision?.specification || feedback?.rule.specification || (proposal?.source_id === source ? proposal.draft : undefined);
  const workbook = revision?.evidence?.workbook || workbookRule?.fields;
  const imported = !feedback && !!(previous?.import_id || workbookRule);
  const [conditions, setConditions] = useState<Condition[]>(proposal?.draft.eligibility || []);
  const base = `/sources/${source}`;

  useEffect(() => {
    if (!source) return;
    let active = true;
    setBusy(true);
    Promise.all([api(`${base}/grouping-rules`), api(`${base}/grouping-runs`), api(`${base}/grouping-permissions`)]).then(([versions, history, rights]) => {
      if (active) { setRules(versions as Rule[]); setRuns(history as RunSummary[]); setPermissions(rights as Permissions); }
    }).catch(() => { if (active) setError("Grouping history could not be loaded."); })
      .finally(() => { if (active) setBusy(false); });
    return () => { active = false; };
  }, [api, source, base]);

  async function interact(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await fn(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Grouping request failed."); }
    finally { setBusy(false); }
  }

  function post(path: string, value?: unknown) {
    return api(path, { method: "POST", body: value === undefined ? undefined : JSON.stringify(value) });
  }

  function period() {
    if (!start && !end) return {};
    if (!start || !end || start >= end) throw new Error("Choose a start and a later exclusive end in UTC.");
    return { start: start + "Z", end: end + "Z", timestamp_column: timestamp.trim() || undefined };
  }

  const batchRules = rules.filter(rule => rule.status === "approved" && (rule.specification.parameter || start) &&
    !rules.some(other => other.rule_key === rule.rule_key && other.status === "approved" && other.version > rule.version));

  function executeBatch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void interact(async () => {
      const selections: Record<string, Record<string, Scalar>> = {};
      for (const rule of batchRules) {
        const choice = String(data.get(rule.id) || "");
        const parameter = rule.specification.parameter;
        if (choice) selections[rule.id] = parameter ? { [parameter.name]: parameter.choices[Number(choice) - 1] } : {};
      }
      if (!Object.keys(selections).length) throw new Error("Choose a validated population for at least one approved rule.");
      const result = await post(`${base}/grouping-batches`, { batch_id: String(data.get("batchId") || "").trim(), selections, ...period() }) as BatchResult;
      setBatchResult(result);
      setRuns(await api(`${base}/grouping-runs`) as RunSummary[]);
    });
  }

  function createDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    void interact(async () => {
      const timeColumn = String(data.get("timeColumn") || "").trim();
      const membershipColumn = String(data.get("membershipColumn") || "").trim();
      const textColumn = String(data.get("textColumn") || "").trim();
      const vectorColumn = String(data.get("vectorColumn") || "").trim();
      const lookupRelationship = String(data.get("lookupRelationship") || "").trim();
      const coverageFloor = String(data.get("minimumCoverage") || "").trim();
      if (textColumn && data.get("textLinkage") !== "connected_components") {
        throw new Error("Choose the transitive linkage for text matching.");
      }
      if (vectorColumn && (textColumn || data.get("vectorLinkage") !== "connected_components")) {
        throw new Error("Choose a single similarity method and confirm transitive linkage for the stored embeddings.");
      }
      const parameterName = String(data.get("parameterName") || "").trim();
      const rawChoices = String(data.get("parameterChoices") || "").trim();
      const parameter = parameterName ? { name: parameterName, choices: JSON.parse(rawChoices) } : undefined;
      const eligibility = conditions.map((_, index) => {
        const column = String(data.get(`filterColumn${index}`) || "").trim();
        const type = data.get(`filterType${index}`);
        const comparison = String(data.get(`filterComparison${index}`) || "eq");
        const operator = comparison === "eq" ? {} : { comparison };
        const raw = String(data.get(`filterValue${index}`) || "");
        if (!column) throw new Error("Enter a column for every eligibility condition.");
        if (type === "parameter") {
          if (!parameterName) throw new Error("Enter a name and allowed values for the execution parameter.");
          return { column, parameter: parameterName, ...operator };
        }
        if (type === "null") return { column, equals: null, ...operator };
        if (type === "boolean") {
          if (!["true", "false"].includes(raw)) throw new Error("Enter true or false for a Boolean value.");
          return { column, equals: raw === "true", ...operator };
        }
        if (type === "number") {
          const value = Number(raw);
          if (!raw.trim() || !Number.isFinite(value) || (Number.isInteger(value) && !Number.isSafeInteger(value))) {
            throw new Error("Enter a supported numeric value.");
          }
          return { column, equals: value, ...operator };
        }
        return { column, equals: raw, ...operator };
      });
      const draft = await post(`${base}/grouping-rules`, {
        rule_key: data.get("key"),
        description: data.get("description"),
        requirement: String(data.get("requirement") || "").trim() || null,
        rationale: String(data.get("rationale") || "").trim() || null,
        workbook_confirmed: data.has("workbookConfirmed"),
        outcome_explanation: String(data.get("outcomeExplanation") || "").trim() || null,
        output_fields: data.get("outputFields") ? JSON.parse(String(data.get("outputFields"))) : null,
        membership: membershipColumn ? { column: membershipColumn, points: JSON.parse(String(data.get("membershipPoints"))),
          threshold: Number(data.get("membershipThreshold")) } : null,
        timestamp_column: String(data.get("timestampColumn") || "").trim() || null,
        investigation_id: previous?.investigation_id,
        evidence_ids: previous?.evidence_ids,
        revision_of: revision?.id,
        table: data.get("table"),
        schema_name: String(data.get("schema") || "").trim() || null,
        record_id: data.get("recordId"),
        keys: String(data.get("keys") || "").split(",").map(key => key.trim()).filter(Boolean),
        eligibility,
        parameter,
        lookup: lookupRelationship ? { relationship_id: lookupRelationship,
          keys: String(data.get("lookupKeys") || "").split(",").map(key => key.trim()).filter(Boolean) } : null,
        null_keys: data.get("missing"),
        minimum_size: Number(data.get("minimum")),
        minimum_coverage_percent: coverageFloor ? Number(coverageFloor) : null,
        import_id: feedback ? undefined : previous?.import_id || workbookRule?.importId,
        import_position: feedback ? undefined : previous?.import_position || workbookRule?.position,
        feedback_run_id: feedback?.id || previous?.feedback_run_id,
        discovery_id: String(data.get("discovery") || "").trim() || null,
        validation_artifact_id: String(data.get("validation_artifact") || "").trim() || null,
        window: timeColumn ? { column: timeColumn, seconds: Number(data.get("windowSeconds")),
          anchor: data.get("timeAnchor") } : null,
        text_match: textColumn ? { column: textColumn, threshold_percent: Number(data.get("textThreshold")),
          linkage: data.get("textLinkage") } : null,
        semantic_match: vectorColumn ? { vector_column: vectorColumn, provenance: data.get("vectorProvenance"),
          dimensions: Number(data.get("vectorDimensions")), threshold_percent: Number(data.get("vectorThreshold")),
          linkage: data.get("vectorLinkage") } : null,
      }) as Rule;
      setRules(current => [draft, ...current]);
      setFeedback(null);
      setRevision(null);
      setConditions([]);
      form.reset();
    });
  }

  function updateRule(rule: Rule, action: "validate" | "submit" | "approve" | "reject" | "run" | "request_revision" | "comment", parameters?: Record<string, Scalar>) {
    void interact(async () => {
      const path = `/grouping-rules/${rule.id}`;
      if (action === "run") {
        const run = await post(`${path}/runs`, { parameters, ...period() }) as Run;
        setSelected(run);
        setRuns(await api(`${base}/grouping-runs`) as RunSummary[]);
        return;
      }
      const updated = (action === "validate" ? await post(`${path}/validate`)
        : action === "submit" ? await post(`${path}/submit`, { reason })
          : action === "comment" ? await post(`${path}/comments`, { reason })
          : await post(`${path}/decision`, { action, reason })) as Rule;
      setRules(current => current.map(item => item.id === updated.id ? updated : item));
      if (action !== "validate") setReason("");
    });
  }

  function decideRun(action: "approve" | "reject" | "remove" | "submit") {
    if (!selected || !reason.trim() || (action === "remove" && !removal)) return;
    const path = `/grouping-runs/${selected.id}`;
    void interact(async () => {
      const expectation = { reason, expected_review_events: selected.audit.length };
      const updated = (action === "remove"
        ? await post(`${path}/removals`, { group_id: removal!.groupId, member_id: removal!.memberId, ...expectation })
        : action === "submit" ? await post(`${path}/submit`, expectation)
          : await post(`${path}/decision`, { action, ...expectation })) as Run;
      setSelected(updated);
      setRuns(current => current.map(run => run.id === updated.id ? { ...run, status: updated.status } : run));
      setReason("");
      setRemoval(null);
      setDecision(null);
    });
  }

  function configureReview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const assignees = (field: string) => String(data.get(field) || "").split(",").map(id => id.trim()).filter(Boolean);
    void interact(async () => {
      const updated = await api(`${base}/grouping-review-policy`, {
        method: "PUT", body: JSON.stringify({ expected_version: permissions?.policy?.version ?? 0,
          reviewers: assignees("reviewers"), approvers: assignees("approvers"), separate_approval: data.has("separate") }),
      }) as Permissions;
      setPermissions(updated);
    });
  }

  function loadReviewPage(kind: "groups" | "unmatched") {
    if (!selected) return;
    const offset = kind === "groups" ? selected.next_group_offset : selected.next_unmatched_offset;
    if (offset == null) return;
    void interact(async () => {
      const param = kind === "groups" ? "group_offset" : "unmatched_offset";
      const page = await api(`/grouping-runs/${selected.id}?${param}=${offset}`) as Run;
      setSelected(kind === "groups" ? { ...selected, groups: [...selected.groups, ...page.groups],
        original: { ...selected.original, groups: [...selected.original.groups, ...page.original.groups] },
        next_group_offset: page.next_group_offset }
        : { ...selected, unmatched_records: [...selected.unmatched_records, ...page.unmatched_records],
          next_unmatched_offset: page.next_unmatched_offset });
    });
  }

  function loadGroupMembers(group: Group, original: boolean) {
    if (!selected || group.next_member_offset == null) return;
    void interact(async () => {
      const page = await api(
        `/grouping-runs/${selected.id}/groups/${group.id}/members?original=${original}&offset=${group.next_member_offset}`,
      ) as { members: Member[]; next_offset: number | null };
      const updated = (groups: Group[]) => groups.map(item => item.id === group.id
        ? { ...item, members: [...item.members, ...page.members], next_member_offset: page.next_offset } : item);
      setSelected(original
        ? { ...selected, original: { ...selected.original, groups: updated(selected.original.groups) } }
        : { ...selected, groups: updated(selected.groups) });
    });
  }

  return <section aria-label="Grouping workbench">
    <h2>{mode === "reviews" ? "Grouping review queue" : "Grouping workbench"}</h2>
    <label>Grouping datasource <select value={source} disabled={busy} onChange={event => {
      setSource(event.target.value); setRules([]); setRuns([]); setSelected(null); setRemoval(null); setReason(""); setFeedback(null);
      setPermissions(null);
      setRevision(null); setStart(""); setEnd(""); setTimestamp("");
      setBatchResult(null);
      setConditions(proposal?.source_id === event.target.value ? proposal.draft.eligibility : []);
    }}>
      <option value="">Choose datasource</option>
      {sources.map(item => <option key={item.id} value={item.id}>{item.display_name || item.alias}</option>)}
    </select></label>
    {error && <p role="alert">{error}</p>}
    {mode === "rules" && permissions?.draft && rules.some(rule => rule.status === "approved") && <fieldset className="run-period">
      <legend>Execution range · UTC</legend>
      <label>Start inclusive <input type="datetime-local" step="1" value={start} onChange={event => setStart(event.target.value)} /></label>
      <label>End exclusive <input type="datetime-local" step="1" value={end} onChange={event => setEnd(event.target.value)} /></label>
      <label>Timestamp column for unmapped rules <input value={timestamp} onChange={event => setTimestamp(event.target.value)} /></label>
      <p>Leave both dates blank to run on all eligible alerts. Alerts with missing timestamps are excluded from a dated run.</p>
    </fieldset>}
    {mode === "rules" && permissions?.draft && batchRules.length > 0 && <details>
      <summary>Execute an ingestion batch</summary>
      <form onSubmit={executeBatch} key={source}>
        <label>Batch identifier <input name="batchId" required maxLength={255} /></label>
        {batchRules.map(rule => <label key={rule.id}>{rule.rule_key} · Version {rule.version} · {rule.specification.parameter?.name}
          <select name={rule.id} defaultValue=""><option value="">Exclude this rule</option>
            {rule.specification.parameter ? rule.specification.parameter.choices.map((choice, index) =>
              <option value={index + 1} key={index}>{String(choice)}</option>) : <option value="1">Include this rule</option>}
          </select></label>)}
        <button disabled={busy}>Execute approved rules</button>
      </form>
      {batchResult && <p role="status">Batch {batchResult.batch_id} · {batchResult.eligible_in_any_rule} eligible · {batchResult.unmatched_in_all_rules} unmatched · {batchResult.overlapping_memberships} ambiguous memberships{batchResult.overlapping_memberships > 0 ? " requiring review" : ""}.</p>}
      {batchResult?.runs.map(run => <button key={run.run_id} onClick={() => interact(async () => {
        setSelected(await api(`/grouping-runs/${run.run_id}`) as Run);
      })}>{rules.find(item => item.id === run.rule_id)?.rule_key} · Version {run.rule_version}</button>)}
    </details>}
    {permissions?.manage && <details key={source}>
      <summary>Reviewer assignments</summary>
      <form onSubmit={configureReview}>
        <label>Reviewer user IDs, separated by commas <input name="reviewers" required
          defaultValue={permissions.policy?.reviewers.join(", ")} /></label>
        <label>Approver user IDs, separated by commas <input name="approvers" required
          defaultValue={permissions.policy?.approvers.join(", ")} /></label>
        <label><input type="checkbox" name="separate" defaultChecked={permissions.policy?.separate_approval ?? true} />
          Require approval by a separate person</label>
        <button disabled={busy}>Save reviewer assignments</button>
      </form>
    </details>}
    {mode === "rules" && source && permissions?.draft && <>
      <h3>Draft a grouping rule</h3>
      {proposal?.source_id === source && proposal.exact_preview?.status === "previewed" && <div className="result-notice">
        <strong>Exact candidate preview</strong>
        {proposal.exact_preview.variants?.map((variant, index) => <p key={index}>
          {Object.keys(variant.parameters).length ? `${JSON.stringify(variant.parameters)} · ` : ""}
          {variant.group_count} groups · {variant.grouped} of {variant.eligible} eligible records grouped · {percent(variant.coverage)} coverage.
        </p>)}
        <p>Validate the saved version before approval. Edits require a new validation.</p>
      </div>}
      {proposal?.source_id === source && proposal.exact_preview?.status === "preview_failed" && <p className="result-notice">Candidate preview did not complete. Save and validate the draft before review.</p>}
      <form onSubmit={createDraft} key={`${source}-${workbookRule?.importId}-${workbookRule?.position}-${feedback?.id}-${revision?.id}`}>
        {revision && <p>Revising version {revision.version} · {revision.approval?.reason}</p>}
        {feedback && <p>New version based on review of {feedback.rule.rule_key} · Version {feedback.rule.version}</p>}
        <label>Rule ID <input name="key" defaultValue={previous?.rule_key || workbookRule?.key || ""} readOnly={!!feedback || !!revision} required maxLength={255} /></label>
        <label>Business requirement <textarea name="requirement" maxLength={1000} defaultValue={previous?.requirement || workbookRule?.description} /></label>
        <label>Business rationale <textarea name="rationale" maxLength={1000} required={imported || !!previous?.investigation_id}
          defaultValue={previous?.rationale || workbook?.business_rationale || ""} /></label>
        {imported && <>
          {workbook && <pre>{JSON.stringify(workbook, null, 2)}</pre>}
          <label>Expected outcome explanation <textarea name="outcomeExplanation" maxLength={1000}
            defaultValue={previous?.outcome_explanation || ""} /></label>
          <label><input type="checkbox" name="workbookConfirmed" required />
            I verified the field mapping, units, thresholds and any ambiguous conditions against the workbook.</label>
        </>}
        <label>Business description <textarea name="description" defaultValue={previous?.description || workbookRule?.description || ""} required maxLength={1000} /></label>
        <label>Published discovery ID <input name="discovery" maxLength={36} defaultValue={previous?.discovery_id ?? undefined} /></label>
        <label>Supporting holdout analysis ID <input name="validation_artifact" maxLength={36} defaultValue={previous?.validation_artifact_id ?? undefined} /></label>
        <label>Table <input name="table" defaultValue={previous?.table} required /></label>
        <label>Schema <input name="schema" defaultValue={previous?.schema_name ?? undefined} /></label>
        <label>Unique record ID column <input name="recordId" defaultValue={previous?.record_id} required /></label>
        <label>Alert timestamp column <input name="timestampColumn" defaultValue={previous?.timestamp_column || ""} /></label>
        <details open={!!previous?.output_fields}>
          <summary>Output field names</summary>
          <label>JSON mapping <textarea name="outputFields" placeholder='{"alert_id":"AlertID","group_id":"GroupID"}'
            defaultValue={previous?.output_fields ? JSON.stringify(previous.output_fields) : ""} /></label>
        </details>
        <details open={!!previous?.membership || !!workbook?.membership_points}>
          <summary>Numeric fuzzy membership</summary>
          <label>Quantitative column <input name="membershipColumn" defaultValue={previous?.membership?.column ||
            (workbook?.membership_points ? workbook.quantitative_attribute : "")} /></label>
          <label>Membership points [value, degree] <input name="membershipPoints"
            defaultValue={previous?.membership ? JSON.stringify(previous.membership.points) : workbook?.membership_points} /></label>
          <label>Membership threshold <input name="membershipThreshold" type="number" step="any" min={0} max={1}
            defaultValue={previous?.membership?.threshold ?? workbook?.membership_threshold} /></label>
          <p>Degrees interpolate between the supplied points. A value must meet the threshold to join a group.</p>
        </details>
        <label>Grouping columns, separated by commas <input name="keys" defaultValue={previous?.keys.join(", ")} /></label>
        <details open={!!previous?.lookup}>
          <summary>Grouping keys from a reviewed lookup</summary>
          <label>Published relationship ID <input name="lookupRelationship" maxLength={36}
            defaultValue={previous?.lookup?.relationship_id} /></label>
          <label>Lookup columns, separated by commas <input name="lookupKeys" defaultValue={previous?.lookup?.keys.join(", ")} /></label>
        </details>
        <fieldset>
          <legend>Eligible records</legend>
          {conditions.length === 0 && <p>All rows are eligible when you add no conditions.</p>}
          {conditions.map((condition, index) => <div key={index}>
            <label>Column <input name={`filterColumn${index}`} defaultValue={condition.column} required /></label>
            <label>Comparison <select name={`filterComparison${index}`} defaultValue={condition.comparison || "eq"}>
              <option value="eq">Equals</option><option value="ne">Does not equal</option>
              <option value="gt">Greater than</option><option value="gte">At least</option>
              <option value="lt">Less than</option><option value="lte">At most</option>
            </select></label>
            <label>Value <input name={`filterValue${index}`} defaultValue={String(condition.equals ?? "")} /></label>
            <label>Value type <select name={`filterType${index}`}
              defaultValue={condition.parameter ? "parameter" : condition.equals == null ? "null" : typeof condition.equals}>
              <option value="string">Text</option><option value="number">Number</option>
              <option value="boolean">Boolean</option><option value="null">Missing</option>
              <option value="parameter">Execution parameter</option>
            </select></label>
          </div>)}
          <button type="button" disabled={conditions.length >= 10} onClick={() => setConditions(current =>
            [...current, { column: "", equals: "" }])}>Add condition</button>
          {conditions.length > 0 && <button type="button" onClick={() => setConditions(current => current.slice(0, -1))}>
            Remove last condition
          </button>}
        </fieldset>
        <details open={!!previous?.parameter}>
          <summary>Execution parameter</summary>
          <label>Parameter name <input name="parameterName" maxLength={32} defaultValue={previous?.parameter?.name} /></label>
          <label>Allowed values as a JSON list <input name="parameterChoices" placeholder='["OPEN", "CLOSED"]'
            defaultValue={previous?.parameter ? JSON.stringify(previous.parameter.choices) : ""} /></label>
        </details>
        <label>Missing grouping values <select name="missing" required defaultValue={previous?.null_keys || ""}>
          <option value="">Choose handling</option><option value="exclude">Leave these records ungrouped</option>
          <option value="group">Treat missing values as a matching key</option>
        </select></label>
        <label>Minimum members <input name="minimum" type="number" min={2} max={10000} defaultValue={previous?.minimum_size} required /></label>
        <label>Minimum grouped coverage (%) <input name="minimumCoverage" type="number" min={1} max={100}
          defaultValue={previous?.minimum_coverage_percent ?? undefined} /></label>
        <details open={!!previous?.window}>
          <summary>Fixed time window</summary>
          <label>Time column <input name="timeColumn" defaultValue={previous?.window?.column} /></label>
          <label>Window length in seconds <input name="windowSeconds" type="number" min={1} max={31536000}
            defaultValue={previous?.window?.seconds} /></label>
          <label>Window anchor with timezone <input name="timeAnchor" placeholder="2026-01-01T00:00:00Z"
            defaultValue={previous?.window?.anchor} /></label>
        </details>
        <details open={!!previous?.text_match}>
          <summary>Text similarity</summary>
          <label>Matching text column <input name="textColumn" defaultValue={previous?.text_match?.column} /></label>
          <label>Minimum shared words as a percentage of distinct words across both records <input name="textThreshold" type="number" min={1} max={100}
            defaultValue={previous?.text_match?.threshold_percent} /></label>
          <label>Linkage <select name="textLinkage" defaultValue={previous?.text_match?.linkage || ""}>
            <option value="">Choose linkage</option>
            <option value="connected_components">Transitive via any matching pair</option>
          </select></label>
        </details>
        <details open={!!previous?.semantic_match}>
          <summary>Stored embedding similarity</summary>
          <label>Approved embedding column <input name="vectorColumn" defaultValue={previous?.semantic_match?.vector_column} /></label>
          <label>Embedding provenance <input name="vectorProvenance" defaultValue={previous?.semantic_match?.provenance} /></label>
          <label>Embedding dimensions <input name="vectorDimensions" type="number" min={2} max={4096}
            defaultValue={previous?.semantic_match?.dimensions} /></label>
          <label>Minimum cosine similarity (%) <input name="vectorThreshold" type="number" min={1} max={100}
            defaultValue={previous?.semantic_match?.threshold_percent} /></label>
          <label>Embedding linkage <select name="vectorLinkage" defaultValue={previous?.semantic_match?.linkage || ""}>
            <option value="">Choose linkage</option>
            <option value="connected_components">Transitive via any matching pair</option>
          </select></label>
        </details>
        <button disabled={busy}>Save rule draft</button>
      </form>
    </>}
    {permissions && (permissions.draft || permissions.approve || permissions.review) &&
      <label>Review reason <input value={reason} onChange={event => setReason(event.target.value)} maxLength={1000} /></label>}
    {mode === "reviews" && <h3>Rule submissions</h3>}
    {rules.filter(rule => mode === "rules" || rule.submission).map(rule => <article key={rule.id}>
      <h3>{rule.rule_key} · Version {rule.version}</h3>
      <p>{rule.status === "validated" && rule.submission ? "Pending approval" : rule.status.replaceAll("_", " ")}</p>
      {mode === "reviews" && <ReviewDetails rule={rule} />}
      {mode === "rules" && rule.status === "revision_requested" && permissions?.draft && <button
        onClick={() => { setRevision(rule); setFeedback(null); setConditions(rule.specification.eligibility);
          document.querySelector('[name="key"]')?.scrollIntoView(); }}>Revise rule</button>}
      {mode === "rules" && rule.specification?.timestamp_column && <p>Event time · {rule.specification.timestamp_column}</p>}
      {mode === "rules" && rule.validation && <>
        <p>{rule.validation.grouped} of {rule.validation.eligible} eligible records grouped ({percent(rule.validation.coverage)})</p>
        {!!rule.validation.variants?.length && <ul>{rule.validation.variants.map(variant =>
          <li key={JSON.stringify(variant.parameters)}>
            {JSON.stringify(variant.parameters)} · {variant.grouped} of {variant.eligible} grouped ({percent(variant.coverage)})
          </li>
        )}</ul>}
        <details><summary>Validation SQL</summary><pre>{rule.validation.sql}</pre></details>
        {rule.validation.expected_outcome && <details open><summary>Expected outcome comparison</summary>
          <pre>{JSON.stringify(rule.validation.expected_outcome, null, 2)}</pre></details>}
      </>}
      {mode === "rules" && rule.submission && <p>Submitted for approval · {rule.submission.reason}</p>}
      {mode === "rules" && permissions?.draft && !rule.submission && (rule.status === "draft" || rule.status === "validated") &&
        <button disabled={busy} onClick={() => updateRule(rule, "validate")}>Validate rule</button>}
      {mode === "rules" && permissions?.submit && rule.status === "validated" && !rule.submission &&
        <button disabled={busy || !reason.trim()} onClick={() => updateRule(rule, "submit")}>Submit rule for approval</button>}
      {mode === "reviews" && rule.status === "validated" && rule.submission && (permissions?.review || permissions?.approve) &&
        <button disabled={busy || !reason.trim()} onClick={() => updateRule(rule, "comment")}>Add comment</button>}
      {mode === "reviews" && permissions?.approve && rule.status === "validated" && rule.submission && <>
        <button disabled={busy || !reason.trim()} onClick={() => updateRule(rule, "approve")}>Approve rule</button>
        <button disabled={busy || !reason.trim()} onClick={() => updateRule(rule, "reject")}>Reject rule</button>
        <button disabled={busy || !reason.trim()} onClick={() => updateRule(rule, "request_revision")}>Request revisions</button>
      </>}
      {mode === "rules" && permissions?.draft && rule.status === "approved" && (rule.specification.parameter
        ? <form onSubmit={event => {
            event.preventDefault();
            const parameter = rule.specification.parameter!;
            const index = Number(new FormData(event.currentTarget).get("runChoice"));
            updateRule(rule, "run", { [parameter.name]: parameter.choices[index] });
          }}>
            <label>{rule.specification.parameter.name} <select name="runChoice" required>
              {rule.specification.parameter.choices.map((choice, index) =>
                <option key={index} value={index}>{JSON.stringify(choice)}</option>
              )}
            </select></label>
            <button disabled={busy}>Execute approved rule</button>
          </form>
        : <button disabled={busy} onClick={() => updateRule(rule, "run")}>Execute approved rule</button>)}
    </article>)}
    {runs.length > 0 && <ul>{runs.map(run => <li key={run.id}>
      <button disabled={busy} onClick={() => interact(async () => {
        setSelected(await api(`/grouping-runs/${run.id}`) as Run); setRemoval(null);
      })}>{new Date(run.created_at).toLocaleString()} · {run.status}</button>
    </li>)}</ul>}
    {selected && <section aria-label="Grouping result">
      <h3>Grouping result</h3>
      <p>{selected.rule.rule_key} · Version {selected.rule.version}</p>
      {selected.original.range && <p>{selected.original.range.timestamp_column} · {selected.original.range.start} inclusive to {selected.original.range.end} exclusive</p>}
      {selected.rule.specification.description && <p>{selected.rule.specification.description}</p>}
      <p>{selected.grouped} of {selected.eligible} eligible records grouped ({percent(selected.coverage)})</p>
      <p>{selected.unmatched} unmatched alerts</p>
      <p>{selected.status}</p>
      {selected.submitted && <p>Submitted for approval</p>}
      {selected.unmatched > 0 && <details>
        <summary>{selected.unmatched} eligible records outside groups</summary>
        {selected.unmatched_records.length > 0 && <ul>{selected.unmatched_records.map(member =>
          <li key={member.id}>{String(member.value)} · {unmatchedReason[member.reason]}
            {member.membership != null && ` · Degree ${member.membership}`}</li>
        )}</ul>}
        {selected.next_unmatched_offset != null && <button type="button" disabled={busy}
          onClick={() => loadReviewPage("unmatched")}>Load more unmatched records</button>}
      </details>}
      {selected.groups.map(group => {
        const original = selected.original.groups.find(item => item.id === group.id);
        return <article key={group.id}>
        <h4>{group.key.map(([, value]) => value == null ? "Missing" : String(value)).join(" · ")}</h4>
        <p>{group.member_count} members</p>
        <ul>{group.members.map(member => <li key={member.id}>
          {String(member.value)}{" "}
          {member.membership != null && <span>· Degree {member.membership} · Value {member.membership_value}</span>}
          {permissions?.review && selected.status === "review" && !selected.submitted &&
            <button disabled={busy} onClick={() => { setReason(""); setRemoval({ groupId: group.id, memberId: member.id }); setDecision("remove"); }}>
              Remove {String(member.value)}
            </button>}
        </li>)}</ul>
        {group.next_member_offset != null && <button type="button" disabled={busy}
          onClick={() => loadGroupMembers(group, false)}>Load more members</button>}
        <details><summary>Original members</summary>
          <ul>{original?.members.map(member =>
            <li key={member.id}>{String(member.value)}</li>)}</ul>
          {original && original.next_member_offset != null && <button type="button" disabled={busy}
            onClick={() => loadGroupMembers(original, true)}>Load more original members</button>}
        </details>
        </article>;
      })}
      {selected.next_group_offset != null && <button type="button" disabled={busy}
        onClick={() => loadReviewPage("groups")}>Load more groups</button>}
      {permissions?.submit && permissions.submission_required && selected.status === "review" && !selected.submitted &&
        <button disabled={busy || !reason.trim()} onClick={() => decideRun("submit")}>Submit groups for approval</button>}
      {permissions?.approve && selected.status === "review" && (!permissions.submission_required || selected.submitted) && <>
        <button disabled={busy || !reason.trim()} onClick={() => decideRun("approve")}>Approve grouping</button>
        <button disabled={busy} onClick={() => { setReason(""); setDecision("reject"); }}>Reject grouping</button>
      </>}
      {decision && <dialog className="reason-dialog" aria-labelledby="review-dialog-title" ref={node => { if (node && !node.open) node.showModal(); }}
        onClose={() => { setDecision(null); setRemoval(null); setReason(""); }} onCancel={event => { if (busy) event.preventDefault(); }}>
        <h3 id="review-dialog-title">{decision === "remove" ? "Remove record from group" : "Reject grouping"}</h3>
        <form onSubmit={event => { event.preventDefault(); decideRun(decision); }}>
          <label>Reason for decision <textarea value={reason} onChange={event => setReason(event.target.value)} maxLength={1000} required autoFocus /></label>
          {error && <p role="alert">{error}</p>}
          <div className="module-actions"><button type="button" disabled={busy} onClick={() => { setDecision(null); setRemoval(null); setReason(""); }}>Cancel</button>
            <button className="primary" disabled={busy || !reason.trim()}>{decision === "remove" ? "Confirm removal" : "Confirm rejection"}</button></div>
        </form>
      </dialog>}
      {selected.audit.length > 0 && <ul aria-label="Review history">{selected.audit.map((event, index) => <li key={index}>
        {event.action} · {event.reason}
      </li>)}</ul>}
      {selected.audit.length > 0 && <>
        <button disabled={busy} onClick={() => onInvestigate(
          `Review feedback for grouping run ${selected.id}. Explain what the recorded evidence suggests and propose changes for a new rule version. Identify any unresolved business semantics.`
        )}>Investigate review feedback</button>
        {permissions?.draft && <button disabled={busy} onClick={() => {
          setRevision(null); setFeedback(selected); setConditions(selected.rule.specification.eligibility);
        }}>Start a new version</button>}
      </>}
    </section>}
  </section>;
}
