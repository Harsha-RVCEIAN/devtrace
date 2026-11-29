import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, GitBranch, Maximize2, ZoomIn, ZoomOut } from "lucide-react";
import { fetchAlternatives, fetchEvidence } from "../../api/client";
import { SectionEmpty, SectionError, SectionLoading, fmtDate, statusColor } from "./shared";
import { ProjectTimeline } from "./ProjectTimeline";

const NODE_WIDTH = 228;
const NODE_HEIGHT = 86;
const COL_GAP = 72;
const ROW_GAP = 22;
const PAD_X = 24;
const PAD_Y = 24;

function truncateLabel(text, maxLen) {
  const s = String(text || "");
  return s.length > maxLen ? `${s.slice(0, maxLen - 1)}…` : s;
}

function getStatusBadgeColors(status) {
  if (status === "active") {
    return { fg: "#10b981", bg: "rgba(16, 185, 129, 0.12)", border: "rgba(16, 185, 129, 0.35)" };
  }
  if (status === "proposed") {
    return { fg: "#f59e0b", bg: "rgba(245, 158, 11, 0.12)", border: "rgba(245, 158, 11, 0.35)" };
  }
  if (status === "replaced") {
    return { fg: "#9ca3af", bg: "rgba(156, 163, 175, 0.12)", border: "rgba(156, 163, 175, 0.35)" };
  }
  if (status === "rejected") {
    return { fg: "#ef4444", bg: "rgba(239, 68, 68, 0.12)", border: "rgba(239, 68, 68, 0.35)" };
  }
  return { fg: "#9ca3af", bg: "rgba(156, 163, 175, 0.1)", border: "rgba(156, 163, 175, 0.3)" };
}

/**
 * Compute deterministic node-and-edge layout strictly from persisted `replaced_by_decision_id`.
 * Never infers or fabricates edges. Detects missing targets, self-loops, and cycles safely.
 */
