import { useState, type FormEvent } from "react";
import {
  ChevronDown,
  ChevronRight,
  FolderGit2,
  FolderOpen,
  GitBranch,
  GitCommitHorizontal,
  Plus,
  RefreshCw,
  X,
} from "lucide-react";
import type {
  RepoDisplayStatus,
  RepoStructureOut,
  RepositoryCreate,
  RepositoryOut,
  SourceType,
  TreeNode,
} from "../types/api";
import { FileTree } from "./FileTree";

interface RepoSidebarProps {
  repositories: RepositoryOut[];
  selectedRepoId: string | null;
  indexingRepoIds: Set<string>;
  structure: RepoStructureOut | null;
  structureLoading: boolean;
  selectedFilePath?: string | null;
  onSelectRepo: (repoId: string) => void;
  onConnectRepo: (payload: RepositoryCreate) => Promise<void>;
  onIndexRepo: (repoId: string, forceFull?: boolean) => Promise<void>;
  onSelectFile: (node: TreeNode) => void;
}

function getRepoStatus(
  repo: RepositoryOut,
  isIndexing: boolean,
): RepoDisplayStatus {
  if (isIndexing) return "running";
  return repo.latest_snapshot?.status ?? "not_indexed";
}

function formatStatusLabel(status: RepoDisplayStatus): string {
  return status.replace(/_/g, " ");
}

function shortSha(sha?: string | null): string {
  if (!sha) return "unindexed";
  return sha.slice(0, 8);
}

