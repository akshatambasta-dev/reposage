import { useEffect, useRef, useState } from "react";
import { motion } from "motion/react";
import {
  AlertTriangle,
  BarChart3,
  ChevronDown,
  ChevronRight,
  GitCommitHorizontal,
  Loader2,
  Play,
} from "lucide-react";
import { api } from "../services/api";
import type {
  EvalRunResult,
  ModeMetrics,
  RepositoryOut,
  RetrievalMode,
} from "../types/api";
import { LiquidGlassCanvas } from "./liquid-glass/LiquidGlassCanvas";

interface EvaluationPanelProps {
  repositories: RepositoryOut[];
  selectedRepoId: string | null;
}

const ALL_MODES: RetrievalMode[] = ["lexical", "dense", "hybrid", "hybrid_graph"];

const MODE_LABELS: Record<RetrievalMode, string> = {
  lexical: "Exact Match",
  dense: "Semantic",
  hybrid: "Hybrid",
  hybrid_graph: "Smart + Graph",
};

const MODE_COLORS: Record<RetrievalMode, string> = {
  lexical: "#8a9bb0",
  dense: "#7dd3fc",
  hybrid: "#d8e4f2",
  hybrid_graph: "#34d399",
};

function fmtPct(val?: number | null): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `${(val * 100).toFixed(1)}%`;
}

function fmtScore(val?: number | null): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return val.toFixed(3);
}

function fmtMs(val?: number | null): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `${val.toFixed(1)} ms`;
}

function maxMetric(
  modes: ModeMetrics[],
  getter: (m: ModeMetrics) => number | null | undefined,
): number {
  let max = -Infinity;
  for (const m of modes) {
    const v = getter(m);
    if (typeof v === "number" && Number.isFinite(v) && v > max) {
      max = v;
    }
  }
  return max;
}

