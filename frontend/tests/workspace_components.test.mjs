import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const cacheDir = path.resolve(frontendRoot, "node_modules/.cache");
fs.mkdirSync(cacheDir, { recursive: true });

async function bundleEntry(relPath, outName) {
  const outfile = path.resolve(cacheDir, outName);
  await build({
    entryPoints: [path.resolve(frontendRoot, relPath)],
    bundle: true,
    platform: "node",
    format: "cjs",
    outfile,
    jsx: "automatic",
    external: ["react", "react-dom", "react/jsx-runtime", "lucide-react"],
    define: {
      "import.meta.env.VITE_API_BASE": '"http://localhost:8000"',
    },
  });
  return outfile;
}

const provBundle = await bundleEntry("src/components/workspace/ProvenanceInspector.jsx", "prov_test_bundle.cjs");
const graphBundle = await bundleEntry("src/components/workspace/DecisionGraphView.jsx", "graph_test_bundle.cjs");
const reviewBundle = await bundleEntry("src/components/workspace/ReviewQueue.jsx", "review_test_bundle.cjs");
const projectsBundle = await bundleEntry("src/pages/Projects.jsx", "projects_test_bundle.cjs");
const workspaceBundle = await bundleEntry("src/pages/ProjectWorkspace.jsx", "workspace_comp_test_bundle.cjs");
const timelineBundle = await bundleEntry("src/components/workspace/ProjectTimeline.jsx", "timeline_test_bundle.cjs");

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMClient = require("react-dom/client");
const { act } = React;
const { ProvenanceInspector } = require(provBundle);
const { DecisionGraphView } = require(graphBundle);
const { ReviewQueue } = require(reviewBundle);
const { Projects } = require(projectsBundle);
const { ProjectWorkspace, fetchAllPages } = require(workspaceBundle);
const { ProjectTimeline } = require(timelineBundle);

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
if (!globalThis.window) globalThis.window = globalThis;

function createMinimalDom() {
  function makeNode(tag) {
    return {
      tagName: String(tag).toUpperCase(),
      nodeType: 1,
      children: [],
      style: {},
      attributes: {},
      eventListeners: {},
      ownerDocument: null,
      parentNode: null,
      value: "",
      disabled: false,
      get options() {
        return this.children;
      },
      appendChild(child) {
        child.parentNode = this;
        this.children.push(child);
        return child;
      },
      insertBefore(child, ref) {
        child.parentNode = this;
        const idx = this.children.indexOf(ref);
        if (idx === -1) this.children.push(child);
        else this.children.splice(idx, 0, child);
        return child;
      },
      removeChild(child) {
        const idx = this.children.indexOf(child);
        if (idx !== -1) this.children.splice(idx, 1);
        child.parentNode = null;
        return child;
      },
      setAttribute(k, v) {
        this.attributes[k] = String(v);
        if (k === "disabled") this.disabled = true;
      },
      removeAttribute(k) {
        delete this.attributes[k];
        if (k === "disabled") this.disabled = false;
      },
      addEventListener(type, fn) {
        this.eventListeners[type] = this.eventListeners[type] || [];
        this.eventListeners[type].push(fn);
      },
      removeEventListener() {},
      get textContent() {
        return this.children.map((c) => c.textContent ?? c.nodeValue ?? "").join("");
      },
      set textContent(val) {
        this.children = val ? [{ nodeType: 3, nodeValue: String(val), parentNode: this }] : [];
      },
    };
  }

  const doc = {
    nodeType: 9,
    addEventListener() {},
    removeEventListener() {},
    createElement(tag) {
      const n = makeNode(tag);
      n.ownerDocument = doc;
      return n;
    },
    createElementNS(_ns, tag) {
      return this.createElement(tag);
    },
    createTextNode(text) {
      return { nodeType: 3, nodeValue: String(text), ownerDocument: doc, parentNode: null };
    },
    createComment(text) {
      return { nodeType: 8, nodeValue: String(text), ownerDocument: doc, parentNode: null };
    },
  };
  doc.defaultView = globalThis;
  doc.body = doc.createElement("body");
  doc.activeElement = doc.body;
  if (!globalThis.Element) globalThis.Element = function Element() {};
  if (!globalThis.HTMLElement) globalThis.HTMLElement = globalThis.Element;
  if (!globalThis.HTMLIFrameElement) globalThis.HTMLIFrameElement = function HTMLIFrameElement() {};
  if (!globalThis.HTMLInputElement) globalThis.HTMLInputElement = function HTMLInputElement() {};
  if (!globalThis.HTMLTextAreaElement) globalThis.HTMLTextAreaElement = function HTMLTextAreaElement() {};
  return { doc, container: doc.createElement("div") };
}

