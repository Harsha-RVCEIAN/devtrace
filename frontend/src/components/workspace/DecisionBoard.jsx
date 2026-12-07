/**
 * frontend/src/components/workspace/DecisionBoard.jsx
 *
 * "Decisions" view: one card per decision with the files that implement it
 * listed INSIDE the card (grouped by folder). No edges are drawn, so dozens of
 * files per decision never turn into crossing lines.
 *
 * Many-to-many stays visible: a file used by several decisions shows a "×N"
 * badge, and hovering any file chip highlights every card containing that file
 * and dims the rest.
 */

import React, { useState } from "react";
import { FileCode2, FolderOpen, GitBranch, Clock3 } from "lucide-react";
import { baseName, groupByFolder } from "./graphModel";
import { DecisionDetails } from "./DecisionDetails";
import { fmtDate, sourceColor, SOURCE_LABELS } from "./shared";

const COLLAPSED_FILE_LIMIT = 8;

function SourcePill({ source }) {
  const col = sourceColor(source);
  return (
    <span
      style={{
        fontSize: "10px",
        fontWeight: 700,
        textTransform: "uppercase",
        letterSpacing: "0.04em",
        padding: "1px 7px",
        borderRadius: "10px",
        color: col,
        background: `${col}1f`,
        border: `1px solid ${col}55`,
      }}
    >
      {SOURCE_LABELS[source] || source}
    </span>
  );
}

function FileChip({ path, file, hoveredFile, setHoveredFile }) {
  const shared = file ? file.decisionIds.size : 0;
  const isHovered = hoveredFile === path;
  return (
    <span
      title={path}
      onMouseEnter={() => setHoveredFile(path)}
      onMouseLeave={() => setHoveredFile(null)}
      className="font-mono"
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: "4px",
        maxWidth: "100%",
        padding: "2px 7px",
        borderRadius: "5px",
        border: `1px solid ${isHovered ? "#818cf8" : "var(--border-subtle)"}`,
        background: isHovered ? "rgba(99,102,241,0.18)" : "var(--bg-app)",
        color: "var(--text-main)",
        fontSize: "11px",
        cursor: "default",
      }}
    >
      <FileCode2 size={11} color="#94a3b8" style={{ flexShrink: 0 }} />
      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{baseName(path)}</span>
      {file?.pending && <span title="Not committed yet" style={{ color: "#f59e0b" }}>●</span>}
      {shared > 1 && (
        <span
          title={`Implements ${shared} decisions`}
          style={{ fontSize: "10px", color: "#a5b4fc", fontWeight: 700 }}
        >
          ×{shared}
        </span>
      )}
    </span>
  );
}

