/**
 * frontend/src/components/workspace/ProvenanceMap.jsx
 *
 * "Map" view: folders/files on the left, decisions on the right.
 *
 * Three things keep it readable when many files link to many decisions:
 *   1. Edge bundling by folder: a collapsed folder draws ONE edge per decision
 *      (thicker, labelled with the file count) instead of one per file.
 *      Click a folder to expand it into its files.
 *   2. Crossing reduction: rows on both sides are ordered with the barycenter
 *      heuristic (graphModel.orderForMap), so connected nodes sit near each other.
 *   3. Focus: hovering or selecting a node fades everything not connected to it.
 */

import React, { useMemo, useState } from "react";
import { ReactFlow, Background, Controls, Handle, Position, MarkerType } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Folder, FolderOpen, FileCode2, GitBranch, X } from "lucide-react";
import { orderForMap } from "./graphModel";
import { sourceColor, SOURCE_LABELS, fmtDate } from "./shared";
import { DecisionDetails } from "./DecisionDetails";

const LEFT_X = 0;
const FILE_X = 34;
const RIGHT_X = 560;
const FOLDER_H = 54;
const FILE_H = 38;
const DECISION_H = 78;
const GAP = 12;

function FolderNode({ data }) {
  return (
    <div
      style={{
        width: 250,
        height: FOLDER_H - 6,
        padding: "7px 11px",
        borderRadius: 8,
        background: "#161b26",
        border: `1.5px solid ${data.highlight ? "#818cf8" : "#2d3548"}`,
        color: "#f3f4f6",
        opacity: data.dim ? 0.18 : 1,
        cursor: "pointer",
      }}
    >
      <Handle type="source" position={Position.Right} style={{ background: "#6366f1", width: 6, height: 6 }} />
      <div style={{ display: "flex", alignItems: "center", gap: 7 }}>
        {data.expanded ? <FolderOpen size={14} color="#818cf8" /> : <Folder size={14} color="#818cf8" />}
        <span className="font-mono" style={{ fontSize: 11.5, fontWeight: 700, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {data.label}
        </span>
      </div>
      <div style={{ fontSize: 10.5, color: "#9ca3af", marginTop: 3 }}>
        {data.linked}/{data.total} files linked · {data.expanded ? "click to collapse" : "click to expand"}
      </div>
    </div>
  );
}

function FileNode({ data }) {
  return (
    <div
      style={{
        width: 216,
        height: FILE_H - 6,
        padding: "6px 10px",
        borderRadius: 7,
        background: "#111520",
        border: `1.5px solid ${data.highlight ? "#818cf8" : data.linked ? "rgba(16,185,129,0.5)" : "rgba(245,158,11,0.35)"}`,
        color: "#f3f4f6",
        opacity: data.dim ? 0.18 : 1,
        display: "flex",
        alignItems: "center",
        gap: 6,
        cursor: "pointer",
      }}
    >
      <Handle type="source" position={Position.Right} style={{ background: "#10b981", width: 6, height: 6 }} />
      <FileCode2 size={12} color={data.linked ? "#34d399" : "#fbbf24"} style={{ flexShrink: 0 }} />
      <span className="font-mono" style={{ fontSize: 11, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
        {data.label}
      </span>
      {data.pending && <span title="Not committed yet" style={{ color: "#f59e0b", fontSize: 10 }}>●</span>}
    </div>
  );
}

function DecisionNode({ data }) {
  const d = data.decision;
  const col = sourceColor(d.source);
  return (
    <div
      style={{
        width: 290,
        height: DECISION_H - 6,
        padding: "8px 12px",
        borderRadius: 8,
        background: "#151a28",
        border: `1.5px solid ${data.highlight ? "#818cf8" : col}`,
        color: "#f3f4f6",
        opacity: data.dim ? 0.18 : 1,
        cursor: "pointer",
        overflow: "hidden",
      }}
    >
      <Handle type="target" position={Position.Left} style={{ background: col, width: 6, height: 6 }} />
      <div style={{ display: "flex", alignItems: "center", gap: 5, fontSize: 9.5, fontWeight: 700, color: col, textTransform: "uppercase" }}>
        <GitBranch size={10} /> {d.decision_type} · {SOURCE_LABELS[d.source] || d.source}
        <span style={{ marginLeft: "auto", color: "#9ca3af", fontWeight: 500, textTransform: "none" }}>
          {data.fileCount} file{data.fileCount === 1 ? "" : "s"}
        </span>
      </div>
      <div
        style={{
          fontSize: 12,
          fontWeight: 600,
          lineHeight: 1.3,
          marginTop: 4,
          overflow: "hidden",
          display: "-webkit-box",
          WebkitLineClamp: 2,
          WebkitBoxOrient: "vertical",
        }}
      >
        {d.title}
      </div>
    </div>
  );
}

const NODE_TYPES = { folderNode: FolderNode, fileNode: FileNode, decisionNode: DecisionNode };

export function ProvenanceMap({ model, decisions, showUnlinked }) {
  const [expanded, setExpanded] = useState(() => new Set());
  const [hovered, setHovered] = useState(null);
  // Clicking a file or decision pins the focus on it; clicking it again unpins.
  const [pinned, setPinned] = useState(null);

  const { nodes, edges } = useMemo(() => {
    const decisionIds = new Set(decisions.map((d) => d.decision_id));

    // Folder -> its files (optionally only linked ones) and folder->decision edge weights.
    const folders = new Map();
    for (const f of model.files.values()) {
      const linkedHere = Array.from(f.decisionIds).filter((id) => decisionIds.has(id));
      if (!showUnlinked && linkedHere.length === 0) continue;
      if (!folders.has(f.folder)) folders.set(f.folder, { files: [], weights: new Map(), linked: 0 });
      const g = folders.get(f.folder);
      g.files.push({ file: f, linkedHere });
      if (linkedHere.length) g.linked += 1;
      for (const id of linkedHere) g.weights.set(id, (g.weights.get(id) || 0) + 1);
    }

    const folderEdges = [];
    for (const [folder, g] of folders) for (const id of g.weights.keys()) folderEdges.push([folder, id]);
    const { left: folderOrder, right: decisionOrder } = orderForMap(
      Array.from(folders.keys()).sort(),
      decisions.map((d) => d.decision_id),
      folderEdges
    );
    const decisionRank = new Map(decisionOrder.map((id, i) => [id, i]));

    const builtNodes = [];
    const builtEdges = [];

    // Right column first: decisions stacked in the crossing-reduced order.
    const decisionById = new Map(decisions.map((d) => [d.decision_id, d]));
    const decisionCentre = new Map();
    decisionOrder.forEach((id, i) => {
      const y = i * (DECISION_H + GAP);
      decisionCentre.set(id, y + DECISION_H / 2);
      const d = decisionById.get(id);
      builtNodes.push({
        id: `dec:${id}`,
        type: "decisionNode",
        position: { x: RIGHT_X, y },
        data: { decision: d, fileCount: d.filePaths.size },
      });
    });

    // Left column: each folder block (folder + its files when expanded) is placed
    // at the average height of the decisions it links to, so its edges run
    // sideways. Blocks keep their order and are pushed down only to avoid overlap.
    let nextFree = 0;
    for (const folder of folderOrder) {
      const g = folders.get(folder);
      const isOpen = expanded.has(folder);
      const linkedIds = Array.from(g.weights.keys());
      const files = isOpen
        ? [...g.files].sort((a, b) => {
            // Files ordered by the position of the decisions they link to (fewer crossings).
            const ra = a.linkedHere.length ? Math.min(...a.linkedHere.map((id) => decisionRank.get(id))) : Infinity;
            const rb = b.linkedHere.length ? Math.min(...b.linkedHere.map((id) => decisionRank.get(id))) : Infinity;
            return ra === rb ? a.file.name.localeCompare(b.file.name) : ra - rb;
          })
        : [];
      const blockHeight = FOLDER_H + files.length * (FILE_H + 6);
      const desiredCentre = linkedIds.length
        ? linkedIds.reduce((sum, id) => sum + decisionCentre.get(id), 0) / linkedIds.length
        : nextFree + blockHeight / 2;
      let y = Math.max(nextFree, desiredCentre - blockHeight / 2);
      nextFree = y + blockHeight + GAP;

      builtNodes.push({
        id: `folder:${folder}`,
        type: "folderNode",
        position: { x: LEFT_X, y },
        data: { label: folder, total: g.files.length, linked: g.linked, expanded: isOpen },
      });
      y += FOLDER_H;

      if (isOpen) {
        for (const { file, linkedHere } of files) {
          builtNodes.push({
            id: `file:${file.path}`,
            type: "fileNode",
            position: { x: FILE_X, y },
            data: { label: file.name, linked: linkedHere.length > 0, pending: file.pending, path: file.path },
          });
          for (const id of linkedHere) {
            builtEdges.push({ id: `e:${file.path}->${id}`, source: `file:${file.path}`, target: `dec:${id}`, weight: 1 });
          }
          y += FILE_H + 6;
        }
      } else {
        for (const [id, count] of g.weights) {
          builtEdges.push({ id: `e:${folder}->${id}`, source: `folder:${folder}`, target: `dec:${id}`, weight: count });
        }
      }
    }

    return { nodes: builtNodes, edges: builtEdges };
  }, [model, decisions, expanded, showUnlinked]);

  // Focus: the hovered node, else the pinned one.
  const focusId = hovered || pinned;

  const { styledNodes, styledEdges } = useMemo(() => {
    const neighbours = new Set();
    if (focusId) {
      neighbours.add(focusId);
      for (const e of edges) {
        if (e.source === focusId) neighbours.add(e.target);
        if (e.target === focusId) neighbours.add(e.source);
      }
    }
    const styledNodes = nodes.map((n) => ({
      ...n,
      data: {
        ...n.data,
        dim: Boolean(focusId) && !neighbours.has(n.id),
        highlight: n.id === pinned || n.id === hovered,
      },
    }));

    const styledEdges = edges.map((e) => {
      const active = focusId && (e.source === focusId || e.target === focusId);
      const faded = focusId && !active;
      const color = active ? "#818cf8" : "#4b5563";
      return {
        id: e.id,
        source: e.source,
        target: e.target,
        type: "default",
        animated: Boolean(active),
        label: e.weight > 1 ? String(e.weight) : undefined,
        labelStyle: { fill: "#cbd5e1", fontSize: 10, fontWeight: 700 },
        labelBgStyle: { fill: "#0a0d14" },
        labelBgPadding: [3, 2],
        markerEnd: { type: MarkerType.ArrowClosed, color, width: 14, height: 14 },
        style: {
          stroke: color,
          strokeWidth: 1.2 + Math.min(e.weight, 8) * 0.45,
          opacity: faded ? 0.06 : active ? 0.95 : 0.4,
        },
      };
    });
    return { styledNodes, styledEdges };
  }, [nodes, edges, focusId, hovered, pinned]);

  const handleNodeClick = (_evt, node) => {
    if (node.type === "folderNode") {
      const folder = node.id.slice("folder:".length);
      setExpanded((prev) => {
        const next = new Set(prev);
        if (next.has(folder)) next.delete(folder);
        else next.add(folder);
        return next;
      });
    } else {
      setPinned((prev) => (prev === node.id ? null : node.id));
    }
  };

  if (nodes.length === 0) {
    return (
      <div style={{ height: "100%", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--text-muted)", fontSize: 13 }}>
        Nothing to map yet.
      </div>
    );
  }

  // Clicking a decision pins it and opens its details panel on the right.
  const pinnedDecision = pinned && pinned.startsWith("dec:") ? model.decisionById.get(pinned.slice(4)) : null;

  return (
    <div style={{ display: "flex", height: "100%" }}>
    <div style={{ flex: 1, minWidth: 0, height: "100%" }}>
    <ReactFlow
      nodes={styledNodes}
      edges={styledEdges}
      nodeTypes={NODE_TYPES}
      onNodeClick={handleNodeClick}
      onNodeMouseEnter={(_e, n) => setHovered(n.id)}
      onNodeMouseLeave={() => setHovered(null)}
      nodesDraggable={false}
      nodesConnectable={false}
      elementsSelectable={false}
      // Start readable at the top and scroll down, instead of shrinking a tall graph to fit.
      defaultViewport={{ x: 40, y: 24, zoom: 0.9 }}
      panOnScroll
      minZoom={0.2}
      maxZoom={1.8}
    >
      <Background color="#1e2433" gap={22} />
      <Controls showInteractive={false} />
    </ReactFlow>
    </div>
    {pinnedDecision && (
      <aside
        style={{
          width: "340px",
          flexShrink: 0,
          height: "100%",
          overflowY: "auto",
          padding: "14px 16px",
          background: "#11151f",
          borderLeft: "1px solid var(--border-subtle)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "10px", fontWeight: 700, textTransform: "uppercase", color: sourceColor(pinnedDecision.source) }}>
          {SOURCE_LABELS[pinnedDecision.source] || pinnedDecision.source} · {pinnedDecision.decision_type}
          <span style={{ marginLeft: "auto", color: "var(--text-muted)", fontWeight: 500, textTransform: "none" }}>
            {fmtDate(pinnedDecision.decided_at)}
          </span>
          <button
            type="button"
            aria-label="Close details"
            onClick={() => setPinned(null)}
            style={{ background: "transparent", border: "none", color: "var(--text-muted)", cursor: "pointer", padding: 0, display: "inline-flex" }}
          >
            <X size={14} />
          </button>
        </div>
        <div style={{ fontSize: "15px", fontWeight: 650, margin: "6px 0 8px", lineHeight: 1.35 }}>{pinnedDecision.title}</div>
        <DecisionDetails decision={pinnedDecision} />
      </aside>
    )}
    </div>
  );
}
