import { useMemo, useState, type FormEvent } from "react";
import { motion } from "motion/react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Code2,
  FileCode2,
  GitFork,
  MessageSquareCode,
  Send,
  Square,
  X,
} from "lucide-react";
import type {
  Citation,
  CodeTarget,
  FileContentOut,
  GraphNodeOut,
  RepoGraphOut,
} from "../types/api";
import type { ConversationTurn } from "./ChatPanel";
import { CodeViewer } from "./CodeViewer";

type DrawerTab = "ask" | "links" | "source";

function getTurnStatus(status: NonNullable<ConversationTurn["response"]>["status"]): {
  label: string;
  className: string;
} {
  switch (status) {
    case "ok":
      return { label: "Verified", className: "status-completed" };
    case "partial":
      return { label: "Partial", className: "status-partial" };
    case "abstained":
      return { label: "Not found", className: "status-partial" };
    case "error":
      return { label: "Error", className: "status-failed" };
  }
}

function getComposerPlaceholder(kind: GraphNodeOut["kind"]): string {
  switch (kind) {
    case "file":
      return "Ask about this file...";
    case "dir":
      return "Ask about this folder...";
    case "route":
      return "Ask about this route...";
    default:
      return "Ask about this repository...";
  }
}

interface NodeInspectorDrawerProps {
  node: GraphNodeOut;
  graph: RepoGraphOut;
  turns: ConversationTurn[];
  isStreaming: boolean;
  openFile: FileContentOut | null;
  fileLoading: boolean;
  fileError: string | null;
  codeTarget: CodeTarget | null;
  onClose: () => void;
  onSelectNode: (node: GraphNodeOut) => void;
  onAskQuestion: (question: string) => void;
  onStopStream: () => void;
  onClickCitation: (citation: Citation) => void;
  onJumpToSymbol: (node: GraphNodeOut, startLine: number, endLine: number) => void;
  onSwitchToNormal: () => void;
}