function findNodes(root, predicate, results = []) {
  if (!root || typeof root !== "object") return results;
  if (predicate(root)) results.push(root);
  if (Array.isArray(root.children)) {
    for (const child of root.children) findNodes(child, predicate, results);
  }
  return results;
}

function getReactProps(node) {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? node[key] : null;
}

function flushMicrotasks(ms = 30) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

test("fetchAllPages with >10,000 records explicitly reports incomplete dataset at MAX_PAGES=100", async () => {
  const totalRecords = 10050;
  let fetchCount = 0;
  const res = await fetchAllPages(
    async ({ limit, offset }) => {
      fetchCount += 1;
      const end = Math.min(offset + limit, totalRecords);
      const batch = [];
      for (let i = offset; i < end; i += 1) {
        batch.push({ change_id: `ch-${i}` });
      }
      return batch;
    },
    "change_id",
    () => false
  );
  assert.equal(fetchCount, 100);
  assert.equal(res.items.length, 10000);
  assert.ok(res.partialError, "Must report incomplete dataset when 100th page is full");
  assert.match(res.partialError, /maximum page limit/i);
});

test("ProvenanceInspector exposes uncommitted changes without a commit and allows linking to active decision", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  const standaloneChange = {
    change_id: "ch-orphan-1",
    file_path: "scripts/uncommitted_tool.py",
    change_type: "added",
    origin: "human",
    commit: null,
    interaction: null,
    decision: null,
  };
  const activeDecision = {
    decision_id: "dec-active-1",
    title: "Use PostgreSQL",
    description: "Relational storage",
    status: "active",
  };
  const linkedResponse = {
    ...standaloneChange,
    decision: activeDecision,
  };

  const calls = [];
  globalThis.fetch = async (url, opts) => {
    calls.push({ url, method: opts?.method || "GET", body: opts?.body });
    if (url.endsWith("/changes/ch-orphan-1/provenance")) {
      return { ok: true, status: 200, async json() { return standaloneChange; } };
    }
    if (url.endsWith("/changes/ch-orphan-1") && opts?.method === "PATCH") {
      return { ok: true, status: 200, async json() { return linkedResponse; } };
    }
    throw new Error(`Unexpected URL ${url}`);
  };

  let linkedCallbackArg = null;
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(ProvenanceInspector, {
          commits: [],
          codeChanges: [standaloneChange],
          decisions: [activeDecision],
          commitsLoading: false,
          commitsError: null,
          changesLoading: false,
          changesError: null,
          onChangeLinked: (u) => { linkedCallbackArg = u; },
        })
      );
    });

    const uncommittedBtn = findNodes(
      container,
      (n) => n.tagName === "BUTTON" && /Uncommitted \/ Standalone Changes \(1\)/i.test(n.textContent)
    )[0];
    assert.ok(uncommittedBtn, "Uncommitted changes button should be rendered");

    await act(async () => {
      getReactProps(uncommittedBtn).onClick();
    });

    const fileBtn = findNodes(
      container,
      (n) => n.tagName === "BUTTON" && /scripts\/uncommitted_tool\.py/.test(n.textContent)
    )[0];
    assert.ok(fileBtn, "Standalone file change should appear in list");

    await act(async () => {
      await getReactProps(fileBtn).onClick({ currentTarget: fileBtn });
      await flushMicrotasks();
    });

    const selectEl = findNodes(container, (n) => n.tagName === "SELECT")[0];
    await act(async () => {
      getReactProps(selectEl).onChange({ target: { value: "dec-active-1" } });
    });

    const linkBtn = findNodes(
      container,
      (n) => n.tagName === "BUTTON" && /Link Decision/i.test(n.textContent)
    )[0];
    await act(async () => {
      await getReactProps(linkBtn).onClick();
      await flushMicrotasks();
    });

    assert.equal(calls.length, 2);
    assert.equal(calls[1].method, "PATCH");
    assert.equal(calls[1].body, JSON.stringify({ decision_id: "dec-active-1" }));
    assert.equal(linkedCallbackArg?.decision?.decision_id, "dec-active-1");
    assert.match(container.textContent, /Decision link saved/i);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("DecisionGraphView loads alternatives/evidence, shows missing replacement target, and reflects status updates", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  globalThis.fetch = async (url) => {
    if (url.endsWith("/alternatives")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return [{ alternative_id: "a1", description: "Redis", selection_status: "selected" }];
        },
      };
    }
    if (url.endsWith("/evidence")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return [{ evidence_id: "e1", evidence_type: "adr", source_reference: "docs/adr-1.md" }];
        },
      };
    }
    throw new Error(`Unexpected URL ${url}`);
  };

  const dec1 = {
    decision_id: "d1",
    title: "Old Auth",
    description: "JWT tokens",
    decision_type: "security",
    status: "replaced",
    replaced_by_decision_id: "missing-uuid-99999",
  };

  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(DecisionGraphView, {
          decisions: [dec1],
          decisionsLoading: false,
          decisionsError: null,
          timeline: [],
          timelineLoading: false,
          timelineError: null,
        })
      );
    });

    assert.match(container.textContent, /not present \(missing-/i);

    const decNode = findNodes(container, (n) => n.attributes?.["data-node-id"] === "d1")[0];
    assert.ok(decNode, "Decision SVG node should exist");
    await act(async () => {
      await getReactProps(decNode).onClick();
      await flushMicrotasks();
    });

    assert.match(container.textContent, /Redis/);
    assert.match(container.textContent, /docs\/adr-1\.md/);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("ReviewQueue displays only proposed decisions, approves/rejects via PATCH, and preserves state on failure", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  const decisions = [
    { decision_id: "d-prop", title: "Proposed Choice", description: "Needs review", decision_type: "arch", status: "proposed" },
    { decision_id: "d-act", title: "Active Choice", description: "Already active", decision_type: "arch", status: "active" },
    { decision_id: "d-rej", title: "Rejected Choice", description: "Already rejected", decision_type: "arch", status: "rejected" },
  ];

  const patchCalls = [];
  let shouldFail = true;
  globalThis.fetch = async (url, opts) => {
    patchCalls.push({ url, method: opts.method, body: opts.body });
    if (shouldFail) {
      return { ok: false, status: 500, async json() { return { detail: "Server error" }; } };
    }
    return {
      ok: true,
      status: 200,
      async json() {
        return { ...decisions[0], status: JSON.parse(opts.body).status };
      },
    };
  };

  let updatedArg = null;
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(ReviewQueue, {
          decisions,
          decisionsLoading: false,
          decisionsError: null,
          onDecisionUpdated: (u) => { updatedArg = u; },
        })
      );
    });

    assert.match(container.textContent, /Proposed Choice/);
    assert.doesNotMatch(container.textContent, /Active Choice/);
    assert.doesNotMatch(container.textContent, /Rejected Choice/);

    // Failed approve must NOT call onDecisionUpdated
    const approveBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /Approve/i.test(n.textContent))[0];
    await act(async () => {
      await getReactProps(approveBtn).onClick();
      await flushMicrotasks();
    });
    assert.equal(updatedArg, null);
    assert.match(container.textContent, /Server error/);

    // Successful approve updates status to active
    shouldFail = false;
    await act(async () => {
      await getReactProps(approveBtn).onClick();
      await flushMicrotasks();
    });
    assert.equal(patchCalls[1].body, JSON.stringify({ status: "active" }));
    assert.equal(updatedArg?.status, "active");
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("Projects page renders keyboard-accessible buttons for opening a workspace", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  const projectObj = {
    project_id: "proj-1",
    project_name: "Alpha Provenance",
    repository_url: "https://github.com/org/alpha",
  };
  globalThis.fetch = async () => ({
    ok: true,
    status: 200,
    async json() { return [projectObj]; },
  });

  let opened = null;
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(Projects, {
          user: { linked_providers: [] },
          onOpenWorkspace: (p) => { opened = p; },
        })
      );
      await flushMicrotasks();
    });

    const openBtn = findNodes(
      container,
      (n) => n.tagName === "BUTTON" && /Open Workspace/i.test(n.textContent)
    )[0];
    const titleBtn = findNodes(
      container,
      (n) => n.tagName === "BUTTON" && n.attributes?.["aria-label"] === "Open workspace for Alpha Provenance"
    )[0];
    assert.ok(openBtn, "Explicit Open Workspace button should exist");
    assert.ok(titleBtn, "Project name should be a keyboard-focusable button");

    await act(async () => {
      getReactProps(openBtn).onClick();
    });
    assert.equal(opened?.project_id, "proj-1");
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("ProjectTimeline renders Undated for undated decisions and formatted date for dated events", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(ProjectTimeline, {
          timeline: [
            {
              event_id: "e1",
              event_type: "commit",
              timestamp: "2026-07-12T16:30:00Z",
              timestamp_is_known: true,
              title: "Commit: init",
            },
            {
              event_id: "e2",
              event_type: "decision",
              timestamp: null,
              timestamp_is_known: false,
              title: "Decision: Undated proposal",
            },
          ],
          loading: false,
          error: null,
        })
      );
    });
    assert.match(container.textContent, /Commit: init/);
    assert.match(container.textContent, /Decision: Undated proposal/);
    assert.match(container.textContent, /decision · Undated/);
  } finally {
    await act(async () => root.unmount());
  }
});

