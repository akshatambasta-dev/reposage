import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type WheelEvent as ReactWheelEvent,
} from "react";
import { motion } from "motion/react";
import {
  FolderGit2,
  Maximize2,
  Minus,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import type {
  GraphEdgeOut,
  GraphEdgeType,
  GraphNodeOut,
  RepoGraphOut,
  RepositoryOut,
} from "../types/api";

export type WebFormation = "layers" | "sphere" | "torus";

type ConceptLens = "all" | "flow" | "deps" | "tests";

interface Vec3 {
  x: number;
  y: number;
  z: number;
}

interface ProjectedPoint {
  x: number;
  y: number;
  z: number;
  scale: number;
}

interface RepoWeb3DProps {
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

const MAX_RENDERED_NODES = 120;

const EDGE_COLOR: Record<GraphEdgeType, string> = {
  CONTAINS: "rgba(188, 212, 238, 0.2)",
  IMPORTS: "#7dd3fc",
  CALLS: "#34d399",
  TESTS: "#fbbf24",
  ROUTE_HANDLES: "#f0f7ff",
  REFERENCES: "#9fb5cd",
};

const EDGE_SHORT_LABEL: Record<GraphEdgeType, string> = {
  CONTAINS: "in",
  IMPORTS: "IMPORTS",
  CALLS: "CALLS",
  TESTS: "TESTS",
  ROUTE_HANDLES: "ROUTE",
  REFERENCES: "REF",
};

const LANG_COLOR: Record<string, string> = {
  python: "#7dd3fc",
  typescript: "#38bdf8",
  tsx: "#67e8f9",
  javascript: "#fbbf24",
  markdown: "#c2d2e3",
  json: "#34d399",
  yaml: "#94a3b8",
  toml: "#94a3b8",
  sql: "#7dd3fc",
  html: "#fca5a5",
  css: "#67e8f9",
  route: "#f4f8fd",
};

function classifyTier(node: GraphNodeOut): "top" | "mid" | "bottom" {
  if (node.kind === "route") return "top";
  if (node.kind === "repo" || node.kind === "dir") return "mid";
  const p = node.path.toLowerCase();
  const base = node.label.toLowerCase();
  if (
    p.startsWith("tests/") ||
    p.includes("/tests/") ||
    base.startsWith("test_") ||
    base.endsWith(".test.ts") ||
    base.endsWith(".spec.ts") ||
    base.endsWith(".md") ||
    base.endsWith(".rst") ||
    base.endsWith(".txt")
  ) {
    return "bottom";
  }
  if (
    node.is_entry_point ||
    p.startsWith("frontend/") ||
    base === "routes.py" ||
    base === "main.py" ||
    base === "app.py"
  ) {
    return "top";
  }
  return "mid";
}

function getRoleLabel(node: GraphNodeOut): string {
  if (node.kind === "repo") return "Repository Hub";
  if (node.kind === "dir") return "Module Directory";
  if (node.kind === "route") return "API Route";
  const tier = classifyTier(node);
  if (tier === "bottom") {
    return node.label.toLowerCase().endsWith(".md") ? "Documentation" : "Test Suite";
  }
  if (tier === "top") return "Entry / Interface";
  return "Core Module";
}

function getBaseRadius(node: GraphNodeOut): number {
  if (node.kind === "repo") return 30;
  if (node.kind === "dir") return 18;
  if (node.kind === "route") return 13;
  const weight = Math.min(7, Math.sqrt(Math.max(1, node.symbol_count)) * 1.45);
  return (node.is_entry_point ? 14 : 10.5) + weight;
}

function edgeMatchesLens(edge: GraphEdgeOut, lens: ConceptLens): boolean {
  if (lens === "all") return true;
  if (edge.type === "CONTAINS") return true;
  if (lens === "flow") return edge.type === "CALLS" || edge.type === "ROUTE_HANDLES";
  if (lens === "deps") return edge.type === "IMPORTS" || edge.type === "REFERENCES";
  if (lens === "tests") return edge.type === "TESTS";
  return true;
}

function buildFormationPositions(
  nodes: GraphNodeOut[],
  formation: WebFormation,
): Record<string, Vec3> {
  const out: Record<string, Vec3> = {};
  const repoNode = nodes.find((n) => n.kind === "repo");
  if (repoNode) out[repoNode.id] = { x: 0, y: 0, z: 0 };

  const dirs = nodes.filter((n) => n.kind === "dir");
  const files = nodes.filter((n) => n.kind === "file");
  const routes = nodes.filter((n) => n.kind === "route");

  if (formation === "layers") {
    // Stratified 3D architectural layers — zero accidental overlap
    const topNodes = [...routes, ...files.filter((f) => classifyTier(f) === "top")];
    const midFiles = files.filter((f) => classifyTier(f) === "mid");
    const bottomFiles = files.filter((f) => classifyTier(f) === "bottom");

    // Top Tier: Routes & Entry (y = -190)
    const topR = Math.max(210, Math.min(315, 165 + topNodes.length * 22));
    topNodes.forEach((n, i) => {
      const a = (i / Math.max(1, topNodes.length)) * Math.PI * 2 - Math.PI / 2;
      out[n.id] = {
        x: Math.cos(a) * topR,
        y: -188 + (n.kind === "route" ? -26 : 16),
        z: Math.sin(a) * (topR * 0.85),
      };
    });

    // Middle Tier: Core Modules & Dirs (y = 0)
    const dirR = 148;
    dirs.forEach((d, i) => {
      const a = (i / Math.max(1, dirs.length)) * Math.PI * 2 - Math.PI / 4;
      out[d.id] = {
        x: Math.cos(a) * dirR,
        y: 6,
        z: Math.sin(a) * dirR,
      };
    });

    const midR = Math.max(290, Math.min(375, 225 + midFiles.length * 14));
    const orderedMid = [...midFiles].sort((a, b) => a.path.localeCompare(b.path));
    orderedMid.forEach((f, i) => {
      const a = (i / Math.max(1, orderedMid.length)) * Math.PI * 2 - Math.PI / 3;
      out[f.id] = {
        x: Math.cos(a) * midR,
        y: (i % 2 === 0 ? -24 : 26),
        z: Math.sin(a) * (midR * 0.9),
      };
    });

    // Bottom Tier: Tests & Docs (y = +195)
    const botR = Math.max(205, Math.min(300, 155 + bottomFiles.length * 24));
    bottomFiles.forEach((f, i) => {
      const a = (i / Math.max(1, bottomFiles.length)) * Math.PI * 2 + Math.PI / 4;
      out[f.id] = {
        x: Math.cos(a) * botR,
        y: 196 + (i % 2 === 0 ? -12 : 16),
        z: Math.sin(a) * (botR * 0.85),
      };
    });
  } else if (formation === "sphere") {
    const goldenAngle = Math.PI * (3 - Math.sqrt(5));
    const placeOnSphere = (items: GraphNodeOut[], radius: number) => {
      items.forEach((n, i) => {
        const y = items.length === 1 ? 0 : 1 - (i / Math.max(1, items.length - 1)) * 2;
        const rAtY = Math.sqrt(Math.max(0, 1 - y * y));
        const theta = goldenAngle * i;
        out[n.id] = {
          x: Math.cos(theta) * rAtY * radius,
          y: y * radius * 0.86,
          z: Math.sin(theta) * rAtY * radius,
        };
      });
    };
    placeOnSphere(dirs, 155);
    placeOnSphere(files, Math.max(270, Math.min(335, 235 + files.length * 4)));
    placeOnSphere(routes, 390);
  } else {
    // Wide Torus Knot matching spring-choreography shape 2
    dirs.forEach((d, i) => {
      const t = (i / Math.max(1, dirs.length)) * Math.PI * 2;
      out[d.id] = {
        x: Math.cos(t) * 160,
        y: Math.sin(t * 2) * 58,
        z: Math.sin(t) * 160,
      };
    });
    const ordered = [...files].sort((a, b) => a.path.localeCompare(b.path));
    ordered.forEach((f, i) => {
      const u = (i / Math.max(1, ordered.length)) * Math.PI * 2;
      const p = 2;
      const q = 3;
      const r = 240 + 82 * Math.cos(q * u);
      out[f.id] = {
        x: r * Math.cos(p * u),
        y: 120 * Math.sin(q * u),
        z: r * Math.sin(p * u),
      };
    });
    routes.forEach((rt, i) => {
      const u = (i / Math.max(1, routes.length)) * Math.PI * 2 + 0.55;
      out[rt.id] = {
        x: Math.cos(u) * 395,
        y: Math.sin(u * 2) * 125,
        z: Math.sin(u) * 395,
      };
    });
  }

  return out;
}

function project3D(
  p: Vec3,
  yaw: number,
  pitch: number,
  distance: number,
  fov = 790,
): ProjectedPoint {
  const cy = Math.cos(yaw);
  const sy = Math.sin(yaw);
  const cx = Math.cos(pitch);
  const sx = Math.sin(pitch);

  const x1 = p.x * cy - p.z * sy;
  const z1 = p.x * sy + p.z * cy;
  const y2 = p.y * cx - z1 * sx;
  const z2 = p.y * sx + z1 * cx;

  const denom = Math.max(150, distance - z2);
  const scale = fov / denom;
  return { x: x1 * scale, y: y2 * scale, z: z2, scale };
}

function buildRingPath(
  radiusX: number,
  radiusZ: number,
  yOffset: number,
  tiltX: number,
  yaw: number,
  pitch: number,
  distance: number,
  segments = 64,
): string {
  const parts: string[] = [];
  for (let i = 0; i <= segments; i++) {
    const a = (i / segments) * Math.PI * 2;
    const x = Math.cos(a) * radiusX;
    const y0 = yOffset;
    const z0 = Math.sin(a) * radiusZ;
    const y = y0 * Math.cos(tiltX) - z0 * Math.sin(tiltX);
    const z = y0 * Math.sin(tiltX) + z0 * Math.cos(tiltX);
    const pt = project3D({ x, y, z }, yaw, pitch, distance);
    parts.push(`${i === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`);
  }
  return parts.join(" ");
}

export function RepoWeb3D({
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
}: RepoWeb3DProps) {
  const svgRef = useRef<SVGSVGElement>(null);

  const [formation, setFormation] = useState<WebFormation>("layers");
  const [lens, setLens] = useState<ConceptLens>("all");
  const [autoOrbit, setAutoOrbit] = useState(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return true;
    }
    return !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  });
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [frameTick, setFrameTick] = useState(0);

  const camRef = useRef({
    yaw: 0.34,
    pitch: 0.24,
    distance: 900,
    targetYaw: 0.34,
    targetPitch: 0.24,
    targetDistance: 900,
  });

  const currentPosRef = useRef<Record<string, Vec3>>({});
  const dragRef = useRef<{
    startX: number;
    startY: number;
    origYaw: number;
    origPitch: number;
  } | null>(null);
  const autoOrbitRef = useRef(autoOrbit);
  const pausedByInteractionRef = useRef(false);
  autoOrbitRef.current = autoOrbit;
  pausedByInteractionRef.current = Boolean(hoveredId || selectedNodeId);

  const trimmedGraph = useMemo(() => {
    if (!graph) return null;
    const truncated = graph.nodes.length > MAX_RENDERED_NODES;
    const sorted = [...graph.nodes].sort((a, b) => {
      const rank = (n: GraphNodeOut) =>
        n.kind === "repo" ? 0 : n.kind === "dir" ? 1 : n.is_entry_point ? 2 : n.kind === "route" ? 3 : 4;
      const dr = rank(a) - rank(b);
      if (dr !== 0) return dr;
      return b.in_degree + b.out_degree - (a.in_degree + a.out_degree);
    });
    const nodes = truncated ? sorted.slice(0, MAX_RENDERED_NODES) : sorted;
    const keptIds = new Set(nodes.map((n) => n.id));
    const edges = graph.edges.filter((e) => keptIds.has(e.source) && keptIds.has(e.target));
    return { nodes, edges, truncated };
  }, [graph]);

  const nodeMap = useMemo(() => {
    const map = new Map<string, GraphNodeOut>();
    trimmedGraph?.nodes.forEach((n) => map.set(n.id, n));
    return map;
  }, [trimmedGraph]);

  const targetPositions = useMemo(() => {
    if (!trimmedGraph) return {};
    return buildFormationPositions(trimmedGraph.nodes, formation);
  }, [trimmedGraph, formation]);

  useEffect(() => {
    if (!trimmedGraph) {
      currentPosRef.current = {};
      return;
    }
    const next: Record<string, Vec3> = {};
    for (const node of trimmedGraph.nodes) {
      next[node.id] = currentPosRef.current[node.id] ?? targetPositions[node.id] ?? { x: 0, y: 0, z: 0 };
    }
    currentPosRef.current = next;
  }, [trimmedGraph, targetPositions]);

  // Smooth 60fps 3D camera orbit + formation spring morph loop
  useEffect(() => {
    if (!trimmedGraph) return;
    let rafId = 0;
    let last = performance.now();

    const step = (now: number) => {
      const dt = Math.min(0.05, Math.max(0.001, (now - last) / 1000));
      last = now;

      const cam = camRef.current;
      // Gently pause auto-orbit when hovering/inspecting so labels never drift away
      if (autoOrbitRef.current && !dragRef.current && !pausedByInteractionRef.current) {
        cam.targetYaw += dt * 0.095;
      }
      const ease = 1 - Math.exp(-8 * dt);
      cam.yaw += (cam.targetYaw - cam.yaw) * ease;
      cam.pitch += (cam.targetPitch - cam.pitch) * ease;
      cam.distance += (cam.targetDistance - cam.distance) * ease;

      const morphEase = 1 - Math.exp(-5.5 * dt);
      const curr = currentPosRef.current;
      for (const node of trimmedGraph.nodes) {
        const tgt = targetPositions[node.id];
        if (!tgt) continue;
        const c = curr[node.id] ?? { x: tgt.x, y: tgt.y, z: tgt.z };
        c.x += (tgt.x - c.x) * morphEase;
        c.y += (tgt.y - c.y) * morphEase;
        c.z += (tgt.z - c.z) * morphEase;
        curr[node.id] = c;
      }

      setFrameTick((t) => (t + 1) % 1000000);
      rafId = requestAnimationFrame(step);
    };

    rafId = requestAnimationFrame(step);
    return () => cancelAnimationFrame(rafId);
  }, [trimmedGraph, targetPositions]);

  const focusNode = useCallback(
    (node: GraphNodeOut | null) => {
      onSelectNode(node);
      if (!node) return;
      const p = currentPosRef.current[node.id];
      if (!p) return;
      const cam = camRef.current;
      if (node.kind !== "repo") {
        cam.targetYaw = Math.atan2(-p.x, p.z);
        const horiz = Math.hypot(p.x, p.z) || 1;
        cam.targetPitch = Math.max(-0.7, Math.min(0.7, Math.atan2(p.y, horiz) * 0.45));
      }
    },
    [onSelectNode],
  );

  const handleWheel = (e: ReactWheelEvent<SVGSVGElement>) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 0.9 : 1.1;
    camRef.current.targetDistance = Math.max(520, Math.min(1480, camRef.current.targetDistance * factor));
  };

  const handlePointerDown = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return;
    if ((e.target as Element).closest("[data-web-node]")) return;
    dragRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      origYaw: camRef.current.targetYaw,
      origPitch: camRef.current.targetPitch,
    };
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: ReactPointerEvent<SVGSVGElement>) => {
    const drag = dragRef.current;
    if (!drag) return;
    camRef.current.targetYaw = drag.origYaw + (e.clientX - drag.startX) * 0.0065;
    camRef.current.targetPitch = Math.max(
      -1.08,
      Math.min(1.08, drag.origPitch + (e.clientY - drag.startY) * 0.0055),
    );
  };

  const handlePointerUp = (e: ReactPointerEvent<SVGSVGElement>) => {
    dragRef.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
  };

  const resetCamera = () => {
    camRef.current.targetYaw = 0.34;
    camRef.current.targetPitch = 0.24;
    camRef.current.targetDistance = 900;
  };

  const activeId = hoveredId ?? selectedNodeId;
  const searchLower = search.trim().toLowerCase();

  const connectedSet = useMemo(() => {
    const ids = new Set<string>();
    if (!activeId || !trimmedGraph) return ids;
    ids.add(activeId);
    for (const edge of trimmedGraph.edges) {
      if (!edgeMatchesLens(edge, lens)) continue;
      if (edge.source === activeId) ids.add(edge.target);
      if (edge.target === activeId) ids.add(edge.source);
    }
    return ids;
  }, [activeId, trimmedGraph, lens]);

  // Plain-English hover summary for instant conceptual understanding
  const hoveredSummary = useMemo(() => {
    if (!hoveredId || !trimmedGraph) return null;
    const node = nodeMap.get(hoveredId);
    if (!node) return null;
    const inc = trimmedGraph.edges
      .filter((e) => e.target === node.id && e.type !== "CONTAINS")
      .map((e) => nodeMap.get(e.source)?.label)
      .filter((x): x is string => Boolean(x));
    const out = trimmedGraph.edges
      .filter((e) => e.source === node.id && e.type !== "CONTAINS")
      .map((e) => nodeMap.get(e.target)?.label)
      .filter((x): x is string => Boolean(x));
    return {
      node,
      role: getRoleLabel(node),
      incoming: Array.from(new Set(inc)).slice(0, 4),
      outgoing: Array.from(new Set(out)).slice(0, 4),
      topSymbol: node.symbols[0]?.name ?? null,
    };
  }, [hoveredId, trimmedGraph, nodeMap]);

  if (!repository || (!trimmedGraph && !loading)) {
    return (
      <div className="web-canvas-root">
        <div data-liquid-card="web-empty" className="web-empty-glass">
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
                ? "Connect a local directory or public GitHub URL to explore it as an animated 3D codebase web with colored dependency threads and citation-verified AI answers."
                : "Run indexing to parse modules, symbols, and cross-file relationships into the 3D web."}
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

  void frameTick;
  const cam = camRef.current;
  const projected: Record<string, ProjectedPoint> = {};
  const sortedNodes: GraphNodeOut[] = [];
  if (trimmedGraph) {
    for (const node of trimmedGraph.nodes) {
      const p3 = currentPosRef.current[node.id] ?? { x: 0, y: 0, z: 0 };
      projected[node.id] = project3D(p3, cam.yaw, cam.pitch, cam.distance);
      sortedNodes.push(node);
    }
    sortedNodes.sort((a, b) => (projected[a.id]?.z ?? 0) - (projected[b.id]?.z ?? 0));
  }

  const tierLabels =
    formation === "layers"
      ? [
          { label: "ROUTES & ENTRY", pos: project3D({ x: -370, y: -195, z: 0 }, cam.yaw, cam.pitch, cam.distance) },
          { label: "CORE MODULES", pos: project3D({ x: -405, y: 4, z: 0 }, cam.yaw, cam.pitch, cam.distance) },
          { label: "TESTS & DOCS", pos: project3D({ x: -345, y: 198, z: 0 }, cam.yaw, cam.pitch, cam.distance) },
        ]
      : [];

  const activeEdgeBadges: { id: string; x: number; y: number; label: string; color: string }[] = [];
  const zoomPercent = Math.round((900 / cam.distance) * 100);

  return (
    <div className={`web-canvas-root ${drawerOpen ? "has-drawer" : ""}`}>
      {/* Top floating HUD: Search + Concept Lenses + 3D Formations */}
      <div className="web-hud-top">
        <div data-liquid-card="web-search" className="web-search-pill">
          <Search size={13} strokeWidth={1.8} />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Find file, route, or symbol..."
            aria-label="Filter nodes on 3D codebase web"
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

        <div data-liquid-card="web-lenses" className="web-filter-pills" role="group" aria-label="Concept lens">
          {(
            [
              ["all", "Full Web"],
              ["flow", "Execution Flow"],
              ["deps", "Dependencies"],
              ["tests", "Test Map"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`web-filter-btn ${lens === key ? "is-active" : ""}`}
              onClick={() => setLens(key)}
            >
              {lens === key && (
                <motion.span
                  layoutId="web-lens-pill"
                  className="liquid-pill-bg"
                  transition={{ type: "spring", stiffness: 420, damping: 34 }}
                />
              )}
              <span className="pill-label-fg">{label}</span>
            </button>
          ))}
        </div>

        <div data-liquid-card="web-formations" className="web-formation-group" role="group" aria-label="3D formation">
          {(
            [
              ["layers", "Layers"],
              ["sphere", "Sphere"],
              ["torus", "Torus"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              className={`web-filter-btn ${formation === key ? "is-active" : ""}`}
              onClick={() => setFormation(key)}
            >
              {formation === key && (
                <motion.span
                  layoutId="web-formation-pill"
                  className="liquid-pill-bg"
                  transition={{ type: "spring", stiffness: 400, damping: 32 }}
                />
              )}
              <span className="pill-label-fg">{label}</span>
            </button>
          ))}
          <button
            type="button"
            className="web-orbit-toggle"
            onClick={() => setAutoOrbit((o) => !o)}
            title={autoOrbit ? "Pause 3D orbit" : "Resume 3D orbit"}
            aria-label={autoOrbit ? "Pause 3D orbit" : "Resume 3D orbit"}
          >
            {autoOrbit ? <Pause size={12} /> : <Play size={12} />}
          </button>
        </div>
      </div>

      {/* True 3D Projected SVG Codebase Web */}
      <svg
        ref={svgRef}
        className="web-svg web-svg-3d"
        viewBox="-640 -460 1280 920"
        onWheel={handleWheel}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
      >
        <defs>
          <radialGradient id="web3d-core-grad" cx="34%" cy="28%" r="72%">
            <stop offset="0%" stopColor="#ffffff" />
            <stop offset="38%" stopColor="#9eb5cf" />
            <stop offset="100%" stopColor="#212d3d" />
          </radialGradient>
          <radialGradient id="web3d-node-glass" cx="30%" cy="24%" r="78%">
            <stop offset="0%" stopColor="rgba(38, 52, 72, 0.94)" />
            <stop offset="100%" stopColor="rgba(11, 16, 24, 0.94)" />
          </radialGradient>
          {(["IMPORTS", "CALLS", "TESTS", "ROUTE_HANDLES", "REFERENCES"] as const).map((t) => (
            <marker
              key={t}
              id={`arrow-${t}`}
              viewBox="0 0 10 10"
              refX="20"
              refY="5"
              markerWidth="5.5"
              markerHeight="5.5"
              orient="auto-start-reverse"
            >
              <path d="M 0 1.5 L 10 5 L 0 8.5 z" fill={EDGE_COLOR[t]} />
            </marker>
          ))}
        </defs>

        {/* Architectural tier rings & labels in Layers mode */}
        <g pointerEvents="none">
          {formation === "layers" ? (
            <>
              <path
                d={buildRingPath(305, 260, -188, 0, cam.yaw, cam.pitch, cam.distance)}
                fill="none"
                stroke="rgba(125, 211, 252, 0.14)"
                strokeWidth={0.95}
                strokeDasharray="4 6"
              />
              <path
                d={buildRingPath(325, 290, 0, 0, cam.yaw, cam.pitch, cam.distance)}
                fill="none"
                stroke="rgba(210, 226, 244, 0.15)"
                strokeWidth={1.05}
              />
              <path
                d={buildRingPath(285, 245, 196, 0, cam.yaw, cam.pitch, cam.distance)}
                fill="none"
                stroke="rgba(251, 191, 36, 0.14)"
                strokeWidth={0.95}
                strokeDasharray="4 6"
              />
            </>
          ) : (
            <path
              d={buildRingPath(310, 310, 0, formation === "sphere" ? Math.PI / 2 : 0.2, cam.yaw, cam.pitch, cam.distance)}
              fill="none"
              stroke="rgba(196, 218, 242, 0.11)"
              strokeWidth={0.9}
            />
          )}

          {tierLabels.map((tl) => (
            <text
              key={tl.label}
              x={tl.pos.x}
              y={tl.pos.y}
              className="web-tier-label"
              textAnchor="end"
            >
              {tl.label}
            </text>
          ))}
        </g>

        {/* 3D Curved Directional Colored Threads */}
        {trimmedGraph &&
          trimmedGraph.edges.map((edge, idx) => {
            const pa = projected[edge.source];
            const pb = projected[edge.target];
            const a3 = currentPosRef.current[edge.source];
            const b3 = currentPosRef.current[edge.target];
            if (!pa || !pb || !a3 || !b3) return null;
            if (!edgeMatchesLens(edge, lens)) return null;

            const isStructural = edge.type === "CONTAINS";
            const touchesActive = activeId
              ? edge.source === activeId || edge.target === activeId
              : false;
            const dimmed = Boolean(activeId && !touchesActive);
            const avgDepth = (pa.z + pb.z) * 0.5;
            const depthAlpha = Math.max(0.32, Math.min(1, 0.65 + avgDepth / 720));

            const lift = isStructural ? -12 : (idx % 2 === 0 ? 1 : -1) * 42;
            const mid3: Vec3 = {
              x: (a3.x + b3.x) * (isStructural ? 0.45 : 0.5),
              y: (a3.y + b3.y) * 0.5 + lift,
              z: (a3.z + b3.z) * (isStructural ? 0.45 : 0.5),
            };
            const pm = project3D(mid3, cam.yaw, cam.pitch, cam.distance);
            const pathD = `M ${pa.x.toFixed(1)} ${pa.y.toFixed(1)} Q ${pm.x.toFixed(1)} ${pm.y.toFixed(1)} ${pb.x.toFixed(1)} ${pb.y.toFixed(1)}`;
            const color = EDGE_COLOR[edge.type] ?? EDGE_COLOR.REFERENCES;

            if (touchesActive && !isStructural && activeEdgeBadges.length < 7) {
              activeEdgeBadges.push({
                id: edge.id,
                x: (pa.x + 2 * pm.x + pb.x) / 4,
                y: (pa.y + 2 * pm.y + pb.y) / 4,
                label: EDGE_SHORT_LABEL[edge.type],
                color,
              });
            }

            return (
              <g key={edge.id} pointerEvents="none">
                <path
                  d={pathD}
                  fill="none"
                  stroke={color}
                  markerEnd={!isStructural && !dimmed ? `url(#arrow-${edge.type})` : undefined}
                  strokeWidth={
                    touchesActive
                      ? isStructural
                        ? 1.5
                        : 2.25
                      : (isStructural ? 0.8 : 1.25) * Math.max(0.75, depthAlpha)
                  }
                  strokeOpacity={
                    dimmed
                      ? 0.06
                      : touchesActive
                        ? 0.96
                        : (isStructural ? 0.42 : 0.68) * depthAlpha
                  }
                  strokeDasharray={edge.type === "TESTS" ? "6 4" : undefined}
                />
                {!isStructural && (touchesActive || (lens !== "all" && !dimmed) || idx % 6 === 0) && !dimmed && (
                  <circle r={touchesActive ? 3.1 : 2.1} fill={color} opacity={touchesActive ? 0.98 : 0.68}>
                    <animateMotion
                      dur={touchesActive ? "1.8s" : "3.8s"}
                      repeatCount="indefinite"
                      path={pathD}
                    />
                  </circle>
                )}
              </g>
            );
          })}

        {/* Floating relation badges on active strands */}
        {activeEdgeBadges.map((b) => (
          <g key={`badge-${b.id}`} transform={`translate(${b.x.toFixed(1)}, ${b.y.toFixed(1)})`} pointerEvents="none">
            <rect
              x={-22}
              y={-7.5}
              width={44}
              height={15}
              rx={7.5}
              fill="rgba(9, 12, 18, 0.9)"
              stroke={b.color}
              strokeWidth={0.8}
              strokeOpacity={0.65}
            />
            <text
              textAnchor="middle"
              dominantBaseline="central"
              fontSize="7.5"
              fontFamily="JetBrains Mono, monospace"
              fontWeight="600"
              fill={b.color}
            >
              {b.label}
            </text>
          </g>
        ))}

        {/* Depth-Sorted 3D Nodes with Clickable Frosted Label Pills */}
        {sortedNodes.map((node) => {
          const p = projected[node.id];
          if (!p) return null;

          const r = getBaseRadius(node) * Math.max(0.62, Math.min(1.36, p.scale));
          const isSelected = node.id === selectedNodeId;
          const isHovered = node.id === hoveredId;
          const isCited = node.kind === "file" && citedFilePaths.has(node.path);
          const matched =
            !searchLower ||
            node.label.toLowerCase().includes(searchLower) ||
            node.path.toLowerCase().includes(searchLower) ||
            node.symbols.some((s) => s.name.toLowerCase().includes(searchLower));
          const depthFade = Math.max(0.5, Math.min(1, 0.74 + p.z / 760));
          const dimmed = Boolean(
            (activeId && !connectedSet.has(node.id)) || (searchLower && !matched),
          );

          const langColor = LANG_COLOR[node.language] ?? "#9db1c7";
          const ringStroke = isSelected
            ? "#ffffff"
            : isCited
              ? "#34d399"
              : isHovered
                ? "#7dd3fc"
                : node.kind === "repo"
                  ? "#e2eeff"
                  : node.kind === "route"
                    ? "rgba(235, 242, 250, 0.85)"
                    : node.is_entry_point
                      ? "#7dd3fc"
                      : "rgba(196, 218, 242, 0.42)";

          const shortLabel =
            node.label.length > 22 ? `${node.label.slice(0, 20)}..` : node.label;
          const pillW = Math.max(46, shortLabel.length * 6.5 + 14);
          const pillY = r + 6;

          return (
            <g
              key={node.id}
              data-web-node={node.id}
              transform={`translate(${p.x.toFixed(1)}, ${p.y.toFixed(1)})`}
              className={`web-node web-node-${node.kind} ${isSelected ? "is-selected" : ""}`}
              style={{ opacity: dimmed ? 0.25 : depthFade }}
              onPointerEnter={() => setHoveredId(node.id)}
              onPointerLeave={() => setHoveredId((curr) => (curr === node.id ? null : curr))}
              onClick={(e) => {
                e.stopPropagation();
                focusNode(node);
              }}
            >
              {(isSelected || isCited || isHovered) && (
                <circle
                  r={r + (isSelected ? 9 : 6)}
                  fill="none"
                  stroke={isCited && !isSelected ? "#34d399" : "#7dd3fc"}
                  strokeWidth={isSelected ? 1.7 : 1.1}
                  strokeOpacity={isSelected ? 0.92 : 0.62}
                  pointerEvents="none"
                />
              )}

              {node.kind === "route" ? (
                <rect
                  x={-r}
                  y={-r * 0.68}
                  width={r * 2}
                  height={r * 1.36}
                  rx={6}
                  fill="rgba(16, 22, 31, 0.94)"
                  stroke={ringStroke}
                  strokeWidth={isSelected ? 2 : 1.25}
                />
              ) : node.kind === "dir" ? (
                <polygon
                  points={`0,${-r} ${r * 0.88},${-r * 0.48} ${r * 0.88},${r * 0.48} 0,${r} ${-r * 0.88},${r * 0.48} ${-r * 0.88},${-r * 0.48}`}
                  fill="url(#web3d-node-glass)"
                  stroke={ringStroke}
                  strokeWidth={isSelected ? 2 : 1.3}
                />
              ) : (
                <circle
                  r={r}
                  fill={node.kind === "repo" ? "url(#web3d-core-grad)" : "url(#web3d-node-glass)"}
                  stroke={ringStroke}
                  strokeWidth={isSelected || node.kind === "repo" ? 2.1 : 1.35}
                />
              )}

              {node.kind === "file" && (
                <circle
                  r={Math.max(3.2, Math.min(5.8, r * 0.3))}
                  fill={isCited ? "#34d399" : langColor}
                  pointerEvents="none"
                />
              )}
              {node.kind === "dir" && (
                <circle r={Math.max(2.8, r * 0.22)} fill="#c2d4e7" opacity={0.92} pointerEvents="none" />
              )}
              {node.kind === "repo" && (
                <polygon
                  points={`0,${-r * 0.34} ${r * 0.34},0 0,${r * 0.34} ${-r * 0.34},0`}
                  fill="#090b0f"
                  opacity={0.86}
                  pointerEvents="none"
                />
              )}
              {node.kind === "route" && (
                <circle r={Math.max(2.5, r * 0.24)} fill="#f0f7ff" pointerEvents="none" />
              )}

              {/* Clickable frosted label pill so filename clicks open the drawer */}
              <g transform={`translate(0, ${pillY})`}>
                <rect
                  x={-pillW / 2}
                  y={0}
                  width={pillW}
                  height={17}
                  rx={8.5}
                  fill={isSelected ? "rgba(22, 34, 49, 0.96)" : "rgba(10, 14, 21, 0.86)"}
                  stroke={isSelected ? "rgba(125, 211, 252, 0.7)" : isHovered ? "rgba(210, 226, 244, 0.38)" : "rgba(206, 222, 240, 0.14)"}
                  strokeWidth={0.85}
                />
                <text
                  y={8.5}
                  textAnchor="middle"
                  dominantBaseline="central"
                  className={`web-node-pill-text web-node-label-${node.kind}`}
                >
                  {shortLabel}
                </text>
              </g>
            </g>
          );
        })}
      </svg>

      {loading && (
        <div className="web-loading-pill">
          <RefreshCw size={13} className="spin" />
          <span>Mapping 3D repository web...</span>
        </div>
      )}

      {/* Floating Hover Insight Bar (plain-English role & connections) */}
      {hoveredSummary && (
        <div data-liquid-card="web-insight" className="web-insight-bar" role="status">
          <div className="web-insight-head">
            <span className="pill pill-kind">{hoveredSummary.role}</span>
            <strong className="mono">{hoveredSummary.node.path || hoveredSummary.node.label}</strong>
            {hoveredSummary.topSymbol && (
              <span className="mono-dim">fn {hoveredSummary.topSymbol}()</span>
            )}
          </div>
          <div className="web-insight-links">
            {hoveredSummary.incoming.length > 0 && (
              <span>
                <em className="insight-key">In:</em> {hoveredSummary.incoming.join(", ")}
              </span>
            )}
            {hoveredSummary.outgoing.length > 0 && (
              <span>
                <em className="insight-key">Out:</em> {hoveredSummary.outgoing.join(", ")}
              </span>
            )}
            <span className="insight-cta">Click to inspect &amp; ask</span>
          </div>
        </div>
      )}

      {/* Bottom-left colored thread legend */}
      <div data-liquid-card="web-legend" className="web-legend-pill">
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
          <i className="dot" style={{ background: "#f0f7ff" }} />
          Routes
        </span>
        {trimmedGraph?.truncated && (
          <span className="web-legend-note">Top {MAX_RENDERED_NODES} nodes</span>
        )}
      </div>

      {/* Bottom-right 3D camera controls */}
      <div data-liquid-card="web-zoom" className="web-zoom-controls">
        <span className="web-hint-pill">Drag to orbit · Click node</span>
        <button
          type="button"
          className="web-zoom-btn"
          onClick={() => {
            camRef.current.targetDistance = Math.min(1480, camRef.current.targetDistance * 1.16);
          }}
          title="Zoom out"
          aria-label="Zoom out"
        >
          <Minus size={14} />
        </button>
        <span className="web-zoom-readout">{zoomPercent}%</span>
        <button
          type="button"
          className="web-zoom-btn"
          onClick={() => {
            camRef.current.targetDistance = Math.max(520, camRef.current.targetDistance * 0.86);
          }}
          title="Zoom in"
          aria-label="Zoom in"
        >
          <Plus size={14} />
        </button>
        <button
          type="button"
          className="web-zoom-btn"
          onClick={resetCamera}
          title="Reset 3D camera"
          aria-label="Reset 3D camera"
        >
          <Maximize2 size={13} />
        </button>
      </div>
    </div>
  );
}