export function buildDecisionGraphLayout(decisions) {
  const list = Array.isArray(decisions) ? decisions : [];
  if (list.length === 0) {
    return {
      nodes: [],
      edges: [],
      warnings: [],
      missingTargets: [],
      cycleNodeIds: new Set(),
      width: 600,
      height: 220,
    };
  }

  const decById = new Map(list.map((d) => [d.decision_id, d]));
  const rawEdges = [];
  const missingTargets = [];
  const warnings = [];
  const selfLoopIds = new Set();

  for (const d of list) {
    const targetId = d.replaced_by_decision_id;
    if (!targetId) continue;

    if (targetId === d.decision_id) {
      selfLoopIds.add(d.decision_id);
      warnings.push(`Invalid self-replacement on "${d.title}" (${String(d.decision_id).slice(0, 8)}…).`);
      continue;
    }

    if (!decById.has(targetId)) {
      missingTargets.push({
        fromId: d.decision_id,
        fromTitle: d.title,
        targetId,
      });
      warnings.push(
        `Decision "${d.title}" references a replacement target that is not present (${String(targetId).slice(0, 8)}…).`
      );
      continue;
    }

    rawEdges.push({
      id: `${d.decision_id}->${targetId}`,
      fromId: d.decision_id,
      toId: targetId,
    });
  }

  // Detect cycles via 3-color DFS so cyclic relationships never cause infinite layout loops
  const outgoingMap = new Map();
  const incomingMap = new Map();
  for (const d of list) {
    outgoingMap.set(d.decision_id, []);
    incomingMap.set(d.decision_id, []);
  }
  for (const e of rawEdges) {
    outgoingMap.get(e.fromId).push(e);
    incomingMap.get(e.toId).push(e);
  }

  const color = new Map(); // 0=unvisited, 1=visiting, 2=done
  const cycleEdgeIds = new Set();
  const cycleNodeIds = new Set(selfLoopIds);

  function dfs(nodeId, stack) {
    color.set(nodeId, 1);
    stack.push(nodeId);
    for (const edge of outgoingMap.get(nodeId) || []) {
      const nextState = color.get(edge.toId) || 0;
      if (nextState === 1) {
        cycleEdgeIds.add(edge.id);
        const startIdx = stack.indexOf(edge.toId);
        for (let i = startIdx; i < stack.length; i += 1) {
          cycleNodeIds.add(stack[i]);
        }
      } else if (nextState === 0) {
        dfs(edge.toId, stack);
      }
    }
    stack.pop();
    color.set(nodeId, 2);
  }

  for (const d of list) {
    if ((color.get(d.decision_id) || 0) === 0) {
      dfs(d.decision_id, []);
    }
  }

  if (cycleEdgeIds.size > 0) {
    warnings.push(
      `Detected ${cycleEdgeIds.size} circular replacement relationship(s). Circular links are highlighted as invalid and not auto-repaired.`
    );
  }

  // Compute connected components (undirected over valid non-cycle edges) so chains stay visually grouped
  const dagEdges = rawEdges.filter((e) => !cycleEdgeIds.has(e.id));
  const undirected = new Map(list.map((d) => [d.decision_id, new Set()]));
  const dagOut = new Map(list.map((d) => [d.decision_id, []]));
  const dagIn = new Map(list.map((d) => [d.decision_id, []]));
  for (const e of dagEdges) {
    undirected.get(e.fromId).add(e.toId);
    undirected.get(e.toId).add(e.fromId);
    dagOut.get(e.fromId).push(e.toId);
    dagIn.get(e.toId).push(e.fromId);
  }

  const visitedComp = new Set();
  const components = [];
  for (const d of list) {
    if (visitedComp.has(d.decision_id)) continue;
    const comp = [];
    const queue = [d.decision_id];
    visitedComp.add(d.decision_id);
    while (queue.length > 0) {
      const cur = queue.shift();
      comp.push(cur);
      for (const nxt of undirected.get(cur)) {
        if (!visitedComp.has(nxt)) {
          visitedComp.add(nxt);
          queue.push(nxt);
        }
      }
    }
    components.push(comp);
  }

  // Sort multi-node chains first, then standalone nodes deterministically
  components.sort((a, b) => {
    if (a.length > 1 && b.length === 1) return -1;
    if (a.length === 1 && b.length > 1) return 1;
    return b.length - a.length;
  });

  // Assign (col, row) coordinates per component
  const positions = new Map();
  let nextRow = 0;

  for (const comp of components) {
    if (comp.length === 1) {
      positions.set(comp[0], { col: 0, row: nextRow });
      nextRow += 1;
      continue;
    }

    // Topological column assignment inside DAG component
    const inDeg = new Map(comp.map((id) => [id, 0]));
    for (const id of comp) {
      for (const toId of dagOut.get(id)) {
        inDeg.set(toId, (inDeg.get(toId) || 0) + 1);
      }
    }
    const colMap = new Map(comp.map((id) => [id, 0]));
    const topoQueue = comp.filter((id) => inDeg.get(id) === 0);
    const processed = new Set();
    while (topoQueue.length > 0) {
      const cur = topoQueue.shift();
      processed.add(cur);
      const curCol = colMap.get(cur) || 0;
      for (const toId of dagOut.get(cur)) {
        colMap.set(toId, Math.max(colMap.get(toId) || 0, curCol + 1));
        inDeg.set(toId, inDeg.get(toId) - 1);
        if (inDeg.get(toId) === 0) topoQueue.push(toId);
      }
    }
    for (const id of comp) {
      if (!processed.has(id)) colMap.set(id, 0);
    }

    const byCol = new Map();
    for (const id of comp) {
      const c = colMap.get(id) || 0;
      if (!byCol.has(c)) byCol.set(c, []);
      byCol.get(c).push(id);
    }

    let maxRowsInComp = 1;
    for (const [c, ids] of byCol.entries()) {
      maxRowsInComp = Math.max(maxRowsInComp, ids.length);
      ids.forEach((id, idx) => {
        positions.set(id, { col: c, row: nextRow + idx });
      });
    }
    nextRow += maxRowsInComp;
  }

  const missingFromIds = new Set(missingTargets.map((m) => m.fromId));
  let maxCol = 0;
  let maxRow = 0;
  const nodes = list.map((d) => {
    const pos = positions.get(d.decision_id) || { col: 0, row: 0 };
    maxCol = Math.max(maxCol, pos.col);
    maxRow = Math.max(maxRow, pos.row);
    const x = PAD_X + pos.col * (NODE_WIDTH + COL_GAP);
    const y = PAD_Y + pos.row * (NODE_HEIGHT + ROW_GAP);
    return {
      id: d.decision_id,
      decision: d,
      col: pos.col,
      row: pos.row,
      x,
      y,
      width: NODE_WIDTH,
      height: NODE_HEIGHT,
      incomingIds: (incomingMap.get(d.decision_id) || []).map((e) => e.fromId),
      outgoingId:
        d.replaced_by_decision_id && decById.has(d.replaced_by_decision_id) && d.replaced_by_decision_id !== d.decision_id
          ? d.replaced_by_decision_id
          : null,
      hasMissingTarget: missingFromIds.has(d.decision_id),
      isInCycle: cycleNodeIds.has(d.decision_id),
    };
  });

  const nodeById = new Map(nodes.map((n) => [n.id, n]));
  const edges = rawEdges.map((e) => {
    const src = nodeById.get(e.fromId);
    const dst = nodeById.get(e.toId);
    const isCycleEdge = cycleEdgeIds.has(e.id);

    let x1;
    let y1;
    let x2;
    let y2;
    let path;

    if (!isCycleEdge && dst.x >= src.x) {
      x1 = src.x + src.width;
      y1 = src.y + src.height / 2;
      x2 = dst.x;
      y2 = dst.y + dst.height / 2;
      const midX = (x1 + x2) / 2;
      path = `M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`;
    } else {
      // Back-edge (cycle): arc cleanly over the top so it remains visually distinct
      x1 = src.x + src.width / 2;
      y1 = src.y;
      x2 = dst.x + dst.width / 2;
      y2 = dst.y;
      const arcY = Math.min(y1, y2) - 34;
      path = `M ${x1} ${y1} C ${x1} ${arcY}, ${x2} ${arcY}, ${x2} ${y2}`;
    }

    return {
      ...e,
      isCycleEdge,
      x1,
      y1,
      x2,
      y2,
      path,
    };
  });

  const width = Math.max(540, PAD_X * 2 + (maxCol + 1) * NODE_WIDTH + maxCol * COL_GAP);
  const height = Math.max(180, PAD_Y * 2 + (maxRow + 1) * NODE_HEIGHT + maxRow * ROW_GAP);

  return {
    nodes,
    edges,
    warnings,
    missingTargets,
    cycleNodeIds,
    width,
    height,
  };
}

