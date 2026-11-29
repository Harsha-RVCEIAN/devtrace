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

const forgotBundle = await bundleEntry("src/pages/ForgotPassword.jsx", "forgot_test_bundle.cjs");
const resetBundle = await bundleEntry("src/pages/ResetPassword.jsx", "reset_test_bundle.cjs");
const loginBundle = await bundleEntry("src/pages/Login.jsx", "login_test_bundle.cjs");

const require = createRequire(import.meta.url);
const React = require("react");
const ReactDOMClient = require("react-dom/client");
const { act } = React;
const { ForgotPassword, validateEmailAddress } = require(forgotBundle);
const { ResetPassword, validateNewPassword } = require(resetBundle);
const { Login } = require(loginBundle);
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
if (!globalThis.window) globalThis.window = globalThis;
if (!globalThis.window.history) {
  globalThis.window.history = { replaceState() {}, pushState() {} };
}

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
      type: "",
      disabled: false,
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
        if (k === "type") this.type = String(v);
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
  const container = doc.createElement("div");
  return { doc, container };
}

function findNodes(root, predicate, results = []) {
  if (!root || typeof root !== "object") return results;
  if (predicate(root)) results.push(root);
  if (Array.isArray(root.children)) {
    for (const child of root.children) {
      findNodes(child, predicate, results);
    }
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

test("validateEmailAddress validates email structure accurately", () => {
  assert.equal(validateEmailAddress("user@example.com"), null);
  assert.equal(validateEmailAddress("  USER@sub.domain.org "), null);
  assert.ok(validateEmailAddress(""));
  assert.ok(validateEmailAddress("not-an-email"));
  assert.ok(validateEmailAddress("bad@domain"));
  assert.ok(validateEmailAddress("a b@example.com"));
});

test("validateNewPassword enforces 8-128 char policy and match check", () => {
  assert.equal(validateNewPassword("StrongPass123!", "StrongPass123!"), null);
  assert.match(validateNewPassword("short", "short"), /at least 8/i);
  assert.match(validateNewPassword("        ", "        "), /spaces/i);
  assert.match(validateNewPassword("StrongPass123!", "Different123!"), /do not match/i);
});

test("ForgotPassword submits real POST /auth/forgot-password and displays generic message", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const calls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts) => {
    calls.push({ url, opts });
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          message: "If an account exists for this email, password reset instructions will be sent.",
        };
      },
    };
  };

  let backClicked = false;
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(React.createElement(ForgotPassword, { onBackToLogin: () => { backClicked = true; } }));
    });

    const input = findNodes(container, (n) => n.tagName === "INPUT")[0];
    const form = findNodes(container, (n) => n.tagName === "FORM")[0];

    await act(async () => {
      getReactProps(input).onChange({ target: { value: "User@Example.com" } });
    });

    await act(async () => {
      await getReactProps(form).onSubmit({ preventDefault() {} });
      await flushMicrotasks();
    });

    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "http://localhost:8000/auth/forgot-password");
    assert.equal(calls[0].opts.method, "POST");
    assert.equal(calls[0].opts.body, JSON.stringify({ email: "user@example.com" }));
    assert.match(container.textContent, /If an account exists for this email/i);

    const returnBtn = findNodes(container, (n) => n.tagName === "BUTTON" && /Return to Login/i.test(n.textContent))[0];
    await act(async () => {
      getReactProps(returnBtn).onClick();
    });
    assert.equal(backClicked, true);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("ForgotPassword does not fake success on 503 or network error", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: false,
    status: 503,
    async json() {
      return { detail: "Password reset email delivery is not configured on the server." };
    },
  });

  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(React.createElement(ForgotPassword, { onBackToLogin: () => {} }));
    });

    const input = findNodes(container, (n) => n.tagName === "INPUT")[0];
    const form = findNodes(container, (n) => n.tagName === "FORM")[0];
    await act(async () => {
      getReactProps(input).onChange({ target: { value: "dev@example.com" } });
    });
    await act(async () => {
      await getReactProps(form).onSubmit({ preventDefault() {} });
      await flushMicrotasks();
    });

    assert.match(container.textContent, /not configured on the server/i);
    assert.equal(findNodes(container, (n) => n.attributes?.role === "status").length, 0);
    assert.match(container.textContent, /Send reset instructions/i);

    // Network failure
    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    await act(async () => {
      await getReactProps(form).onSubmit({ preventDefault() {} });
      await flushMicrotasks();
    });
    assert.match(container.textContent, /Unable to reach the server/i);
    assert.equal(findNodes(container, (n) => n.attributes?.role === "status").length, 0);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});

