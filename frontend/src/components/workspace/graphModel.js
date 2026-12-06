/**
 * frontend/src/components/workspace/graphModel.js
 *
 * Pure functions (no React) that turn API rows into what the graph views draw.
 *
 *   buildModel()      -> files keyed by path (all their changes + linked decisions)
 *                        and decisions with the set of file paths they touch.
 *   orderForMap()     -> row order for the Map view that reduces edge crossings
 *                        (barycenter heuristic, the ordering step of a Sugiyama layout).
 */

export function folderOf(path) {
  const idx = path.lastIndexOf("/");
  return idx > 0 ? path.slice(0, idx + 1) : "(root)/";
}

export function baseName(path) {
  const idx = path.lastIndexOf("/");
  return idx >= 0 ? path.slice(idx + 1) : path;
}

function changeTime(ch) {
  return new Date(ch.commit?.commit_time || ch.changed_at).getTime();
}

/** Decision ids linked to one change (many-to-many links, with the old single link as fallback). */
export function decisionIdsOf(change) {
  if (Array.isArray(change.linked_decisions) && change.linked_decisions.length > 0) {
    return change.linked_decisions.map((d) => d.decision_id);
  }
  return change.decision?.decision_id ? [change.decision.decision_id] : [];
}

/**
 * @returns {{
 *   files: Map<string, {path, folder, name, changes, latest, decisionIds:Set<string>, pending:boolean}>,
 *   decisions: Array<decision & {filePaths:Set<string>}>,
 *   decisionById: Map<string, object>,
 * }}
 */
export function buildModel(codeChanges, decisions, { showRejected = false } = {}) {
  const visible = decisions.filter((d) => showRejected || d.status !== "rejected");
  const decisionById = new Map(visible.map((d) => [d.decision_id, { ...d, filePaths: new Set() }]));

  const files = new Map();
  for (const ch of codeChanges) {
    let f = files.get(ch.file_path);
    if (!f) {
      f = {
        path: ch.file_path,
        folder: folderOf(ch.file_path),
        name: baseName(ch.file_path),
        changes: [],
        latest: ch,
        decisionIds: new Set(),
        pending: false,
      };
      files.set(ch.file_path, f);
    }
    f.changes.push(ch);
    if (changeTime(ch) >= changeTime(f.latest)) f.latest = ch;
    if (!ch.commit) f.pending = true;
    for (const id of decisionIdsOf(ch)) {
      if (decisionById.has(id)) {
        f.decisionIds.add(id);
        decisionById.get(id).filePaths.add(ch.file_path);
      }
    }
  }
  for (const f of files.values()) {
    f.changes.sort((a, b) => changeTime(b) - changeTime(a));
  }

  const ordered = Array.from(decisionById.values()).sort(
    (a, b) => new Date(a.decided_at || 0) - new Date(b.decided_at || 0)
  );
  return { files, decisions: ordered, decisionById };
}

/** Case-insensitive text filter over a decision and its file paths. */
export function decisionMatches(decision, query) {
  if (!query) return true;
  const q = query.toLowerCase();
  if (`${decision.title} ${decision.description || ""} ${decision.reason_text || ""}`.toLowerCase().includes(q)) {
    return true;
  }
  for (const p of decision.filePaths) if (p.toLowerCase().includes(q)) return true;
  return false;
}

/** Group file paths by folder: [[folder, [path, ...]], ...] sorted by folder then name. */
export function groupByFolder(paths) {
  const groups = new Map();
  for (const p of paths) {
    const folder = folderOf(p);
    if (!groups.has(folder)) groups.set(folder, []);
    groups.get(folder).push(p);
  }
  return Array.from(groups.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([folder, list]) => [folder, list.sort((a, b) => baseName(a).localeCompare(baseName(b)))]);
}

/**
 * Order the two columns of a bipartite graph so edges cross less.
 *
 * Repeatedly sort each side by the average position (barycenter) of its
 * neighbours on the other side. Nodes without neighbours keep their relative
 * order at the end. A few sweeps are enough for graphs of this size.
 *
 * @param leftIds   array of left node ids (initial order)
 * @param rightIds  array of right node ids (initial order)
 * @param edges     array of [leftId, rightId]
 */
export function orderForMap(leftIds, rightIds, edges, sweeps = 6) {
  const leftNbrs = new Map(leftIds.map((id) => [id, []]));
  const rightNbrs = new Map(rightIds.map((id) => [id, []]));
  for (const [l, r] of edges) {
    if (leftNbrs.has(l) && rightNbrs.has(r)) {
      leftNbrs.get(l).push(r);
      rightNbrs.get(r).push(l);
    }
  }

  let left = [...leftIds];
  let right = [...rightIds];

  const reorder = (nodes, nbrs, otherOrder) => {
    const pos = new Map(otherOrder.map((id, i) => [id, i]));
    const keyed = nodes.map((id, i) => {
      const ns = nbrs.get(id);
      const bary = ns.length ? ns.reduce((s, n) => s + pos.get(n), 0) / ns.length : Infinity;
      return { id, bary, i };
    });
    keyed.sort((a, b) => (a.bary === b.bary ? a.i - b.i : a.bary - b.bary));
    return keyed.map((k) => k.id);
  };

  for (let s = 0; s < sweeps; s += 1) {
    left = reorder(left, leftNbrs, right);
    right = reorder(right, rightNbrs, left);
  }
  return { left, right };
}
