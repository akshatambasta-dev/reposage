import { useEffect, useMemo, useRef } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FileCode2,
  GitCommitHorizontal,
  Loader2,
  ShieldAlert,
} from "lucide-react";
import type { CodeTarget, FileContentOut } from "../types/api";

interface CodeViewerProps {
  target: CodeTarget | null;
  file: FileContentOut | null;
  loading: boolean;
  error: string | null;
}

interface NormalizedLine {
  lineNumber: number;
  text: string;
}

function normalizeLines(file: FileContentOut): NormalizedLine[] {
  if (Array.isArray(file.numbered_lines) && file.numbered_lines.length > 0) {
    return file.numbered_lines.map((entry, idx) => {
      const lineNumber =
        typeof entry.line === "number"
          ? entry.line
          : typeof entry.line_number === "number"
            ? entry.line_number
            : idx + 1;
      const text =
        typeof entry.text === "string"
          ? entry.text
          : typeof entry.content === "string"
            ? entry.content
            : "";
      return { lineNumber, text };
    });
  }

  return file.content.split(/\r?\n/).map((text, idx) => ({
    lineNumber: idx + 1,
    text,
  }));
}

export function CodeViewer({ target, file, loading, error }: CodeViewerProps) {
  const firstHighlightedRef = useRef<HTMLTableRowElement | null>(null);

  const lines = useMemo(() => (file ? normalizeLines(file) : []), [file]);

  const highlightStart =
    target && file && target.filePath === file.path ? target.startLine : undefined;
  const highlightEnd =
    target && file && target.filePath === file.path
      ? target.endLine ?? target.startLine
      : undefined;

  useEffect(() => {
    if (!highlightStart || !firstHighlightedRef.current) return;
    firstHighlightedRef.current.scrollIntoView({
      behavior: "smooth",
      block: "center",
    });
  }, [file?.file_id, file?.path, highlightStart, highlightEnd]);

  const hasHighlight =
    typeof highlightStart === "number" &&
    typeof highlightEnd === "number" &&
    highlightStart > 0;

  return (
    <section className="code-viewer" aria-label="Evidence code viewer">
      <div className="code-header">
        <div className="code-header-path" title={file?.path ?? target?.filePath ?? ""}>
          <FileCode2 size={14} color="#38bdf8" style={{ flexShrink: 0 }} />
          <span className="truncate">
            {file?.path ?? target?.filePath ?? "Evidence Viewer"}
          </span>
        </div>

        {file && (
          <div className="code-header-meta">
            {hasHighlight && (
              <span
                className={`status-pill ${
                  target?.verified === false ? "status-warning" : "status-verified"
                }`}
                title={
                  target?.verified === false
                    ? "Unverified citation range"
                    : "Cited source range"
                }
              >
                {target?.verified === false ? (
                  <ShieldAlert size={10} />
                ) : (
                  <CheckCircle2 size={10} />
                )}
                L{highlightStart}
                {highlightEnd !== highlightStart ? `–${highlightEnd}` : ""}
              </span>
            )}
            <span className="sha-chip" title={`Snapshot ${file.commit_sha}`}>
              <GitCommitHorizontal size={11} />
              {file.commit_sha.slice(0, 8)}
            </span>
            <span className="meta-chip">{file.language || "text"}</span>
            <span className="meta-chip">{file.line_count} ln</span>
          </div>
        )}
      </div>

      {loading ? (
        <div className="code-empty">
          <Loader2 size={20} className="spin" color="#38bdf8" />
          <span>Loading snapshot file...</span>
        </div>
      ) : error ? (
        <div className="code-empty" style={{ color: "#fca5a5" }}>
          <AlertCircle size={20} color="#ef4444" />
          <span>{error}</span>
        </div>
      ) : !file ? (
        <div className="code-empty">
          <FileCode2 size={28} color="#324154" />
          <div style={{ color: "var(--text-secondary)", fontWeight: 500 }}>
            No source file open
          </div>
          <span style={{ fontSize: 12 }}>
            Select a file from the tree or click any citation chip in an answer to
            jump directly to the exact snapshot lines.
          </span>
        </div>
      ) : (
        <div className="code-scroll">
          <table className="code-table">
            <tbody>
              {lines.map((row) => {
                const isHighlighted =
                  hasHighlight &&
                  row.lineNumber >= (highlightStart as number) &&
                  row.lineNumber <= (highlightEnd as number);
                const isFirstHighlighted =
                  isHighlighted && row.lineNumber === highlightStart;
                const isVerified = target?.verified !== false;

                return (
                  <tr
                    key={row.lineNumber}
                    ref={isFirstHighlighted ? firstHighlightedRef : undefined}
                    className={`code-line ${
                      isHighlighted
                        ? `highlighted ${isVerified ? "verified" : ""}`
                        : ""
                    }`}
                  >
                    <td className="code-gutter">{row.lineNumber}</td>
                    <td className="code-text">{row.text || " "}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
