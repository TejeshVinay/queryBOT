import { FormEvent, lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Activity, ArrowUp, BookOpen, Check, ChevronRight, Circle, Copy, ClipboardCheck, Database, GitBranch, LockKeyhole, LogOut, MessageSquare, Moon, PanelLeft, PanelRight, Paperclip, Plus, ScanSearch, Settings, Square, Sun, Table2, TrendingUp } from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import ResultCard, { type Artifact } from "./ResultCard";
import "@fontsource-variable/inter";
import "@fontsource/jetbrains-mono/latin-400.css";
import "./workspace.css";
import BusinessGlossary from "./BusinessGlossary";
import BusinessDocuments from "./BusinessDocuments";
import GroupingWorkbench, { type RuleProposal, type WorkbookRule } from "./GroupingWorkbench";
import RuleImports from "./RuleImports";
import PersonalNotes from "./PersonalNotes";
import ConnectDatabase from "./ConnectDatabase";
import ManagedDatasets from "./ManagedDatasets";
import VerifiedDiscoveries from "./VerifiedDiscoveries";
const Reports = lazy(() => import("./SavedReports"));
function SavedReports(props: React.ComponentProps<typeof Reports>) { return <Suspense fallback={<p>Loading saved reports…</p>}><Reports {...props} /></Suspense>; }

type HistoricalReference = { conversation_id: string; assistant_sequence: number; created_at: string; label: string };
type Message = { elapsed_ms?: number; steps?: Step[]; skills?: string[]; sourceId?: string; role: "user" | "assistant"; content: string; sequence?: number; evidence?: string[]; analyses?: string[]; historical_references?: HistoricalReference[] };
type Source = { id: string; alias: string; display_name: string | null; kind: string };
type SchemaObject = { name: string; schema?: string | null; kind: string; comment?: string; primary_key: string[];
  foreign_keys: { columns: string[]; target_schema?: string; target_object: string; target_columns: string[] }[];
  columns: { name: string; native_type: string; nullable: boolean; comment?: string }[] };
type Analysis = { id: string; input_artifact_ids: string[]; code: string; runtime_image: string; result: unknown };
type Conversation = { id: string; title: string };
type TurnResult = { elapsed_ms?: number; content: string; status?: string; historical_references?: HistoricalReference[]; analytical_state?: { termination_reason?: string; main_artifact_id?: string; active_skills?: string[]; source_id?: string }; events: { type?: string; name?: string; status?: string; duration_ms?: number; artifact_id?: string; analysis_artifact_id?: string; rule_proposal?: RuleProposal }[] };

function responseStatus(result: TurnResult): string {
  if (result.status === "partial") return "Partial investigation saved. Inspect the evidence or continue the investigation.";
  return result.analytical_state?.termination_reason === "budget_synthesis"
    ? "Investigation reached a limit. Review the findings and any remaining work."
    : "Response received.";
}
const navigation = [["Chat", MessageSquare], ["Data Sources", Database], ["Knowledge", BookOpen], ["Grouping Rules", GitBranch], ["Reviews", ClipboardCheck], ["Settings", Settings]] as const;
type View = typeof navigation[number][0];
const suggestions = [
  ["Explore a database", "What tables are available, and what does each one contain?", Database],
  ["Find patterns", "What important patterns or outliers stand out in the data?", TrendingUp],
  ["Compare datasets", "Help me compare two datasets. Which sources and fields can be compared?", Table2],
  ["Analyze relationships", "Which tables are related, and how can I join them reliably?", GitBranch],
] as const;
type Step = { name: string; state: "running" | "done" | "failed"; duration?: number };
const toolLabels: Record<string, string> = { expand_hierarchy: "Expand hierarchy", resume_hierarchy: "Continue unfinished paths", semantic_review: "Check answer against question", search_schema: "Search database metadata", describe_table: "Inspect table structure", execute_sql: "Execute analytical query", validate_sql: "Validate SQL", explain_sql: "Inspect query plan", load_skill: "Select analytical method", search_knowledge: "Retrieve verified knowledge", run_python: "Analyze result data", clarification: "Request clarification", resumed: "Resume investigation" };
const describe = (name: string) => toolLabels[name] ?? name.replaceAll("_", " ");

