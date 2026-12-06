/**
 * frontend/src/components/workspace/ProvenanceGraph.jsx
 *
 * Container for the provenance views:
 *   - "Decisions" board (DecisionBoard.jsx): cards with their files inside, no edges.
 *   - "Map" (ProvenanceMap.jsx): folders -> decisions with bundled edges.
 * Shared toolbar (search, status filter, unlinked toggle). Read-only: decisions are
 * recorded by chat import or the coding agent (MCP), not edited here.
 */

import React, { useMemo, useState } from "react";
import { LayoutGrid, Network, Search } from "lucide-react";
import { buildModel, decisionMatches } from "./graphModel";
import { DecisionBoard } from "./DecisionBoard";
import { ProvenanceMap } from "./ProvenanceMap";

const STATUS_FILTERS = [
  { key: "all", label: "All" },
  { key: "active", label: "Active" },
  { key: "proposed", label: "Proposed" },
];

function Segmented({ value, onChange, options }) {
  return (
    <div style={{ display: "flex", gap: "2px", background: "var(--bg-app)", border: "1px solid var(--border-subtle)", borderRadius: "6px", padding: "3px" }}>
      {options.map((o) => (
        <button
          key={o.key}
          type="button"
          onClick={() => onChange(o.key)}
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "5px",
            padding: "4px 10px",
            borderRadius: "4px",
            border: "none",
            background: value === o.key ? "var(--color-primary)" : "transparent",
            color: value === o.key ? "#fff" : "var(--text-secondary)",
            fontSize: "12px",
            fontWeight: 600,
            cursor: "pointer",
          }}
        >
          {o.icon}
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function ProvenanceGraph({ codeChanges, decisions }) {
  const [view, setView] = useState("board");
  const [statusFilter, setStatusFilter] = useState("all");
  const [showRejected, setShowRejected] = useState(false);
  const [showUnlinked, setShowUnlinked] = useState(true);
  const [query, setQuery] = useState("");

  const model = useMemo(
    () => buildModel(codeChanges, decisions, { showRejected }),
    [codeChanges, decisions, showRejected]
  );

  const visibleDecisions = useMemo(
    () =>
      model.decisions.filter(
        (d) => (statusFilter === "all" || d.status === statusFilter) && decisionMatches(d, query.trim())
      ),
    [model, statusFilter, query]
  );

  const viewProps = { model, decisions: visibleDecisions, showUnlinked };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
      {/* Toolbar */}
      <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
        <Segmented
          value={view}
          onChange={setView}
          options={[
            { key: "board", label: "Decisions", icon: <LayoutGrid size={13} /> },
            { key: "map", label: "Map", icon: <Network size={13} /> },
          ]}
        />
        <Segmented value={statusFilter} onChange={setStatusFilter} options={STATUS_FILTERS} />
        <div style={{ display: "flex", alignItems: "center", gap: "6px", background: "var(--bg-app)", border: "1px solid var(--border-subtle)", borderRadius: "6px", padding: "5px 9px", flex: "1 1 200px", maxWidth: "340px" }}>
          <Search size={13} color="var(--text-muted)" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search decisions or files…"
            style={{ flex: 1, background: "transparent", border: "none", outline: "none", color: "var(--text-main)", fontSize: "12px" }}
          />
        </div>
        <label style={{ display: "flex", alignItems: "center", gap: "5px", fontSize: "12px", color: "var(--text-secondary)" }}>
          <input type="checkbox" checked={showUnlinked} onChange={(e) => setShowUnlinked(e.target.checked)} />
          Unlinked files
        </label>
        <label style={{ display: "flex", alignItems: "center", gap: "5px", fontSize: "12px", color: "var(--text-secondary)" }}>
          <input type="checkbox" checked={showRejected} onChange={(e) => setShowRejected(e.target.checked)} />
          Rejected
        </label>
      </div>

      <div style={{ height: "calc(100vh - 230px)", minHeight: "560px" }}>
        <div style={{ position: "relative", height: "100%", background: "#0a0d14", border: "1px solid var(--border-subtle)", borderRadius: "8px", overflow: "hidden" }}>
          {view === "board" ? <DecisionBoard {...viewProps} /> : <ProvenanceMap {...viewProps} />}
          {view === "map" && (
            <div style={{ position: "absolute", bottom: 12, right: 12, zIndex: 10, background: "rgba(20,23,33,0.92)", border: "1px solid var(--border-subtle)", borderRadius: "6px", padding: "6px 10px", fontSize: "11px", color: "var(--text-secondary)" }}>
              Edge number = files in that folder · click a folder to expand · click a node to pin focus
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