export function EvaluationPanel({
  repositories,
  selectedRepoId,
}: EvaluationPanelProps) {
  const evalRootRef = useRef<HTMLDivElement>(null);
  const [datasets, setDatasets] = useState<string[]>([]);
  const [datasetName, setDatasetName] = useState<string>("demo_repo_eval.json");
  const [repoId, setRepoId] = useState<string>(selectedRepoId ?? "");
  const [selectedModes, setSelectedModes] = useState<RetrievalMode[]>([...ALL_MODES]);
  const [topK, setTopK] = useState<number>(5);
  const [runAnswers, setRunAnswers] = useState<boolean>(true);
  const [loadingDatasets, setLoadingDatasets] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<EvalRunResult | null>(null);
  const [expandedFailures, setExpandedFailures] = useState<Record<string, boolean>>(
    {},
  );

  useEffect(() => {
    if (selectedRepoId) {
      setRepoId(selectedRepoId);
    }
  }, [selectedRepoId]);

  useEffect(() => {
    let active = true;
    setLoadingDatasets(true);
    api
      .listEvaluationDatasets()
      .then((list) => {
        if (!active) return;
        setDatasets(list);
        if (list.length > 0 && !list.includes(datasetName)) {
          setDatasetName(list[0]);
        }
      })
      .catch(() => {
        // Keep fallback input usable if endpoint is not yet ready
      })
      .finally(() => {
        if (active) setLoadingDatasets(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const toggleMode = (mode: RetrievalMode) => {
    setSelectedModes((prev) =>
      prev.includes(mode) ? prev.filter((m) => m !== mode) : [...prev, mode],
    );
  };

  const handleRun = async () => {
    if (!repoId) {
      setError("Select an indexed repository first.");
      return;
    }
    if (selectedModes.length === 0) {
      setError("Select at least one mode.");
      return;
    }
    setRunning(true);
    setError(null);
    try {
      const data = await api.runEvaluation({
        repository_id: repoId,
        dataset_name: datasetName,
        modes: selectedModes,
        top_k: topK,
        run_answers: runAnswers,
      });
      setResult(data);
      setExpandedFailures({});
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Benchmark failed. Check the server logs and try again.",
      );
    } finally {
      setRunning(false);
    }
  };

  const indexedRepos = repositories.filter((r) => Boolean(r.latest_snapshot));

  const bestPrecision = result
    ? maxMetric(result.modes, (m) => m.precision_at_k)
    : -1;
  const bestRecall = result ? maxMetric(result.modes, (m) => m.recall_at_k) : -1;
  const bestMrr = result ? maxMetric(result.modes, (m) => m.mrr) : -1;

  const barMetrics: Array<{
    title: string;
    getter: (m: ModeMetrics) => number | null | undefined;
    format: (v: number) => string;
  }> = [
    {
      title: `Precision@${result?.top_k ?? topK}`,
      getter: (m) => m.precision_at_k,
      format: fmtScore,
    },
    {
      title: `Recall@${result?.top_k ?? topK}`,
      getter: (m) => m.recall_at_k,
      format: fmtScore,
    },
    {
      title: "MRR",
      getter: (m) => m.mrr,
      format: fmtScore,
    },
    {
      title: "Citation Validity",
      getter: (m) => m.citation_validity_rate,
      format: fmtPct,
    },
  ];

  return (
    <div ref={evalRootRef} className="eval-liquid-shell">
      <LiquidGlassCanvas containerRef={evalRootRef} dimWhenPanelOpen={false} />
      <div className="eval-scroll-layer">
        <div className="eval-container eval-liquid-content">
        <motion.div
          layout
          data-liquid-card="eval-controls"
          className="eval-card liquid-card-surface"
          initial={{ opacity: 0, scale: 0.98 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
        >
          <div className="eval-card-header">
            <div className="eval-card-title">
              <BarChart3 size={15} color="#10b981" />
              Retrieval Benchmarks
            </div>
            {loadingDatasets && (
              <span className="muted" style={{ fontSize: 11 }}>
                Loading datasets...
              </span>
            )}
          </div>

          <div className="eval-controls-grid">
            <label className="field-label">
              <span>Repository</span>
              <select
                className="select"
                value={repoId}
                onChange={(e) => setRepoId(e.target.value)}
              >
                <option value="">Select repository...</option>
                {indexedRepos.map((repo) => (
                  <option key={repo.id} value={repo.id}>
                    {repo.name} ({repo.latest_snapshot?.commit_sha.slice(0, 8)})
                  </option>
                ))}
              </select>
            </label>

            <label className="field-label">
              <span>Dataset</span>
              {datasets.length > 0 ? (
                <select
                  className="select mono"
                  value={datasetName}
                  onChange={(e) => setDatasetName(e.target.value)}
                >
                  {datasets.map((ds) => (
                    <option key={ds} value={ds}>
                      {ds}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  className="input mono"
                  value={datasetName}
                  onChange={(e) => setDatasetName(e.target.value)}
                  placeholder="demo_repo_eval.json"
                />
              )}
            </label>

            <label className="field-label">
              <span>Top K</span>
              <input
                type="number"
                className="input mono"
                min={1}
                max={20}
                value={topK}
                onChange={(e) => {
                  const n = Number.parseInt(e.target.value, 10);
                  if (Number.isFinite(n)) setTopK(Math.max(1, Math.min(20, n)));
                }}
              />
            </label>

            <button
              type="button"
              className="btn btn-primary"
              style={{ height: 34, padding: "0 14px" }}
              disabled={running || !repoId || selectedModes.length === 0}
              onClick={handleRun}
            >
              {running ? (
                <Loader2 size={13} className="spin" />
              ) : (
                <Play size={13} />
              )}
              {running ? "Running..." : "Run benchmark"}
            </button>
          </div>

          <div className="eval-modes-row">
            <div className="checkbox-group" role="group" aria-label="Retrieval modes">
              {ALL_MODES.map((mode) => {
                const checked = selectedModes.includes(mode);
                return (
                  <label
                    key={mode}
                    className={`checkbox-pill ${checked ? "checked" : ""}`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleMode(mode)}
                    />
                    <span>{MODE_LABELS[mode]}</span>
                  </label>
                );
              })}
            </div>

            <label className="checkbox-pill">
              <input
                type="checkbox"
                checked={runAnswers}
                onChange={(e) => setRunAnswers(e.target.checked)}
              />
              <span>Include answer &amp; citation checks</span>
            </label>
          </div>

          {error && (
            <div className="callout callout-error" style={{ marginTop: 0 }}>
              <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
              <span>{error}</span>
            </div>
          )}
        </motion.div>

        {!result ? (
          <motion.div
            layout
            data-liquid-card="eval-empty"
            className="eval-card liquid-card-surface"
            initial={{ opacity: 0, scale: 0.98 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.38, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="empty-state-box">
              <BarChart3 size={28} color="#324154" />
              <div style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
                No benchmark results yet
              </div>
              <span style={{ fontSize: 12, maxWidth: 460 }}>
                Compare Exact Match, Semantic, Hybrid, and Smart + Graph retrieval
                on precision, recall, MRR, citation validity, abstention accuracy,
                and latency.
              </span>
            </div>
          </motion.div>
        ) : (
          <>
            <motion.div
              layout
              data-liquid-card="eval-table"
              className="eval-card liquid-card-surface"
              initial={{ opacity: 0, y: 10, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              transition={{ duration: 0.36, ease: [0.16, 1, 0.3, 1] }}
            >
              <div className="eval-card-header">
                <div className="eval-card-title">
                  <span>Comparison</span>
                  <span className="sha-chip">
                    <GitCommitHorizontal size={11} />
                    {result.commit_sha.slice(0, 8)}
                  </span>
                  <span className="meta-chip">{result.dataset_name}</span>
                  <span className="meta-chip">Top K: {result.top_k}</span>
                </div>
                <div className="meta-chip">
                  {result.embedding_model} · {result.llm_provider}
                </div>
              </div>

              <div className="eval-table-wrap">
                <table className="eval-table">
                  <thead>
                    <tr>
                      <th>Mode</th>
                      <th>Cases</th>
                      <th>Precision@{result.top_k}</th>
                      <th>Recall@{result.top_k}</th>
                      <th>MRR</th>
                      <th>Citation Validity</th>
                      <th>Citation Coverage</th>
                      <th>Abstention Accuracy</th>
                      <th>p50 Latency</th>
                      <th>p95 Latency</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.modes.map((m) => (
                      <tr key={m.mode}>
                        <td>
                          <span
                            style={{
                              display: "inline-flex",
                              alignItems: "center",
                              gap: 7,
                              fontWeight: 600,
                            }}
                          >
                            <span
                              className="lang-dot"
                              style={{ backgroundColor: MODE_COLORS[m.mode] }}
                            />
                            {MODE_LABELS[m.mode]}
                          </span>
                        </td>
                        <td className="mono">{m.total_cases}</td>
                        <td
                          className={`mono ${
                            m.precision_at_k === bestPrecision && bestPrecision > 0
                              ? "eval-best"
                              : ""
                          }`}
                        >
                          {fmtScore(m.precision_at_k)}
                        </td>
                        <td
                          className={`mono ${
                            m.recall_at_k === bestRecall && bestRecall > 0
                              ? "eval-best"
                              : ""
                          }`}
                        >
                          {fmtScore(m.recall_at_k)}
                        </td>
                        <td
                          className={`mono ${
                            m.mrr === bestMrr && bestMrr > 0 ? "eval-best" : ""
                          }`}
                        >
                          {fmtScore(m.mrr)}
                        </td>
                        <td className="mono">{fmtPct(m.citation_validity_rate)}</td>
                        <td className="mono">{fmtPct(m.citation_coverage)}</td>
                        <td className="mono">{fmtPct(m.abstention_accuracy)}</td>
                        <td className="mono">{fmtMs(m.p50_latency_ms)}</td>
                        <td className="mono">{fmtMs(m.p95_latency_ms)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </motion.div>

            <motion.div
              layout
              data-liquid-card="eval-bars"
              className="eval-card liquid-card-surface"
              initial={{ opacity: 0, y: 10, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1], delay: 0.04 }}
            >
              <div className="eval-card-header">
                <div className="eval-card-title">Metrics by mode</div>
              </div>
              <div className="bar-grid">
                {barMetrics.map((metric) => (
                  <div key={metric.title} className="bar-metric-card">
                    <div className="bar-metric-title">{metric.title}</div>
                    {result.modes.map((m) => {
                      const raw = metric.getter(m);
                      const hasValue =
                        typeof raw === "number" && Number.isFinite(raw);
                      const pct = hasValue
                        ? Math.max(0, Math.min(100, raw * 100))
                        : 0;
                      return (
                        <div key={m.mode} className="bar-row">
                          <span className="secondary truncate">{MODE_LABELS[m.mode]}</span>
                          <div className="bar-track">
                            <div
                              className="bar-fill"
                              style={{
                                width: `${pct}%`,
                                backgroundColor: MODE_COLORS[m.mode],
                              }}
                            />
                          </div>
                          <span style={{ textAlign: "right" }}>
                            {hasValue ? metric.format(raw) : "—"}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                ))}
              </div>
            </motion.div>

            <div data-liquid-card="eval-failures" className="eval-card liquid-card-surface">
              <div className="eval-card-header">
                <div className="eval-card-title">Failures</div>
              </div>
              {result.modes.every((m) => m.failures.length === 0) ? (
                <div className="empty-state-box" style={{ padding: "20px 16px" }}>
                  <span style={{ color: "#34d399" }}>
                    No failures in any selected mode.
                  </span>
                </div>
              ) : (
                result.modes.map((m) => {
                  const isOpen = Boolean(expandedFailures[m.mode]);
                  return (
                    <div key={m.mode}>
                      <button
                        type="button"
                        className="trace-toggle"
                        style={{
                          padding: "10px 16px",
                          borderTop: "1px solid var(--border-subtle)",
                        }}
                        onClick={() =>
                          setExpandedFailures((prev) => ({
                            ...prev,
                            [m.mode]: !prev[m.mode],
                          }))
                        }
                      >
                        <span className="trace-toggle-left">
                          {isOpen ? (
                            <ChevronDown size={13} />
                          ) : (
                            <ChevronRight size={13} />
                          )}
                          <span
                            className="lang-dot"
                            style={{ backgroundColor: MODE_COLORS[m.mode] }}
                          />
                          <span>{MODE_LABELS[m.mode]}</span>
                        </span>
                        <span
                          className={`status-pill ${
                            m.failures.length > 0
                              ? "status-warning"
                              : "status-completed"
                          }`}
                        >
                          {m.failures.length}{" "}
                          {m.failures.length === 1 ? "failure" : "failures"}
                        </span>
                      </button>

                      {isOpen &&
                        m.failures.map((f, idx) => {
                          const caseId = f.case_id ?? f.id ?? `case-${idx + 1}`;
                          const expected =
                            f.expected_files ?? f.expected ?? undefined;
                          const actual =
                            f.retrieved_files ?? f.actual ?? undefined;
                          return (
                            <div
                              key={`${m.mode}-${caseId}-${idx}`}
                              className="failure-row"
                              style={{ paddingLeft: 32 }}
                            >
                              <div
                                style={{
                                  display: "flex",
                                  alignItems: "center",
                                  gap: 8,
                                }}
                              >
                                <span className="meta-chip">{String(caseId)}</span>
                                {f.category && (
                                  <span className="meta-chip">
                                    {String(f.category)}
                                  </span>
                                )}
                                <span className="secondary">
                                  {f.question
                                    ? String(f.question)
                                    : f.reason
                                      ? String(f.reason)
                                      : "Mismatch"}
                                </span>
                              </div>
                              {f.reason && f.question && (
                                <div className="muted">{String(f.reason)}</div>
                              )}
                              {(expected || actual) && (
                                <div
                                  className="mono muted"
                                  style={{ fontSize: 11 }}
                                >
                                  {expected && (
                                    <div>expected: {expected.join(", ") || "—"}</div>
                                  )}
                                  {actual && (
                                    <div>retrieved: {actual.join(", ") || "—"}</div>
                                  )}
                                </div>
                              )}
                            </div>
                          );
                        })}
                    </div>
                  );
                })
              )}
            </div>

            {result.notes && (
              <div className="muted" style={{ fontSize: 11.5, padding: "0 4px" }}>
                Notes: {result.notes}
              </div>
            )}
          </>
        )}
        </div>
      </div>
    </div>
  );
}
