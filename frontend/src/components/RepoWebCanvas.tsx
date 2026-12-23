import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
} from "react";
import {
  FolderGit2,
  Maximize2,
  Minus,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import type {
  GraphEdgeOut,
  GraphEdgeType,
  GraphNodeOut,
  RepoGraphOut,
  RepositoryOut,
} from "../types/api";

interface RepoWebCanvasProps {
  graph: RepoGraphOut | null;
  loading: boolean;
  error: string | null;
  repository: RepositoryOut | null;
  isIndexing: boolean;
  selectedNodeId: string | null;
  drawerOpen: boolean;
  citedFilePaths: Set<string>;
  onSelectNode: (node: GraphNodeOut | null) => void;
  onOpenConnect: () => void;
  onIndexRepo: (repoId: string) => void;
}

type EdgeFilter = "all" | "IMPORTS" | "CALLS" | "TESTS" | "ROUTE_HANDLES";

interface Point {
  x: number;
  y: number;
}

const MAX_RENDERED_NODES = 120;

const EDGE_COLOR: Record<GraphEdgeType, string> = {
  CONTAINS: "rgba(182, 204, 228, 0.16)",
  IMPORTS: "#7dd3fc",
  CALLS: "#34d399",
  TESTS: "#fbbf24",
  ROUTE_HANDLES: "#e6edf5",
  REFERENCES: "rgba(148, 173, 200, 0.55)",
};

const LANG_COLOR: Record<string, string> = {
  python: "#7dd3fc",
  typescript: "#38bdf8",
  tsx: "#67e8f9",
  javascript: "#fbbf24",
  markdown: "#b6c5d8",
  json: "#34d399",
  yaml: "#94a3b8",
  toml: "#94a3b8",
  sql: "#7dd3fc",
  html: "#fca5a5",
  css: "#67e8f9",
  route: "#f0f7ff",
};

function getNodeRadius(node: GraphNodeOut): number {
  if (node.kind === "repo") return 34;
  if (node.kind === "dir") return 20;
  if (node.kind === "route") return 14;
  const weight = Math.min(8, Math.sqrt(Math.max(1, node.symbol_count)) * 1.6);
  return (node.is_entry_point ? 15 : 11) + weight;
}

function computeWebLayout(graph: RepoGraphOut): {
  nodes: GraphNodeOut[];
  edges: GraphEdgeOut[];
  positions: Record<string, Point>;
  rings: number[];
  truncated: boolean;
} {
  // Prioritize repo hub, dirs, entry points, routes, and highest-degree files
  const truncated = graph.nodes.length > MAX_RENDERED_NODES;
  const sortedNodes = [...graph.nodes].sort((a, b) => {
    const rank = (n: GraphNodeOut) =>
      n.kind === "repo" ? 0 : n.kind === "dir" ? 1 : n.is_entry_point ? 2 : n.kind === "route" ? 3 : 4;
    const dr = rank(a) - rank(b);
    if (dr !== 0) return dr;
    return b.in_degree + b.out_degree - (a.in_degree + a.out_degree);
  });
  const keptNodes = truncated ? sortedNodes.slice(0, MAX_RENDERED_NODES) : sortedNodes;
  const keptIds = new Set(keptNodes.map((n) => n.id));
  const keptEdges = graph.edges.filter((e) => keptIds.has(e.source) && keptIds.has(e.target));

  const positions: Record<string, Point> = {};
  const repoNode = keptNodes.find((n) => n.kind === "repo");
  if (repoNode) {
    positions[repoNode.id] = { x: 0, y: 0 };
  }

  // Group dirs by depth; top-level dirs sit on ring 1
  const dirNodes = keptNodes.filter((n) => n.kind === "dir");
  const topDirs = dirNodes.filter(
    (d) => !d.path.includes("/") || !keptIds.has(`dir:${d.path.split("/").slice(0, -1).join("/")}`),
  );
  const fileNodes = keptNodes.filter((n) => n.kind === "file");
  const routeNodes = keptNodes.filter((n) => n.kind === "route");

  // Assign every file to its top-level module bucket (or "__root__" if root file)
  const bucketKeyForFile = (file: GraphNodeOut): string => {
    const parts = file.path.split("/");
    if (parts.length <= 1) return "__root__";
    return `dir:${parts[0]}`;
  };

  const buckets: { key: string; dirNode?: GraphNodeOut; files: GraphNodeOut[] }[] = [];
  for (const dir of topDirs) {
    buckets.push({ key: dir.id, dirNode: dir, files: [] });
  }
  const rootFiles: GraphNodeOut[] = [];
  const bucketMap = new Map(buckets.map((b) => [b.key, b]));

  for (const file of fileNodes) {
    const bk = bucketKeyForFile(file);
    const found = bucketMap.get(bk);
    if (found) {
      found.files.push(file);
    } else {
      rootFiles.push(file);
    }
  }
  if (rootFiles.length > 0) {
    buckets.push({ key: "__root__", files: rootFiles });
  }

  const totalFiles = Math.max(1, fileNodes.length);
  const dirRing = Math.max(135, Math.min(185, 110 + buckets.length * 14));
  const fileRingBase = Math.max(275, Math.min(390, 210 + totalFiles * 7));
  const routeRing = fileRingBase + 115;

  const totalWeight = buckets.reduce((sum, b) => sum + Math.max(1.4, b.files.length + (b.dirNode ? 0.6 : 0)), 0);
  let cursorAngle = -Math.PI / 2;

  for (const bucket of buckets) {
    const weight = Math.max(1.4, bucket.files.length + (bucket.dirNode ? 0.6 : 0));
    const span = (weight / Math.max(1, totalWeight)) * Math.PI * 2;
    const midAngle = cursorAngle + span / 2;

    if (bucket.dirNode) {
      positions[bucket.dirNode.id] = {
        x: Math.cos(midAngle) * dirRing,
        y: Math.sin(midAngle) * dirRing,
      };
    }

    // Place any nested subdirectories slightly outside their top-level parent
    const nestedDirs = dirNodes.filter(
      (d) =>
        bucket.dirNode &&
        d.id !== bucket.dirNode.id &&
        d.path.startsWith(`${bucket.dirNode.path}/`),
    );
    nestedDirs.forEach((nd, idx) => {
      const a = midAngle + ((idx - (nestedDirs.length - 1) / 2) * span) / Math.max(2, nestedDirs.length + 1);
      const r = dirRing + 62;
      positions[nd.id] = { x: Math.cos(a) * r, y: Math.sin(a) * r };
    });

    // Fan files cleanly across the bucket's angular wedge
    const innerPad = Math.min(0.14, span * 0.14);
    const usableStart = cursorAngle + innerPad;
    const usableSpan = Math.max(0.08, span - innerPad * 2);
    const sortedFiles = [...bucket.files].sort((a, b) => a.path.localeCompare(b.path));
    sortedFiles.forEach((file, idx) => {
      const frac = sortedFiles.length === 1 ? 0.5 : idx / (sortedFiles.length - 1);
      const angle = usableStart + frac * usableSpan;
      // Gently stagger dense sectors radially so labels never collide
      const stagger = sortedFiles.length > 5 ? (idx % 2 === 0 ? -28 : 34) : (file.is_entry_point ? -20 : 12);
      const r = fileRingBase + stagger;
      positions[file.id] = {
        x: Math.cos(angle) * r,
        y: Math.sin(angle) * r,
      };
    });

    cursorAngle += span;
  }

  // Place routes around the outer orbital silk ring near their handler file
  const routesByHandler = new Map<string, GraphNodeOut[]>();
  for (const r of routeNodes) {
    const key = r.parent_id ?? "";
    const list = routesByHandler.get(key) ?? [];
    list.push(r);
    routesByHandler.set(key, list);
  }
  routesByHandler.forEach((rList, handlerId) => {
    const hp = positions[handlerId];
    const baseAngle = hp ? Math.atan2(hp.y, hp.x) : -Math.PI / 2;
    rList.forEach((rNode, idx) => {
      const spread = rList.length === 1 ? 0 : (idx - (rList.length - 1) / 2) * 0.24;
      const a = baseAngle + spread;
      positions[rNode.id] = {
        x: Math.cos(a) * routeRing,
        y: Math.sin(a) * routeRing,
      };
    });
  });

  return {
    nodes: keptNodes,
    edges: keptEdges,
    positions,
    rings: [dirRing, fileRingBase, routeRing],
    truncated,
  };
}

function edgeCurvePath(a: Point, b: Point, edgeType: GraphEdgeType, seedIndex: number): string {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const dist = Math.hypot(dx, dy) || 1;
  if (edgeType === "CONTAINS") {
    // Pull structural silk gently toward the origin for organic spider-web tension
    const cx = (a.x + b.x) * 0.46;
    const cy = (a.y + b.y) * 0.46;
    return `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
  }
  // Cross-file dependency strands bow gently outward/perpendicularly
  const nx = -dy / dist;
  const ny = dx / dist;
  const sign = seedIndex % 2 === 0 ? 1 : -1;
  const bend = Math.min(72, Math.max(22, dist * 0.16)) * sign;
  const cx = (a.x + b.x) * 0.5 + nx * bend;
  const cy = (a.y + b.y) * 0.5 + ny * bend;
  return `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
}

export function RepoWebCanvas({
  graph,
  loading,
  error,
  repository,
  isIndexing,
  selectedNodeId,
  drawerOpen,
  citedFilePaths,
  onSelectNode,
  onOpenConnect,
  onIndexRepo,
}: RepoWebCanvasProps) {
  const svgRef = useRef<SVGSVGElement>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [edgeFilter, setEdgeFilter] = useState<EdgeFilter>("all");
  const [search, setSearch] = useState("");

  // Camera pan & zoom
  const [zoom, setZoom] = useState(0.74);
  const [pan, setPan] = useState<Point>({ x: 0, y: 0 });
  const [nodeOverrides, setNodeOverrides] = useState<Record<string, Point>>({});
  const dragRef = useRef<
    | { kind: "pan"; startX: number; startY: number; origX: number; origY: number }
    | { kind: "node"; nodeId: string; startX: number; startY: number; origX: number; origY: number; moved: boolean }
    | null
  >(null);

  const layout = useMemo(() => {
    if (!graph) return null;
    return computeWebLayout(graph);
  }, [graph]);

  // Reset custom positions & camera when switching repo/snapshot
  useEffect(() => {
    setNodeOverrides({});
    setPan({ x: 0, y: 0 });
    setZoom(layout && layout.nodes.length > 26 ? 0.58 : 0.74);
  }, [graph?.repository_id, graph?.commit_sha, layout?.nodes.length]);

  const positions = useMemo(() => {
    if (!layout) return {};
    return { ...layout.positions, ...nodeOverrides };
  }, [layout, nodeOverrides]);

  const activeId = hoveredId ?? selectedNodeId;

  const connectedSet = useMemo(() => {
    const ids = new Set<string>();
    if (!activeId || !layout) return ids;
    ids.add(activeId);
    for (const edge of layout.edges) {
      if (edgeFilter !== "all" && edge.type !== "CONTAINS" && edge.type !== edgeFilter) {
        continue;
      }
      if (edge.source === activeId) ids.add(edge.target);
      if (edge.target === activeId) ids.add(edge.source);
    }
    return ids;
  }, [activeId, layout, edgeFilter]);

  const searchLower = search.trim().toLowerCase();
  const matchesSearch = useCallback(
    (node: GraphNodeOut) => {
      if (!searchLower) return true;
      if (node.label.toLowerCase().includes(searchLower)) return true;
      if (node.path.toLowerCase().includes(searchLower)) return true;
      return node.symbols.some((s) => s.name.toLowerCase().includes(searchLower));
    },
    [searchLower],
  );

  const handleWheel = (e: ReactWheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.1 : 0.91;
    setZoom((z) => Math.max(0.32, Math.min(2.4, Number((z * factor).toFixed(3)))));
  };

  const handleCanvasPointerDown = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return;
    if ((e.target as Element).closest("[data-web-node]")) return;
    dragRef.current = {
      kind: "pan",
      startX: e.clientX,
      startY: e.clientY,
      origX: pan.x,
      origY: pan.y,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handleNodePointerDown = (e: ReactPointerEvent<SVGGElement>, node: GraphNodeOut) => {
    e.stopPropagation();
    const pt = positions[node.id] ?? { x: 0, y: 0 };
    dragRef.current = {
      kind: "node",
      nodeId: node.id,
      startX: e.clientX,
      startY: e.clientY,
      origX: pt.x,
      origY: pt.y,
      moved: false,
    };
    svgRef.current?.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = e.clientX - drag.startX;
    const dy = e.clientY - drag.startY;
    if (drag.kind === "pan") {
      setPan({ x: drag.origX + dx, y: drag.origY + dy });
    } else {
      if (Math.hypot(dx, dy) > 4) drag.moved = true;
      setNodeOverrides((prev) => ({
        ...prev,
        [drag.nodeId]: {
          x: drag.origX + dx / zoom,
          y: drag.origY + dy / zoom,
        },
      }));
    }
  };

  const handlePointerUp = (e: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (drag?.kind === "node" && !drag.moved && layout) {
      const node = layout.nodes.find((n) => n.id === drag.nodeId) ?? null;
      onSelectNode(node);
    }
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
  };

  const resetView = () => {
    setPan({ x: 0, y: 0 });
    setZoom(layout && layout.nodes.length > 26 ? 0.58 : 0.74);
    setNodeOverrides({});
  };

  // Empty / unindexed / loading states over the ambient silk rings
  if (!repository || (!graph && !loading)) {
    return (
      <div className="web-canvas-root">
        <div className="web-ambient-rings" aria-hidden="true" />
        <div className="web-empty-glass">
          <div className="web-empty-icon">
            <FolderGit2 size={22} strokeWidth={1.6} />
          </div>
          <h2>
            {!repository
              ? "Map your first repository"
              : `${repository.name} is not indexed yet`}
          </h2>
          <p>
            {error
              ? error
              : !repository
                ? "Connect a local directory or public GitHub URL to generate an interactive codebase web with Tree-sitter symbols, dependencies, and citation-verified AI answers."
                : "Run indexing to parse modules, extract symbols, build the dependency web, and unlock click-to-ask investigation."}
          </p>
          <div className="web-empty-actions">
            {!repository ? (
              <button type="button" className="btn btn-chrome" onClick={onOpenConnect}>
                <Plus size={15} strokeWidth={2} />
                <span>Connect Repository</span>
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-chrome"
                disabled={isIndexing}
                onClick={() => onIndexRepo(repository.id)}
              >
                <RefreshCw size={14} className={isIndexing ? "spin" : ""} />
                <span>{isIndexing ? "Indexing..." : "Index Repository"}</span>
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className={`web-canvas-root ${drawerOpen ? "has-drawer" : ""}`}>
      {/* Top floating liquid-glass HUD controls */}
      <div className="web-hud-top">
        <div className="web-search-pill">
          <Search size={13} strokeWidth={1.8} />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Find file, route, or symbol..."
            aria-label="Filter nodes on codebase web"
          />
          {search && (
            <button
              type="button"
              className="web-search-clear"
              onClick={() => setSearch("")}
              aria-label="Clear filter"
            >
              <X size={12} />
            </button>
          )}
        </div>

        <div className="web-filter-pills" role="group" aria-label="Edge type filter">
          {(
            [
              ["all", "All strands"],
              ["IMPORTS", "Imports"],
              ["CALLS", "Calls"],
              ["TESTS", "Tests"],
              ["ROUTE_HANDLES", "Routes"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`web-filter-btn ${edgeFilter === key ? "is-active" : ""}`}
              onClick={() => setEdgeFilter(key)}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Main SVG Liquid Spider-Web */}
      <svg
        ref={svgRef}
        className="web-svg"
        viewBox="-640 -465 1280 930"
        onWheel={handleWheel}
        onPointerDown={handleCanvasPointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
      >
        <defs>
          <radialGradient id="web-core-grad" cx="35%" cy="30%" r="70%">
            <stop offset="0%" stopColor="#f8fbff" />
            <stop offset="38%" stopColor="#9ab0c9" />
            <stop offset="100%" stopColor="#263242" />
          </radialGradient>
          <radialGradient id="web-node-glass" cx="30%" cy="25%" r="80%">
            <stop offset="0%" stopColor="#1e2734" />
            <stop offset="100%" stopColor="#0e131b" />
          </radialGradient>
          <radialGradient id="web-aura" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="rgba(125, 211, 252, 0.12)" />
            <stop offset="55%" stopColor="rgba(52, 211, 153, 0.04)" />
            <stop offset="100%" stopColor="rgba(9, 11, 15, 0)" />
          </radialGradient>
        </defs>

        <g
          transform={`translate(${pan.x}, ${pan.y}) scale(${zoom})`}
          style={{ transformBox: "view-box" }}
          className="web-world"
        >
          {/* Ambient center glow */}
          <circle cx="0" cy="0" r={layout ? layout.rings[2] + 90 : 420} fill="url(#web-aura)" />

          {/* Structural spider-web concentric rings & spokes */}
          {layout && (
            <g className="web-lattice" pointerEvents="none">
              {layout.rings.map((r, idx) => (
                <circle
                  key={r}
                  cx="0"
                  cy="0"
                  r={r}
                  fill="none"
                  stroke="rgba(196, 216, 238, 0.085)"
                  strokeWidth={idx === 0 ? 1 : 0.9}
                  strokeDasharray={idx === 2 ? "4 7" : undefined}
                />
              ))}
              {Array.from({ length: 12 }).map((_, i) => {
                const a = (i / 12) * Math.PI * 2 - Math.PI / 2;
                const outer = layout.rings[2] + 40;
                return (
                  <line
                    key={i}
                    x1={0}
                    y1={0}
                    x2={Math.cos(a) * outer}
                    y2={Math.sin(a) * outer}
                    stroke="rgba(196, 216, 238, 0.045)"
                    strokeWidth={0.8}
                  />
                );
              })}
            </g>
          )}

          {/* Graph silk strands (edges) */}
          {layout &&
            layout.edges.map((edge, idx) => {
              const a = positions[edge.source];
              const b = positions[edge.target];
              if (!a || !b) return null;

              const isStructural = edge.type === "CONTAINS";
              if (edgeFilter !== "all" && !isStructural && edge.type !== edgeFilter) {
                return null;
              }
              const touchesActive = activeId
                ? edge.source === activeId || edge.target === activeId
                : false;
              const dimmed = Boolean(activeId && !touchesActive);
              const d = edgeCurvePath(a, b, edge.type, idx);
              const color = EDGE_COLOR[edge.type] ?? EDGE_COLOR.REFERENCES;

              return (
                <g key={edge.id} pointerEvents="none">
                  <path
                    d={d}
                    fill="none"
                    stroke={color}
                    strokeWidth={touchesActive ? (isStructural ? 1.5 : 2.1) : isStructural ? 0.95 : 1.15}
                    strokeOpacity={
                      dimmed
                        ? 0.07
                        : touchesActive
                          ? 0.95
                          : isStructural
                            ? 0.65
                            : 0.42
                    }
                    strokeDasharray={edge.type === "TESTS" ? "5 4" : undefined}
                    className="web-edge"
                  />
                  {touchesActive && !isStructural && (
                    <circle r={2.8} fill={color} opacity={0.95}>
                      <animateMotion dur="2.2s" repeatCount="indefinite" path={d} />
                    </circle>
                  )}
                </g>
              );
            })}

          {/* Interactive nodes */}
          {layout &&
            layout.nodes.map((node) => {
              const p = positions[node.id];
              if (!p) return null;

              const r = getNodeRadius(node);
              const isSelected = node.id === selectedNodeId;
              const isHovered = node.id === hoveredId;
              const isCited = node.kind === "file" && citedFilePaths.has(node.path);
              const matched = matchesSearch(node);
              const dimmed = Boolean(
                (activeId && !connectedSet.has(node.id)) || (searchLower && !matched),
              );

              const langColor = LANG_COLOR[node.language] ?? "#9db1c7";
              const ringStroke = isSelected
                ? "#f8fbff"
                : isCited
                  ? "#34d399"
                  : isHovered
                    ? "#7dd3fc"
                    : node.kind === "repo"
                      ? "#dbeafe"
                      : node.kind === "route"
                        ? "rgba(230, 237, 245, 0.72)"
                        : node.is_entry_point
                          ? "#7dd3fc"
                          : "rgba(196, 216, 238, 0.28)";

              const labelY = r + 15;
              const shortLabel =
                node.label.length > 22 ? `${node.label.slice(0, 20)}..` : node.label;

              return (
                <g
                  key={node.id}
                  data-web-node={node.id}
                  transform={`translate(${p.x}, ${p.y})`}
                  className={`web-node web-node-${node.kind} ${isSelected ? "is-selected" : ""}`}
                  style={{ opacity: dimmed ? 0.34 : 1 }}
                  onPointerEnter={() => setHoveredId(node.id)}
                  onPointerLeave={() => setHoveredId((curr) => (curr === node.id ? null : curr))}
                  onPointerDown={(e) => handleNodePointerDown(e, node)}
                >
                  {/* Selection / citation halo ring */}
                  {(isSelected || isCited || isHovered) && (
                    <circle
                      r={r + (isSelected ? 9 : 6)}
                      fill="none"
                      stroke={isCited && !isSelected ? "#34d399" : "#7dd3fc"}
                      strokeWidth={isSelected ? 1.5 : 1}
                      strokeOpacity={isSelected ? 0.8 : 0.45}
                      className="web-node-ring"
                      pointerEvents="none"
                    />
                  )}

                  {/* Node body */}
                  {node.kind === "route" ? (
                    <rect
                      x={-r}
                      y={-r * 0.72}
                      width={r * 2}
                      height={r * 1.44}
                      rx={6}
                      fill="#121821"
                      stroke={ringStroke}
                      strokeWidth={isSelected ? 1.8 : 1.1}
                    />
                  ) : node.kind === "dir" ? (
                    <polygon
                      points={`0,${-r} ${r * 0.88},${-r * 0.48} ${r * 0.88},${r * 0.48} 0,${r} ${-r * 0.88},${r * 0.48} ${-r * 0.88},${-r * 0.48}`}
                      fill="url(#web-node-glass)"
                      stroke={ringStroke}
                      strokeWidth={isSelected ? 2 : 1.25}
                    />
                  ) : (
                    <circle
                      r={r}
                      fill={node.kind === "repo" ? "url(#web-core-grad)" : "url(#web-node-glass)"}
                      stroke={ringStroke}
                      strokeWidth={isSelected || node.kind === "repo" ? 2 : 1.25}
                    />
                  )}

                  {/* Center language pip */}
                  {node.kind === "file" && (
                    <circle
                      r={Math.max(3.6, Math.min(6, r * 0.28))}
                      fill={isCited ? "#34d399" : langColor}
                      pointerEvents="none"
                    />
                  )}
                  {node.kind === "dir" && (
                    <circle r={4} fill="#b8cbe0" opacity={0.85} pointerEvents="none" />
                  )}
                  {node.kind === "repo" && (
                    <polygon points="0,-10 10,0 0,10 -10,0" fill="#090b0f" opacity={0.88} pointerEvents="none" />
                  )}
                  {node.kind === "route" && (
                    <circle r={3.2} fill="#e6edf5" pointerEvents="none" />
                  )}

                  {/* Node label pill */}
                  <g transform={`translate(0, ${labelY})`} pointerEvents="none">
                    <text
                      textAnchor="middle"
                      className={`web-node-label web-node-label-${node.kind}`}
                    >
                      {shortLabel}
                    </text>
                  </g>
                </g>
              );
            })}
        </g>
      </svg>

      {loading && (
        <div className="web-loading-pill">
          <RefreshCw size={13} className="spin" />
          <span>Mapping repository strands...</span>
        </div>
      )}

      {/* Bottom-left compact legend */}
      <div className="web-legend-pill">
        <span className="web-legend-item">
          <i className="dot" style={{ background: "#7dd3fc" }} />
          Imports
        </span>
        <span className="web-legend-item">
          <i className="dot" style={{ background: "#34d399" }} />
          Calls
        </span>
        <span className="web-legend-item">
          <i className="dot" style={{ background: "#fbbf24" }} />
          Tests
        </span>
        <span className="web-legend-item">
          <i className="dot" style={{ background: "#e6edf5" }} />
          Routes
        </span>
        {layout?.truncated && (
          <span className="web-legend-note">Showing top {MAX_RENDERED_NODES} nodes</span>
        )}
      </div>

      {/* Bottom-right camera zoom controls */}
      <div className="web-zoom-controls">
        <span className="web-hint-pill">
          <Sparkles size={11} />
          Click any node to ask
        </span>
        <button
          type="button"
          className="web-zoom-btn"
          onClick={() => setZoom((z) => Math.max(0.32, Number((z * 0.85).toFixed(3))))}
          title="Zoom out"
          aria-label="Zoom out"
        >
          <Minus size={14} />
        </button>
        <span className="web-zoom-readout">{Math.round(zoom * 100)}%</span>
        <button
          type="button"
          className="web-zoom-btn"
          onClick={() => setZoom((z) => Math.min(2.4, Number((z * 1.18).toFixed(3))))}
          title="Zoom in"
          aria-label="Zoom in"
        >
          <Plus size={14} />
        </button>
        <button
          type="button"
          className="web-zoom-btn"
          onClick={resetView}
          title="Reset web view"
          aria-label="Reset web view"
        >
          <Maximize2 size={13} />
        </button>
      </div>
    </div>
  );
}