export default function App({ localDemo = false }: { localDemo?: boolean }) {
  const [token, setToken] = useState("");
  const [workspace, setWorkspace] = useState("");
  const [connected, setConnected] = useState(false);
  const [sources, setSources] = useState<Source[]>([]);
  const [investigationSource, setInvestigationSource] = useState("");
  const [glossarySource, setGlossarySource] = useState<string | null>(null);
  const [documentsSource, setDocumentsSource] = useState<string | null>(null);
  const [discoverySource, setDiscoverySource] = useState<string | null>(null);
  const [notes, setNotes] = useState<{ sourceId: string; artifactId: string | null } | null>(null);
  const [ruleImportsOpen, setRuleImportsOpen] = useState(false);
  const [datasetsOpen, setDatasetsOpen] = useState(false);
  const [reportsOpen, setReportsOpen] = useState(false);
  const [reportArtifact, setReportArtifact] = useState<string | null>(null);
  const [workbookRule, setWorkbookRule] = useState<WorkbookRule | null>(null);
  const [ruleProposal, setRuleProposal] = useState<RuleProposal | null>(null);
  const [proposalVersion, setProposalVersion] = useState(0);
  const [conversation, setConversation] = useState<string | null>(null);
  const [retryRunId, setRetryRunId] = useState<string | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [messages, setMessages] = useState<Message[]>([]);
  const citationTarget = useRef<{ chat: string; sequence: number } | null>(null);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [analyses, setAnalyses] = useState<Analysis[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(localDemo);
  const [status, setStatus] = useState(localDemo ? "Connecting to the local workspace…" : "Connect to begin.");
  const [localAttempt, setLocalAttempt] = useState(0);
  const [view, setView] = useState<View>("Chat");
  const [theme, setTheme] = useState(() => localStorage.getItem("querybot-theme") ?? (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  const [navOpen, setNavOpen] = useState(() => !window.matchMedia?.("(max-width: 760px)").matches);
  const [inspector, setInspector] = useState(false);
  const [inspectTab, setInspectTab] = useState("Investigation");
  const [effort, setEffort] = useState("quality");
  const [previousChats, setPreviousChats] = useState(true);
  const [steps, setSteps] = useState<Step[]>([]);
  const [skills, setSkills] = useState<string[]>([]);
  const [pending, setPending] = useState("");
  const [selectedTurn, setSelectedTurn] = useState<number | null>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [connectionOpen, setConnectionOpen] = useState(false);
  const started = useRef(0);
  const turn = selectedTurn === null ? undefined : messages[selectedTurn];
  const shownSteps = turn?.steps ?? (selectedTurn === messages.length - 1 || selectedTurn === null ? steps : []);
  const shownArtifacts = (turn?.evidence ?? []).flatMap(id => artifacts.filter(item => item.id === id));
  const shownAnalyses = (turn?.analyses ?? []).flatMap(id => analyses.filter(item => item.id === id));
  const objective = selectedTurn === null ? pending : messages[selectedTurn - 1]?.content;
  useEffect(() => {
    if (!pending) return;
    const timer = window.setInterval(() => setElapsed(performance.now() - started.current), 250);
    return () => window.clearInterval(timer);
  }, [pending]);
  useEffect(() => {
    if (copied === null) return;
    const timer = window.setTimeout(() => setCopied(null), 1800);
    return () => window.clearTimeout(timer);
  }, [copied]);
  const [reference, setReference] = useState<Artifact | null>(null);
  const [schemaSource, setSchemaSource] = useState<Source | null>(null);
  const [schema, setSchema] = useState<SchemaObject[]>([]);
  const [schemaOffset, setSchemaOffset] = useState<number | null>(null);
  const [schemaChecked, setSchemaChecked] = useState("");
  const schemaRevision = useRef("");
  const [schemaFilter, setSchemaFilter] = useState("");
  const [schemaLoading, setSchemaLoading] = useState(false);
  const [schemaError, setSchemaError] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const screen = useRef<HTMLElement>(null);
  const navRail = useRef<HTMLElement>(null);
  const detailRail = useRef<HTMLElement>(null);
  useEffect(() => { localStorage.setItem("querybot-theme", theme); document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => { screen.current?.scrollTo?.({ top: 0 }); }, [view]);
  useEffect(() => {
    const citation = citationTarget.current;
    if (!pending && citation?.chat === conversation) {
      citationTarget.current = null;
      const target = document.getElementById(`chat-${citation.chat}-message-${citation.sequence}`);
      if (target) {
        target.focus({ preventScroll: true });
        target.scrollIntoView?.({ block: "center" });
        return;
      }
      setStatus("The cited exchange is no longer available.");
    }
    if (pending || messages.length) end.current?.scrollIntoView?.({ block: "end" });
  }, [conversation, messages, pending]);
  useEffect(() => {
    if (!connected || !window.matchMedia) return;
    const narrow = window.matchMedia("(max-width: 760px)");
    const overlay = window.matchMedia("(max-width: 1080px)");
    const main = screen.current;
    const original = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    let drawer: HTMLElement | null = null;
    const sync = () => {
      const next = narrow.matches && navOpen ? navRail.current : overlay.matches && inspector && view === "Chat" ? detailRail.current : null;
      if (main) main.inert = Boolean(next);
      if (next && next !== drawer) next.querySelector<HTMLElement>("button")?.focus();
      drawer = next;
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || !drawer || document.querySelector("dialog[open]")) return;
      if (drawer === navRail.current) setNavOpen(false); else setInspector(false);
    };
    sync(); narrow.addEventListener("change", sync); overlay.addEventListener("change", sync);
    document.addEventListener("keydown", escape);
    return () => {
      narrow.removeEventListener("change", sync); overlay.removeEventListener("change", sync);
      document.removeEventListener("keydown", escape);
      if (main) main.inert = false;
      if (drawer && original?.isConnected && (drawer.contains(document.activeElement) || document.activeElement === document.body)) original.focus();
    };
  }, [connected, inspector, navOpen, view]);
  const activeTurn = useRef<AbortController | null>(null);
  const activeRunId = useRef<string | null>(null);
  const stopRequested = useRef(false);
  const sessionEpoch = useRef(0);

  const request = useCallback(async (path: string, options: RequestInit = {}) => {
    const headers = new Headers(options.headers);
    if (!localDemo) headers.set("Authorization", `Bearer ${token}`);
    if (!localDemo && workspace.trim()) headers.set("X-Workspace-Id", workspace.trim());
    if (options.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const response = await fetch(`/api${path}`, { ...options, headers });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body?.error?.message || "Request failed.");
    }
    return response;
  }, [localDemo, token, workspace]);

  const api = useCallback(async (path: string, options?: RequestInit) => {
    const response = await request(path, options);
    return response.status === 204 ? null : response.json();
  }, [request]);

  useEffect(() => {
    if (!inspector || inspectTab !== "Evidence" || !turn) return;
    const controller = new AbortController();
    const options = { signal: controller.signal };
    for (const id of turn.evidence ?? []) {
      if (artifacts.some(item => item.id === id)) continue;
      api("/artifacts/" + id, options).then((item: Artifact) => {
        if (!controller.signal.aborted) setArtifacts(current => [...current, item]);
      }).catch(() => { if (!controller.signal.aborted) setStatus("Could not load this query result."); });
    }
    for (const id of turn.analyses ?? []) {
      if (analyses.some(item => item.id === id)) continue;
      api("/analyses/" + id, options).then((item: Analysis) => {
        if (!controller.signal.aborted) setAnalyses(current => [...current, item]);
      }).catch(() => { if (!controller.signal.aborted) setStatus("Could not load this analysis."); });
    }
    return () => controller.abort();
  }, [api, inspector, inspectTab, turn]);

  async function streamTurn(id: string, message: string, signal: AbortSignal): Promise<TurnResult> {
    const response = await request(`/conversations/${id}/turns/stream`, {
      method: "POST",
      body: JSON.stringify({ message, source_id: investigationSource || undefined, effort }),
      signal,
    });
    return readTurnStream(response, signal);
  }

  async function readTurnStream(initial: Response, signal: AbortSignal): Promise<TurnResult> {
    let response = initial;
    const runId = response.headers.get("X-Run-Id");
    activeRunId.current = runId;
    if (stopRequested.current && activeTurn.current?.signal === signal) {
      await stopTurn();
      if (signal.aborted) { await response.body?.cancel().catch(() => undefined); signal.throwIfAborted(); }
    }
    let cursor = "0";
    for (let attempt = 0; attempt < 2; attempt++) {
      if (!response.body) throw new Error("Investigation stream unavailable.");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      try {
        while (true) {
          const chunk = await reader.read().catch(error => {
            if (signal.aborted || !runId || attempt > 0) throw error;
            return { done: true as const, value: undefined };
          });
          if (chunk.done) break;
          buffer += decoder.decode(chunk.value, { stream: true });
          let boundary = buffer.indexOf("\n\n");
          while (boundary !== -1) {
            const lines = buffer.slice(0, boundary).split("\n");
            buffer = buffer.slice(boundary + 2);
            boundary = buffer.indexOf("\n\n");
            const data = lines.find(line => line.startsWith("data: "));
            if (!data) continue;
            const event = JSON.parse(data.slice(6));
            cursor = lines.find(line => line.startsWith("id: "))?.slice(4) ?? cursor;
            if (event.type === "error") throw new Error(event.message);
            if (event.type === "skills_selected") setSkills(event.names);
            if (event.type === "complete" || event.type === "partial") return event.result;
            if (["tool_started", "tool_result", "tool_reused"].includes(event.type) && typeof event.name === "string") {
              const state = event.type === "tool_started" ? "running" : event.status === "error" ? "failed" : "done";
              setSteps(current => {
                const index = current.map(step => step.name === event.name && step.state === "running").lastIndexOf(true);
                const entry: Step = { name: event.name, state, duration: typeof event.duration_ms === "number" ? event.duration_ms : undefined };
                return index >= 0 && state !== "running" ? current.map((step, i) => i === index ? entry : step) : [...current, entry];
              });
              if (state === "running") setStatus(`${describe(event.name)}…`);
            }
            if (event.type === "clarification_requested") setSteps(current => [...current, { name: "clarification", state: "done" }]);
            if (event.type === "investigation_resumed") setSteps(current => [...current, { name: "resumed", state: "done" }]);
          }
        }
      } finally {
        await reader.cancel().catch(() => undefined);
        reader.releaseLock();
      }
      if (!runId || attempt > 0) break;
      response = await request(`/investigations/${runId}/events`, {
        headers: { "Last-Event-ID": cursor },
        signal,
      });
    }
    throw new Error("Investigation stream ended before the answer arrived.");
  }

  async function stopTurn() {
    const controller = activeTurn.current;
    const runId = activeRunId.current;
    if (!controller) return;
    stopRequested.current = true;
    if (!runId) { setStatus("Waiting for the investigation to start before stopping…"); return; }
    try {
      const result = await api(`/investigations/${runId}/cancel`, { method: "POST" });
      if (result.status === "cancelled") controller.abort();
    } catch { if (activeTurn.current === controller) setStatus("Investigation could not be stopped. Try again."); }
  }

  const connect = useCallback(async (signal?: AbortSignal) => {
    setBusy(true);
    try {
      const [available, saved]: [Source[], Conversation[]] = await Promise.all([api("/sources", { signal }), api("/conversations", { signal })]);
      if (signal?.aborted) return;
      setSources(available);
      setConversations(saved);
      setConnected(true);
      setStatus("Connected. Ask about your available sources and their schemas.");
    } catch (error) {
      if (!signal?.aborted) setStatus(localDemo ? "Could not open the local demo. Start the backend with uv run python -m scripts.run_local, then retry." : error instanceof Error ? error.message : "Connection failed.");
    } finally { if (!signal?.aborted) setBusy(false); }
  }, [api, localDemo]);

  useEffect(() => {
    if (!localDemo) return;
    const attempt = new AbortController();
    void connect(attempt.signal);
    return () => attempt.abort();
  }, [connect, localAttempt, localDemo]);

  async function testSource(source: Source) {
    setBusy(true);
    try {
      const result = await api(`/sources/${source.id}/probe`, { method: "POST" });
      setStatus(result.available ? `${source.display_name || source.alias} is reachable.` : "Source unavailable.");
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Source unavailable.");
    } finally { setBusy(false); }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = question.trim();
    const transmitted = reference ? `${text}\n\nEvidence reference: ${reference.id}` : text;
    if (!text || busy || transmitted.length > 10000) return;
    setBusy(true);
    setRetryRunId(null);
    setStatus("Investigating…");
    setSteps([]);
    setPending(text);
    setSkills([]);
    setSelectedTurn(null);
    setQuestion("");
    setReference(null);
    started.current = performance.now();
    setElapsed(0);
    setInspector(effort === "quality" || effort === "deep" || (effort === "auto" && /\b(compare|comparative|investigat\w*|diagnos\w*|pattern\w*|correlat\w*|why|root cause|trend\w*|join\w*|relationships?|cross.table|tables)\b/i.test(text)));
    setInspectTab("Investigation");
    const controller = new AbortController();
    stopRequested.current = false;
    activeTurn.current = controller;
    let id = conversation;
    try {
      if (!id) {
        const created = await api("/conversations", { method: "POST", body: JSON.stringify({ title: text.slice(0, 100) }), signal: controller.signal });
        id = created.id as string;
        setConversation(id);
        setPreviousChats(true);
        setConversations(current => [{ id: id!, title: text.slice(0, 100) }, ...current]);
      }
      const result = await streamTurn(id, transmitted, controller.signal);
      const evidence = [...new Set((result.events || []).flatMap(item => item.artifact_id ? [item.artifact_id] : []))];
      const main = result.analytical_state?.main_artifact_id;
      if (main && evidence.includes(main)) {
        evidence.splice(evidence.indexOf(main), 1);
        evidence.unshift(main);
      }
      const resultAnalyses = [...new Set((result.events || []).flatMap(item => item.analysis_artifact_id ? [item.analysis_artifact_id] : []))];
      const recordedSteps: Step[] = (result.events || []).flatMap(event => event.type === "tool_result" && event.name
        ? [{ name: event.name, state: event.status === "error" ? "failed" : "done", duration: event.duration_ms }] : []);
      const duration = result.elapsed_ms ?? performance.now() - started.current;
      setMessages(current => [...current, { role: "user", content: text }, {
        role: "assistant", content: result.content, evidence, analyses: resultAnalyses,
        steps: recordedSteps.length ? recordedSteps : undefined, elapsed_ms: duration,
        skills: result.analytical_state?.active_skills ?? [], sourceId: result.analytical_state?.source_id ?? investigationSource,
        historical_references: result.historical_references,
      }]);
      setSelectedTurn(messages.length + 1);
      setPending("");
      setStatus(responseStatus(result));
      showProposal(result);
    } catch (error) {
      setStatus(controller.signal.aborted ? "Investigation stopped." : error instanceof Error ? error.message : "Investigation failed.");
      setQuestion(draft => draft || text);
      if (id) await refreshRetry(id);
    } finally {
      setPending("");
      activeTurn.current = null;
      activeRunId.current = null;
      setBusy(false);
    }
  }

  function disconnect() {
    sessionEpoch.current += 1;
    setToken(""); setWorkspace(""); setConnected(false); setSources([]);
    setInvestigationSource("");
    setGlossarySource(null);
    setDocumentsSource(null);
    setDiscoverySource(null);
    setNotes(null);
    setRuleImportsOpen(false);
    setDatasetsOpen(false);
    setReportsOpen(false);
    setReportArtifact(null);
    setView("Chat"); setSteps([]); setInspector(false); setReference(null); setSchemaSource(null); setSchema([]); setSchemaLoading(false); setEffort("quality");
    setWorkbookRule(null);
    setRuleProposal(null);
    setConversation(null); setRetryRunId(null); setConversations([]); setMessages([]); setArtifacts([]); setAnalyses([]); setQuestion(""); setStatus("Disconnected.");
  }

  function showProposal(result: TurnResult) {
    const proposal = [...(result.events || [])].reverse().find(event => event.rule_proposal)?.rule_proposal;
    if (!proposal) return;
    setRuleProposal(proposal);
    setWorkbookRule(null);
    setProposalVersion(current => current + 1);
  }

  async function refreshRetry(id: string) {
    const saved = await api(`/conversations/${id}`).catch(() => null);
    setRetryRunId(saved?.retry_run_id || null);
  }

  async function restoreConversation(id: string) {
    const saved = await api(`/conversations/${id}`);
    setConversation(id);
    setMessages(saved.messages);
    const sourceId = saved.messages.at(-1)?.sourceId;
    if (sources.some(source => source.id === sourceId)) setInvestigationSource(sourceId);
    setSelectedTurn(saved.messages.length ? saved.messages.length - 1 : null);
    setArtifacts([]);
    setAnalyses([]);
    setRetryRunId(saved.retry_run_id || null);
    setPreviousChats(saved.memory_settings?.previous_chats !== false);
    return saved;
  }

  async function savePreviousChats(enabled: boolean) {
    if (busy || !conversation) return;
    setBusy(true);
    try {
      const saved = await api(`/conversations/${conversation}/memory/settings`, {
        method: "PATCH", body: JSON.stringify({ previous_chats: enabled }),
      });
      setPreviousChats(saved.previous_chats !== false);
    } catch {
      setStatus("Could not save the conversation’s memory setting. Try again.");
    } finally { setBusy(false); }
  }

  async function openConversation(id: string, sequence?: number) {
    citationTarget.current = sequence === undefined ? null : { chat: id, sequence };
    setBusy(true);
    navigate("Chat"); setSteps([]); setInspector(false); setReference(null); setQuestion(""); setRuleProposal(null);
    stopRequested.current = false;
    const controller = new AbortController();
    try {
      const saved = await restoreConversation(id);
      setStatus("Conversation loaded.");
      if (saved.active_run_id) {
        setSelectedTurn(null);
        setPending(saved.active_objective || "");
        started.current = performance.now();
        setInspector(true); setInspectTab("Investigation");
        activeTurn.current = controller;
        activeRunId.current = saved.active_run_id;
        setStatus("Following the active investigation…");
        const response = await request(`/investigations/${saved.active_run_id}/events`, { signal: controller.signal });
        const result = await readTurnStream(response, controller.signal);
        showProposal(result);
        await restoreConversation(id);
        setStatus(responseStatus(result));
      }
    } catch (error) {
      citationTarget.current = null;
      setStatus(controller.signal.aborted ? "Investigation stopped." : error instanceof Error ? error.message : "Conversation could not be loaded.");
      if (activeRunId.current) await refreshRetry(id);
    } finally {
      setPending("");
      activeTurn.current = null;
      activeRunId.current = null;
      setBusy(false);
    }
  }

  async function retryInvestigation() {
    if (!conversation || !retryRunId || busy) return;
    const controller = new AbortController();
    setBusy(true);
    setSteps([]); setInspector(true); setInspectTab("Investigation");
    setStatus("Retrying the investigation…");
    activeTurn.current = controller;
    stopRequested.current = false;
    try {
      const response = await request(`/investigations/${retryRunId}/retry`, { method: "POST", signal: controller.signal });
      const result = await readTurnStream(response, controller.signal);
      showProposal(result);
      await restoreConversation(conversation);
      setQuestion("");
      setStatus(responseStatus(result));
    } catch (error) {
      setStatus(controller.signal.aborted ? "Investigation stopped." : error instanceof Error ? error.message : "Retry failed.");
      await refreshRetry(conversation);
    } finally {
      activeTurn.current = null;
      activeRunId.current = null;
      setBusy(false);
    }
  }

  async function downloadFile(path: string, filename: string) {
    try {
      const response = await request(path);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url; link.download = filename; link.click();
      URL.revokeObjectURL(url);
    } catch { setStatus("Export failed."); }
  }

  async function loadMore(artifact: Artifact) {
    setBusy(true);
    try {
      const page: Artifact = await api(`/artifacts/${artifact.id}?offset=${artifact.next_offset}`);
      setArtifacts(current => current.map(item => item.id === artifact.id
        ? { ...item, rows: [...item.rows, ...page.rows], next_offset: page.next_offset } : item));
    } catch { setStatus("More rows could not be loaded."); }
    finally { setBusy(false); }
  }

  function navigate(next: View) {
    setView(next);
    if (window.matchMedia?.("(max-width: 760px)").matches) setNavOpen(false);
  }
  function focusQuestion() { requestAnimationFrame(() => document.getElementById("investigation-question")?.focus()); }
  function prompt(text: string) { setQuestion(text); setReference(null); navigate("Chat"); focusQuestion(); }
  function newChat() {
    setSelectedTurn(null); setConversation(null); setRetryRunId(null); setMessages([]); setArtifacts([]); setAnalyses([]);
    setSteps([]); setQuestion(""); setReference(null); setInspector(false); setRuleProposal(null); setStatus("Ready for a new investigation.");
    navigate("Chat"); focusQuestion();
  }
  async function explore(source: Source, offset = 0) {
    const epoch = sessionEpoch.current;
    setSchemaSource(source); setSchemaError(""); setSchemaLoading(true);
    if (!offset) { setSchemaFilter(""); setSchema([]); setSchemaOffset(null); setSchemaChecked(""); }
    try {
      const data = await api(`/sources/${source.id}/catalog?offset=${offset}`);
      if (epoch !== sessionEpoch.current) return;
      if (offset && data.revision_id !== schemaRevision.current) { await explore(source); return; }
      schemaRevision.current = data.revision_id;
      setSchema(current => offset ? [...current, ...data.objects] : data.objects);
      setSchemaOffset(data.next_offset); setSchemaChecked(data.checked_at);
    }
    catch (error) { if (epoch === sessionEpoch.current) setSchemaError(error instanceof Error ? error.message : "Catalog unavailable."); }
    finally { if (epoch === sessionEpoch.current) setSchemaLoading(false); }
  }
  const sourceName = (source: Source) => source.display_name || source.alias;
  const brand = <><span className="brand-mark"><ScanSearch size={19} /></span><span>QueryBOT</span></>;
  const toggleTheme = () => setTheme(theme === "dark" ? "light" : "dark");
  const themeButton = <button type="button" className="icon-button" aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"} onClick={toggleTheme}>{theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}</button>;
  if (!connected) return <div className="login-shell">
    <header><div className="brand">{brand}</div>{themeButton}</header>
    <main className="login-main"><div className="login-card">
      <span className="hero-mark"><ScanSearch size={25} /></span>
      <h1>QueryBOT</h1>{localDemo ? <>
        <p className="login-status" role="status">{busy ? "Connecting to the local workspace…" : status}</p>
        {!busy && <form onSubmit={event => { event.preventDefault(); setLocalAttempt(count => count + 1); }}><button className="primary">Retry connection</button></form>}
      </> : <><p>Ask questions, investigate patterns, and verify the answers in your data.</p>
      <form onSubmit={event => { event.preventDefault(); void connect(); }}>
        <label>Access token <input type="password" value={token} onChange={e => setToken(e.target.value)} required autoComplete="off" placeholder="Enter your access token" /></label>
        <label>Workspace ID <input value={workspace} onChange={e => setWorkspace(e.target.value)} placeholder="Default workspace" /></label>
        <button className="primary" disabled={busy}>{busy ? "Connecting…" : "Connect"}<ChevronRight size={16} /></button>
      </form>
      <p className="login-status" role="status">{status}</p></>}
    </div></main>
    <footer><LockKeyhole size={14} /> Access is scoped to your workspace.</footer>
  </div>;

  const selectedSource = sources.find(item => item.id === investigationSource);
  const title = conversations.find(item => item.id === conversation)?.title ?? "New investigation";
  const empty = !messages.length && !pending && !conversation;
  const currentActivity = steps.at(-1);
  const durationLabel = (ms: number) => ms < 60000 ? (ms / 1000).toFixed(1) + " s" :
    Math.floor(ms / 60000) + " min " + Math.floor(ms / 1000 % 60) + " s";
  const renderArtifact = (artifact: Artifact) => <ResultCard key={artifact.id} artifact={artifact} index={shownArtifacts.indexOf(artifact)} busy={busy}
    loadMore={() => void loadMore(artifact)} download={format => void downloadFile(`/artifacts/${artifact.id}/${format}`, `query-result.${format}`)}
    reference={() => { setReference(artifact); setInvestigationSource(artifact.source_id); focusQuestion(); }}
    remember={() => { setNotes({ sourceId: artifact.source_id, artifactId: artifact.id }); navigate("Knowledge"); }}
    report={() => { setReportArtifact(artifact.id); setReportsOpen(true); }} />;
  const renderAnalysis = (analysis: Analysis) => <section className="result-card analysis-result" key={analysis.id} id={`analysis-${analysis.id}`}>
    <h3>{analysis.runtime_image.startsWith("querybot/hierarchy:") ? "Hierarchy expansion" : analysis.runtime_image.startsWith("querybot/structured-analysis:") ? "Structured analysis" : "Python analysis"}</h3><pre>{JSON.stringify(analysis.result, null, 2)}</pre>
    <details><summary>Analysis lineage</summary><ul aria-label="Input evidence">{analysis.input_artifact_ids.map(id => <li key={id}><code>{id}</code></li>)}</ul>
      <p>Runtime image <code>{analysis.runtime_image}</code></p><pre>{analysis.code}</pre></details>
    <button type="button" onClick={() => downloadFile(`/analyses/${analysis.id}/json`, "analysis-result.json")}>Download analysis JSON</button>
  </section>;
  const composer = <form className="composer" onSubmit={send}>
    {conversation && <label className="reference-tag" title="Workspace memory restrictions still apply">
      <input type="checkbox" checked={previousChats} disabled={busy} onChange={event => void savePreviousChats(event.target.checked)} />
      Reference previous chats
    </label>}
    {reference && <div className="reference-tag"><Table2 size={14} /> Query {String(artifacts.findIndex(item => item.id === reference.id) + 1).padStart(2, "0")} attached <button type="button" aria-label="Remove result reference" onClick={() => setReference(null)}>Remove</button></div>}
    <textarea aria-label="Question" placeholder={empty ? "Ask a question about your data…" : "Ask a follow-up question…"} id="investigation-question" value={question}
      onChange={e => setQuestion(e.target.value)} required maxLength={10000 - (reference ? reference.id.length + 22 : 0)}
      onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }} />
    <div className="composer-toolbar">
      <button type="button" className="subtle-button" aria-label="Attach CSV or Excel" disabled={busy} onClick={() => { setDatasetsOpen(true); navigate("Data Sources"); }}><Paperclip size={16} /><span>Attach</span></button>
      <label className="composer-select"><Database size={15} /><select aria-label="Investigation source" disabled={busy} value={investigationSource} onChange={event => setInvestigationSource(event.target.value)}>
        <option value="">Auto-select source</option>{sources.map(source => <option key={source.id} value={source.id}>{sourceName(source)}</option>)}
      </select></label>
      <label className="composer-select"><Activity size={15} /><select aria-label="Analysis mode" disabled={busy} value={effort} onChange={event => setEffort(event.target.value)}>
        <option value="quality">Quality</option><option value="auto">Auto</option><option value="quick">Quick Answer</option><option value="deep">Deep Analysis</option>
      </select></label>
      {busy && activeTurn.current ? <button type="button" className="primary send" aria-label="Stop" title="Stop investigation" onClick={stopTurn}><Square size={16} /></button>
        : <button type="submit" className="primary send" aria-label="Send" title="Send question" disabled={busy || !question.trim()}><ArrowUp size={19} /></button>}
    </div>
  </form>;
  const timeline = <ol className="timeline">{shownSteps.map((step, index) => <li key={index} data-state={step.state}>
    {step.state === "done" ? <Check size={16} /> : step.state === "running" ? <Activity size={16} /> : <Circle size={15} />}<span>{describe(step.name)}<small>{step.state === "done" ? "Completed" : step.state === "failed" ? "Failed" : busy ? "In progress" : "Interrupted"}</small></span>
    {step.duration != null && <small>{step.duration} ms</small>}
  </li>)}</ol>;
  return <div className="workspace" data-nav={navOpen} data-inspector={inspector && view === "Chat"}>
    <header className="workspace-header">
      <div className="header-brand"><button type="button" className="icon-button" aria-label="Toggle navigation" aria-expanded={navOpen} onClick={() => setNavOpen(!navOpen)}><PanelLeft size={18} /></button><div className="brand">{brand}</div></div>
      <div className="header-title"><ChevronRight size={14} /><span title={view === "Chat" ? title : view}>{view === "Chat" ? title : view}</span></div>
      <div className="header-tools"><span className="source-indicator"><Database size={15} /><span>{selectedSource ? sourceName(selectedSource) : "Auto-select source"}</span></span>{themeButton}
        {view === "Chat" && <button type="button" className="icon-button" aria-label="Toggle investigation panel" aria-expanded={inspector} onClick={() => setInspector(!inspector)}><PanelRight size={18} /></button>}
      </div>
    </header>
    {navOpen && <><button type="button" className="nav-scrim" tabIndex={-1} aria-label="Close navigation" onClick={() => setNavOpen(false)} /><aside ref={navRail} className="navigation-sidebar" aria-label="Workspace navigation">
      <button type="button" className="primary new-chat" disabled={busy} onClick={newChat}><Plus size={17} /> New Chat</button>
      <nav aria-label="Main navigation">{navigation.slice(0, -1).map(([label, Icon]) => <button type="button" key={label} aria-current={view === label ? "page" : undefined} onClick={() => navigate(label)}><Icon size={17} />{label}</button>)}</nav>
      <section className="history" aria-label="Conversation history"><h2>Conversations</h2>
        {!conversations.length && <p>No conversations yet</p>}
        {conversations.map(item => <button type="button" key={item.id} aria-current={view === "Chat" && conversation === item.id ? "true" : undefined} disabled={busy} title={item.title} onClick={() => void openConversation(item.id)}><MessageSquare size={15} /><span>{item.title}</span></button>)}
      </section>
      <div className="nav-footer"><button type="button" aria-current={view === "Settings" ? "page" : undefined} onClick={() => navigate("Settings")}><Settings size={17} />Settings</button><div><LockKeyhole size={14} /><span>Private workspace</span></div></div>
    </aside></>}
    <main ref={screen} className={view === "Chat" ? `chat-workspace${empty ? " is-empty" : ""}` : "module-workspace"}>
      {view === "Chat" ? <>
        {empty ? <div className="chat-welcome"><span className="hero-mark"><ScanSearch size={29} /></span><h1>What would you like to investigate?</h1><p>Ask a question about your data, then inspect the evidence behind the answer.</p>{composer}
          <div className="suggestions">{suggestions.map(([label, text, Icon]) => <button type="button" key={label} onClick={() => prompt(text)}><Icon size={16} />{label}<ChevronRight size={14} /></button>)}</div>
        </div> : <>
          <div className="conversation-body"><h1 className="sr-only">{title}</h1>
            {messages.map((message, index) => <article key={index} className={`message message-${message.role}`}
              id={message.sequence === undefined ? undefined : `chat-${conversation}-message-${message.sequence}`}
              tabIndex={message.sequence === undefined ? undefined : -1}>
              {message.role === "user" ? <><span className="sr-only">You: </span><p>{message.content}</p></> : <>
                <div className="agent-label"><span className="brand-mark"><ScanSearch size={15} /></span> QueryBOT</div>
                <div className="markdown"><Markdown remarkPlugins={[remarkGfm]} skipHtml components={{
                  img: ({ alt }) => alt ? <span>{alt}</span> : null,
                  table: ({ children }) => <div className="table-scroll" tabIndex={0}><table>{children}</table></div>,
                  pre: ({ node, children }) => {
                    const code = node?.children[0];
                    if (code?.type === "element" && String(code.properties.className).includes("language-sql") && message.evidence?.length) {
                      return <button type="button" onClick={() => {
                        setSelectedTurn(index); setInspector(true); setInspectTab("Evidence");
                      }}>View SQL in Evidence</button>;
                    }
                    return <pre>{children}</pre>;
                  },
                }}>{message.content}</Markdown></div>
                {!!message.historical_references?.length && <ul aria-label="Historical references">{message.historical_references.map(reference => <li key={`${reference.conversation_id}:${reference.assistant_sequence}`}><button type="button" className="subtle-button" disabled={busy} onClick={() => void openConversation(reference.conversation_id, reference.assistant_sequence)}>{reference.label} · {reference.created_at.slice(0, 10)}</button></li>)}</ul>}
                <div className="answer-actions">
                  <button type="button" className="subtle-button" onClick={async () => {
                    try { await navigator.clipboard.writeText(message.content); setCopied(index); }
                    catch { setStatus("Clipboard unavailable. Select the answer to copy it."); }
                  }}>{copied === index ? <Check size={15} /> : <Copy size={15} />}{copied === index ? "Copied" : "Copy"}</button>
                  <button type="button" className="subtle-button" onClick={() => {
                    setSelectedTurn(index); setInspector(true); setInspectTab("Investigation");
                  }}><Activity size={15} />View activity</button>
                  {!!message.evidence?.length && <button type="button" className="subtle-button" onClick={() => {
                    setSelectedTurn(index); setInspector(true); setInspectTab("Evidence");
                  }}><Table2 size={15} />Evidence ({message.evidence.length})</button>}
                  {message.elapsed_ms != null && <small>{durationLabel(message.elapsed_ms)}</small>}
                </div>
              </>}
            </article>)}
            {pending && <article className="message message-user"><span className="sr-only">You: </span><p>{pending}</p></article>}
            {busy && activeTurn.current && <div className="active-progress"><Activity size={17} /><div><strong>{currentActivity ? describe(currentActivity.name) : "Starting investigation"}</strong><small>{steps.filter(step => step.state === "done").length} steps completed · {durationLabel(elapsed)}</small></div><button type="button" className="subtle-button" onClick={() => { setSelectedTurn(null); setInspector(true); setInspectTab("Investigation"); }}>View activity</button></div>}
            {ruleProposal && <button type="button" onClick={() => navigate("Grouping Rules")}>Review proposed grouping rule</button>}
            {retryRunId && <button type="button" disabled={busy} onClick={retryInvestigation}>Retry interrupted investigation</button>}
            {reportsOpen && <div className="module-section"><button type="button" onClick={() => setReportsOpen(false)}>Close saved reports</button><SavedReports artifactId={reportArtifact} api={api} download={downloadFile} /></div>}
            <div ref={end} />
          </div>
          <div className="composer-dock">{composer}</div>
        </>}
        <div className="workspace-status" role="status">{empty && status.startsWith("Connected.") ? <><LockKeyhole size={13} /> Read-only access to authorized sources</> : status}</div>
      </> : <div className="module-content">
        <header className="module-heading"><h1>{view}</h1><p>{{ "Data Sources": "Explore connected databases and import files for analysis.", Knowledge: "Browse business definitions, supporting documents, and private notes.", "Grouping Rules": "Import workbooks and draft rules against authorized data.", Reviews: "Review proposed rules, inspect evidence and record decisions.", Settings: "Manage your workspace session and appearance." }[view]}</p></header>
        <p className="module-status" role="status">{status}</p>
        {view === "Data Sources" && <>
          <div className="module-actions">
            {localDemo && <button type="button" className="primary" aria-expanded={connectionOpen} onClick={() => setConnectionOpen(!connectionOpen)}><Database size={16} />Connect database</button>}
            <button type="button" aria-expanded={datasetsOpen} onClick={() => setDatasetsOpen(!datasetsOpen)}><Plus size={16} />{datasetsOpen ? "Hide analytical files" : "Import analytical file"}</button></div>
          {localDemo && connectionOpen && <ConnectDatabase api={api} onConnected={async id => {
            setSources(await api("/sources"));
            setInvestigationSource(id);
            setConnectionOpen(false);
            navigate("Chat");
            focusQuestion();
          }} />}
          {datasetsOpen && <div className="module-section"><ManagedDatasets api={api} onChange={async id => {
            const epoch = sessionEpoch.current;
            const available = await api("/sources") as Source[];
            if (epoch !== sessionEpoch.current) return;
            setSources(available);
            setInvestigationSource(current => id || (available.some(source => source.id === current) ? current : "")); if (id) { navigate("Chat"); focusQuestion(); }
          }} /></div>}
          <h2>Authorized sources</h2>
          {!sources.length && <p className="quiet">No database sources are available in this workspace.</p>}
          <div className="source-list">{sources.map(source => <article className="source-row" key={source.id}>
            <span className="source-icon"><Database size={19} /></span><div><h3>{sourceName(source)}</h3><p>{source.kind} · Read-only</p></div>
            <div className="module-actions"><button type="button" disabled={schemaLoading} onClick={() => void explore(source)}>Explore schema</button><button type="button" disabled={busy} onClick={() => void testSource(source)}>Test connection</button></div>
          </article>)}</div>
          {schemaSource && <section className="module-section schema-browser"><div className="module-actions"><h2>{sourceName(schemaSource)} schema</h2>
            <button type="button" disabled={schemaLoading} onClick={async () => {
              const epoch = sessionEpoch.current;
              setSchemaLoading(true);
              try { await api(`/sources/${schemaSource.id}/catalog/refresh`, { method: "POST" }); if (epoch === sessionEpoch.current) await explore(schemaSource); }
              catch (error) { if (epoch === sessionEpoch.current) setSchemaError(error instanceof Error ? error.message : "Catalog refresh failed."); }
              finally { if (epoch === sessionEpoch.current) setSchemaLoading(false); }
            }}>Refresh catalog</button>
            <button type="button" disabled={schemaLoading} onClick={() => setSchemaSource(null)}>Close</button></div>
            {schemaLoading ? <p>Loading schema…</p> : schemaError ? <p role="alert">{schemaError}</p> : <>
              {schemaChecked && <p className="quiet">Catalog checked {new Date(schemaChecked).toLocaleString()}</p>}
              <label>Search loaded schema <input value={schemaFilter} onChange={e => setSchemaFilter(e.target.value)} placeholder="Table or column name" /></label>
              {!schema.length && <p>No schema objects are available.</p>}
              {schema.filter(item => [item.name, item.schema, ...item.columns.map(col => col.name)].some(value => value?.toLowerCase().includes(schemaFilter.toLowerCase()))).map(item => <details key={`${item.schema}.${item.name}`}>
                <summary><code>{item.schema ? `${item.schema}.` : ""}{item.name}</code> <span className="quiet">{item.kind} · {item.columns.length} columns</span></summary>
                {item.comment && <p>{item.comment}</p>}
                <button type="button" disabled={busy} onClick={() => { setInvestigationSource(schemaSource.id); prompt(`Analyze the ${item.schema ? `${item.schema}.` : ""}${item.name} ${item.kind}. Describe its purpose, keys, and data quality.`); }}>Analyze this {item.kind}</button>
                <ul className="schema-columns">{item.columns.map(col => <li key={col.name}><code>{col.name}</code><span>{col.native_type}{item.primary_key.includes(col.name) ? " · Primary key" : ""}{col.nullable ? " · Nullable" : ""}{col.comment ? ` · ${col.comment}` : ""}</span></li>)}</ul>
                {item.foreign_keys.length > 0 && <><h3>Declared relationships</h3><ul>{item.foreign_keys.map((key, i) => <li key={i}><code>{key.columns.join(", ")}</code> references <code>{key.target_schema ? `${key.target_schema}.` : ""}{key.target_object} ({key.target_columns.join(", ")})</code></li>)}</ul></>}
              </details>)}
              {schemaOffset != null && <button type="button" onClick={() => void explore(schemaSource, schemaOffset)}>Load more schema objects</button>}
            </>}
          </section>}
        </>}
        {view === "Knowledge" && <><div className="source-list">{sources.map(source => <article className="source-row" key={source.id}>
          <span className="source-icon"><BookOpen size={19} /></span><div><h3>{sourceName(source)}</h3><p>{source.kind}</p></div><div className="module-actions">
            <button type="button" aria-pressed={glossarySource === source.id} onClick={() => { setGlossarySource(source.id); setDocumentsSource(null); setNotes(null); setDiscoverySource(null); }}>Business glossary</button>
            <button type="button" aria-pressed={documentsSource === source.id} onClick={() => { setDocumentsSource(source.id); setGlossarySource(null); setNotes(null); setDiscoverySource(null); }}>Business documents</button>
            <button type="button" aria-pressed={discoverySource === source.id} onClick={() => { setDiscoverySource(source.id); setGlossarySource(null); setDocumentsSource(null); setNotes(null); }}>Verified discoveries</button>
            <button type="button" aria-pressed={notes?.sourceId === source.id} onClick={() => { setNotes({ sourceId: source.id, artifactId: null }); setGlossarySource(null); setDocumentsSource(null); setDiscoverySource(null); }}>My notes</button>
          </div></article>)}</div>
          {!sources.length && <p>No authorized sources.</p>}
          {glossarySource && <div className="module-section"><BusinessGlossary key={glossarySource} sourceId={glossarySource} api={api} /></div>}
          {documentsSource && <div className="module-section"><BusinessDocuments key={documentsSource} sourceId={documentsSource} api={api} /></div>}
          {discoverySource && <VerifiedDiscoveries key={discoverySource} sourceId={discoverySource} api={api} download={downloadFile} />}
          {notes && <div className="module-section"><PersonalNotes key={`${notes.sourceId}-${notes.artifactId}`} sourceId={notes.sourceId} artifactId={notes.artifactId} api={api} /></div>}
        </>}
        {(view === "Grouping Rules" || view === "Reviews") && <>
          {view === "Grouping Rules" && <><div className="module-actions"><button type="button" className="primary" aria-expanded={ruleImportsOpen} onClick={() => setRuleImportsOpen(!ruleImportsOpen)}><Plus size={16} />{ruleImportsOpen ? "Close grouping workbooks" : "Import Excel"}</button></div>
            {ruleImportsOpen && <div className="module-section"><RuleImports api={api} onInvestigate={prompt} onDraft={rule => { setWorkbookRule(rule); setRuleProposal(null); setProposalVersion(current => current + 1); }} onDownloadExample={() => downloadFile("/rule-imports/example.xlsx", "example-grouping-rules.xlsx")} /></div>}</>}
          <div className="module-section"><GroupingWorkbench key={`${view}-${proposalVersion}`} mode={view === "Reviews" ? "reviews" : "rules"} sources={sources} workbookRule={workbookRule} proposal={ruleProposal} api={api} onInvestigate={prompt} /></div>
        </>}
        {view === "Settings" && <><section className="module-section"><h2>Appearance</h2><div className="view-switch">{["Light", "Dark"].map(item => <button type="button" key={item} aria-pressed={theme === item.toLowerCase()} onClick={() => setTheme(item.toLowerCase())}>{item}</button>)}</div></section>
          <section className="module-section"><h2>Workspace session</h2><p>{localDemo ? "Local demo workspace" : workspace.trim() || "Default workspace"}</p>{!localDemo && <button type="button" disabled={busy} onClick={disconnect}><LogOut size={16} /> Disconnect</button>}</section>
          <section className="module-section"><h2>Saved work</h2><button type="button" aria-expanded={reportsOpen} onClick={() => { setReportArtifact(null); setReportsOpen(!reportsOpen); }}>Saved reports</button>{reportsOpen && <SavedReports artifactId={null} api={api} download={downloadFile} />}</section></>}
      </div>}
    </main>
    {inspector && view === "Chat" && <aside ref={detailRail} className="inspector" aria-label="Investigation details">
      <header><h2><Activity size={17} /> Investigation details</h2><button className="icon-button" type="button" aria-label="Close investigation panel" onClick={() => setInspector(false)}><PanelRight size={17} /></button></header>
      <div className="view-switch inspector-tabs" aria-label="Investigation views">{["Investigation", "Evidence", "Data", "Knowledge"].map(tab => <button type="button" aria-pressed={inspectTab === tab} key={tab} onClick={() => setInspectTab(tab)}>{tab}</button>)}</div>
      <div className="inspector-content">
        {inspectTab === "Investigation" && <><h3>Objective</h3><p>{objective || "Ask a question to start an investigation."}</p>
          {!!(turn?.skills ?? skills).length && <details><summary>Analytical skills</summary>
            <ul>{(turn?.skills ?? skills).map(name => <li key={name}>{name.replaceAll("-", " ")}</li>)}</ul>
          </details>}
          <h3>Activity</h3>{shownSteps.length ? timeline : <p>No recorded tool activity for this view.</p>}</>}
        {inspectTab === "Evidence" && <><h3>Supporting evidence</h3>
          {!turn?.evidence?.length && !turn?.analyses?.length && <p>No saved results for this question.</p>}
          {shownArtifacts.map(renderArtifact)}{shownAnalyses.map(renderAnalysis)}</>}
        {inspectTab === "Data" && <><h3>Data sources</h3>{sources.length ? sources.filter(item => turn ? turn.sourceId === item.id || shownArtifacts.some(artifact => artifact.source_id === item.id) : !selectedSource || item.id === selectedSource.id).map(item => <button type="button" className="evidence-link" key={item.id} disabled={schemaLoading} onClick={() => { navigate("Data Sources"); void explore(item); }}><Database size={16} />{sourceName(item)}<ChevronRight size={14} /></button>) : <p>No authorized data sources.</p>}</>}
        {inspectTab === "Knowledge" && <><h3>Knowledge activity</h3>{shownSteps.some(step => /knowledge|semantic|memory/.test(step.name)) ? <p>This investigation used workspace knowledge tools. Published definitions are available in Knowledge.</p> : <p>No knowledge retrieval has been recorded for this run.</p>}<button type="button" onClick={() => navigate("Knowledge")}>Open Knowledge</button></>}
      </div>
    </aside>}
  </div>;
}