export function NodeInspectorDrawer({
  node,
  graph,
  turns,
  isStreaming,
  openFile,
  fileLoading,
  fileError,
  codeTarget,
  onClose,
  onSelectNode,
  onAskQuestion,
  onStopStream,
  onClickCitation,
  onJumpToSymbol,
  onSwitchToNormal,
}: NodeInspectorDrawerProps) {
  const [tab, setTab] = useState<DrawerTab>("ask");
  const [question, setQuestion] = useState("");
  const [expandedTraceIds, setExpandedTraceIds] = useState<Set<string>>(() => new Set());

  const nodeMap = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph.nodes]);

  const { incoming, outgoing } = useMemo(() => {
    const inc = graph.edges.filter((e) => e.target === node.id && e.type !== "CONTAINS");
    const out = graph.edges.filter((e) => e.source === node.id && e.type !== "CONTAINS");
    return { incoming: inc, outgoing: out };
  }, [graph.edges, node.id]);

  const childFiles = useMemo(() => {
    if (node.kind === "file") return [];
    if (node.kind === "repo") {
      return graph.nodes.filter((n) => n.kind === "file").slice(0, 24);
    }
    return graph.nodes.filter(
      (n) => n.kind === "file" && n.path.startsWith(`${node.path}/`),
    );
  }, [graph.nodes, node]);

  const contextualPrompts = useMemo(() => {
    const target = node.kind === "file" ? node.path : node.label;
    if (node.kind === "repo") {
      return [
        { short: "How is this structured?", full: "How is this repository structured and what are its main modules?" },
        { short: "How do requests flow?", full: "Trace the main request flow across files." },
        { short: "Where are errors handled?", full: "Where does this repository handle errors or fallbacks?" },
      ];
    }
    if (node.kind === "route") {
      return [
        { short: "What calls this route?", full: `Trace what happens when ${target} is called.` },
        { short: "What tests cover this?", full: `Which tests cover ${target}?` },
        { short: "What breaks if this changes?", full: `What breaks if ${target} changes?` },
      ];
    }
    if (node.kind === "dir") {
      return [
        { short: "What does this folder do?", full: `What does the ${target} directory do?` },
        { short: "What connects here?", full: `What connects to ${target}?` },
        { short: "Which tests cover this?", full: `Which entry points and tests live in ${target}?` },
      ];
    }
    return [
      { short: "What does this do?", full: `What does ${target} do and what are its main symbols?` },
      { short: "What connects here?", full: `What imports or calls ${target}?` },
      { short: "What breaks if this changes?", full: `What breaks if ${target} changes?` },
    ];
  }, [node]);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || isStreaming) return;
    setQuestion("");
    setTab("ask");
    onAskQuestion(trimmed);
  };

  const toggleTrace = (id: string) => {
    setExpandedTraceIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  // Show the most recent 4 turns in the compact inspector drawer
  const recentTurns = turns.slice(-4);

  return (
    <motion.aside
      data-liquid-card="node-drawer"
      data-liquid-layer="panel"
      className="node-drawer"
      aria-label={`Inspector for ${node.label}`}
      initial={{ opacity: 0, x: 28, scale: 0.97 }}
      animate={{ opacity: 1, x: 0, scale: 1 }}
      exit={{ opacity: 0, x: 24, scale: 0.97 }}
      transition={{ type: "spring", stiffness: 360, damping: 34, mass: 0.85 }}
    >
      <div className="node-drawer-header">
        <div className="node-drawer-title-group">
          <div className="node-drawer-badges">
            <span className="pill pill-kind">{node.kind}</span>
            {node.language && node.language !== "route" && (
              <span className="pill pill-lang">{node.language}</span>
            )}
            <span className="mono-dim">{graph.commit_sha.slice(0, 8)}</span>
          </div>
          <h3 className="node-drawer-title" title={node.path || node.label}>
            {node.label}
          </h3>
          {node.path && node.path !== node.label && (
            <p className="node-drawer-path">{node.path}</p>
          )}
        </div>

        <button
          type="button"
          className="icon-btn"
          onClick={onClose}
          title="Close inspector"
          aria-label="Close inspector"
        >
          <X size={16} />
        </button>
      </div>

      {/* Compact degree & shortcut row */}
      <div className="node-drawer-stats">
        <span>
          <strong>{incoming.length}</strong> in
        </span>
        <span>
          <strong>{outgoing.length}</strong> out
        </span>
        {node.symbol_count > 0 && (
          <span>
            <strong>{node.symbol_count}</strong> symbols
          </span>
        )}
        <button
          type="button"
          className="node-normal-link"
          onClick={onSwitchToNormal}
        >
          <span>Standard view</span>
          <ArrowUpRight size={12} />
        </button>
      </div>

      {/* Tabs */}
      <div className="node-drawer-tabs" role="tablist">
        {(
          [
            ["ask", "Ask", MessageSquareCode],
            ["links", "Links", GitFork],
            ["source", "Source", Code2],
          ] as const
        ).map(([key, label, Icon]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={`drawer-tab ${tab === key ? "is-active" : ""}`}
            onClick={() => setTab(key)}
          >
            {tab === key && (
              <motion.span
                layoutId="drawer-tab-liquid-pill"
                className="drawer-tab-pill-bg"
                transition={{ type: "spring", stiffness: 420, damping: 34 }}
              />
            )}
            <span className="pill-label-fg">
              <Icon size={13} />
              <span>{label}</span>
            </span>
          </button>
        ))}
      </div>

      {/* Tab Content */}
      <div className="node-drawer-body">
        {tab === "ask" && (
          <div className="drawer-ask-stack">
            <div className={`drawer-prompts ${recentTurns.length > 0 ? "is-compact" : ""}`}>
              {contextualPrompts.map((p) => (
                <button
                  key={p.short}
                  type="button"
                  className="drawer-prompt-chip"
                  disabled={isStreaming}
                  title={p.full}
                  onClick={() => onAskQuestion(p.full)}
                >
                  {p.short}
                </button>
              ))}
            </div>

            {recentTurns.length === 0 ? (
              <div className="drawer-empty-note">
                Pick a question above or ask your own below. Answers cite exact lines from this snapshot.
              </div>
            ) : (
              <div className="drawer-turns">
                {recentTurns.map((turn) => {
                  const res = turn.response;
                  const statusInfo = res ? getTurnStatus(res.status) : null;
                  const traceOpen = expandedTraceIds.has(turn.id) || (turn.isStreaming && !res);
                  return (
                    <div key={turn.id} className="drawer-turn">
                      <div className="drawer-q">{turn.question}</div>

                      {turn.steps.length > 0 && (
                        <button
                          type="button"
                          className="drawer-trace-toggle"
                          onClick={() => toggleTrace(turn.id)}
                        >
                          {traceOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                          <span>
                            {turn.isStreaming
                              ? "Investigating..."
                              : `${turn.steps.length} ${turn.steps.length === 1 ? "step" : "steps"}`}
                          </span>
                          {res && <span className="mono-dim">{Math.round(res.latency_ms)} ms</span>}
                        </button>
                      )}

                      {traceOpen && (
                        <div className="drawer-trace-list">
                          {turn.steps.map((step, i) => (
                            <div key={`${step.node}-${i}`} className="drawer-trace-row">
                              <span className="trace-node-tag">{step.node}</span>
                              <span className="trace-row-text">{step.summary}</span>
                            </div>
                          ))}
                          {res && (
                            <div className="drawer-trace-row">
                              <span className="trace-node-tag">meta</span>
                              <span className="trace-row-text mono-dim">
                                {turn.retrievalMode} · {res.stop_reason}
                              </span>
                            </div>
                          )}
                        </div>
                      )}

                      {turn.error && (
                        <div className="drawer-error">
                          <AlertTriangle size={13} />
                          <span>{turn.error}</span>
                        </div>
                      )}

                      {res && statusInfo && (
                        <div className="drawer-answer-block">
                          <div className="drawer-answer-meta">
                            <span className={`status-pill ${statusInfo.className}`}>
                              {statusInfo.label}
                            </span>
                            <span className="mono-dim">{Math.round(res.latency_ms)} ms</span>
                          </div>
                          <div className="answer-markdown compact-md">
                            <ReactMarkdown remarkPlugins={[remarkGfm]}>
                              {res.answer}
                            </ReactMarkdown>
                          </div>
                          {res.citations.length > 0 && (
                            <div className="drawer-section">
                              <h4 className="drawer-section-title">
                                Sources ({res.citations.length})
                              </h4>
                              <div className="citation-list">
                                {res.citations.map((cit, i) => (
                                  <button
                                    key={`${cit.file_path}-${cit.start_line}-${i}`}
                                    type="button"
                                    className={`citation-chip ${cit.verified ? "is-verified" : "is-unverified"}`}
                                    onClick={() => {
                                      onClickCitation(cit);
                                      setTab("source");
                                    }}
                                  >
                                    {cit.verified ? (
                                      <CheckCircle2 size={11} />
                                    ) : (
                                      <AlertTriangle size={11} />
                                    )}
                                    <span>
                                      {cit.file_path}:{cit.start_line}-{cit.end_line}
                                    </span>
                                  </button>
                                ))}
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {tab === "links" && (
          <div className="drawer-links-stack">
            {node.symbols.length > 0 && (
              <section className="drawer-section">
                <h4 className="drawer-section-title">Symbols</h4>
                <div className="drawer-list">
                  {node.symbols.map((sym) => (
                    <button
                      key={`${sym.qualified_name}-${sym.start_line}`}
                      type="button"
                      className="drawer-list-row"
                      onClick={() => {
                        onJumpToSymbol(node, sym.start_line, sym.end_line);
                        setTab("source");
                      }}
                    >
                      <span className="drawer-sym-type">{sym.symbol_type}</span>
                      <span className="drawer-row-main">{sym.name}</span>
                      <span className="mono-dim">
                        L{sym.start_line}-{sym.end_line}
                      </span>
                    </button>
                  ))}
                </div>
              </section>
            )}

            <section className="drawer-section">
              <h4 className="drawer-section-title">Incoming ({incoming.length})</h4>
              {incoming.length === 0 ? (
                <p className="drawer-muted">No incoming links.</p>
              ) : (
                <div className="drawer-list">
                  {incoming.map((edge) => {
                    const src = nodeMap.get(edge.source);
                    if (!src) return null;
                    return (
                      <button
                        key={edge.id}
                        type="button"
                        className="drawer-list-row"
                        onClick={() => onSelectNode(src)}
                      >
                        <span className="edge-type-tag">{edge.type}</span>
                        <span className="drawer-row-main">{src.label}</span>
                        <span className="mono-dim">
                          {Math.round(edge.confidence * 100)}%
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </section>

            <section className="drawer-section">
              <h4 className="drawer-section-title">Outgoing ({outgoing.length})</h4>
              {outgoing.length === 0 ? (
                <p className="drawer-muted">No outgoing links.</p>
              ) : (
                <div className="drawer-list">
                  {outgoing.map((edge) => {
                    const tgt = nodeMap.get(edge.target);
                    if (!tgt) return null;
                    return (
                      <button
                        key={edge.id}
                        type="button"
                        className="drawer-list-row"
                        onClick={() => onSelectNode(tgt)}
                      >
                        <span className="edge-type-tag">{edge.type}</span>
                        <span className="drawer-row-main">{tgt.label}</span>
                        <span className="mono-dim">L{edge.line_number}</span>
                      </button>
                    );
                  })}
                </div>
              )}
            </section>
          </div>
        )}

        {tab === "source" && (
          <div className="drawer-source-wrap">
            {node.kind === "file" || openFile ? (
              <CodeViewer
                file={openFile}
                loading={fileLoading}
                error={fileError}
                target={codeTarget}
              />
            ) : (
              <div className="drawer-links-stack">
                <h4 className="drawer-section-title">
                  Files in {node.label} ({childFiles.length})
                </h4>
                <div className="drawer-list">
                  {childFiles.map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      className="drawer-list-row"
                      onClick={() => onSelectNode(f)}
                    >
                      <FileCode2 size={13} />
                      <span className="drawer-row-main">{f.path}</span>
                      <span className="mono-dim">{f.line_count} ln</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Pinned Ask Input */}
      <form className="node-drawer-composer" onSubmit={handleSubmit}>
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={getComposerPlaceholder(node.kind)}
          disabled={isStreaming}
        />
        {isStreaming ? (
          <button
            type="button"
            className="btn btn-stop"
            onClick={onStopStream}
            aria-label="Stop"
          >
            <Square size={12} />
          </button>
        ) : (
          <button
            type="submit"
            className="btn btn-chrome btn-icon-send"
            disabled={!question.trim()}
            aria-label="Send"
          >
            <Send size={13} />
          </button>
        )}
      </form>
    </motion.aside>
  );
}
