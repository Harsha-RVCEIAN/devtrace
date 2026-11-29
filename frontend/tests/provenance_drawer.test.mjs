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

const provBundle = path.resolve(cacheDir, "provenance_drawer_full_test.cjs");
await build({
  entryPoints: [path.resolve(frontendRoot, "src/components/workspace/ProvenanceInspector.jsx")],
  bundle: true,
  platform: "node",
  format: "cjs",
  outfile: provBundle,
  jsx: "automatic",
  external: ["react", "react-dom", "react/jsx-runtime", "lucide-react"],
  define: { "import.meta.env.VITE_API_BASE": '"http://localhost:8000"' },
});

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMClient = require("react-dom/client");
const { act } = React;
const { ProvenanceInspector } = require(provBundle);

globalThis.IS_REACT_ACT_ENVIRONMENT = true;

function createDom() {
  const windowListeners = {};
  if (!globalThis.window) globalThis.window = globalThis;
  globalThis.window.addEventListener = (type, fn) => {
    windowListeners[type] = windowListeners[type] || [];
    windowListeners[type].push(fn);
  };
  globalThis.window.removeEventListener = (type, fn) => {
    windowListeners[type] = (windowListeners[type] || []).filter((f) => f !== fn);
  };
  globalThis.window.dispatchKeyDown = (key) => {
    for (const fn of [...(windowListeners.keydown || [])]) {
      fn({ key, preventDefault() {} });
    }
  };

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
      focused: false,
      get options() {
        return this.children;
      },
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
  doc.defaultView = globalThis.window;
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

const COMMIT_1 = {
  commit_id: "c1",
  commit_hash: "abcdef1234567890",
  message: "feat: implement auth middleware",
  commit_time: "2026-07-12T10:00:00Z",
};

const FULL_CHANGE = {
  change_id: "ch-full",
  file_path: "app/auth.py",
  change_type: "modified",
  origin: "ai_exact",
  confidence: 0.94,
  lines_added: 42,
  lines_deleted: 5,
  line_start: 10,
  line_end: 52,
  commit: COMMIT_1,
  interaction: {
    interaction_id: "i1",
    tool_name: "Cursor",
    model_name: "claude-3.5",
    prompt: "Add session cookie middleware",
    response: "Implemented session middleware.",
  },
  decision: {
    decision_id: "dec-1",
    title: "Use HTTP-Only Cookies",
    description: "Store sessions in HTTP-only cookies",
    decision_type: "security",
    status: "active",
    reason_text: "Mitigates XSS token theft",
    reason_source_type: "EXPLICIT",
    alternatives: [{ alternative_id: "a1", description: "localStorage JWT", selection_status: "rejected" }],
    evidence: [{ evidence_id: "e1", evidence_type: "owasp", source_reference: "OWASP Session Cheatsheet" }],
  },
};

const UNLINKED_CHANGE = {
  change_id: "ch-unlinked",
  file_path: "app/utils.py",
  change_type: "added",
  origin: "ai_inferred",
  confidence: 0.72,
  lines_added: 12,
  lines_deleted: 0,
  line_start: null,
  line_end: null,
  commit: null,
  interaction: null,
  decision: null,
};

const DECISIONS = [
  { decision_id: "dec-1", title: "Use HTTP-Only Cookies", status: "active" },
  { decision_id: "dec-2", title: "Use PostgreSQL", status: "active" },
  { decision_id: "dec-prop", title: "Proposed Draft", status: "proposed" },
];

test("1-8. Drawer opens, shows loading then full provenance, closes via button & Escape, and restores focus", async () => {
  const { doc, container } = createDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  let resolveFetch;
  const requestedUrls = [];
  globalThis.fetch = (url) => {
    requestedUrls.push(url);
    return new Promise((resolve) => {
      resolveFetch = () =>
        resolve({ ok: true, status: 200, async json() { return FULL_CHANGE; } });
    });
  };

  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(ProvenanceInspector, {
          commits: [COMMIT_1],
          codeChanges: [FULL_CHANGE],
          decisions: DECISIONS,
          commitsLoading: false,
          commitsError: null,
          changesLoading: false,
          changesError: null,
        })
      );
    });

    // Select commit
    const commitBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /abcdef1/.test(n.textContent))[0];
    await act(async () => reactProps(commitBtn).onClick());

    // Click file row -> drawer opens in loading state
    const fileBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /app\/auth\.py/.test(n.textContent))[0];
    await act(async () => {
      reactProps(fileBtn).onClick({ currentTarget: fileBtn });
    });

    const dialog = findNodes(container, (n) => n.attributes?.role === "dialog")[0];
    assert.ok(dialog, "Drawer dialog must open on file selection");
    assert.equal(dialog.attributes["aria-modal"], "true");
    assert.equal(requestedUrls[0], "http://localhost:8000/changes/ch-full/provenance");
    assert.match(dialog.textContent, /Loading provenance/i);
    // Focus moved to close button
    const closeBtn = findNodes(dialog, (n) => n.attributes?.["aria-label"] === "Close provenance drawer")[0];
    assert.equal(doc.activeElement, closeBtn);

    // Resolve provenance fetch -> full details render
    await act(async () => {
      resolveFetch();
      await flush();
    });
    assert.match(dialog.textContent, /Lines 10–52/);
    assert.match(dialog.textContent, /abcdef1234567890/);
    assert.match(dialog.textContent, /Cursor \/ claude-3\.5/);
    assert.match(dialog.textContent, /Use HTTP-Only Cookies/);
    assert.match(dialog.textContent, /localStorage JWT/);
    assert.match(dialog.textContent, /OWASP Session Cheatsheet/);

    // Close via Escape -> drawer closes & focus restores to file row
    await act(async () => {
      globalThis.window.dispatchKeyDown("Escape");
    });
    assert.equal(findNodes(container, (n) => n.attributes?.role === "dialog").length, 0);
    assert.equal(doc.activeElement, fileBtn, "Focus must restore to triggering file row");

    // Reopen and close via close button
    await act(async () => {
      reactProps(fileBtn).onClick({ currentTarget: fileBtn });
    });
    await act(async () => {
      resolveFetch();
      await flush();
    });
    const closeBtn2 = findNodes(container, (n) => n.attributes?.["aria-label"] === "Close provenance drawer")[0];
    await act(async () => reactProps(closeBtn2).onClick());
    assert.equal(findNodes(container, (n) => n.attributes?.role === "dialog").length, 0);
    assert.equal(doc.activeElement, fileBtn);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("5, 9, 10. Drawer handles API errors, switching files mid-flight, and project switch abort safely", async () => {
  const { doc, container } = createDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  let resolveFirst;
  let abortedSignals = 0;
  globalThis.fetch = (url, opts) => {
    if (opts?.signal) {
      opts.signal.addEventListener("abort", () => {
        abortedSignals += 1;
      });
    }
    if (url.includes("ch-full")) {
      return new Promise((resolve) => {
        resolveFirst = () =>
          resolve({ ok: true, status: 200, async json() { return FULL_CHANGE; } });
      });
    }
    if (url.includes("ch-err")) {
      return Promise.resolve({ ok: false, status: 500, async json() { return { detail: "Provenance backend failed" }; } });
    }
    return Promise.resolve({ ok: true, status: 200, async json() { return UNLINKED_CHANGE; } });
  };

  const errChange = { ...UNLINKED_CHANGE, change_id: "ch-err", file_path: "app/broken.py", commit: COMMIT_1 };
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(ProvenanceInspector, {
          key: "p1",
          commits: [COMMIT_1],
          codeChanges: [FULL_CHANGE, errChange],
          decisions: DECISIONS,
          commitsLoading: false,
          commitsError: null,
          changesLoading: false,
          changesError: null,
        })
      );
    });

    const commitBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /abcdef1/.test(n.textContent))[0];
    await act(async () => reactProps(commitBtn).onClick());

    // Start slow request for ch-full, then immediately switch to ch-err
    const authBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /app\/auth\.py/.test(n.textContent))[0];
    const brokenBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /app\/broken\.py/.test(n.textContent))[0];

    await act(async () => {
      reactProps(authBtn).onClick({ currentTarget: authBtn });
    });
    await act(async () => {
      await reactProps(brokenBtn).onClick({ currentTarget: brokenBtn });
      await flush();
    });

    // Late resolution of first request must be ignored
    await act(async () => {
      resolveFirst();
      await flush();
    });

    assert.ok(abortedSignals >= 1, "In-flight request should be aborted on file switch");
    const dialog = findNodes(container, (n) => n.attributes?.role === "dialog")[0];
    assert.match(dialog.textContent, /Provenance backend failed/);
    assert.doesNotMatch(dialog.textContent, /Use HTTP-Only Cookies/);

    // Start new slow request, then switch project (unmount/remount via key)
    await act(async () => {
      reactProps(authBtn).onClick({ currentTarget: authBtn });
    });
    const abortsBeforeSwitch = abortedSignals;
    await act(async () => {
      root.render(
        React.createElement(ProvenanceInspector, {
          key: "p2",
          commits: [],
          codeChanges: [],
          decisions: [],
          commitsLoading: false,
          commitsError: null,
          changesLoading: false,
          changesError: null,
        })
      );
    });
    assert.equal(abortedSignals, abortsBeforeSwitch + 1, "Unmount on project switch must abort pending fetch");
    assert.equal(findNodes(container, (n) => n.attributes?.role === "dialog").length, 0);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("11-16. Missing links, Unknown provenance, active-only linking, error preservation, and overwrite confirmation", async () => {
  const { doc, container } = createDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  let failPatch = true;
  const patchCalls = [];
  globalThis.fetch = async (url, opts) => {
    if (opts?.method === "PATCH") {
      patchCalls.push({ url, body: JSON.parse(opts.body) });
      if (failPatch) {
        return { ok: false, status: 500, async json() { return { detail: "PATCH failed" }; } };
      }
      const nextDec = DECISIONS.find((d) => d.decision_id === JSON.parse(opts.body).decision_id) || null;
      return {
        ok: true,
        status: 200,
        async json() {
          return { ...UNLINKED_CHANGE, decision: nextDec ? { ...nextDec, description: "Linked desc", alternatives: [], evidence: [] } : null };
        },
      };
    }
    return { ok: true, status: 200, async json() { return UNLINKED_CHANGE; } };
  };

  let onLinkedCalls = [];
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(ProvenanceInspector, {
          commits: [],
          codeChanges: [UNLINKED_CHANGE],
          decisions: DECISIONS,
          commitsLoading: false,
          commitsError: null,
          changesLoading: false,
          changesError: null,
          onChangeLinked: (u) => onLinkedCalls.push(u),
        })
      );
    });

    // Open uncommitted change
    const uncBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /Uncommitted \/ Standalone Changes \(1\)/.test(n.textContent))[0];
    await act(async () => reactProps(uncBtn).onClick());

    const fileBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /app\/utils\.py/.test(n.textContent))[0];
    await act(async () => {
      await reactProps(fileBtn).onClick({ currentTarget: fileBtn });
      await flush();
    });

    const dialog = findNodes(container, (n) => n.attributes?.role === "dialog")[0];
    assert.match(dialog.textContent, /Unknown provenance/);
    assert.match(dialog.textContent, /Not linked/);

    // Verify select contains ONLY active decisions (excludes "Proposed Draft")
    const select = findNodes(dialog, (n) => n.tagName === "SELECT")[0];
    assert.match(select.textContent, /Use HTTP-Only Cookies/);
    assert.match(select.textContent, /Use PostgreSQL/);
    assert.doesNotMatch(select.textContent, /Proposed Draft/);

    // Link to dec-1 -> first fails (preserves existing data, no onChangeLinked)
    await act(async () => reactProps(select).onChange({ target: { value: "dec-1" } }));
    const linkBtn = findNodes(dialog, (n) => n.tagName === "BUTTON" && /Link Decision/.test(n.textContent))[0];
    await act(async () => {
      await reactProps(linkBtn).onClick();
      await flush();
    });
    assert.match(dialog.textContent, /PATCH failed/);
    assert.match(dialog.textContent, /Unknown provenance/, "Failed PATCH must not discard existing data");
    assert.equal(onLinkedCalls.length, 0);

    // Retry PATCH -> succeeds
    failPatch = false;
    await act(async () => {
      await reactProps(linkBtn).onClick();
      await flush();
    });
    assert.equal(patchCalls[1].body.decision_id, "dec-1");
    assert.equal(onLinkedCalls.length, 1);
    assert.match(dialog.textContent, /Decision link saved/);
    assert.doesNotMatch(dialog.textContent, /Unknown provenance/);

    // Attempt to overwrite existing link dec-1 -> dec-2: requires confirmation before PATCH
    await act(async () => reactProps(select).onChange({ target: { value: "dec-2" } }));
    const linkBtn2 = findNodes(dialog, (n) => n.tagName === "BUTTON" && /Link Decision/.test(n.textContent))[0];
    const patchCountBeforeConfirm = patchCalls.length;
    await act(async () => reactProps(linkBtn2).onClick());
    assert.equal(patchCalls.length, patchCountBeforeConfirm, "Must require confirmation before overwriting");
    assert.match(dialog.textContent, /Confirm Replace/);

    const confirmBtn = findNodes(dialog, (n) => n.tagName === "BUTTON" && /Confirm Replace/.test(n.textContent))[0];
    await act(async () => {
      await reactProps(confirmBtn).onClick();
      await flush();
    });
    assert.equal(patchCalls.length, patchCountBeforeConfirm + 1);
    assert.equal(patchCalls[patchCalls.length - 1].body.decision_id, "dec-2");
    assert.equal(onLinkedCalls.length, 2);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});