test("ResetPassword handles missing token, mismatch feedback, valid reset, and expired token error", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;

  // 1. Missing token
  const root1 = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root1.render(
        React.createElement(ResetPassword, {
          token: "",
          onBackToLogin: () => {},
          onRequestNewLink: () => {},
        })
      );
    });
    assert.match(container.textContent, /invalid or incomplete/i);
  } finally {
    await act(async () => root1.unmount());
  }

  // 2. Valid reset submits POST /auth/reset-password and shows confirmation without auto-login
  const calls = [];
  let resetSuccessCalled = false;
  globalThis.fetch = async (url, opts) => {
    calls.push({ url, opts });
    return {
      ok: true,
      status: 200,
      async json() {
        return { message: "Your password has been reset successfully." };
      },
    };
  };

  const root2 = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root2.render(
        React.createElement(ResetPassword, {
          token: "valid_token_abc123456",
          onBackToLogin: () => {},
          onRequestNewLink: () => {},
          onResetSuccess: () => { resetSuccessCalled = true; },
        })
      );
    });

    const inputs = findNodes(container, (n) => n.tagName === "INPUT");
    assert.equal(inputs.length, 2);

    // Trigger mismatch feedback first
    await act(async () => {
      getReactProps(inputs[0]).onChange({ target: { value: "NewSecurePass123!" } });
      getReactProps(inputs[1]).onChange({ target: { value: "Mismatch123!" } });
    });
    assert.match(container.textContent, /Passwords do not match/i);

    // Fix confirm password and submit
    await act(async () => {
      getReactProps(inputs[1]).onChange({ target: { value: "NewSecurePass123!" } });
    });
    const form = findNodes(container, (n) => n.tagName === "FORM")[0];
    await act(async () => {
      await getReactProps(form).onSubmit({ preventDefault() {} });
      await flushMicrotasks();
    });

    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "http://localhost:8000/auth/reset-password");
    assert.equal(
      calls[0].opts.body,
      JSON.stringify({ token: "valid_token_abc123456", new_password: "NewSecurePass123!" })
    );
    assert.equal(resetSuccessCalled, true);
    assert.match(container.textContent, /reset successfully/i);
    assert.match(container.textContent, /Return to Login/i);
  } finally {
    await act(async () => root2.unmount());
    globalThis.fetch = origFetch;
  }

  // 3. Expired/invalid token shows error + request new link option
  globalThis.fetch = async () => ({
    ok: false,
    status: 400,
    async json() {
      return { detail: "This password reset link has expired. Please request a new one." };
    },
  });

  const root3 = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root3.render(
        React.createElement(ResetPassword, {
          token: "expired_token_123456",
          onBackToLogin: () => {},
          onRequestNewLink: () => {},
        })
      );
    });

    const inputs = findNodes(container, (n) => n.tagName === "INPUT");
    await act(async () => {
      getReactProps(inputs[0]).onChange({ target: { value: "NewSecurePass123!" } });
      getReactProps(inputs[1]).onChange({ target: { value: "NewSecurePass123!" } });
    });
    const form = findNodes(container, (n) => n.tagName === "FORM")[0];
    await act(async () => {
      await getReactProps(form).onSubmit({ preventDefault() {} });
      await flushMicrotasks();
    });

    assert.match(container.textContent, /expired/i);
    assert.match(container.textContent, /Request a new password reset link/i);
  } finally {
    await act(async () => root3.unmount());
    globalThis.fetch = origFetch;
  }
});

test("Login exposes Forgot password link and displays OAuth 503 error when provider unconfigured", async () => {
  const { doc, container } = createMinimalDom();
  globalThis.document = doc;
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: false,
    type: "cors",
    status: 503,
    async json() {
      return { detail: "GitHub OAuth is not configured on the server." };
    },
  });

  let forgotClicked = false;
  const root = ReactDOMClient.createRoot(container);
  try {
    await act(async () => {
      root.render(
        React.createElement(Login, {
          onAuthSuccess: () => {},
          onForgotPassword: () => { forgotClicked = true; },
        })
      );
    });

    const forgotBtn = findNodes(
      container,
      (n) => n.tagName === "BUTTON" && /Forgot password\?/i.test(n.textContent)
    )[0];
    assert.ok(forgotBtn, "Forgot password button should be rendered on Login");
    await act(async () => {
      getReactProps(forgotBtn).onClick();
    });
    assert.equal(forgotClicked, true);

    const ghLink = findNodes(
      container,
      (n) => n.tagName === "A" && /Continue with GitHub/i.test(n.textContent)
    )[0];
    await act(async () => {
      await getReactProps(ghLink).onClick({ preventDefault() {} });
      await flushMicrotasks();
    });
    assert.match(container.textContent, /GitHub OAuth is not configured/i);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = origFetch;
  }
});