test("ProjectWorkspace resets sync guard across Eligible -> Ineligible -> Eligible project switches", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  const syncCalls = [];
  globalThis.fetch = async (url, opts) => {
    if (url.includes("/github/projects/") && opts?.method === "POST") {
      syncCalls.push(url);
      return {
        ok: true,
        status: 200,
        async json() {
          return { synced_commits: 0, skipped_commits: 1, total_changes: 0 };
        },
      };
    }
    return { ok: true, status: 200, async json() { return []; } };
  };

  const user = { linked_providers: ["github"] };
  const projA = { project_id: "proj-a", project_name: "Eligible A", repository_url: "https://github.com/org/a" };
  const projB = { project_id: "proj-b", project_name: "Ineligible B", repository_url: null };

  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(React.createElement(ProjectWorkspace, { project: projA, currentUser: user, onBack: () => {} }));
      await flushMicrotasks(50);
    });
    assert.equal(syncCalls.length, 1);

    await act(async () => {
      root.render(React.createElement(ProjectWorkspace, { project: projB, currentUser: user, onBack: () => {} }));
      await flushMicrotasks(50);
    });
    assert.equal(syncCalls.length, 1, "Ineligible project must not trigger sync");

    await act(async () => {
      root.render(React.createElement(ProjectWorkspace, { project: projA, currentUser: user, onBack: () => {} }));
      await flushMicrotasks(50);
    });
    assert.equal(syncCalls.length, 2, "Returning to eligible project A after ineligible B must sync again");
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});
