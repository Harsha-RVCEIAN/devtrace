import React, { useEffect, useRef, useState } from "react";
import { AlertCircle, FileCode2, GitCommit, X } from "lucide-react";
import { fetchProvenance, linkDecisionToChange } from "../../api/client";
import { OriginBadge, SectionEmpty, SectionError, SectionLoading, fmtDateTime, statusColor } from "./shared";

function formatLineRange(p) {
  if (p.line_start != null && p.line_end != null) {
    return p.line_start === p.line_end ? `Line ${p.line_start}` : `Lines ${p.line_start}–${p.line_end}`;
  }
  if (p.line_start != null) return `From line ${p.line_start}`;
  return "Line range not recorded";
}

export function ProvenanceInspector({
  commits,
  codeChanges,
  decisions,
  commitsLoading,
  commitsError,
  changesLoading,
  changesError,
  onChangeLinked,
}) {
  const [selectedCommit, setSelectedCommit] = useState(null);
  const [showUncommitted, setShowUncommitted] = useState(false);
  const [selectedChange, setSelectedChange] = useState(null);
  const [provenance, setProvenance] = useState(null);
  const [provLoading, setProvLoading] = useState(false);
  const [provError, setProvError] = useState(null);
  const [linkDecision, setLinkDecision] = useState("");
  const [confirmOverwrite, setConfirmOverwrite] = useState(false);
  const [linking, setLinking] = useState(false);
  const [linkMsg, setLinkMsg] = useState(null);

  const provRequestSeqRef = useRef(0);
  const abortControllerRef = useRef(null);
  const triggerButtonRef = useRef(null);
  const closeButtonRef = useRef(null);

  // Only offer eligible active decisions from the current project
  const activeDecisions = (decisions || []).filter((d) => d.status === "active");
  const uncommittedChanges = (codeChanges || []).filter((c) => !c.commit);

  const displayedChanges = showUncommitted
    ? uncommittedChanges
    : selectedCommit
    ? (codeChanges || []).filter(
        (c) =>
          c.commit?.commit_id === selectedCommit.commit_id ||
          c.commit?.commit_hash === selectedCommit.commit_hash
      )
    : [];

  const isDrawerOpen = Boolean(selectedChange);

  const closeDrawer = ({ restoreFocus = true } = {}) => {
    provRequestSeqRef.current += 1;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setSelectedChange(null);
    setProvenance(null);
    setProvLoading(false);
    setProvError(null);
    setConfirmOverwrite(false);
    setLinkMsg(null);
    if (restoreFocus && triggerButtonRef.current && typeof triggerButtonRef.current.focus === "function") {
      triggerButtonRef.current.focus();
    }
  };

  // Abort any pending provenance request on unmount / project switch
  useEffect(() => {
    return () => {
      provRequestSeqRef.current += 1;
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
    };
  }, []);

  // Move focus into drawer when opened & bind Escape key to close
  useEffect(() => {
    if (!isDrawerOpen) return;
    if (closeButtonRef.current && typeof closeButtonRef.current.focus === "function") {
      closeButtonRef.current.focus();
    }

    const handleKeyDown = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeDrawer({ restoreFocus: true });
      }
    };
    if (typeof window !== "undefined" && window.addEventListener) {
      window.addEventListener("keydown", handleKeyDown);
      return () => window.removeEventListener("keydown", handleKeyDown);
    }
    return undefined;
  }, [isDrawerOpen]);

  const handleSelectChange = async (change, triggerEl = null) => {
    if (triggerEl) {
      triggerButtonRef.current = triggerEl;
    }
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const seq = ++provRequestSeqRef.current;
    setSelectedChange(change);
    setProvenance(null);
    setProvError(null);
    setLinkDecision("");
    setConfirmOverwrite(false);
    setLinkMsg(null);
    setProvLoading(true);

    try {
      const p = await fetchProvenance(change.change_id, { signal: controller.signal });
      if (provRequestSeqRef.current !== seq) return;
      setProvenance(p);
      setLinkDecision(p.decision?.decision_id || "");
    } catch (err) {
      if (provRequestSeqRef.current !== seq || err?.name === "AbortError") return;
      setProvError(err.message || "Failed to load provenance.");
    } finally {
      if (provRequestSeqRef.current === seq) {
        setProvLoading(false);
      }
    }
  };

  const existingDecisionId = provenance?.decision?.decision_id || "";
  const isOverwritingExisting =
    Boolean(existingDecisionId) && linkDecision !== existingDecisionId;

  const handleLink = async () => {
    if (!selectedChange || !provenance) return;
    if (isOverwritingExisting && !confirmOverwrite) {
      setConfirmOverwrite(true);
      return;
    }
    setLinking(true);
    setLinkMsg(null);
    try {
      const updated = await linkDecisionToChange(selectedChange.change_id, linkDecision || null);
      setSelectedChange(updated);
      setProvenance(updated);
      setLinkDecision(updated.decision?.decision_id || "");
      setConfirmOverwrite(false);
      setLinkMsg({ ok: true, text: "Decision link saved." });
      if (onChangeLinked) onChangeLinked(updated);
    } catch (err) {
      setLinkMsg({ ok: false, text: err.message || "Failed to update decision link." });
    } finally {
      setLinking(false);
    }
  };

  const isUnknownProvenance = Boolean(provenance && !provenance.decision && !provenance.interaction);

  return (
    <div style={{ position: "relative" }}>
      {/* Main underlying layout: Commits + File Changes remain visible while drawer opens */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 360px), 1fr))",
          gap: "16px",
          alignItems: "start",
        }}
      >
        {/* Left: Commits & Standalone Changes */}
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
              display: "flex",
              alignItems: "center",
              gap: "6px",
            }}
          >
            <GitCommit size={13} />
            Commits ({(commits || []).length})
          </h3>
          {commitsLoading ? (
            <SectionLoading label="Loading commits…" />
          ) : commitsError ? (
            <SectionError message={commitsError} />
          ) : (commits || []).length === 0 ? (
            <SectionEmpty label="No commits found." />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "2px", maxHeight: "360px", overflowY: "auto" }}>
              {commits.map((c) => (
                <button
                  key={c.commit_id}
                  type="button"
                  className="dt-focus-ring"
                  onClick={() => {
                    setShowUncommitted(false);
                    setSelectedCommit(c);
                    if (isDrawerOpen) closeDrawer({ restoreFocus: false });
                  }}
                  style={{
                    textAlign: "left",
                    padding: "7px 10px",
                    borderRadius: "4px",
                    border: "1px solid transparent",
                    background: !showUncommitted && selectedCommit?.commit_id === c.commit_id ? "rgba(99,102,241,0.1)" : "transparent",
                    borderColor: !showUncommitted && selectedCommit?.commit_id === c.commit_id ? "rgba(99,102,241,0.3)" : "transparent",
                    cursor: "pointer",
                    color: "var(--text-main)",
                  }}
                >
                  <div style={{ fontSize: "12px", fontFamily: "monospace", color: "var(--text-muted)" }}>
                    {c.commit_hash?.slice(0, 7)}
                  </div>
                  <div style={{ fontSize: "13px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {c.message}
                  </div>
                  <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>{fmtDateTime(c.commit_time)}</div>
                </button>
              ))}
            </div>
          )}

          {uncommittedChanges.length > 0 && (
            <div style={{ marginTop: "10px", paddingTop: "10px", borderTop: "1px solid var(--border-subtle)" }}>
              <button
                type="button"
                className="dt-focus-ring"
                onClick={() => {
                  setShowUncommitted(true);
                  setSelectedCommit(null);
                  if (isDrawerOpen) closeDrawer({ restoreFocus: false });
                }}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "7px 10px",
                  borderRadius: "4px",
                  border: "1px solid transparent",
                  background: showUncommitted ? "rgba(245,158,11,0.12)" : "rgba(245,158,11,0.05)",
                  borderColor: showUncommitted ? "rgba(245,158,11,0.4)" : "rgba(245,158,11,0.2)",
                  cursor: "pointer",
                  color: "var(--text-main)",
                  fontSize: "12px",
                  fontWeight: 500,
                }}
              >
                Uncommitted / Standalone Changes ({uncommittedChanges.length})
              </button>
            </div>
          )}
        </section>

        {/* Right: File Changes list (selecting any row opens the slide-in drawer) */}
        <section
          style={{
            background: "var(--bg-surface)",
            border: "1px solid var(--border-subtle)",
            borderRadius: "8px",
            padding: "14px 16px",
            minHeight: "220px",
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
              display: "flex",
              alignItems: "center",
              gap: "6px",
            }}
          >
            <FileCode2 size={13} />
            {showUncommitted
              ? `Uncommitted / Standalone Changes (${uncommittedChanges.length})`
              : selectedCommit
              ? `File Changes — ${selectedCommit.commit_hash?.slice(0, 7)}`
              : "File Changes"}
          </h3>

          {!selectedCommit && !showUncommitted ? (
            <div style={{ color: "var(--text-muted)", fontSize: "13px" }}>
              Select a commit{uncommittedChanges.length > 0 ? " or standalone changes" : ""} to browse file changes and inspect provenance in the slide-in drawer.
            </div>
          ) : changesLoading ? (
            <SectionLoading label="Loading file changes…" />
          ) : changesError ? (
            <SectionError message={changesError} />
          ) : displayedChanges.length === 0 ? (
            <SectionEmpty
              label={
                showUncommitted
                  ? "No uncommitted file changes recorded."
                  : "No file changes recorded for this commit."
              }
            />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "4px", maxHeight: "360px", overflowY: "auto" }}>
              {displayedChanges.map((ch) => {
                const isSelected = selectedChange?.change_id === ch.change_id;
                const rowUnknown = !ch.decision && !ch.interaction;
                return (
                  <button
                    key={ch.change_id}
                    type="button"
                    className="dt-focus-ring"
                    aria-expanded={isSelected}
                    onClick={(e) => handleSelectChange(ch, e.currentTarget)}
                    style={{
                      textAlign: "left",
                      padding: "8px 10px",
                      borderRadius: "4px",
                      border: "1px solid transparent",
                      background: isSelected ? "rgba(99,102,241,0.1)" : "var(--bg-app)",
                      borderColor: isSelected ? "rgba(99,102,241,0.35)" : "var(--border-subtle)",
                      cursor: "pointer",
                      color: "var(--text-main)",
                      display: "flex",
                      alignItems: "center",
                      gap: "8px",
                      flexWrap: "wrap",
                    }}
                  >
                    <span
                      style={{
                        fontFamily: "monospace",
                        fontSize: "12px",
                        flex: 1,
                        minWidth: "140px",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {ch.file_path}
                    </span>
                    <OriginBadge origin={ch.origin} />
                    {rowUnknown ? (
                      <span style={{ fontSize: "11px", color: "var(--text-muted)" }}>Unknown provenance</span>
                    ) : (
                      <>
                        <span style={{ fontSize: "11px", color: ch.decision ? "#10b981" : "var(--text-muted)" }}>
                          {ch.decision ? "Decision linked" : "No decision"}
                        </span>
                        {ch.interaction && (
                          <span style={{ fontSize: "11px", color: "#6366f1" }}>AI interaction</span>
                        )}
                      </>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </section>
      </div>

      {/* Accessible Right-Side Slide-In Provenance Drawer */}
      {isDrawerOpen && (
        <div
          className="dt-drawer-backdrop"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              closeDrawer({ restoreFocus: true });
            }
          }}
        >
          <aside
            role="dialog"
            aria-modal="true"
            aria-labelledby="provenance-drawer-title"
            className="dt-drawer-panel"
          >
            {/* Drawer Header */}
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "12px",
                padding: "14px 18px",
                borderBottom: "1px solid var(--border-subtle)",
                background: "var(--bg-surface-elevated)",
              }}
            >
              <div style={{ minWidth: 0 }}>
                <div
                  style={{
                    fontSize: "11px",
                    fontWeight: 600,
                    color: "var(--text-muted)",
                    textTransform: "uppercase",
                    letterSpacing: "0.05em",
                  }}
                >
                  Provenance Inspector
                </div>
                <h2
                  id="provenance-drawer-title"
                  style={{
                    fontFamily: "var(--font-mono)",
                    fontSize: "13px",
                    fontWeight: 600,
                    marginTop: "2px",
                    wordBreak: "break-all",
                  }}
                >
                  {selectedChange.file_path}
                </h2>
              </div>

              <button
                ref={closeButtonRef}
                type="button"
                className="dt-focus-ring"
                aria-label="Close provenance drawer"
                onClick={() => closeDrawer({ restoreFocus: true })}
                style={{
                  padding: "6px",
                  borderRadius: "4px",
                  border: "1px solid var(--border-subtle)",
                  background: "var(--bg-app)",
                  color: "var(--text-secondary)",
                  cursor: "pointer",
                  display: "inline-flex",
                  alignItems: "center",
                  flexShrink: 0,
                }}
              >
                <X size={16} />
              </button>
            </div>

            {/* Drawer Body */}
            <div style={{ flex: 1, overflowY: "auto", padding: "16px 18px" }}>
              {provLoading ? (
                <SectionLoading label="Loading provenance…" />
              ) : provError ? (
                <SectionError message={provError} />
              ) : provenance ? (
                <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
                  {/* Unknown Provenance Banner */}
                  {isUnknownProvenance && (
                    <div
                      role="status"
                      style={{
                        display: "flex",
                        alignItems: "flex-start",
                        gap: "8px",
                        padding: "9px 11px",
                        borderRadius: "6px",
                        background: "rgba(245, 158, 11, 0.08)",
                        border: "1px solid rgba(245, 158, 11, 0.3)",
                        color: "#f59e0b",
                        fontSize: "12px",
                      }}
                    >
                      <AlertCircle size={14} style={{ flexShrink: 0, marginTop: "2px" }} />
                      <div>
                        <strong>Unknown provenance</strong> — neither an AI interaction nor an engineering decision is linked to this change.
                      </div>
                    </div>
                  )}

                  {/* File Change Metadata */}
                  <div
                    style={{
                      padding: "10px 12px",
                      borderRadius: "6px",
                      background: "var(--bg-app)",
                      border: "1px solid var(--border-subtle)",
                    }}
                  >
                    <div
                      style={{
                        fontSize: "11px",
                        fontWeight: 600,
                        color: "var(--text-muted)",
                        marginBottom: "6px",
                        textTransform: "uppercase",
                        letterSpacing: "0.04em",
                      }}
                    >
                      File Change
                    </div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px", fontWeight: 600, wordBreak: "break-all" }}>
                      {provenance.file_path}
                    </div>
                    <div style={{ display: "flex", gap: "8px", marginTop: "6px", flexWrap: "wrap", alignItems: "center" }}>
                      <OriginBadge origin={provenance.origin} />
                      <span style={{ fontSize: "12px", color: "var(--text-secondary)" }}>{provenance.change_type}</span>
                      <span style={{ fontSize: "12px", color: "var(--text-muted)" }}>{formatLineRange(provenance)}</span>
                      {provenance.lines_added != null && (
                        <span style={{ fontSize: "12px", color: "#10b981" }}>+{provenance.lines_added}</span>
                      )}
                      {provenance.lines_deleted != null && (
                        <span style={{ fontSize: "12px", color: "#ef4444" }}>−{provenance.lines_deleted}</span>
                      )}
                      {provenance.confidence != null && (
                        <span style={{ fontSize: "12px", color: "var(--text-muted)" }}>
                          conf: {(provenance.confidence * 100).toFixed(0)}%
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: "11px", color: "var(--text-muted)", marginTop: "6px" }}>
                      Commit relationship: {provenance.commit ? provenance.commit.commit_hash?.slice(0, 7) : "Not linked"}
                    </div>
                  </div>

                  {/* Git Commit Section */}
                  <div
                    style={{
                      padding: "10px 12px",
                      borderRadius: "6px",
                      background: "var(--bg-app)",
                      border: "1px solid var(--border-subtle)",
                    }}
                  >
                    <div
                      style={{
                        fontSize: "11px",
                        fontWeight: 600,
                        color: "var(--text-muted)",
                        marginBottom: "4px",
                        textTransform: "uppercase",
                        letterSpacing: "0.04em",
                      }}
                    >
                      Git Commit
                    </div>
                    {provenance.commit ? (
                      <div style={{ display: "flex", flexDirection: "column", gap: "3px" }}>
                        <div style={{ fontFamily: "var(--font-mono)", fontSize: "12px" }} title={provenance.commit.commit_hash}>
                          {provenance.commit.commit_hash}
                        </div>
                        <div style={{ fontSize: "12px", color: "var(--text-secondary)" }}>
                          {provenance.commit.message}
                        </div>
                        {(provenance.commit.author || provenance.commit.author_name) && (
                          <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                            Author: {provenance.commit.author || provenance.commit.author_name}
                          </div>
                        )}
                        <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                          {fmtDateTime(provenance.commit.commit_time)}
                        </div>
                      </div>
                    ) : (
                      <div style={{ fontSize: "12px", color: "var(--text-muted)", fontStyle: "italic" }}>
                        Not linked
                      </div>
                    )}
                  </div>

                  {/* AI Interaction Section */}
                  <div
                    style={{
                      padding: "10px 12px",
                      borderRadius: "6px",
                      background: "var(--bg-app)",
                      border: "1px solid var(--border-subtle)",
                    }}
                  >
                    <div
                      style={{
                        fontSize: "11px",
                        fontWeight: 600,
                        color: "var(--text-muted)",
                        marginBottom: "4px",
                        textTransform: "uppercase",
                        letterSpacing: "0.04em",
                      }}
                    >
                      AI Interaction
                    </div>
                    {provenance.interaction ? (
                      <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                        <div style={{ fontSize: "12px", fontWeight: 500 }}>
                          {provenance.interaction.tool_name}
                          {provenance.interaction.model_name ? ` / ${provenance.interaction.model_name}` : ""}
                        </div>
                        {provenance.interaction.created_at && (
                          <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                            {fmtDateTime(provenance.interaction.created_at)}
                          </div>
                        )}
                        <div style={{ fontSize: "12px", color: "var(--text-secondary)", whiteSpace: "pre-wrap" }}>
                          {provenance.interaction.prompt}
                        </div>
                      </div>
                    ) : (
                      <div style={{ fontSize: "12px", color: "var(--text-muted)", fontStyle: "italic" }}>
                        Not linked
                      </div>
                    )}
                  </div>

                  {/* Engineering Decision, Alternatives & Evidence */}
                  <div
                    style={{
                      padding: "10px 12px",
                      borderRadius: "6px",
                      background: "var(--bg-app)",
                      border: "1px solid var(--border-subtle)",
                      display: "flex",
                      flexDirection: "column",
                      gap: "10px",
                    }}
                  >
                    <div
                      style={{
                        fontSize: "11px",
                        fontWeight: 600,
                        color: "var(--text-muted)",
                        textTransform: "uppercase",
                        letterSpacing: "0.04em",
                      }}
                    >
                      Engineering Decision
                    </div>

                    {provenance.decision ? (
                      <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                        <div>
                          <div style={{ fontSize: "13px", fontWeight: 600 }}>{provenance.decision.title}</div>
                          <div style={{ fontSize: "12px", color: "var(--text-secondary)", marginTop: "2px" }}>
                            {provenance.decision.description}
                          </div>
                          {provenance.decision.reason_text && (
                            <div style={{ fontSize: "12px", color: "var(--text-muted)", marginTop: "4px", fontStyle: "italic" }}>
                              Rationale: {provenance.decision.reason_text}
                            </div>
                          )}
                          <div style={{ display: "flex", gap: "8px", marginTop: "5px", flexWrap: "wrap" }}>
                            <span style={{ fontSize: "11px", color: statusColor(provenance.decision.status), fontWeight: 600 }}>
                              {provenance.decision.status}
                            </span>
                            {provenance.decision.decision_type && (
                              <span style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                                {provenance.decision.decision_type}
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Nested Alternatives */}
                        <div>
                          <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)", marginBottom: "4px" }}>
                            Alternatives
                          </div>
                          {provenance.decision.alternatives && provenance.decision.alternatives.length > 0 ? (
                            <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                              {provenance.decision.alternatives.map((alt) => (
                                <div
                                  key={alt.alternative_id}
                                  style={{
                                    display: "flex",
                                    justifyContent: "space-between",
                                    gap: "8px",
                                    padding: "5px 8px",
                                    borderRadius: "4px",
                                    background: "var(--bg-surface)",
                                    border: "1px solid var(--border-subtle)",
                                    fontSize: "12px",
                                  }}
                                >
                                  <span>{alt.description}</span>
                                  <span
                                    style={{
                                      fontSize: "11px",
                                      fontWeight: 600,
                                      color:
                                        alt.selection_status === "selected"
                                          ? "#10b981"
                                          : alt.selection_status === "rejected"
                                          ? "#ef4444"
                                          : "var(--text-muted)",
                                    }}
                                  >
                                    {alt.selection_status}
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

                        {/* Nested Evidence */}
                        <div>
                          <div style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)", marginBottom: "4px" }}>
                            Evidence
                          </div>
                          {provenance.decision.evidence && provenance.decision.evidence.length > 0 ? (
                            <div style={{ display: "flex", flexDirection: "column", gap: "4px" }}>
                              {provenance.decision.evidence.map((ev) => {
                                const storedQuote = ev.quote || ev.quotation || ev.excerpt || null;
                                return (
                                  <div
                                    key={ev.evidence_id}
                                    style={{
                                      padding: "5px 8px",
                                      borderRadius: "4px",
                                      background: "var(--bg-surface)",
                                      border: "1px solid var(--border-subtle)",
                                      fontSize: "12px",
                                    }}
                                  >
                                    <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                                      <span style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-muted)" }}>
                                        {ev.evidence_type}
                                      </span>
                                      <span style={{ wordBreak: "break-all" }}>{ev.source_reference}</span>
                                    </div>
                                    {storedQuote && (
                                      <div style={{ fontSize: "11px", color: "var(--text-secondary)", marginTop: "3px", fontStyle: "italic" }}>
                                        {storedQuote}
                                      </div>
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
                    ) : (
                      <div style={{ fontSize: "12px", color: "var(--text-muted)", fontStyle: "italic" }}>
                        Not linked
                      </div>
                    )}

                    {/* Manual Active-Decision Linking */}
                    <div style={{ paddingTop: "8px", borderTop: "1px solid var(--border-subtle)", display: "flex", flexDirection: "column", gap: "6px" }}>
                      <label
                        htmlFor="drawer-link-decision-select"
                        style={{ fontSize: "11px", fontWeight: 600, color: "var(--text-secondary)" }}
                      >
                        Link to Active Decision
                      </label>
                      <div style={{ display: "flex", gap: "6px", alignItems: "center", flexWrap: "wrap" }}>
                        <select
                          id="drawer-link-decision-select"
                          aria-label="Select active decision to link"
                          disabled={linking}
                          value={linkDecision}
                          onChange={(e) => {
                            setLinkDecision(e.target.value);
                            setConfirmOverwrite(false);
                            setLinkMsg(null);
                          }}
                          style={{
                            flex: 1,
                            minWidth: "160px",
                            padding: "6px 8px",
                            borderRadius: "4px",
                            border: "1px solid var(--border-subtle)",
                            background: "var(--bg-surface)",
                            color: "var(--text-main)",
                            fontSize: "12px",
                          }}
                        >
                          <option value="">— Not linked —</option>
                          {activeDecisions.map((d) => (
                            <option key={d.decision_id} value={d.decision_id}>
                              {d.title}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="dt-focus-ring"
                          onClick={handleLink}
                          disabled={linking || linkDecision === existingDecisionId}
                          style={{
                            padding: "6px 12px",
                            borderRadius: "4px",
                            border: "none",
                            background: confirmOverwrite ? "#f59e0b" : "var(--color-primary)",
                            color: "#fff",
                            fontSize: "12px",
                            fontWeight: 600,
                            cursor: linking || linkDecision === existingDecisionId ? "not-allowed" : "pointer",
                            opacity: linking || linkDecision === existingDecisionId ? 0.6 : 1,
                          }}
                        >
                          {linking ? "Saving…" : confirmOverwrite ? "Confirm Replace" : "Link Decision"}
                        </button>
                      </div>
                      {confirmOverwrite && (
                        <div role="alert" style={{ fontSize: "11px", color: "#f59e0b" }}>
                          This change already has a linked decision. Click &ldquo;Confirm Replace&rdquo; to update it.
                        </div>
                      )}
                      {activeDecisions.length === 0 && (
                        <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>
                          No active decisions available to link. Approve a proposed decision in the Review Queue first.
                        </div>
                      )}
                      {linkMsg && (
                        <div
                          role={linkMsg.ok ? "status" : "alert"}
                          style={{ fontSize: "12px", color: linkMsg.ok ? "#10b981" : "#f87171" }}
                        >
                          {linkMsg.text}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