export function RepoSidebar({
  repositories,
  selectedRepoId,
  indexingRepoIds,
  structure,
  structureLoading,
  selectedFilePath,
  onSelectRepo,
  onConnectRepo,
  onIndexRepo,
  onSelectFile,
}: RepoSidebarProps) {
  const [treeOpen, setTreeOpen] = useState(true);
  const [modalOpen, setModalOpen] = useState(false);
  const [sourceType, setSourceType] = useState<SourceType>("local");
  const [pathOrUrl, setPathOrUrl] = useState("");
  const [name, setName] = useState("");
  const [defaultBranch, setDefaultBranch] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const resetForm = () => {
    setPathOrUrl("");
    setName("");
    setDefaultBranch("");
    setFormError(null);
  };

  const handleOpenModal = () => {
    resetForm();
    setModalOpen(true);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = pathOrUrl.trim();
    if (!trimmed) {
      setFormError(
        sourceType === "local"
          ? "Please enter an absolute or workspace-relative local directory path."
          : "Please enter a GitHub repository URL.",
      );
      return;
    }

    setSubmitting(true);
    setFormError(null);
    try {
      await onConnectRepo({
        source_type: sourceType,
        path_or_url: trimmed,
        name: name.trim() || undefined,
        default_branch: defaultBranch.trim() || undefined,
        access_scope:
          sourceType === "local" ? "private_local" : "public_github",
      });
      setModalOpen(false);
      resetForm();
    } catch (error) {
      setFormError(
        error instanceof Error ? error.message : "Failed to connect repository.",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <aside className="sidebar">
      <div className="sidebar-section-header">
        <span>Repositories</span>
        <button
          type="button"
          className="btn btn-primary btn-sm"
          onClick={handleOpenModal}
        >
          <Plus size={12} />
          Connect
        </button>
      </div>

      <div className="repo-list">
        {repositories.length === 0 ? (
          <div className="empty-state-box" style={{ padding: "18px 10px" }}>
            <FolderGit2 size={20} />
            <span style={{ fontSize: 12 }}>No repositories connected.</span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={handleOpenModal}
            >
              <Plus size={12} />
              Connect Repository
            </button>
          </div>
        ) : (
          repositories.map((repo) => {
            const isSelected = repo.id === selectedRepoId;
            const isIndexing = indexingRepoIds.has(repo.id);
            const status = getRepoStatus(repo, isIndexing);
            const snap = repo.latest_snapshot;

            return (
              <div
                key={repo.id}
                role="button"
                tabIndex={0}
                className={`repo-card ${isSelected ? "selected" : ""}`}
                onClick={() => onSelectRepo(repo.id)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelectRepo(repo.id);
                  }
                }}
              >
                <div className="repo-card-top">
                  <div className="repo-card-title">
                    {repo.source_type === "github" ? (
                      <GitBranch size={13} color="#38bdf8" style={{ flexShrink: 0 }} />
                    ) : (
                      <FolderOpen size={13} color="#10b981" style={{ flexShrink: 0 }} />
                    )}
                    <span title={repo.name}>{repo.name}</span>
                  </div>
                  <span className={`status-pill status-${status}`}>
                    {isIndexing && <RefreshCw size={10} className="spin" />}
                    {formatStatusLabel(status)}
                  </span>
                </div>

                <div className="repo-card-path" title={repo.path_or_url}>
                  {repo.path_or_url}
                </div>

                <div className="repo-counts">
                  <div className="repo-count-item">
                    <span className="repo-count-val">{snap?.file_count ?? 0}</span>
                    <span className="repo-count-label">Files</span>
                  </div>
                  <div className="repo-count-item">
                    <span className="repo-count-val">{snap?.symbol_count ?? 0}</span>
                    <span className="repo-count-label">Syms</span>
                  </div>
                  <div className="repo-count-item">
                    <span className="repo-count-val">{snap?.chunk_count ?? 0}</span>
                    <span className="repo-count-label">Chunks</span>
                  </div>
                  <div className="repo-count-item">
                    <span className="repo-count-val">
                      {snap?.relationship_count ?? 0}
                    </span>
                    <span className="repo-count-label">Edges</span>
                  </div>
                </div>

                <div className="repo-card-actions">
                  <span className="sha-chip" title={snap?.commit_sha ?? "Not indexed"}>
                    <GitCommitHorizontal size={11} />
                    {shortSha(snap?.commit_sha)}
                  </span>

                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={isIndexing}
                    onClick={(e) => {
                      e.stopPropagation();
                      void onIndexRepo(repo.id, true);
                    }}
                    title="Re-index repository snapshot"
                  >
                    <RefreshCw size={11} className={isIndexing ? "spin" : ""} />
                    {isIndexing ? "Indexing" : snap ? "Re-Index" : "Index"}
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>

      <div className="tree-section">
        <button
          type="button"
          className="tree-toggle"
          onClick={() => setTreeOpen((prev) => !prev)}
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            {treeOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
            File Tree
          </span>
          {structure && (
            <span className="mono" style={{ fontSize: 10.5, textTransform: "none" }}>
              {structure.total_files} files
            </span>
          )}
        </button>

        {treeOpen && (
          <div className="tree-scroll">
            {structureLoading ? (
              <div className="empty-state-box" style={{ padding: "20px 10px" }}>
                <RefreshCw size={15} className="spin" />
                <span style={{ fontSize: 11.5 }}>Loading snapshot tree...</span>
              </div>
            ) : (
              <FileTree
                nodes={structure?.tree ?? []}
                selectedPath={selectedFilePath}
                onSelectFile={onSelectFile}
              />
            )}
          </div>
        )}
      </div>

      {modalOpen && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="connect-repo-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !submitting) {
              setModalOpen(false);
            }
          }}
        >
          <div className="modal-card">
            <div className="modal-header">
              <div className="modal-title" id="connect-repo-title">
                Connect Repository
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-icon btn-sm"
                aria-label="Close modal"
                onClick={() => setModalOpen(false)}
                disabled={submitting}
              >
                <X size={15} />
              </button>
            </div>

            <form onSubmit={handleSubmit}>
              <div className="modal-body">
                <div className="segmented-tabs" role="tablist">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={sourceType === "local"}
                    className={`segmented-tab ${sourceType === "local" ? "active" : ""}`}
                    onClick={() => {
                      setSourceType("local");
                      setFormError(null);
                    }}
                  >
                    <FolderOpen size={13} />
                    Local Path
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={sourceType === "github"}
                    className={`segmented-tab ${sourceType === "github" ? "active" : ""}`}
                    onClick={() => {
                      setSourceType("github");
                      setFormError(null);
                    }}
                  >
                    <GitBranch size={13} />
                    GitHub URL
                  </button>
                </div>

                <label className="field-label">
                  <span>
                    {sourceType === "local" ? "Local Directory Path" : "GitHub Repository URL"}
                  </span>
                  <input
                    className="input mono"
                    type="text"
                    value={pathOrUrl}
                    onChange={(e) => setPathOrUrl(e.target.value)}
                    placeholder={
                      sourceType === "local"
                        ? "e.g. ../sample_data/demo_repo"
                        : "e.g. https://github.com/org/repo"
                    }
                    autoFocus
                  />
                </label>

                <label className="field-label">
                  <span>Display Name (optional)</span>
                  <input
                    className="input"
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Defaults to folder or repository name"
                  />
                </label>

                {sourceType === "github" && (
                  <label className="field-label">
                    <span>Default Branch (optional)</span>
                    <input
                      className="input mono"
                      type="text"
                      value={defaultBranch}
                      onChange={(e) => setDefaultBranch(e.target.value)}
                      placeholder="main"
                    />
                  </label>
                )}

                {formError && (
                  <div className="callout callout-error" style={{ margin: 0 }}>
                    <span>{formError}</span>
                  </div>
                )}

                <p className="muted" style={{ margin: 0, fontSize: 11.5 }}>
                  Repositories are indexed strictly read-only. Secrets, lockfiles, and
                  virtual environments are excluded automatically.
                </p>
              </div>

              <div className="modal-footer">
                <button
                  type="button"
                  className="btn"
                  onClick={() => setModalOpen(false)}
                  disabled={submitting}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={submitting}
                >
                  {submitting && <RefreshCw size={12} className="spin" />}
                  {submitting ? "Connecting..." : "Connect & Index"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </aside>
  );
}