export function DecisionGraphView({
  decisions,
  decisionsLoading,
  decisionsError,
  timeline,
  timelineLoading,
  timelineError,
}) {
  const [selectedDecisionId, setSelectedDecisionId] = useState(null);
  const [alts, setAlts] = useState(null);
  const [altsError, setAltsError] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const [evidenceError, setEvidenceError] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const dragRef = useRef(null);

  // Cache alternatives and evidence per decision_id for this mounted project
  const cacheRef = useRef({});
  const detailSeqRef = useRef(0);
  const nodeRefs = useRef({});

  const decById = useMemo(
    () => Object.fromEntries((decisions || []).map((d) => [d.decision_id, d])),
    [decisions]
  );

  const graph = useMemo(() => buildDecisionGraphLayout(decisions), [decisions]);

  const activeSelected = selectedDecisionId ? decById[selectedDecisionId] || null : null;
  const selectedNode = activeSelected
    ? graph.nodes.find((n) => n.id === activeSelected.decision_id) || null
    : null;

  const connectedEdgeIds = useMemo(() => {
    const set = new Set();
    if (!selectedDecisionId) return set;
    for (const e of graph.edges) {
      if (e.fromId === selectedDecisionId || e.toId === selectedDecisionId) {
        set.add(e.id);
      }
    }
    return set;
  }, [graph.edges, selectedDecisionId]);

  const connectedNodeIds = useMemo(() => {
    const set = new Set();
    if (!selectedDecisionId) return set;
    set.add(selectedDecisionId);
    for (const e of graph.edges) {
      if (e.fromId === selectedDecisionId) set.add(e.toId);
      if (e.toId === selectedDecisionId) set.add(e.fromId);
    }
    return set;
  }, [graph.edges, selectedDecisionId]);

  useEffect(() => {
    return () => {
      detailSeqRef.current += 1;
    };
  }, []);

  const handleSelectDecision = async (d) => {
    if (!d?.decision_id) return;
    const seq = ++detailSeqRef.current;
    setSelectedDecisionId(d.decision_id);
    setAltsError(null);
    setEvidenceError(null);

    const cached = cacheRef.current[d.decision_id];
    if (cached) {
      setAlts(cached.alts);
      setEvidence(cached.evidence);
      setDetailLoading(false);
      return;
    }

    setAlts(null);
    setEvidence(null);
    setDetailLoading(true);
    try {
      const [altsRes, evRes] = await Promise.allSettled([
        fetchAlternatives(d.decision_id),
        fetchEvidence(d.decision_id),
      ]);
      if (detailSeqRef.current !== seq) return;

      const loadedAlts = altsRes.status === "fulfilled" ? altsRes.value : [];
      const loadedEv = evRes.status === "fulfilled" ? evRes.value : [];

      if (altsRes.status === "rejected") {
        setAltsError(altsRes.reason?.message || "Failed to load alternatives.");
      }
      if (evRes.status === "rejected") {
        setEvidenceError(evRes.reason?.message || "Failed to load evidence.");
      }
      if (altsRes.status === "fulfilled" && evRes.status === "fulfilled") {
        cacheRef.current[d.decision_id] = { alts: loadedAlts, evidence: loadedEv };
      }

      setAlts(altsRes.status === "fulfilled" ? loadedAlts : null);
      setEvidence(evRes.status === "fulfilled" ? loadedEv : null);
    } finally {
      if (detailSeqRef.current === seq) {
        setDetailLoading(false);
      }
    }
  };

  const handleNodeKeyDown = (e, node, idx) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      handleSelectDecision(node.decision);
      return;
    }
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      e.preventDefault();
      const targetId =
        e.key === "ArrowRight" && node.outgoingId
          ? node.outgoingId
          : graph.nodes[(idx + 1) % graph.nodes.length]?.id;
      if (targetId && nodeRefs.current[targetId]?.focus) {
        nodeRefs.current[targetId].focus();
      }
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      const targetId =
        e.key === "ArrowLeft" && node.incomingIds.length > 0
          ? node.incomingIds[0]
          : graph.nodes[(idx - 1 + graph.nodes.length) % graph.nodes.length]?.id;
      if (targetId && nodeRefs.current[targetId]?.focus) {
        nodeRefs.current[targetId].focus();
      }
    }
  };

  const handleResetView = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };

  const handleMouseDown = (e) => {
    if (e.target.closest?.(".dt-graph-node")) return;
    dragRef.current = { startX: e.clientX, startY: e.clientY, origX: pan.x, origY: pan.y };
  };

  const handleMouseMove = (e) => {
    if (!dragRef.current) return;
    setPan({
      x: dragRef.current.origX + (e.clientX - dragRef.current.startX),
      y: dragRef.current.origY + (e.clientY - dragRef.current.startY),
    });
  };

  const handleMouseUp = () => {
    dragRef.current = null;
  };

  const replacerDecision =
    activeSelected?.replaced_by_decision_id
      ? decById[activeSelected.replaced_by_decision_id] || null
      : null;

  const replacedByThis = activeSelected
    ? (decisions || []).filter((d) => d.replaced_by_decision_id === activeSelected.decision_id)
    : [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
      {/* Visual Decision Graph Canvas + Decision Detail Panel */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 360px), 1fr))",
          gap: "16px",
          alignItems: "start",
        }}
      >
        {/* Interactive Node-and-Edge SVG Graph */}
        <section
          aria-label="Decision replacement graph"
          style={{
            background: "var(--bg-surface)",
            border: "1px solid var(--border-subtle)",
            borderRadius: "8px",
            padding: "14px 16px",
            gridColumn: "span 1",
          }}
        >
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "8px",
              flexWrap: "wrap",
              marginBottom: "10px",
            }}
          >
            <h3
              style={{
                fontSize: "12px",
                fontWeight: 600,
                color: "var(--text-secondary)",
                textTransform: "uppercase",
                letterSpacing: "0.05em",
                display: "flex",
                alignItems: "center",
                gap: "6px",
              }}
            >
              <GitBranch size={13} />
              Decision Graph ({graph.nodes.length} node{graph.nodes.length !== 1 ? "s" : ""}, {graph.edges.length} edge
              {graph.edges.length !== 1 ? "s" : ""})
            </h3>

            {graph.nodes.length > 0 && (
              <div style={{ display: "flex", alignItems: "center", gap: "4px" }}>
                <button
                  type="button"
                  className="dt-focus-ring"
                  aria-label="Zoom out graph"
                  onClick={() => setZoom((z) => Math.max(0.6, Number((z - 0.15).toFixed(2))))}
                  style={{
                    padding: "4px 6px",
                    borderRadius: "4px",
                    border: "1px solid var(--border-subtle)",
                    background: "var(--bg-app)",
                    color: "var(--text-secondary)",
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                  }}
                >
                  <ZoomOut size={13} />
                </button>
                <span style={{ fontSize: "11px", color: "var(--text-muted)", minWidth: "38px", textAlign: "center" }}>
                  {Math.round(zoom * 100)}%
                </span>
                <button
                  type="button"
                  className="dt-focus-ring"
                  aria-label="Zoom in graph"
                  onClick={() => setZoom((z) => Math.min(1.5, Number((z + 0.15).toFixed(2))))}
                  style={{
                    padding: "4px 6px",
                    borderRadius: "4px",
                    border: "1px solid var(--border-subtle)",
                    background: "var(--bg-app)",
                    color: "var(--text-secondary)",
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                  }}
                >
                  <ZoomIn size={13} />
                </button>
                <button
                  type="button"
                  className="dt-focus-ring"
                  aria-label="Reset graph view"
                  onClick={handleResetView}
                  style={{
                    padding: "4px 8px",
                    borderRadius: "4px",
                    border: "1px solid var(--border-subtle)",
                    background: "var(--bg-app)",
                    color: "var(--text-secondary)",
                    fontSize: "11px",
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "4px",
                  }}
                >
                  <Maximize2 size={12} />
                  Fit
                </button>
              </div>
            )}
          </div>

          {graph.warnings.length > 0 && (
            <div
              role="alert"
              style={{
                marginBottom: "10px",
                padding: "8px 10px",
                borderRadius: "6px",
                background: "rgba(245, 158, 11, 0.08)",
                border: "1px solid rgba(245, 158, 11, 0.3)",
                color: "#f59e0b",
                fontSize: "12px",
                display: "flex",
                flexDirection: "column",
                gap: "4px",
              }}
            >
              {graph.warnings.map((w, i) => (
                <div key={i} style={{ display: "flex", alignItems: "flex-start", gap: "6px" }}>
                  <AlertTriangle size={13} style={{ flexShrink: 0, marginTop: "2px" }} />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          {decisionsLoading ? (
            <SectionLoading label="Loading decisions…" />
          ) : decisionsError ? (
            <SectionError message={decisionsError} />
          ) : graph.nodes.length === 0 ? (
            <SectionEmpty label="No decisions recorded for this project yet." />
          ) : (
            <div>
              <div
                style={{
                  fontSize: "11px",
                  color: "var(--text-muted)",
                  marginBottom: "8px",
                  display: "flex",
                  justifyContent: "space-between",
                  flexWrap: "wrap",
                  gap: "6px",
                }}
              >
                <span>Direction: Old decision → Replacing decision</span>
                <span>Click or press Enter/Space on a node to inspect</span>
              </div>

              <div
                onMouseDown={handleMouseDown}
                onMouseMove={handleMouseMove}
                onMouseUp={handleMouseUp}
                onMouseLeave={handleMouseUp}
                style={{
                  width: "100%",
                  overflow: "auto",
                  maxHeight: "460px",
                  background: "var(--bg-app)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "6px",
                  cursor: dragRef.current ? "grabbing" : "grab",
                }}
              >
                <svg
                  role="img"
                  aria-label="Engineering decision replacement graph"
                  width={Math.round(graph.width * zoom)}
                  height={Math.round(graph.height * zoom)}
                  viewBox={`0 0 ${graph.width} ${graph.height}`}
                  style={{ display: "block", minWidth: "100%" }}
                >
                  <defs>
                    <marker
                      id="dt-arrow-default"
                      markerWidth="8"
                      markerHeight="8"
                      refX="7"
                      refY="4"
                      orient="auto"
                    >
                      <path d="M 0 1 L 7 4 L 0 7 z" fill="#6b7280" />
                    </marker>
                    <marker
                      id="dt-arrow-active"
                      markerWidth="8"
                      markerHeight="8"
                      refX="7"
                      refY="4"
                      orient="auto"
                    >
                      <path d="M 0 1 L 7 4 L 0 7 z" fill="#6366f1" />
                    </marker>
                    <marker
                      id="dt-arrow-cycle"
                      markerWidth="8"
                      markerHeight="8"
                      refX="7"
                      refY="4"
                      orient="auto"
                    >
                      <path d="M 0 1 L 7 4 L 0 7 z" fill="#ef4444" />
                    </marker>
                  </defs>

                  <g transform={`translate(${pan.x}, ${pan.y})`}>
                    {/* Directed replacement edges */}
                    {graph.edges.map((edge) => {
                      const isConnected = connectedEdgeIds.has(edge.id);
                      const strokeColor = edge.isCycleEdge
                        ? "#ef4444"
                        : isConnected
                        ? "#6366f1"
                        : "#4b5563";
                      const markerId = edge.isCycleEdge
                        ? "url(#dt-arrow-cycle)"
                        : isConnected
                        ? "url(#dt-arrow-active)"
                        : "url(#dt-arrow-default)";

                      return (
                        <path
                          key={edge.id}
                          data-edge-id={edge.id}
                          data-edge-cycle={edge.isCycleEdge ? "true" : "false"}
                          d={edge.path}
                          fill="none"
                          stroke={strokeColor}
                          strokeWidth={isConnected ? 2.2 : 1.5}
                          strokeDasharray={edge.isCycleEdge ? "5 4" : undefined}
                          opacity={!selectedDecisionId || isConnected ? 0.95 : 0.4}
                          markerEnd={markerId}
                        />
                      );
                    })}

                    {/* Selectable decision nodes */}
                    {graph.nodes.map((node, idx) => {
                      const d = node.decision;
                      const isSelected = selectedDecisionId === node.id;
                      const isNeighbor = connectedNodeIds.has(node.id);
                      const badge = getStatusBadgeColors(d.status);
                      const dateLabel = d.decided_at ? fmtDate(d.decided_at) : "Undated";
                      const indicator = node.isInCycle
                        ? "Circular link"
                        : node.hasMissingTarget
                        ? "Missing target"
                        : node.outgoingId
                        ? "Replaced →"
                        : node.incomingIds.length > 0
                        ? "← Replaces prior"
                        : "";

                      return (
                        <g
                          key={node.id}
                          ref={(el) => {
                            if (el) nodeRefs.current[node.id] = el;
                          }}
                          className="dt-graph-node"
                          role="button"
                          tabIndex={0}
                          aria-pressed={isSelected}
                          aria-label={`${d.title}, status ${d.status}, ${d.decision_type || "decision"}, ${dateLabel}`}
                          data-node-id={node.id}
                          transform={`translate(${node.x}, ${node.y})`}
                          opacity={!selectedDecisionId || isNeighbor ? 1 : 0.72}
                          onClick={() => handleSelectDecision(d)}
                          onKeyDown={(e) => handleNodeKeyDown(e, node, idx)}
                        >
                          <title>{`${d.title} (${d.status})`}</title>
                          <rect
                            className="dt-graph-node-rect"
                            x={0}
                            y={0}
                            width={node.width}
                            height={node.height}
                            rx={6}
                            fill={isSelected ? "#1a1e2b" : "#141721"}
                            stroke={
                              isSelected
                                ? "#6366f1"
                                : node.isInCycle || node.hasMissingTarget
                                ? "#f59e0b"
                                : "#2c3347"
                            }
                            strokeWidth={isSelected ? 2 : 1}
                          />

                          {/* Status dot & status text */}
                          <circle cx={14} cy={17} r={4} fill={badge.fg} />
                          <text
                            x={24}
                            y={21}
                            fill={badge.fg}
                            fontSize="10.5"
                            fontWeight="600"
                            fontFamily="var(--font-mono)"
                          >
                            {String(d.status || "").toUpperCase()}
                          </text>
                          <text
                            x={node.width - 12}
                            y={21}
                            textAnchor="end"
                            fill="#9ca3af"
                            fontSize="10.5"
                          >
                            {dateLabel}
                          </text>

                          {/* Decision title */}
                          <text
                            x={12}
                            y={44}
                            fill="#f3f4f6"
                            fontSize="12.5"
                            fontWeight="600"
                          >
                            {truncateLabel(d.title, 26)}
                          </text>

                          {/* Decision type & replacement indicator */}
                          <text x={12} y={66} fill="#9ca3af" fontSize="11">
                            {truncateLabel(d.decision_type || "decision", 16)}
                          </text>
                          {indicator && (
                            <text
                              x={node.width - 12}
                              y={66}
                              textAnchor="end"
                              fill={node.isInCycle || node.hasMissingTarget ? "#f59e0b" : "#9ca3af"}
                              fontSize="10.5"
                            >
                              {indicator}
                            </text>
                          )}
                        </g>
                      );
                    })}
                  </g>
                </svg>
              </div>
            </div>
          )}
        </section>

        {/* Right: Decision Detail Panel */}
        <section
          aria-label="Selected decision details"
          style={{
            background: "var(--bg-surface)",
            border: "1px solid var(--border-subtle)",
            borderRadius: "8px",
            padding: "14px 16px",
          }}
        >
          <h3
            style={{
              fontSize: "12px",
              fontWeight: 600,
              marginBottom: "10px",
              color: "var(--text-secondary)",
              textTransform: "uppercase",
              letterSpacing: "0.05em",
            }}
          >
            Decision Detail
          </h3>

          {!activeSelected ? (
            <div style={{ color: "var(--text-muted)", fontSize: "13px" }}>
              Select a node in the Decision Graph to inspect its rationale, replacement links, alternatives, and evidence.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
              <div>
                <div style={{ fontSize: "15px", fontWeight: 700 }}>{activeSelected.title}</div>
                <div style={{ fontSize: "12px", color: "var(--text-secondary)", marginTop: "4px" }}>
                  {activeSelected.description}
                </div>
                {activeSelected.reason_text ? (
                  <div style={{ fontSize: "12px", color: "var(--text-muted)", marginTop: "6px", fontStyle: "italic" }}>
                    Rationale ({activeSelected.reason_source_type || "UNKNOWN"}): {activeSelected.reason_text}
                  </div>
                ) : (
                  <div style={{ fontSize: "12px", color: "var(--text-muted)", marginTop: "6px" }}>
                    Rationale: Not recorded ({activeSelected.reason_source_type || "UNKNOWN"})
                  </div>
                )}
                <div style={{ display: "flex", gap: "10px", marginTop: "8px", flexWrap: "wrap", alignItems: "center" }}>
                  <span style={{ fontSize: "11px", color: statusColor(activeSelected.status), fontWeight: 600 }}>
                    {activeSelected.status}
                  </span>
                  <span style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                    {activeSelected.decision_type}
                  </span>
                  <span style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                    {activeSelected.decided_at ? fmtDate(activeSelected.decided_at) : "Undated"}
                  </span>
                </div>
              </div>

              {/* Replacement Relationships & Connected Navigation */}
              <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
                <div
                  style={{
                    fontSize: "11px",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    textTransform: "uppercase",
                    letterSpacing: "0.04em",
                  }}
                >
                  Replacement Relationships
                </div>

                {replacerDecision ? (
                  <button
                    type="button"
                    className="dt-focus-ring"
                    onClick={() => handleSelectDecision(replacerDecision)}
                    style={{
                      textAlign: "left",
                      padding: "6px 10px",
                      borderRadius: "4px",
                      border: "1px solid var(--border-subtle)",
                      background: "var(--bg-app)",
                      color: "var(--text-main)",
                      fontSize: "12px",
                      cursor: "pointer",
                    }}
                  >
                    Replaced by → <strong>{replacerDecision.title}</strong> ({replacerDecision.status})
                  </button>
                ) : activeSelected.replaced_by_decision_id ? (
                  <div
                    role="alert"
                    style={{
                      padding: "6px 10px",
                      borderRadius: "4px",
                      border: "1px solid rgba(245, 158, 11, 0.3)",
                      background: "rgba(245, 158, 11, 0.08)",
                      color: "#f59e0b",
                      fontSize: "12px",
                    }}
                  >
                    {activeSelected.replaced_by_decision_id === activeSelected.decision_id
                      ? "Invalid self-replacement reference."
                      : `Replaced by: target unavailable (${String(activeSelected.replaced_by_decision_id).slice(0, 8)}…)`}
                  </div>
                ) : null}

                {replacedByThis.length > 0 &&
                  replacedByThis.map((prior) => (
                    <button
                      key={prior.decision_id}
                      type="button"
                      className="dt-focus-ring"
                      onClick={() => handleSelectDecision(prior)}
                      style={{
                        textAlign: "left",
                        padding: "6px 10px",
                        borderRadius: "4px",
                        border: "1px solid var(--border-subtle)",
                        background: "var(--bg-app)",
                        color: "var(--text-main)",
                        fontSize: "12px",
                        cursor: "pointer",
                      }}
                    >
                      Replaces ← <strong>{prior.title}</strong> ({prior.status})
                    </button>
                  ))}

                {!activeSelected.replaced_by_decision_id && replacedByThis.length === 0 && (
                  <div style={{ fontSize: "12px", color: "var(--text-muted)", fontStyle: "italic" }}>
                    No replacement links recorded.
                  </div>
                )}

                {selectedNode?.isInCycle && (
                  <div style={{ fontSize: "11px", color: "#ef4444" }}>
                    Warning: this decision participates in a circular replacement relationship.
                  </div>
                )}
              </div>

              {/* Alternatives (independent loading / error / empty states) */}
              <div>
                <div
                  style={{
                    fontSize: "11px",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    textTransform: "uppercase",
                    letterSpacing: "0.04em",
                    marginBottom: "5px",
                  }}
                >
                  Alternatives
                </div>
                {detailLoading && alts === null && !altsError ? (
                  <SectionLoading label="Loading alternatives…" />
                ) : altsError ? (
                  <SectionError message={altsError} />
                ) : alts && alts.length > 0 ? (
                  <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                    {alts.map((a) => (
                      <div
                        key={a.alternative_id}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: "8px",
                          padding: "6px 8px",
                          borderRadius: "4px",
                          background: "var(--bg-app)",
                          border: "1px solid var(--border-subtle)",
                        }}
                      >
                        <span style={{ fontSize: "12px", flex: 1 }}>{a.description}</span>
                        <span
                          style={{
                            fontSize: "11px",
                            color:
                              a.selection_status === "selected"
                                ? "#10b981"
                                : a.selection_status === "rejected"
                                ? "#ef4444"
                                : "var(--text-muted)",
                            fontWeight: 600,
                          }}
                        >
                          {a.selection_status}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div style={{ fontSize: "12px", color: "var(--text-muted)", fontStyle: "italic" }}>
                    No alternatives recorded.
                  </div>
                )}
              </div>

              {/* Evidence (independent loading / error / empty states) */}
              <div>
                <div
                  style={{
                    fontSize: "11px",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    textTransform: "uppercase",
                    letterSpacing: "0.04em",
                    marginBottom: "5px",
                  }}
                >
                  Evidence
                </div>
                {detailLoading && evidence === null && !evidenceError ? (
                  <SectionLoading label="Loading evidence…" />
                ) : evidenceError ? (
                  <SectionError message={evidenceError} />
                ) : evidence && evidence.length > 0 ? (
                  <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                    {evidence.map((ev) => {
                      const storedQuote = ev.quote || ev.quotation || ev.excerpt || null;
                      return (
                        <div
                          key={ev.evidence_id}
                          style={{
                            display: "flex",
                            flexDirection: "column",
                            gap: "3px",
                            padding: "6px 8px",
                            borderRadius: "4px",
                            background: "var(--bg-app)",
                            border: "1px solid var(--border-subtle)",
                          }}
                        >
                          <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                            <span style={{ fontSize: "11px", color: "var(--text-muted)", fontWeight: 600 }}>
                              {ev.evidence_type}
                            </span>
                            <span
                              style={{
                                fontSize: "12px",
                                flex: 1,
                                wordBreak: "break-all",
                              }}
                            >
                              {ev.source_reference}
                            </span>
                          </div>
                          {storedQuote && (
                            <blockquote
                              style={{
                                margin: "2px 0 0",
                                paddingLeft: "8px",
                                borderLeft: "2px solid var(--border-strong)",
                                fontSize: "12px",
                                color: "var(--text-secondary)",
                                fontStyle: "italic",
                              }}
                            >
                              {storedQuote}
                            </blockquote>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div style={{ fontSize: "12px", color: "var(--text-muted)", fontStyle: "italic" }}>
                    No evidence recorded.
                  </div>
                )}
              </div>
            </div>
          )}
        </section>
      </div>

      {/* Preserved Project Timeline */}
      <section
        style={{
          background: "var(--bg-surface)",
          border: "1px solid var(--border-subtle)",
          borderRadius: "8px",
          padding: "14px 16px",
        }}
      >
        <h3
          style={{
            fontSize: "12px",
            fontWeight: 600,
            marginBottom: "10px",
            color: "var(--text-secondary)",
            textTransform: "uppercase",
            letterSpacing: "0.05em",
          }}
        >
          Project Timeline
        </h3>
        <ProjectTimeline
          timeline={timeline}
          loading={timelineLoading}
          error={timelineError}
          maxItems={30}
          maxHeight="260px"
        />
      </section>
    </div>
  );
}
