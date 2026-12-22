import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Compass,
  Cpu,
  GitFork,
  Loader2,
  SearchCode,
  Send,
  ShieldAlert,
  ShieldQuestion,
  Square,
  Trash2,
  Workflow,
  Bug,
} from "lucide-react";
import type {
  ChatResponse,
  Citation,
  RetrievalMode,
  TraceStep,
} from "../types/api";

export interface ConversationTurn {
  id: string;
  question: string;
  retrievalMode: RetrievalMode;
  topK: number;
  isStreaming: boolean;
  steps: TraceStep[];
  response?: ChatResponse;
  error?: string;
}

interface ChatPanelProps {
  repositoryName: string | null;
  hasSnapshot: boolean;
  retrievalMode: RetrievalMode;
  topK: number;
  turns: ConversationTurn[];
  isStreaming: boolean;
  onRetrievalModeChange: (mode: RetrievalMode) => void;
  onTopKChange: (topK: number) => void;
  onAsk: (question: string) => void;
  onStop: () => void;
  onClear: () => void;
  onOpenCitation: (citation: Citation) => void;
}

const RETRIEVAL_MODES: Array<{ value: RetrievalMode; label: string }> = [
  { value: "hybrid_graph", label: "hybrid_graph" },
  { value: "hybrid", label: "hybrid" },
  { value: "dense", label: "dense" },
  { value: "lexical", label: "lexical" },
];

const DEMO_PROMPTS = [
  {
    label: "Architecture Overview",
    category: "overview",
    icon: Compass,
    warn: false,
    prompt:
      "Give me an architecture overview of this repository, including its main entry points and modules.",
  },
  {
    label: "Code Search",
    category: "code_search",
    icon: SearchCode,
    warn: false,
    prompt: "Where is retry logic or backoff handling implemented in this codebase?",
  },
  {
    label: "Execution Flow",
    category: "execution_flow",
    icon: Workflow,
    warn: false,
    prompt:
      "Trace the execution flow when a user uploads or submits a request from the API route down to storage.",
  },
  {
    label: "Cloud Fallback Debug",
    category: "debugging",
    icon: Bug,
    warn: false,
    prompt:
      "Why might the cloud upload or primary storage path fall back to local storage, and where should I investigate?",
  },
  {
    label: "Change Impact",
    category: "impact",
    icon: GitFork,
    warn: false,
    prompt:
      "What files, functions, or tests would be impacted if we change the storage service interface?",
  },
  {
    label: "Abstention Test",
    category: "negative",
    icon: ShieldQuestion,
    warn: true,
    prompt:
      "Where is the GraphQL subscription resolver for real-time Kubernetes pod telemetry implemented?",
  },
];

function statusBadgeProps(status: ChatResponse["status"]): {
  label: string;
  className: string;
} {
  switch (status) {
    case "ok":
      return { label: "verified", className: "status-ok" };
    case "partial":
      return { label: "partial", className: "status-partial" };
    case "abstained":
      return { label: "abstained", className: "status-abstained" };
    case "error":
      return { label: "error", className: "status-error" };
  }
}

interface TraceAccordionProps {
  steps: TraceStep[];
  isStreaming: boolean;
  totalLatencyMs?: number;
}

