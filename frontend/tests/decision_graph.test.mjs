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

const graphBundle = path.resolve(cacheDir, "decision_graph_full_test.cjs");
await build({
  entryPoints: [path.resolve(frontendRoot, "src/components/workspace/DecisionGraphView.jsx")],
  bundle: true,
  platform: "node",
  format: "cjs",
  outfile: graphBundle,
  jsx: "automatic",
  external: ["react", "react-dom", "react/jsx-runtime", "lucide-react"],
  define: { "import.meta.env.VITE_API_BASE": '"http://localhost:8000"' },
});

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMClient = require("react-dom/client");
const { act } = React;
const { DecisionGraphView, buildDecisionGraphLayout } = require(graphBundle);

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
if (!globalThis.window) globalThis.window = globalThis;

function createDom() {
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
      focused: false,
      focus() {
        this.focused = true;
        doc.activeElement = this;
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
      },
      removeAttribute(k) {
        delete this.attributes[k];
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

function findNodes(root, predicate, out = []) {
  if (!root || typeof root !== "object") return out;
  if (predicate(root)) out.push(root);
  if (Array.isArray(root.children)) {
    for (const c of root.children) findNodes(c, predicate, out);
  }
  return out;
}

function reactProps(node) {
  const k = Object.keys(node).find((key) => key.startsWith("__reactProps$"));
  return k ? node[k] : null;
}

function flush(ms = 30) {
  return new Promise((r) => setTimeout(r, ms));
}

test("1-6. buildDecisionGraphLayout handles empty, single, multi-chain, missing target, self-loop, and cycles", () => {
  // 1. Empty graph
  const empty = buildDecisionGraphLayout([]);
  assert.equal(empty.nodes.length, 0);
  assert.equal(empty.edges.length, 0);
  assert.equal(empty.warnings.length, 0);

  // 2. Single decision (no edges invented)
  const single = buildDecisionGraphLayout([
    { decision_id: "d1", title: "Use PostgreSQL", status: "active", decision_type: "db", replaced_by_decision_id: null },
  ]);
  assert.equal(single.nodes.length, 1);
  assert.equal(single.edges.length, 0);

  // 3 & 4. Multiple decisions + replacement chain Old -> Mid -> New + standalone
  const multi = buildDecisionGraphLayout([
    { decision_id: "d1", title: "JWT", status: "replaced", decision_type: "auth", replaced_by_decision_id: "d2" },
    { decision_id: "d2", title: "Cookies", status: "replaced", decision_type: "auth", replaced_by_decision_id: "d3" },
    { decision_id: "d3", title: "Redis Sessions", status: "active", decision_type: "auth", replaced_by_decision_id: null },
    { decision_id: "d4", title: "Use Vite", status: "proposed", decision_type: "build", replaced_by_decision_id: null },
  ]);
  assert.equal(multi.nodes.length, 4);
  assert.equal(multi.edges.length, 2);
  assert.deepEqual(multi.edges.map((e) => e.id), ["d1->d2", "d2->d3"]);
  const n1 = multi.nodes.find((n) => n.id === "d1");
  const n2 = multi.nodes.find((n) => n.id === "d2");
  const n3 = multi.nodes.find((n) => n.id === "d3");
  assert.ok(n1.x < n2.x && n2.x < n3.x, "Replacement chain must flow left-to-right");

  // 5. Missing replacement target
  const missing = buildDecisionGraphLayout([
    { decision_id: "d1", title: "Orphan Ref", status: "replaced", replaced_by_decision_id: "ghost-99999" },
  ]);
  assert.equal(missing.edges.length, 0, "Must never invent edge to missing target");
  assert.equal(missing.missingTargets.length, 1);
  assert.ok(missing.warnings.some((w) => /not present/i.test(w)));

  // 6. Circular relationship + self-loop (must terminate cleanly and warn)
  const cyclic = buildDecisionGraphLayout([
    { decision_id: "c1", title: "Cycle A", status: "replaced", replaced_by_decision_id: "c2" },
    { decision_id: "c2", title: "Cycle B", status: "replaced", replaced_by_decision_id: "c1" },
    { decision_id: "s1", title: "Self Ref", status: "replaced", replaced_by_decision_id: "s1" },
  ]);
  assert.equal(cyclic.nodes.length, 3);
  assert.ok(cyclic.edges.some((e) => e.isCycleEdge), "Cycle edge must be flagged");
  assert.ok(cyclic.warnings.some((w) => /circular replacement/i.test(w)));
  assert.ok(cyclic.warnings.some((w) => /self-replacement/i.test(w)));
});

test("7-13. DecisionGraphView renders SVG nodes/edges, lazy-loads details, handles errors, project switch, and undated decisions", async () => {
  const { doc, container } = createDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  let failEvidence = false;
  const fetchCalls = [];
  globalThis.fetch = async (url) => {
    fetchCalls.push(url);
    if (url.endsWith("/decisions/d1/alternatives")) {
      return {
        ok: true,
        status: 200,
        async json() {
          return [
            { alternative_id: "a1", description: "Stateless JWT", selection_status: "selected" },
            { alternative_id: "a2", description: "Basic Auth", selection_status: "rejected" },
          ];
        },
      };
    }
    if (url.endsWith("/decisions/d1/evidence")) {
      if (failEvidence) {
        return { ok: false, status: 500, async json() { return { detail: "Evidence service error" }; } };
      }
      return {
        ok: true,
        status: 200,
        async json() {
          return [{ evidence_id: "e1", evidence_type: "adr", source_reference: "docs/adr-001.md" }];
        },
      };
    }
    return { ok: true, status: 200, async json() { return []; } };
  };

  const projADecisions = [
    {
      decision_id: "d1",
      title: "Initial JWT Auth",
      description: "First auth iteration",
      reason_text: "Fast MVP setup",
      reason_source_type: "EXPLICIT",
      decision_type: "security",
      status: "replaced",
      replaced_by_decision_id: "d2",
      decided_at: "2026-07-10T10:00:00Z",
    },
    {
      decision_id: "d2",
      title: "Redis Session Auth",
      description: "Revocable sessions",
      reason_text: null,
      reason_source_type: "UNKNOWN",
      decision_type: "security",
      status: "active",
      replaced_by_decision_id: null,
      decided_at: null, // Undated
    },
  ];

  const root = ReactDOMClient.createRoot(container);
  try {
    // Render empty first
    await act(async () => {
      root.render(
        React.createElement(DecisionGraphView, {
          key: "empty",
          decisions: [],
          decisionsLoading: false,
          decisionsError: null,
          timeline: [],
          timelineLoading: false,
          timelineError: null,
        })
      );
    });
    assert.match(container.textContent, /No decisions recorded/i);
    assert.equal(fetchCalls.length, 0, "Lazy loading must not fetch before selection");

    // Render Project A with chain + undated decision
    await act(async () => {
      root.render(
        React.createElement(DecisionGraphView, {
          key: "proj-a",
          decisions: projADecisions,
          decisionsLoading: false,
          decisionsError: null,
          timeline: [
            { event_id: "d2", event_type: "decision", timestamp: null, timestamp_is_known: false, title: "Decision: Redis Session Auth" },
          ],
          timelineLoading: false,
          timelineError: null,
        })
      );
    });

    const svgNodes = findNodes(container, (n) => n.attributes?.["data-node-id"]);
    const svgEdges = findNodes(container, (n) => n.attributes?.["data-edge-id"]);
    assert.equal(svgNodes.length, 2);
    assert.equal(svgEdges.length, 1);
    assert.equal(svgEdges[0].attributes["data-edge-id"], "d1->d2");
    assert.match(container.textContent, /Undated/);
    assert.equal(fetchCalls.length, 0, "Must not prefetch alternatives/evidence before selecting a node");

    // Select d1 via keyboard Enter
    const nodeD1 = svgNodes.find((n) => n.attributes["data-node-id"] === "d1");
    await act(async () => {
      reactProps(nodeD1).onKeyDown({ key: "Enter", preventDefault() {} });
      await flush();
    });

    assert.equal(nodeD1.attributes["aria-pressed"], "true");
    assert.match(container.textContent, /Fast MVP setup/);
    assert.match(container.textContent, /Stateless JWT/);
    assert.match(container.textContent, /docs\/adr-001\.md/);
    assert.match(container.textContent, /Replaced by → Redis Session Auth/);

    // Navigate to connected replacing node via button in detail panel
    const navBtn = findNodes(
      container,
      (n) => n.tagName === "BUTTON" && /Replaced by → Redis Session Auth/.test(n.textContent)
    )[0];
    assert.ok(navBtn);
    await act(async () => {
      await reactProps(navBtn).onClick();
      await flush();
    });
    assert.match(container.textContent, /Replaces ← Initial JWT Auth/);
    assert.match(container.textContent, /Undated/);

    // Test API failure on evidence fetch with fresh mount (uncached)
    failEvidence = true;
    await act(async () => {
      root.render(
        React.createElement(DecisionGraphView, {
          key: "proj-a-err",
          decisions: projADecisions,
          decisionsLoading: false,
          decisionsError: null,
          timeline: [],
          timelineLoading: false,
          timelineError: null,
        })
      );
    });
    const nodeD1Err = findNodes(container, (n) => n.attributes?.["data-node-id"] === "d1")[0];
    await act(async () => {
      await reactProps(nodeD1Err).onClick();
      await flush();
    });
    assert.match(container.textContent, /Stateless JWT/);
    assert.match(container.textContent, /Evidence service error/);

    // 12. Project switching resets selection and cache cleanly
    await act(async () => {
      root.render(
        React.createElement(DecisionGraphView, {
          key: "proj-b",
          decisions: [
            { decision_id: "b1", title: "Project B Choice", description: "Isolated", decision_type: "arch", status: "active" },
          ],
          decisionsLoading: false,
          decisionsError: null,
          timeline: [],
          timelineLoading: false,
          timelineError: null,
        })
      );
    });
    assert.match(container.textContent, /Project B Choice/);
    assert.doesNotMatch(container.textContent, /Initial JWT Auth/);
    assert.doesNotMatch(container.textContent, /Stateless JWT/);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});
