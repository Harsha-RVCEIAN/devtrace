import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const workspacePath = path.resolve(frontendRoot, "src/pages/ProjectWorkspace.jsx");
const cacheDir = path.resolve(frontendRoot, "node_modules/.cache");
fs.mkdirSync(cacheDir, { recursive: true });
const bundleFile = path.resolve(cacheDir, "workspace_test_bundle.cjs");

await build({
  entryPoints: [workspacePath],
  bundle: true,
  platform: "node",
  format: "cjs",
  outfile: bundleFile,
  jsx: "automatic",
  external: ["react", "react-dom", "react/jsx-runtime", "lucide-react"],
  define: {
    "import.meta.env.VITE_API_BASE": '"http://localhost:8000"',
  },
});

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMClient = require("react-dom/client");
const { act } = require("react-dom/test-utils");
const { ProjectWorkspace, fetchAllPages } = require(bundleFile);
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

// Minimal DOM shim for React 18 createRoot + StrictMode in Node
function createMinimalDom() {
  function makeNode(tag) {
    const node = {
      tagName: String(tag).toUpperCase(),
      nodeType: 1,
      children: [],
      style: {},
      attributes: {},
      eventListeners: {},
      ownerDocument: null,
      parentNode: null,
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
    return node;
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
  const container = doc.createElement("div");
  return { doc, container };
}

function flushMicrotasks(ms = 30) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

// ============================================================================
// Bug 2: fetchAllPages pagination edge cases
// ============================================================================

test("fetchAllPages: empty first page", async () => {
  const res = await fetchAllPages(
    async () => [],
    "commit_id",
    () => false,
    { pageSize: 2, maxPages: 3 }
  );
  assert.deepEqual(res, { items: [], partialError: null });
});

test("fetchAllPages: partial first page", async () => {
  const res = await fetchAllPages(
    async () => [{ commit_id: "c1" }],
    "commit_id",
    () => false,
    { pageSize: 2, maxPages: 3 }
  );
  assert.equal(res.items.length, 1);
  assert.equal(res.partialError, null);
});

test("fetchAllPages: one full page followed by empty page", async () => {
  const pages = [[{ commit_id: "c1" }, { commit_id: "c2" }], []];
  let calls = 0;
  const res = await fetchAllPages(
    async () => pages[calls++],
    "commit_id",
    () => false,
    { pageSize: 2, maxPages: 3 }
  );
  assert.equal(res.items.length, 2);
  assert.equal(res.partialError, null);
  assert.equal(calls, 2);
});

test("fetchAllPages: multiple full pages followed by partial page", async () => {
  const pages = [
    [{ commit_id: "c1" }, { commit_id: "c2" }],
    [{ commit_id: "c3" }, { commit_id: "c4" }],
    [{ commit_id: "c5" }],
  ];
  let calls = 0;
  const res = await fetchAllPages(
    async () => pages[calls++],
    "commit_id",
    () => false,
    { pageSize: 2, maxPages: 5 }
  );
  assert.equal(res.items.length, 5);
  assert.equal(res.partialError, null);
});

test("fetchAllPages: maximum page limit reached with full final page reports incomplete data", async () => {
  const res = await fetchAllPages(
    async ({ offset }) => [
      { commit_id: `c_${offset}_1` },
      { commit_id: `c_${offset}_2` },
    ],
    "commit_id",
    () => false,
    { pageSize: 2, maxPages: 3 }
  );
  assert.equal(res.items.length, 6);
  assert.ok(res.partialError, "Expected partialError warning when maxPages reached with full page");
  assert.match(res.partialError, /maximum page limit/i);
});

test("fetchAllPages: API failure on later page preserves loaded items and sets partialError", async () => {
  let calls = 0;
  const res = await fetchAllPages(
    async () => {
      calls += 1;
      if (calls === 1) return [{ commit_id: "c1" }, { commit_id: "c2" }];
      throw new Error("Network timeout");
    },
    "commit_id",
    () => false,
    { pageSize: 2, maxPages: 5 }
  );
  assert.equal(res.items.length, 2);
  assert.equal(res.partialError, "Network timeout");
});

test("fetchAllPages: cancellation during pagination stops early", async () => {
  let cancelled = false;
  let calls = 0;
  const res = await fetchAllPages(
    async () => {
      calls += 1;
      cancelled = true;
      return [{ commit_id: "c1" }, { commit_id: "c2" }];
    },
    "commit_id",
    () => cancelled,
    { pageSize: 2, maxPages: 5 }
  );
  assert.equal(calls, 1);
  assert.equal(res.items.length, 0);
  assert.equal(res.partialError, null);
});

test("fetchAllPages: deduplicates records across pages", async () => {
  const pages = [
    [{ commit_id: "c1" }, { commit_id: "c2" }],
    [{ commit_id: "c2" }, { commit_id: "c3" }],
    [],
  ];
  let calls = 0;
  const res = await fetchAllPages(
    async () => pages[calls++],
    "commit_id",
    () => false,
    { pageSize: 2, maxPages: 5 }
  );
  assert.deepEqual(
    res.items.map((x) => x.commit_id),
    ["c1", "c2", "c3"]
  );
  assert.equal(res.partialError, null);
});

// ============================================================================
// Bug 1: React StrictMode auto-sync lifecycle
// ============================================================================

test("ProjectWorkspace under React.StrictMode: eligible project completes one effective sync", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  globalThis.window = globalThis;

  let syncAttempts = 0;
  let abortedAttempts = 0;
  let completedAttempts = 0;

  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (u.endsWith("/sync")) {
      syncAttempts += 1;
      return new Promise((resolve, reject) => {
        if (opts.signal?.aborted) {
          abortedAttempts += 1;
          const err = new Error("Aborted");
          err.name = "AbortError";
          return reject(err);
        }
        let timer;
        const onAbort = () => {
          clearTimeout(timer);
          abortedAttempts += 1;
          const err = new Error("Aborted");
          err.name = "AbortError";
          reject(err);
        };
        opts.signal?.addEventListener("abort", onAbort, { once: true });
        timer = setTimeout(() => {
          opts.signal?.removeEventListener?.("abort", onAbort);
          completedAttempts += 1;
          resolve({
            ok: true,
            status: 200,
            json: async () => ({
              project_id: "p1",
              synced_commits: 2,
              skipped_commits: 0,
              total_changes: 3,
            }),
          });
        }, 10);
      });
    }
    return { ok: true, status: 200, json: async () => [] };
  };

  try {
    let root;
    await act(async () => {
      root = ReactDOMClient.createRoot(container);
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(ProjectWorkspace, {
            project: {
              project_id: "p1",
              project_name: "Test Repo",
              repository_url: "https://github.com/org/repo",
              created_at: "2026-01-01T00:00:00Z",
            },
            currentUser: { user_id: "u1", linked_providers: ["github"] },
            onBack: () => {},
          })
        )
      );
    });
    await act(async () => {
      await flushMicrotasks(40);
    });

    assert.equal(syncAttempts, 2, "StrictMode runs setup twice");
    assert.equal(abortedAttempts, 1, "First StrictMode setup is aborted on cleanup");
    assert.equal(completedAttempts, 1, "Exactly one effective sync completes");
    assert.match(container.textContent, /Synced 2 new \(0 skipped\), 3 file change\(s\)/);

    await act(async () => {
      root.unmount();
      await flushMicrotasks(20);
    });
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("ProjectWorkspace under React.StrictMode: ineligible project does not sync, reopening triggers new sync, switching projects isolates state", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  globalThis.window = globalThis;

  const syncedUrls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (u.endsWith("/sync")) {
      return new Promise((resolve, reject) => {
        if (opts.signal?.aborted) {
          const err = new Error("Aborted");
          err.name = "AbortError";
          return reject(err);
        }
        let timer;
        opts.signal?.addEventListener("abort", () => {
          clearTimeout(timer);
          const err = new Error("Aborted");
          err.name = "AbortError";
          reject(err);
        }, { once: true });
        timer = setTimeout(() => {
          syncedUrls.push(u);
          resolve({
            ok: true,
            status: 200,
            json: async () => ({
              project_id: u.includes("/p1/") ? "p1" : "p2",
              synced_commits: 1,
              skipped_commits: 0,
              total_changes: 1,
            }),
          });
        }, 10);
      });
    }
    return { ok: true, status: 200, json: async () => [] };
  };

  try {
    // 1. Ineligible project (no repository_url)
    let root;
    await act(async () => {
      root = ReactDOMClient.createRoot(container);
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(ProjectWorkspace, {
            project: { project_id: "p_ineligible", project_name: "Local Only", created_at: "2026-01-01T00:00:00Z" },
            currentUser: { user_id: "u1", linked_providers: ["github"] },
            onBack: () => {},
          })
        )
      );
      await flushMicrotasks(30);
    });
    assert.equal(syncedUrls.length, 0, "Ineligible project must not attempt sync");

    // 2. Switch to eligible project p1
    await act(async () => {
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(ProjectWorkspace, {
            project: { project_id: "p1", project_name: "Repo 1", repository_url: "https://github.com/org/r1", created_at: "2026-01-01T00:00:00Z" },
            currentUser: { user_id: "u1", linked_providers: ["github"] },
            onBack: () => {},
          })
        )
      );
    });
    await act(async () => {
      await flushMicrotasks(40);
    });
    assert.equal(syncedUrls.filter((u) => u.includes("/p1/")).length, 1);

    // 3. Unmount and remount same project p1 (simulates returning to Projects & reopening)
    await act(async () => {
      root.unmount();
    });
    await act(async () => {
      root = ReactDOMClient.createRoot(container);
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(ProjectWorkspace, {
            project: { project_id: "p1", project_name: "Repo 1", repository_url: "https://github.com/org/r1", created_at: "2026-01-01T00:00:00Z" },
            currentUser: { user_id: "u1", linked_providers: ["github"] },
            onBack: () => {},
          })
        )
      );
    });
    await act(async () => {
      await flushMicrotasks(40);
    });
    assert.equal(syncedUrls.filter((u) => u.includes("/p1/")).length, 2, "Reopening same project triggers another sync");

    await act(async () => {
      root.unmount();
      await flushMicrotasks(20);
    });
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("ProjectWorkspace under React.StrictMode: failed sync shows error and remains retryable", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  globalThis.window = globalThis;

  let attempt = 0;
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (u.endsWith("/sync")) {
      if (opts.signal?.aborted) {
        const err = new Error("Aborted");
        err.name = "AbortError";
        throw err;
      }
      attempt += 1;
      // First non-aborted attempt fails, retry succeeds
      if (attempt <= 2) {
        return {
          ok: false,
          status: 502,
          json: async () => ({ detail: "GitHub upstream timeout" }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          project_id: "p_retry",
          synced_commits: 1,
          skipped_commits: 0,
          total_changes: 2,
        }),
      };
    }
    return { ok: true, status: 200, json: async () => [] };
  };

  try {
    let root;
    await act(async () => {
      root = ReactDOMClient.createRoot(container);
      root.render(
        React.createElement(
          React.StrictMode,
          null,
          React.createElement(ProjectWorkspace, {
            project: { project_id: "p_retry", project_name: "Retry Repo", repository_url: "https://github.com/org/retry", created_at: "2026-01-01T00:00:00Z" },
            currentUser: { user_id: "u1", linked_providers: ["github"] },
            onBack: () => {},
          })
        )
      );
      await flushMicrotasks(30);
    });
    assert.match(container.textContent, /GitHub upstream timeout/);
    assert.match(container.textContent, /Retry Sync/);

    // Click Retry Sync button in WorkspaceHeader
    const findButtons = (n) => {
      let out = [];
      if (n.tagName === "BUTTON") out.push(n);
      for (const c of n.children || []) out = out.concat(findButtons(c));
      return out;
    };
    const retryBtn = findButtons(container).find((b) => b.textContent.includes("Retry Sync"));
    assert.ok(retryBtn, "Retry Sync button should be rendered on error");

    // Trigger React onClick via __reactProps$ on the DOM node
    const propsKey = Object.keys(retryBtn).find((k) => k.startsWith("__reactProps$"));
    assert.ok(propsKey, "Expected React props on button");
    await act(async () => {
      await retryBtn[propsKey].onClick();
      await flushMicrotasks(30);
    });

    assert.match(container.textContent, /Synced 1 new \(0 skipped\), 2 file change\(s\)/);

    await act(async () => {
      root.unmount();
      await flushMicrotasks(20);
    });
  } finally {
    globalThis.fetch = origFetch;
  }
});
