/**
 * frontend/src/pages/ProjectWorkspace.jsx
 *
 * Live Project Workspace — coordinates GitHub auto-sync, full paginated data
 * loading, Overview, Architecture Map (React Flow), Provenance Inspector
 * (slide-in drawer), Decision Graph & Timeline (SVG), Review Queue, and
 * batch AI chat import modal.
 */

import React, { useEffect, useRef, useState } from "react";
import {
  fetchCommits,
  fetchCodeChanges,
  fetchDecisions,
  fetchTimeline,
  syncGitHubProject,
} from "../api/client";
import { WorkspaceHeader } from "../components/workspace/WorkspaceHeader";
import { ProvenanceGraph } from "../components/workspace/ProvenanceGraph";
import { ProvenanceInspector } from "../components/workspace/ProvenanceInspector";
import { DecisionGraphView } from "../components/workspace/DecisionGraphView";
import { ReviewQueue } from "../components/workspace/ReviewQueue";
import { ProjectTimeline } from "../components/workspace/ProjectTimeline";
import { ImportChatsModal } from "../components/workspace/ImportChatsModal";
import { fmtDate } from "../components/workspace/shared";

const PAGE_SIZE = 100;
const MAX_PAGES = 100;

/**
 * Fetch all pages from a limit/offset endpoint, deduplicating by `idKey`.
 * If a subsequent page fails, preserves already-loaded items and returns `partialError`.
 * If `maxPages` is reached with a full final page, returns a partial-data warning.
 */
export async function fetchAllPages(
  fetchPageFn,
  idKey,
  isCancelled,
  { pageSize = PAGE_SIZE, maxPages = MAX_PAGES } = {}
) {
  const seen = new Set();
  const items = [];
  let offset = 0;
  let reachedMaxPagesWithFullPage = false;

  for (let pageIndex = 0; pageIndex < maxPages; pageIndex += 1) {
    if (isCancelled()) return { items, partialError: null };

    let page;
    try {
      page = await fetchPageFn({ limit: pageSize, offset });
    } catch (err) {
      if (items.length === 0) throw err;
      return {
        items,
        partialError: err.message || "Failed to load remaining pages; showing partial results.",
      };
    }

    if (isCancelled()) return { items, partialError: null };
    if (!Array.isArray(page) || page.length === 0) break;

    let added = 0;
    for (const row of page) {
      const key = row?.[idKey];
      if (key != null && !seen.has(key)) {
        seen.add(key);
        items.push(row);
        added += 1;
      }
    }

    if (page.length < pageSize || added === 0) break;

    if (pageIndex === maxPages - 1) {
      reachedMaxPagesWithFullPage = true;
      break;
    }

    offset += pageSize;
  }

  if (reachedMaxPagesWithFullPage) {
    return {
      items,
      partialError: `Reached maximum page limit (${maxPages} pages / ${items.length} records); additional records may exist.`,
    };
  }

  return { items, partialError: null };
}

function OverviewSection({
  project,
  metrics,
  timeline,
  timelineLoading,
  timelineError,
  partialWarning,
}) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "20px" }}>
      <div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "12px" }}>
          {metrics.map((m) => (
            <div
              key={m.label}
              style={{
                flex: "1 1 150px",
                minWidth: 130,
                background: "var(--bg-surface)",
                border: "1px solid var(--border-subtle)",
                borderRadius: "6px",
                padding: "12px 16px",
              }}
            >
              <div style={{ fontSize: "22px", fontWeight: 700, lineHeight: 1.2 }}>{m.value}</div>
              <div style={{ fontSize: "12px", color: "var(--text-secondary)", marginTop: "2px" }}>
                {m.label}
              </div>
              {m.sub && (
                <div style={{ fontSize: "11px", color: "var(--text-muted)", marginTop: "2px" }}>
                  {m.sub}
                </div>
              )}
            </div>
          ))}
        </div>
        {partialWarning && (
          <div
            role="alert"
            style={{
              marginTop: "8px",
              padding: "8px 12px",
              borderRadius: "6px",
              background: "rgba(245,158,11,0.08)",
              border: "1px solid rgba(245,158,11,0.3)",
              color: "#f59e0b",
              fontSize: "12px",
            }}
          >
            Incomplete dataset: {partialWarning}
          </div>
        )}
      </div>

      <section
        style={{
          background: "var(--bg-surface)",
          border: "1px solid var(--border-subtle)",
          borderRadius: "8px",
          padding: "16px 20px",
        }}
      >
        <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "10px" }}>Project Details</h3>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "120px 1fr",
            gap: "6px 12px",
            fontSize: "13px",
          }}
        >
          <span style={{ color: "var(--text-secondary)" }}>Name</span>
          <span>{project.project_name}</span>
          {project.description && (
            <>
              <span style={{ color: "var(--text-secondary)" }}>Description</span>
              <span>{project.description}</span>
            </>
          )}
          {project.repository_url && (
            <>
              <span style={{ color: "var(--text-secondary)" }}>Repository</span>
              <a
                href={project.repository_url}
                target="_blank"
                rel="noopener noreferrer"
                style={{ color: "var(--color-primary)", wordBreak: "break-all" }}
              >
                {project.repository_url}
              </a>
            </>
          )}
          <span style={{ color: "var(--text-secondary)" }}>Created</span>
          <span>{fmtDate(project.created_at)}</span>
        </div>
      </section>

      <section
        style={{
          background: "var(--bg-surface)",
          border: "1px solid var(--border-subtle)",
          borderRadius: "8px",
          padding: "16px 20px",
        }}
      >
        <h3 style={{ fontSize: "14px", fontWeight: 600, marginBottom: "12px" }}>
          Recent Activity &amp; Timeline
        </h3>
        <ProjectTimeline
          timeline={timeline}
          loading={timelineLoading}
          error={timelineError}
          maxItems={20}
        />
      </section>
    </div>
  );
}

