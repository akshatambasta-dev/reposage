import { useState } from "react";
import { ChevronDown, ChevronRight, Folder, FolderOpen } from "lucide-react";
import type { TreeNode } from "../types/api";

interface FileTreeProps {
  nodes: TreeNode[];
  selectedPath?: string | null;
  onSelectFile: (node: TreeNode) => void;
}

const LANGUAGE_COLORS: Record<string, string> = {
  python: "#38bdf8",
  typescript: "#60a5fa",
  tsx: "#60a5fa",
  javascript: "#fbbf24",
  jsx: "#fbbf24",
  json: "#a3e635",
  yaml: "#f472b6",
  yml: "#f472b6",
  toml: "#c084fc",
  markdown: "#94a3b8",
  md: "#94a3b8",
  sql: "#2dd4bf",
  html: "#fb923c",
  css: "#818cf8",
  text: "#64748b",
};

function getLanguageColor(language?: string | null, filename?: string): string {
  if (language) {
    const key = language.toLowerCase();
    if (LANGUAGE_COLORS[key]) return LANGUAGE_COLORS[key];
  }
  if (filename) {
    const ext = filename.split(".").pop()?.toLowerCase() ?? "";
    const extMap: Record<string, string> = {
      py: "python",
      ts: "typescript",
      tsx: "tsx",
      js: "javascript",
      jsx: "jsx",
      json: "json",
      yaml: "yaml",
      yml: "yml",
      toml: "toml",
      md: "markdown",
      sql: "sql",
      html: "html",
      css: "css",
    };
    const mapped = extMap[ext];
    if (mapped && LANGUAGE_COLORS[mapped]) return LANGUAGE_COLORS[mapped];
  }
  return "#6e7f93";
}

function countFiles(node: TreeNode): number {
  if (node.node_type === "file") return 1;
  return node.children.reduce((sum, child) => sum + countFiles(child), 0);
}

interface TreeBranchProps {
  node: TreeNode;
  depth: number;
  selectedPath?: string | null;
  onSelectFile: (node: TreeNode) => void;
}

function TreeBranch({ node, depth, selectedPath, onSelectFile }: TreeBranchProps) {
  const [expanded, setExpanded] = useState<boolean>(depth < 1);
  const indent = 8 + depth * 12;

  if (node.node_type === "dir") {
    const fileCount = countFiles(node);
    return (
      <div>
        <button
          type="button"
          className="tree-row"
          style={{ paddingLeft: indent }}
          onClick={() => setExpanded((prev) => !prev)}
          title={node.path}
        >
          {expanded ? (
            <ChevronDown size={12} className="muted" style={{ flexShrink: 0 }} />
          ) : (
            <ChevronRight size={12} className="muted" style={{ flexShrink: 0 }} />
          )}
          {expanded ? (
            <FolderOpen size={13} color="#38bdf8" style={{ flexShrink: 0 }} />
          ) : (
            <Folder size={13} color="#6e7f93" style={{ flexShrink: 0 }} />
          )}
          <span className="tree-row-name">{node.name}</span>
          <span className="tree-row-meta">{fileCount}</span>
        </button>
        {expanded &&
          node.children.map((child) => (
            <TreeBranch
              key={child.path}
              node={child}
              depth={depth + 1}
              selectedPath={selectedPath}
              onSelectFile={onSelectFile}
            />
          ))}
      </div>
    );
  }

  const isSelected = selectedPath === node.path;
  const dotColor = getLanguageColor(node.language, node.name);

  return (
    <button
      type="button"
      className={`tree-row ${isSelected ? "selected" : ""}`}
      style={{ paddingLeft: indent + 14 }}
      onClick={() => onSelectFile(node)}
      title={node.path}
    >
      <span
        className="lang-dot"
        style={{ backgroundColor: dotColor }}
        aria-hidden="true"
      />
      <span className="tree-row-name">{node.name}</span>
    </button>
  );
}

export function FileTree({ nodes, selectedPath, onSelectFile }: FileTreeProps) {
  if (nodes.length === 0) {
    return (
      <div className="empty-state-box" style={{ padding: "20px 12px" }}>
        <span style={{ fontSize: 11.5 }}>
          No indexed files yet. Index a repository to inspect its tree.
        </span>
      </div>
    );
  }

  return (
    <div role="tree" aria-label="Repository file tree">
      {nodes.map((node) => (
        <TreeBranch
          key={node.path}
          node={node}
          depth={0}
          selectedPath={selectedPath}
          onSelectFile={onSelectFile}
        />
      ))}
    </div>
  );
}