function TraceAccordion({ steps, isStreaming, totalLatencyMs }: TraceAccordionProps) {
  const [open, setOpen] = useState(true);

  if (steps.length === 0 && !isStreaming) return null;

  const totalStepMs = steps.reduce((acc, s) => acc + (s.duration_ms || 0), 0);
  const displayMs = totalLatencyMs ?? totalStepMs;

  return (
    <div className="trace-accordion">
      <button
        type="button"
        className="trace-toggle"
        onClick={() => setOpen((prev) => !prev)}
      >
        <span className="trace-toggle-left">
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          {isStreaming ? (
            <Loader2 size={12} className="spin" color="#38bdf8" />
          ) : (
            <Activity size={12} color="#10b981" />
          )}
          <span>
            Investigation Trace{" "}
            <span className="muted">
              ({steps.length} {steps.length === 1 ? "step" : "steps"})
            </span>
          </span>
        </span>
        <span className="mono muted" style={{ fontSize: 10.5 }}>
          {displayMs > 0 ? `${displayMs.toFixed(0)} ms` : isStreaming ? "running..." : ""}
        </span>
      </button>

      {open && (
        <div className="trace-steps">
          {steps.map((step, idx) => (
            <div key={`${step.node}-${idx}`} className="trace-step-row">
              <span className="trace-node-badge">{step.node || step.step}</span>
              <span className="trace-step-summary">{step.summary}</span>
              <span className="trace-step-ms">{step.duration_ms.toFixed(1)} ms</span>
            </div>
          ))}
          {isStreaming && (
            <div className="trace-step-row" style={{ opacity: 0.72 }}>
              <span className="trace-node-badge">pending</span>
              <span className="trace-step-summary">
                Waiting for next investigation step...
              </span>
              <Loader2 size={11} className="spin" color="#38bdf8" />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function ChatPanel({
  repositoryName,
  hasSnapshot,
  retrievalMode,
  topK,
  turns,
  isStreaming,
  onRetrievalModeChange,
  onTopKChange,
  onAsk,
  onStop,
  onClear,
  onOpenCitation,
}: ChatPanelProps) {
  const [draft, setDraft] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns]);

  const handleSubmit = (e?: FormEvent) => {
    e?.preventDefault();
    const question = draft.trim();
    if (!question || !hasSnapshot || isStreaming) return;
    setDraft("");
    onAsk(question);
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  return (
    <section className="chat-panel" aria-label="Investigation chat panel">
      <div className="chat-header">
        <div className="chat-header-title">
          <Activity size={14} color="#10b981" />
          <span>Investigation</span>
        </div>

        <div className="chat-controls">
          <label className="control-group" htmlFor="retrieval-mode-select">
            <span>Mode</span>
            <select
              id="retrieval-mode-select"
              className="select select-compact mono"
              value={retrievalMode}
              onChange={(e) =>
                onRetrievalModeChange(e.target.value as RetrievalMode)
              }
            >
              {RETRIEVAL_MODES.map((mode) => (
                <option key={mode.value} value={mode.value}>
                  {mode.label}
                </option>
              ))}
            </select>
          </label>

          <label className="control-group" htmlFor="topk-input">
            <span>top_k</span>
            <input
              id="topk-input"
              type="number"
              min={1}
              max={20}
              className="topk-input"
              value={topK}
              onChange={(e) => {
                const parsed = Number.parseInt(e.target.value, 10);
                if (Number.isFinite(parsed)) {
                  onTopKChange(Math.max(1, Math.min(20, parsed)));
                }
              }}
            />
          </label>

          {turns.length > 0 && (
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={onClear}
              title="Clear conversation"
              aria-label="Clear conversation"
              disabled={isStreaming}
            >
              <Trash2 size={13} />
            </button>
          )}
        </div>
      </div>

      <div className="chat-scroll">
        {turns.length === 0 ? (
          <div className="empty-chat">
            <div className="empty-hero">
              <h2>
                {repositoryName
                  ? `Investigate ${repositoryName}`
                  : "Connect & index a repository to begin"}
              </h2>
              <p>
                Every answer is grounded in exact snapshot lines via bounded LangGraph
                investigation, hybrid retrieval, and citation verification.
              </p>
            </div>

            {!hasSnapshot && (
              <div className="callout callout-warning" style={{ margin: 0 }}>
                <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                <span>
                  Select an indexed repository (or click <strong>Index</strong> in the
                  sidebar) before running an investigation.
                </span>
              </div>
            )}

            <div className="prompt-grid">
              {DEMO_PROMPTS.map((item) => {
                const Icon = item.icon;
                return (
                  <button
                    key={item.category}
                    type="button"
                    className="prompt-card"
                    disabled={!hasSnapshot || isStreaming}
                    onClick={() => onAsk(item.prompt)}
                  >
                    <span
                      className={`prompt-card-tag ${item.warn ? "warn" : ""}`}
                    >
                      <Icon size={12} />
                      {item.label}
                    </span>
                    <span className="prompt-card-text">{item.prompt}</span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : (
          turns.map((turn) => {
            const resp = turn.response;
            const badge = resp ? statusBadgeProps(resp.status) : null;
            const steps = resp?.trace_steps?.length ? resp.trace_steps : turn.steps;

            return (
              <div key={turn.id} className="turn-card">
                <div className="user-bubble">{turn.question}</div>

                <div className="assistant-card">
                  {resp && badge && (
                    <div className="assistant-meta-bar">
                      <span className={`status-pill ${badge.className}`}>
                        {resp.status === "ok" && <CheckCircle2 size={10} />}
                        {resp.status === "abstained" && <ShieldAlert size={10} />}
                        {badge.label}
                      </span>
                      <span className="meta-chip">{resp.query_type}</span>
                      <span className="meta-chip">
                        mode: {resp.retrieval_mode}
                      </span>
                      <span className="meta-chip">
                        stop: {resp.stop_reason}
                      </span>
                      <span className="meta-chip">
                        retries: {resp.retry_count}
                      </span>
                      {(resp.model_provider || resp.model_id) && (
                        <span className="meta-chip">
                          <Cpu size={10} />
                          {resp.model_provider}
                          {resp.model_id ? `/${resp.model_id}` : ""}
                        </span>
                      )}
                      <span className="meta-chip" style={{ marginLeft: "auto" }}>
                        {resp.latency_ms.toFixed(0)} ms
                      </span>
                    </div>
                  )}

                  <TraceAccordion
                    steps={steps}
                    isStreaming={turn.isStreaming}
                    totalLatencyMs={resp?.latency_ms}
                  />

                  {turn.error && (
                    <div
                      className="callout callout-error"
                      style={{ marginTop: 12 }}
                    >
                      <AlertTriangle
                        size={15}
                        style={{ flexShrink: 0, marginTop: 1 }}
                      />
                      <span>{turn.error}</span>
                    </div>
                  )}

                  {resp && (
                    <>
                      <div className="assistant-body markdown-content">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {resp.answer}
                        </ReactMarkdown>
                      </div>

                      {resp.limitations.length > 0 && (
                        <div className="callout callout-warning">
                          <AlertTriangle
                            size={15}
                            style={{ flexShrink: 0, marginTop: 2 }}
                          />
                          <div>
                            <strong style={{ fontSize: 11.5 }}>
                              Limitations & Verification Notes
                            </strong>
                            <ul className="callout-list">
                              {resp.limitations.map((lim, i) => (
                                <li key={i}>{lim}</li>
                              ))}
                            </ul>
                          </div>
                        </div>
                      )}

                      {resp.citations.length > 0 && (
                        <div className="citations-section">
                          <div className="citations-label">
                            <span>Citations ({resp.citations.length})</span>
                            <span className="muted" style={{ fontWeight: 400 }}>
                              — click to inspect snapshot lines
                            </span>
                          </div>
                          <div className="citations-list">
                            {resp.citations.map((cit, idx) => (
                              <button
                                key={`${cit.chunk_id || cit.file_path}-${idx}`}
                                type="button"
                                className={`citation-chip ${
                                  cit.verified ? "verified" : "unverified"
                                }`}
                                onClick={() => onOpenCitation(cit)}
                                title={
                                  cit.validation_note ||
                                  (cit.verified
                                    ? "Verified against indexed snapshot"
                                    : "Unverified citation")
                                }
                              >
                                {cit.verified ? (
                                  <CheckCircle2 size={12} color="#10b981" />
                                ) : (
                                  <ShieldAlert size={12} color="#f59e0b" />
                                )}
                                <span>{cit.file_path}</span>
                                <span className="citation-range">
                                  :{cit.start_line}-{cit.end_line}
                                </span>
                              </button>
                            ))}
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </div>
              </div>
            );
          })
        )}
        <div ref={endRef} />
      </div>

      <div className="chat-composer">
        <form className="composer-form" onSubmit={handleSubmit}>
          <textarea
            className="composer-input"
            rows={2}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              hasSnapshot
                ? "Ask about architecture, execution flow, debugging hypotheses, or change impact..."
                : "Index a repository first to ask questions..."
            }
            disabled={!hasSnapshot || isStreaming}
          />
          {isStreaming ? (
            <button
              type="button"
              className="btn"
              onClick={onStop}
              style={{ height: 40, borderColor: "rgba(239,68,68,0.45)", color: "#fca5a5" }}
            >
              <Square size={12} fill="currentColor" />
              Stop
            </button>
          ) : (
            <button
              type="submit"
              className="btn btn-primary"
              disabled={!hasSnapshot || !draft.trim()}
              style={{ height: 40, padding: "0 14px" }}
            >
              <Send size={13} />
              Ask
            </button>
          )}
        </form>
        <div className="composer-hint">
          <span>Enter to submit · Shift+Enter for newline</span>
          <span className="mono">
            {retrievalMode} · top_k={topK}
          </span>
        </div>
      </div>
    </section>
  );
}
