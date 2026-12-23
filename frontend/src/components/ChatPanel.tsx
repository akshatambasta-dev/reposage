import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  Loader2,
  Send,
  ShieldAlert,
  Square,
  Trash2,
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
  { value: "hybrid_graph", label: "Smart + Graph" },
  { value: "hybrid", label: "Hybrid" },
  { value: "dense", label: "Semantic" },
  { value: "lexical", label: "Exact Match" },
];

const STARTER_PROMPTS = [
  "What does this project do? Explain in simple words.",
  "Trace the main request or execution flow.",
  "Where are errors, retries, or edge cases handled?",
  "Which files depend on the core module?",
];

function formatModelLabel(provider?: string, modelId?: string): string | null {
  const id = modelId?.trim();
  const prov = provider?.trim();
  if (id) {
    if (prov && id.toLowerCase().startsWith(`${prov.toLowerCase()}/`)) {
      return id.slice(prov.length + 1);
    }
    return id;
  }
  return prov || null;
}

function statusBadgeProps(status: ChatResponse["status"]): {
  label: string;
  className: string;
} {
  switch (status) {
    case "ok":
      return { label: "Verified", className: "status-ok" };
    case "partial":
      return { label: "Partial", className: "status-partial" };
    case "abstained":
      return { label: "Not found", className: "status-abstained" };
    case "error":
      return { label: "Error", className: "status-error" };
  }
}

interface TraceMeta {
  queryType: string;
  retrievalMode: string;
  stopReason: string;
  retryCount: number;
}

interface TraceAccordionProps {
  steps: TraceStep[];
  isStreaming: boolean;
  totalLatencyMs?: number;
  meta?: TraceMeta;
}

function TraceAccordion({
  steps,
  isStreaming,
  totalLatencyMs,
  meta,
}: TraceAccordionProps) {
  const [open, setOpen] = useState(true);

  if (steps.length === 0 && !isStreaming && !meta) return null;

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
            Steps <span className="muted">({steps.length})</span>
          </span>
        </span>
        <span className="mono muted" style={{ fontSize: 10.5 }}>
          {displayMs > 0 ? `${displayMs.toFixed(0)} ms` : isStreaming ? "running..." : ""}
        </span>
      </button>

      {open && (
        <div className="trace-steps">
          {meta && (
            <div className="trace-meta-row">
              <span>{meta.queryType}</span>
              <span>mode: {meta.retrievalMode}</span>
              <span>stop: {meta.stopReason}</span>
              <span>retries: {meta.retryCount}</span>
            </div>
          )}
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
              <span className="trace-step-summary">Waiting for next step...</span>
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

  const activeModeLabel =
    RETRIEVAL_MODES.find((m) => m.value === retrievalMode)?.label ?? retrievalMode;

  return (
    <section className="chat-panel" aria-label="Chat panel">
      <div className="chat-header">
        <div className="chat-header-title">
          <Activity size={14} color="#10b981" />
          <span>Chat</span>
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
            <span>Sources</span>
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
                  ? `Ask about ${repositoryName}`
                  : "Connect a repository"}
              </h2>
              <p>Every answer cites exact lines from the current snapshot.</p>
            </div>

            {!hasSnapshot && (
              <div className="callout callout-warning" style={{ margin: 0 }}>
                <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                <span>
                  Select an indexed repository or click <strong>Index</strong> in the
                  sidebar to start.
                </span>
              </div>
            )}

            <div className="prompt-list">
              {STARTER_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="prompt-row"
                  disabled={!hasSnapshot || isStreaming}
                  onClick={() => onAsk(prompt)}
                >
                  <span className="prompt-row-text">{prompt}</span>
                  <ArrowRight size={14} className="prompt-row-arrow" />
                </button>
              ))}
            </div>
          </div>
        ) : (
          turns.map((turn) => {
            const resp = turn.response;
            const badge = resp ? statusBadgeProps(resp.status) : null;
            const modelLabel = resp
              ? formatModelLabel(resp.model_provider, resp.model_id)
              : null;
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
                      {modelLabel && (
                        <span className="meta-chip">
                          <Cpu size={10} />
                          {modelLabel}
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
                    meta={
                      resp
                        ? {
                            queryType: resp.query_type,
                            retrievalMode: resp.retrieval_mode,
                            stopReason: resp.stop_reason,
                            retryCount: resp.retry_count,
                          }
                        : undefined
                    }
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
                            <strong style={{ fontSize: 11.5 }}>Notes</strong>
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
                            <span>Sources ({resp.citations.length})</span>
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
                ? "Ask a question about this repository..."
                : "Index a repository first..."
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
          <span>Enter to send · Shift+Enter for new line</span>
          <span className="mono">
            {activeModeLabel} · {topK} sources
          </span>
        </div>
      </div>
    </section>
  );
}