export function ProjectWorkspace({ project, currentUser, onBack }) {
  const [activeTab, setActiveTab] = useState("overview");
  const [showImportModal, setShowImportModal] = useState(false);

  const [commits, setCommits] = useState([]);
  const [commitsLoading, setCommitsLoading] = useState(true);
  const [commitsError, setCommitsError] = useState(null);
  const [commitsPartialError, setCommitsPartialError] = useState(null);

  const [codeChanges, setCodeChanges] = useState([]);
  const [changesLoading, setChangesLoading] = useState(true);
  const [changesError, setChangesError] = useState(null);
  const [changesPartialError, setChangesPartialError] = useState(null);

  const [decisions, setDecisions] = useState([]);
  const [decisionsLoading, setDecisionsLoading] = useState(true);
  const [decisionsError, setDecisionsError] = useState(null);

  const [timeline, setTimeline] = useState([]);
  const [timelineLoading, setTimelineLoading] = useState(true);
  const [timelineError, setTimelineError] = useState(null);

  const [syncStatus, setSyncStatus] = useState(null);
  const [syncMsg, setSyncMsg] = useState(null);

  const syncedProjectRef = useRef(null);
  const activeProjectRef = useRef(project?.project_id || null);
  const manualSyncAbortRef = useRef(null);

  useEffect(() => {
    activeProjectRef.current = project?.project_id || null;
    return () => {
      activeProjectRef.current = null;
      if (manualSyncAbortRef.current) {
        manualSyncAbortRef.current.abort();
        manualSyncAbortRef.current = null;
      }
    };
  }, [project?.project_id]);

  const hasGitHub = Boolean(currentUser?.linked_providers?.includes("github"));
  const canSync = hasGitHub && Boolean(project?.repository_url);

  const refreshWorkspaceData = async (projectId, isStale) => {
    const [c, ch, d, tl] = await Promise.allSettled([
      fetchAllPages(({ limit, offset }) => fetchCommits(projectId, { limit, offset }), "commit_id", isStale),
      fetchAllPages(({ limit, offset }) => fetchCodeChanges(projectId, { limit, offset }), "change_id", isStale),
      fetchDecisions(projectId),
      fetchTimeline(projectId, { limit: 100 }),
    ]);
    if (isStale()) return;
    if (c.status === "fulfilled") {
      setCommits(c.value.items);
      setCommitsPartialError(c.value.partialError);
    }
    if (ch.status === "fulfilled") {
      setCodeChanges(ch.value.items);
      setChangesPartialError(ch.value.partialError);
    }
    if (d.status === "fulfilled") setDecisions(d.value);
    if (tl.status === "fulfilled") setTimeline(tl.value);
  };

  // Load persisted project data independently with full pagination
  useEffect(() => {
    if (!project?.project_id) return;
    const projectId = project.project_id;
    let cancelled = false;
    const isCancelled = () => cancelled;

    async function loadAll() {
      setCommits([]);
      setCodeChanges([]);
      setDecisions([]);
      setTimeline([]);
      setCommitsLoading(true);
      setCommitsError(null);
      setCommitsPartialError(null);
      setChangesLoading(true);
      setChangesError(null);
      setChangesPartialError(null);
      setDecisionsLoading(true);
      setDecisionsError(null);
      setTimelineLoading(true);
      setTimelineError(null);

      const [commitsRes, changesRes, decisionsRes, timelineRes] = await Promise.allSettled([
        fetchAllPages(({ limit, offset }) => fetchCommits(projectId, { limit, offset }), "commit_id", isCancelled),
        fetchAllPages(({ limit, offset }) => fetchCodeChanges(projectId, { limit, offset }), "change_id", isCancelled),
        fetchDecisions(projectId),
        fetchTimeline(projectId, { limit: 100 }),
      ]);

      if (cancelled) return;

      if (commitsRes.status === "fulfilled") {
        setCommits(commitsRes.value.items);
        setCommitsPartialError(commitsRes.value.partialError);
      } else {
        setCommitsError(commitsRes.reason?.message || "Failed to load commits.");
      }
      setCommitsLoading(false);

      if (changesRes.status === "fulfilled") {
        setCodeChanges(changesRes.value.items);
        setChangesPartialError(changesRes.value.partialError);
      } else {
        setChangesError(changesRes.reason?.message || "Failed to load code changes.");
      }
      setChangesLoading(false);

      if (decisionsRes.status === "fulfilled") {
        setDecisions(decisionsRes.value);
      } else {
        setDecisionsError(decisionsRes.reason?.message || "Failed to load decisions.");
      }
      setDecisionsLoading(false);

      if (timelineRes.status === "fulfilled") {
        setTimeline(timelineRes.value);
      } else {
        setTimelineError(timelineRes.reason?.message || "Failed to load timeline.");
      }
      setTimelineLoading(false);
    }

    loadAll();
    return () => {
      cancelled = true;
    };
  }, [project?.project_id]);

  // Automatic GitHub synchronization on workspace open when eligible
  useEffect(() => {
    const projectId = project?.project_id;
    if (!projectId || !canSync) {
      syncedProjectRef.current = null;
      setSyncStatus(null);
      setSyncMsg(null);
      return;
    }
    if (syncedProjectRef.current === projectId) return;

    let cancelled = false;
    const controller = new AbortController();
    const isCancelled = () => cancelled;
    setSyncStatus("syncing");
    setSyncMsg(null);

    syncGitHubProject(projectId, 20, { signal: controller.signal })
      .then((res) => {
        if (cancelled) return;
        syncedProjectRef.current = projectId;
        setSyncStatus("done");
        setSyncMsg(
          `Synced ${res.synced_commits} new (${res.skipped_commits} skipped), ${res.total_changes} file change(s)`
        );
        refreshWorkspaceData(projectId, isCancelled);
      })
      .catch((err) => {
        if (cancelled || err?.name === "AbortError") return;
        setSyncStatus("error");
        setSyncMsg(err.message || "Synchronization failed.");
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [project?.project_id, canSync]);

  const handleManualSync = async () => {
    if (!canSync || !project?.project_id) return;
    const projectId = project.project_id;
    if (manualSyncAbortRef.current) {
      manualSyncAbortRef.current.abort();
    }
    const controller = new AbortController();
    manualSyncAbortRef.current = controller;
    const isStale = () => activeProjectRef.current !== projectId || controller.signal.aborted;

    setSyncStatus("syncing");
    setSyncMsg(null);
    try {
      const res = await syncGitHubProject(projectId, 20, { signal: controller.signal });
      if (isStale()) return;
      syncedProjectRef.current = projectId;
      setSyncStatus("done");
      setSyncMsg(
        `Synced ${res.synced_commits} new (${res.skipped_commits} skipped), ${res.total_changes} file change(s)`
      );
      await refreshWorkspaceData(projectId, isStale);
    } catch (err) {
      if (isStale() || err?.name === "AbortError") return;
      setSyncStatus("error");
      setSyncMsg(err.message || "Synchronization failed.");
    }
  };

  const handleBatchIngested = (res) => {
    const projectId = project?.project_id;
    if (!projectId) return;
    setSyncStatus("done");
    setSyncMsg(
      `Imported ${res.total_interactions} chat(s), ${res.total_decisions} decision(s), linked ${res.total_linked_changes} file(s)`
    );
    refreshWorkspaceData(projectId, () => activeProjectRef.current !== projectId);
  };

  const handleDecisionUpdated = (updated) => {
    setDecisions((prev) =>
      prev.map((d) => (d.decision_id === updated.decision_id ? updated : d))
    );
    const projectId = project?.project_id;
    if (projectId) {
      fetchTimeline(projectId, { limit: 100 })
        .then((tl) => {
          if (activeProjectRef.current === projectId) {
            setTimeline(tl);
          }
        })
        .catch(() => {});
    }
  };

  const handleChangeLinked = (updated) => {
    setCodeChanges((prev) =>
      prev.map((c) => (c.change_id === updated.change_id ? updated : c))
    );
  };

  if (!project?.project_id) {
    return (
      <div style={{ padding: "24px", maxWidth: "800px", margin: "0 auto" }}>
        <p style={{ color: "var(--text-secondary)", fontSize: "14px", marginBottom: "12px" }}>
          Invalid or missing project selection.
        </p>
        <button
          type="button"
          onClick={onBack}
          style={{
            padding: "6px 12px",
            borderRadius: "4px",
            border: "1px solid var(--border-subtle)",
            background: "transparent",
            color: "var(--text-main)",
            cursor: "pointer",
          }}
        >
          ← Back to Projects
        </button>
      </div>
    );
  }

  const aiAttributed = codeChanges.filter(
    (c) => c.origin === "ai_exact" || c.origin === "ai_inferred"
  ).length;
  const humanAttributed = codeChanges.filter((c) => c.origin === "human").length;
  const unlinked = codeChanges.filter((c) => !c.decision && !c.interaction).length;
  const missingProvenance = codeChanges.filter((c) => !c.decision || !c.interaction).length;
  const proposedCount = decisions.filter((d) => d.status === "proposed").length;

  const partialWarning = [commitsPartialError, changesPartialError].filter(Boolean).join(" | ") || null;

  const metrics = [
    { label: "Total Commits", value: commits.length },
    { label: "Total File Changes", value: codeChanges.length },
    { label: "AI-Attributed", value: aiAttributed, sub: "ai_exact + ai_inferred" },
    { label: "Human", value: humanAttributed, sub: "origin = human" },
    {
      label: "Unlinked",
      value: unlinked,
      sub:
        missingProvenance > unlinked
          ? `missing both decision & interaction (${missingProvenance} missing ≥1)`
          : "missing both decision & interaction",
    },
  ];

  return (
    <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column", background: "var(--bg-app)" }}>
      <WorkspaceHeader
        project={project}
        hasGitHub={hasGitHub}
        canSync={canSync}
        syncStatus={syncStatus}
        syncMsg={syncMsg}
        onSync={handleManualSync}
        onOpenImportChats={() => setShowImportModal(true)}
        onBack={onBack}
        metrics={metrics}
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        proposedCount={proposedCount}
      />

      <main style={{ flex: 1, padding: "24px", maxWidth: "1400px", width: "100%", margin: "0 auto", boxSizing: "border-box" }}>
        {partialWarning && activeTab !== "overview" && (
          <div
            role="alert"
            style={{
              marginBottom: "16px",
              padding: "8px 12px",
              borderRadius: "6px",
              background: "rgba(245,158,11,0.08)",
              border: "1px solid rgba(245,158,11,0.3)",
              color: "#f59e0b",
              fontSize: "12px",
            }}
          >
            Incomplete dataset: {partialWarning}
          </div>
        )}
        {activeTab === "overview" && (
          <OverviewSection
            project={project}
            metrics={metrics}
            timeline={timeline}
            timelineLoading={timelineLoading}
            timelineError={timelineError}
            partialWarning={partialWarning}
          />
        )}
        {activeTab === "arch" && (
          <ProvenanceGraph
            key={project.project_id}
            commits={commits}
            codeChanges={codeChanges}
            decisions={decisions}
            onChangeLinked={handleChangeLinked}
          />
        )}
        {activeTab === "provenance" && (
          <ProvenanceInspector
            key={project.project_id}
            commits={commits}
            codeChanges={codeChanges}
            decisions={decisions}
            commitsLoading={commitsLoading}
            commitsError={commitsError}
            changesLoading={changesLoading}
            changesError={changesError}
            onChangeLinked={handleChangeLinked}
          />
        )}
        {activeTab === "graph" && (
          <DecisionGraphView
            key={project.project_id}
            decisions={decisions}
            decisionsLoading={decisionsLoading}
            decisionsError={decisionsError}
            timeline={timeline}
            timelineLoading={timelineLoading}
            timelineError={timelineError}
          />
        )}
        {activeTab === "review" && (
          <ReviewQueue
            key={project.project_id}
            decisions={decisions}
            decisionsLoading={decisionsLoading}
            decisionsError={decisionsError}
            onDecisionUpdated={handleDecisionUpdated}
          />
        )}
      </main>

      {showImportModal && (
        <ImportChatsModal
          projectId={project.project_id}
          onClose={() => setShowImportModal(false)}
          onIngested={handleBatchIngested}
        />
      )}
    </div>
  );
}