/** Collapsible "Why & alternatives" section of a card. */
function DecisionWhy({ decision }) {
  const [open, setOpen] = useState(false);
  return (
    <div style={{ marginTop: "8px" }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        style={{ background: "transparent", border: "none", color: "#a5b4fc", fontSize: "11px", cursor: "pointer", padding: 0 }}
      >
        {open ? "Hide why & alternatives" : "Why & alternatives"}
      </button>
      {open && (
        <div style={{ marginTop: "4px" }}>
          <DecisionDetails decision={decision} />
        </div>
      )}
    </div>
  );
}

function DecisionCard({ decision, files, hoveredFile, setHoveredFile }) {
  const [expanded, setExpanded] = useState(false);
  const paths = Array.from(decision.filePaths);
  const groups = groupByFolder(paths);
  const containsHovered = hoveredFile ? decision.filePaths.has(hoveredFile) : false;
  const dimmed = Boolean(hoveredFile) && !containsHovered;
  const col = sourceColor(decision.source);

  let shown = 0;
  const visibleGroups = [];
  for (const [folder, list] of groups) {
    if (!expanded && shown >= COLLAPSED_FILE_LIMIT) break;
    const take = expanded ? list : list.slice(0, COLLAPSED_FILE_LIMIT - shown);
    shown += take.length;
    visibleGroups.push([folder, take]);
  }
  const hiddenCount = paths.length - shown;

  return (
    <div
      style={{
        breakInside: "avoid",
        marginBottom: "14px",
        background: "#141a28",
        border: `1.5px solid ${
          containsHovered ? "#818cf8" : `${col}88`
        }`,
        borderRadius: "10px",
        padding: "12px 13px",
        opacity: dimmed ? 0.3 : 1,
        transition: "opacity 120ms ease",
        boxShadow: "0 4px 14px rgba(0,0,0,0.25)",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: "6px", marginBottom: "6px", flexWrap: "wrap" }}>
        <SourcePill source={decision.source} />
        <span style={{ display: "inline-flex", alignItems: "center", gap: "4px", fontSize: "10px", color: "var(--text-muted)", textTransform: "uppercase" }}>
          <GitBranch size={10} /> {decision.decision_type}
        </span>
        <span style={{ marginLeft: "auto", display: "inline-flex", alignItems: "center", gap: "4px", fontSize: "10px", color: "var(--text-muted)" }}>
          <Clock3 size={10} /> {fmtDate(decision.decided_at)}
        </span>
      </div>

      <div style={{ fontSize: "13.5px", fontWeight: 650, lineHeight: 1.35 }}>{decision.title}</div>

      <div
        style={{
          fontSize: "11.5px",
          color: decision.reason_text ? "var(--text-secondary)" : "var(--text-muted)",
          fontStyle: decision.reason_text ? "normal" : "italic",
          marginTop: "5px",
          overflow: "hidden",
          display: "-webkit-box",
          WebkitLineClamp: 2,
          WebkitBoxOrient: "vertical",
        }}
      >
        {decision.reason_text ? `Why: ${decision.reason_text}` : "No rationale recorded"}
      </div>

      <DecisionWhy decision={decision} />

      <div style={{ marginTop: "10px", borderTop: "1px solid var(--border-subtle)", paddingTop: "8px" }}>
        {paths.length === 0 ? (
          <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>No files linked yet</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
            {visibleGroups.map(([folder, list]) => (
              <div key={folder}>
                <div className="font-mono" style={{ display: "flex", alignItems: "center", gap: "4px", fontSize: "10px", color: "var(--text-muted)", marginBottom: "3px" }}>
                  <FolderOpen size={10} /> {folder}
                </div>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "4px" }}>
                  {list.map((p) => (
                    <FileChip
                      key={p}
                      path={p}
                      file={files.get(p)}
                      hoveredFile={hoveredFile}
                      setHoveredFile={setHoveredFile}
                    />
                  ))}
                </div>
              </div>
            ))}
            {(hiddenCount > 0 || expanded) && paths.length > COLLAPSED_FILE_LIMIT && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setExpanded((v) => !v);
                }}
                style={{ alignSelf: "flex-start", background: "transparent", border: "none", color: "#a5b4fc", fontSize: "11px", cursor: "pointer", padding: 0 }}
              >
                {expanded ? "Show less" : `+${hiddenCount} more file${hiddenCount === 1 ? "" : "s"}`}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function UnlinkedFilesCard({ paths, files, hoveredFile, setHoveredFile }) {
  const [open, setOpen] = useState(false);
  if (paths.length === 0) return null;
  return (
    <div
      style={{
        breakInside: "avoid",
        marginBottom: "14px",
        background: "transparent",
        border: "1.5px dashed var(--border-subtle)",
        borderRadius: "10px",
        padding: "12px 13px",
      }}
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        style={{ background: "transparent", border: "none", color: "var(--text-secondary)", fontSize: "12.5px", fontWeight: 600, cursor: "pointer", padding: 0 }}
      >
        {open ? "▾" : "▸"} Files without a decision ({paths.length})
      </button>
      {open && (
        <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginTop: "8px" }}>
          {groupByFolder(paths).map(([folder, list]) => (
            <div key={folder}>
              <div className="font-mono" style={{ fontSize: "10px", color: "var(--text-muted)", marginBottom: "3px" }}>{folder}</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "4px" }}>
                {list.map((p) => (
                  <FileChip key={p} path={p} file={files.get(p)} hoveredFile={hoveredFile} setHoveredFile={setHoveredFile} />
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function DecisionBoard({ model, decisions, showUnlinked }) {
  const [hoveredFile, setHoveredFile] = useState(null);
  const unlinked = Array.from(model.files.values())
    .filter((f) => f.decisionIds.size === 0)
    .map((f) => f.path);

  if (decisions.length === 0 && unlinked.length === 0) {
    return (
      <div style={{ padding: "60px 20px", textAlign: "center", color: "var(--text-muted)", fontSize: "13px" }}>
        No decisions match. Import AI chats, or let your coding agent record decisions over MCP.
      </div>
    );
  }

  return (
    <div style={{ height: "100%", overflowY: "auto", padding: "14px" }}>
      <div style={{ columnWidth: "310px", columnGap: "14px" }}>
        {decisions.map((d) => (
          <DecisionCard
            key={d.decision_id}
            decision={d}
            files={model.files}
            hoveredFile={hoveredFile}
            setHoveredFile={setHoveredFile}
          />
        ))}
        {showUnlinked && (
          <UnlinkedFilesCard
            paths={unlinked}
            files={model.files}
            hoveredFile={hoveredFile}
            setHoveredFile={setHoveredFile}
          />
        )}
      </div>
    </div>
  );
}
