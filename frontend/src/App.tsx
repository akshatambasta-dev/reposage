import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  GitCommitHorizontal,
  MessageSquareCode,
  Terminal,
  X,
} from "lucide-react";
import { api, streamChat } from "./services/api";
import type {
  Citation,
  CodeTarget,
  FileContentOut,
  HealthOut,
  RepoStructureOut,
  RepositoryCreate,
  RepositoryOut,
  RetrievalMode,
  TreeNode,
} from "./types/api";
import { RepoSidebar } from "./components/RepoSidebar";
import { ChatPanel, type ConversationTurn } from "./components/ChatPanel";
import { CodeViewer } from "./components/CodeViewer";
import { EvaluationPanel } from "./components/EvaluationPanel";

type AppMode = "investigate" | "evaluate";

function createTurnId(): string {
  return `turn-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export default function App() {
  const [mode, setMode] = useState<AppMode>("investigate");
  const [health, setHealth] = useState<HealthOut | null>(null);
  const [healthOffline, setHealthOffline] = useState(false);

  const [repositories, setRepositories] = useState<RepositoryOut[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  const [indexingRepoIds, setIndexingRepoIds] = useState<Set<string>>(
    () => new Set(),
  );

  const [structure, setStructure] = useState<RepoStructureOut | null>(null);
  const [structureLoading, setStructureLoading] = useState(false);

  const [codeTarget, setCodeTarget] = useState<CodeTarget | null>(null);
  const [openFile, setOpenFile] = useState<FileContentOut | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  const [retrievalMode, setRetrievalMode] =
    useState<RetrievalMode>("hybrid_graph");
  const [topK, setTopK] = useState<number>(6);
  const [turnsByRepo, setTurnsByRepo] = useState<
    Record<string, ConversationTurn[]>
  >({});
  const [isStreaming, setIsStreaming] = useState(false);
  const streamAbortRef = useRef<AbortController | null>(null);

  const [bannerError, setBannerError] = useState<string | null>(null);

  const selectedRepo =
    repositories.find((r) => r.id === selectedRepoId) ?? null;
  const activeTurns = selectedRepoId ? turnsByRepo[selectedRepoId] ?? [] : [];
  const hasSnapshot = Boolean(selectedRepo?.latest_snapshot);

  const fetchHealth = useCallback(async () => {
    try {
      const data = await api.getHealth();
      setHealth(data);
      setHealthOffline(false);
    } catch {
      setHealth(null);
      setHealthOffline(true);
    }
  }, []);

  const fetchRepositories = useCallback(async () => {
    try {
      const list = await api.listRepositories();
      setRepositories(list);
      setSelectedRepoId((current) => {
        if (current && list.some((r) => r.id === current)) return current;
        return list.length > 0 ? list[0].id : null;
      });
    } catch (err) {
      setBannerError(
        err instanceof Error
          ? err.message
          : "Unable to load repositories from backend.",
      );
    }
  }, []);

  const fetchStructure = useCallback(async (repoId: string) => {
    setStructureLoading(true);
    try {
      const data = await api.getRepositoryStructure(repoId);
      setStructure(data);
    } catch {
      setStructure(null);
    } finally {
      setStructureLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchHealth();
    void fetchRepositories();
    const interval = window.setInterval(() => {
      void fetchHealth();
    }, 30000);
    return () => window.clearInterval(interval);
  }, [fetchHealth, fetchRepositories]);

  useEffect(() => {
    if (!selectedRepoId) {
      setStructure(null);
      return;
    }
    const repo = repositories.find((r) => r.id === selectedRepoId);
    if (repo?.latest_snapshot) {
      void fetchStructure(selectedRepoId);
    } else {
      setStructure(null);
    }
  }, [
    selectedRepoId,
    repositories.find((r) => r.id === selectedRepoId)?.latest_snapshot?.id,
    fetchStructure,
  ]);

  // Abort active stream if user switches repositories or unmounts
  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort();
    };
  }, [selectedRepoId]);

  const handleSelectRepo = (repoId: string) => {
    if (repoId === selectedRepoId) return;
    streamAbortRef.current?.abort();
    setIsStreaming(false);
    setSelectedRepoId(repoId);
    setCodeTarget(null);
    setOpenFile(null);
    setFileError(null);
    setBannerError(null);
  };

  const handleIndexRepo = useCallback(
    async (repoId: string, forceFull = false) => {
      setIndexingRepoIds((prev) => {
        const next = new Set(prev);
        next.add(repoId);
        return next;
      });
      setBannerError(null);
      try {
        await api.indexRepository(repoId, { force_full: forceFull });
        await fetchRepositories();
        if (repoId === selectedRepoId) {
          await fetchStructure(repoId);
        }
      } catch (err) {
        setBannerError(
          err instanceof Error
            ? `Indexing failed: ${err.message}`
            : "Repository indexing failed.",
        );
      } finally {
        setIndexingRepoIds((prev) => {
          const next = new Set(prev);
          next.delete(repoId);
          return next;
        });
      }
    },
    [fetchRepositories, fetchStructure, selectedRepoId],
  );

  const handleConnectRepo = async (payload: RepositoryCreate) => {
    const created = await api.createRepository(payload);
    setRepositories((prev) => [created, ...prev.filter((r) => r.id !== created.id)]);
    setSelectedRepoId(created.id);
    setCodeTarget(null);
    setOpenFile(null);
    setFileError(null);
    // Kick off initial index right after connecting
    void handleIndexRepo(created.id, false);
  };

  const handleSelectFile = async (node: TreeNode) => {
    if (!selectedRepoId || node.node_type !== "file") return;
    setCodeTarget({
      filePath: node.path,
      fileId: node.file_id,
    });
    setFileLoading(true);
    setFileError(null);
    try {
      const content = node.file_id
        ? await api.getFileById(node.file_id)
        : await api.getFileByPath(selectedRepoId, node.path);
      setOpenFile(content);
    } catch (err) {
      setOpenFile(null);
      setFileError(
        err instanceof Error ? err.message : `Failed to load ${node.path}.`,
      );
    } finally {
      setFileLoading(false);
    }
  };

  const handleOpenCitation = async (citation: Citation) => {
    const targetRepoId = citation.repository_id || selectedRepoId;
    if (!targetRepoId) return;

    setCodeTarget({
      filePath: citation.file_path,
      startLine: citation.start_line,
      endLine: citation.end_line,
      symbol: citation.symbol,
      verified: citation.verified,
      commitSha: citation.commit_sha,
    });

    // Reuse already-loaded file content if it matches snapshot & path
    if (
      openFile &&
      openFile.path === citation.file_path &&
      openFile.repository_id === targetRepoId &&
      (!citation.commit_sha || openFile.commit_sha === citation.commit_sha)
    ) {
      setFileError(null);
      return;
    }

    setFileLoading(true);
    setFileError(null);
    try {
      const content = await api.getFileByPath(targetRepoId, citation.file_path);
      setOpenFile(content);
    } catch (err) {
      setOpenFile(null);
      setFileError(
        err instanceof Error
          ? err.message
          : `Failed to load cited file ${citation.file_path}.`,
      );
    } finally {
      setFileLoading(false);
    }
  };

  const handleAsk = async (question: string) => {
    if (!selectedRepoId || !selectedRepo?.latest_snapshot) return;

    const repoId = selectedRepoId;
    const turnId = createTurnId();
    const initialTurn: ConversationTurn = {
      id: turnId,
      question,
      retrievalMode,
      topK,
      isStreaming: true,
      steps: [],
    };

    setTurnsByRepo((prev) => ({
      ...prev,
      [repoId]: [...(prev[repoId] ?? []), initialTurn],
    }));

    const controller = new AbortController();
    streamAbortRef.current?.abort();
    streamAbortRef.current = controller;
    setIsStreaming(true);

    const updateTurn = (
      updater: (turn: ConversationTurn) => ConversationTurn,
    ) => {
      setTurnsByRepo((prev) => ({
        ...prev,
        [repoId]: (prev[repoId] ?? []).map((t) =>
          t.id === turnId ? updater(t) : t,
        ),
      }));
    };

    await streamChat(
      {
        repository_id: repoId,
        question,
        commit_sha: selectedRepo.latest_snapshot.commit_sha,
        retrieval_mode: retrievalMode,
        top_k: topK,
      },
      {
        onStep: (step) => {
          updateTurn((t) => ({
            ...t,
            steps: [...t.steps, step],
          }));
        },
        onResult: (result) => {
          updateTurn((t) => ({
            ...t,
            isStreaming: false,
            response: result,
          }));
        },
        onError: (message) => {
          updateTurn((t) => ({
            ...t,
            isStreaming: false,
            error: message,
          }));
        },
      },
      controller.signal,
    );

    if (controller.signal.aborted) {
      updateTurn((t) =>
        t.isStreaming
          ? {
              ...t,
              isStreaming: false,
              error: t.error ?? "Investigation stopped by user.",
            }
          : t,
      );
    }

    if (streamAbortRef.current === controller) {
      streamAbortRef.current = null;
      setIsStreaming(false);
    }
  };

  const handleStopStream = () => {
    streamAbortRef.current?.abort();
    streamAbortRef.current = null;
    setIsStreaming(false);
  };

  const handleClearChat = () => {
    if (!selectedRepoId || isStreaming) return;
    setTurnsByRepo((prev) => ({ ...prev, [selectedRepoId]: [] }));
  };

  const healthState = healthOffline
    ? "offline"
    : health?.status === "ok"
      ? "ok"
      : "degraded";

  const healthTooltip = health
    ? `${health.app_name} v${health.version} · DB: ${health.database} · Vector: ${health.vector_store} · LLM: ${health.llm_provider}/${health.llm_model} · Embed: ${health.embedding_provider}`
    : healthOffline
      ? "Backend API unreachable at /api/health"
      : "Checking backend health...";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-left">
          <div className="brand">
            <span className="brand-mark">
              <Terminal size={14} />
            </span>
            <span>RepoSage</span>
          </div>
          <span className="brand-sub">Codebase Intelligence Workbench</span>
        </div>

        <div className="topbar-center">
          <nav className="mode-tabs" aria-label="Workspace mode">
            <button
              type="button"
              className={`mode-tab ${mode === "investigate" ? "active" : ""}`}
              onClick={() => setMode("investigate")}
            >
              <MessageSquareCode size={13} />
              Investigate
            </button>
            <button
              type="button"
              className={`mode-tab ${mode === "evaluate" ? "active" : ""}`}
              onClick={() => setMode("evaluate")}
            >
              <BarChart3 size={13} />
              Evaluate
            </button>
          </nav>
        </div>

        <div className="topbar-right">
          {selectedRepo && (
            <div className="active-context-pill" title={selectedRepo.path_or_url}>
              <span className="repo-name">{selectedRepo.name}</span>
              <span className="sha-chip">
                <GitCommitHorizontal size={11} />
                {selectedRepo.latest_snapshot
                  ? selectedRepo.latest_snapshot.commit_sha.slice(0, 8)
                  : "no snapshot"}
              </span>
            </div>
          )}

          <div className="health-indicator" title={healthTooltip}>
            <span className={`health-dot ${healthState}`} />
            <span>
              {healthOffline
                ? "offline"
                : health
                  ? `${health.llm_provider}`
                  : "connecting"}
            </span>
          </div>
        </div>
      </header>

      {bannerError && (
        <div
          className="callout callout-error"
          style={{
            margin: 0,
            borderRadius: 0,
            borderLeft: "none",
            borderRight: "none",
            borderTop: "none",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <AlertTriangle size={14} />
            {bannerError}
          </span>
          <button
            type="button"
            className="btn btn-ghost btn-icon btn-sm"
            aria-label="Dismiss error"
            onClick={() => setBannerError(null)}
          >
            <X size={13} />
          </button>
        </div>
      )}

      {mode === "investigate" ? (
        <main className="workbench">
          <div className="pane pane-surface">
            <RepoSidebar
              repositories={repositories}
              selectedRepoId={selectedRepoId}
              indexingRepoIds={indexingRepoIds}
              structure={structure}
              structureLoading={structureLoading}
              selectedFilePath={openFile?.path ?? codeTarget?.filePath ?? null}
              onSelectRepo={handleSelectRepo}
              onConnectRepo={handleConnectRepo}
              onIndexRepo={handleIndexRepo}
              onSelectFile={handleSelectFile}
            />
          </div>

          <div className="pane">
            <ChatPanel
              repositoryName={selectedRepo?.name ?? null}
              hasSnapshot={hasSnapshot}
              retrievalMode={retrievalMode}
              topK={topK}
              turns={activeTurns}
              isStreaming={isStreaming}
              onRetrievalModeChange={setRetrievalMode}
              onTopKChange={setTopK}
              onAsk={(q) => void handleAsk(q)}
              onStop={handleStopStream}
              onClear={handleClearChat}
              onOpenCitation={(c) => void handleOpenCitation(c)}
            />
          </div>

          <div className="pane">
            <CodeViewer
              target={codeTarget}
              file={openFile}
              loading={fileLoading}
              error={fileError}
            />
          </div>
        </main>
      ) : (
        <main className="eval-workspace">
          <EvaluationPanel
            repositories={repositories}
            selectedRepoId={selectedRepoId}
          />
        </main>
      )}
    </div>
  );
}
