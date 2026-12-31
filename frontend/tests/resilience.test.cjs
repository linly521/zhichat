const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");
const dependencyRequire = createRequire(path.join(
  process.env.FRONTEND_DEPENDENCIES || path.resolve(__dirname, ".."), "package.json",
));
const ts = dependencyRequire("typescript");
const React = dependencyRequire("react");
const { createRoot } = dependencyRequire("react-dom/client");
const act = React.act || dependencyRequire("react-dom/test-utils").act;
const frontend = path.resolve(__dirname, "..");

function sourceLoader(shims = {}) {
  const cache = new Map();
  function load(filename) {
    const full = [filename, filename + ".ts", filename + ".tsx"].find((file) => fs.existsSync(file) && fs.statSync(file).isFile());
    if (!full) throw new Error("Source file not found: " + filename);
    if (cache.has(full)) return cache.get(full);
    const module = { exports: {} };
    cache.set(full, module.exports);
    const js = ts.transpileModule(fs.readFileSync(full, "utf8"), {
      fileName: full,
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
        esModuleInterop: true, jsx: ts.JsxEmit.React },
    }).outputText;
    new Function("require", "module", "exports", js)((name) => {
      if (Object.hasOwn(shims, name)) return shims[name];
      return name.startsWith(".") ? load(path.resolve(path.dirname(full), name)) : dependencyRequire(name);
    }, module, module.exports);
    cache.set(full, module.exports);
    return module.exports;
  }
  return load;
}

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    get length() { return values.size; },
    key: (index) => [...values.keys()][index] ?? null,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
    clear: () => values.clear(),
  };
}

const load = sourceLoader();
const { createResilientStorage } = load(path.join(frontend, "app/chat/safe-storage"));
const { getMessageCitations, parseHandbookResult, extractAnswerCitations } = load(path.join(frontend, "app/chat/citations"));
const storageSource = load(path.join(frontend, "app/chat/storage"));

test("blocked or absent browser storage supports the complete Storage interface and warns once", () => {
  for (const getStorage of [() => { throw new Error("SecurityError"); }, () => null, () => undefined]) {
    const errors = [];
    const storage = createResilientStorage(getStorage, (error) => errors.push(error));
    storage.setItem("answer", 42);
    storage.setItem("empty", "");
    assert.equal(storage.length, 2);
    assert.equal(storage.key(0), "answer");
    assert.equal(storage.key(9), null);
    assert.equal(storage.getItem("answer"), "42");
    assert.equal(storage.getItem("empty"), "");
    storage.removeItem("answer");
    assert.equal(storage.getItem("answer"), null);
    storage.clear();
    assert.equal(storage.length, 0);
    assert.equal(errors.length, 1);
  }
});

test("a quota failure preserves existing history and the failed write in a persistent memory mirror", () => {
  const real = memoryStorage({ existing: "saved" });
  let warnings = 0;
  const storage = createResilientStorage(() => real, () => warnings++);
  real.setItem = () => { throw new DOMException("Full", "QuotaExceededError"); };
  storage.setItem("new", "session");
  assert.equal(storage.getItem("existing"), "saved");
  assert.equal(storage.getItem("new"), "session");
  storage.setItem("new", "updated");
  storage.removeItem("existing");
  assert.equal(storage.getItem("new"), "updated");
  assert.equal(storage.getItem("existing"), null);
  assert.equal(storage.length, 1);
  assert.equal(warnings, 1);
});

test("read, enumeration, deletion and clear failures safely switch to the current mirror", () => {
  for (const operation of ["getItem", "key", "length", "removeItem", "clear"]) {
    const real = memoryStorage({ keep: "value", remove: "gone" });
    let warnings = 0;
    const storage = createResilientStorage(() => real, () => warnings++);
    if (operation === "length") Object.defineProperty(real, "length", { get() { throw new Error("unavailable"); } });
    else real[operation] = () => { throw new Error("unavailable"); };
    if (operation === "getItem") assert.equal(storage.getItem("keep"), "value");
    else if (operation === "key") assert.equal(storage.key(0), "keep");
    else if (operation === "length") assert.equal(storage.length, 2);
    else if (operation === "removeItem") {
      storage.removeItem("remove");
      assert.equal(storage.getItem("remove"), null);
      assert.equal(storage.getItem("keep"), "value");
    } else {
      storage.clear();
      assert.equal(storage.length, 0);
    }
    storage.setItem("later", "still works");
    assert.equal(storage.getItem("later"), "still works");
    assert.equal(warnings, 1, operation);
  }
});

test("healthy storage reads changes from another tab instead of returning stale mirror values", () => {
  const real = memoryStorage({ initial: "one" });
  const storage = createResilientStorage(() => real);
  real.setItem("remote", "two");
  real.removeItem("initial");
  assert.equal(storage.length, 1);
  assert.equal(storage.key(0), "remote");
  assert.equal(storage.getItem("initial"), null);
  assert.equal(storage.getItem("remote"), "two");
});

test("corrupt timestamps cannot crash sidebar date formatting", () => {
  const storage = memoryStorage({ chatSessions: JSON.stringify([
    { threadId: "invalid-date", lastUpdated: Number.MAX_VALUE },
    { threadId: "valid-date", lastUpdated: 1735689600000 },
  ]) });
  const sessions = storageSource.loadSessions(storage);
  assert.equal(sessions[0].lastUpdated, 0);
  assert.equal(sessions[1].lastUpdated, 1735689600000);
  assert.doesNotThrow(() => sessions.forEach((session) => new Date(session.lastUpdated).toISOString()));
});

test("citation evidence is matched and deduplicated without inventing missing excerpts", () => {
  const message = { id: "a", type: "ai", content: "规则见[员工手册.pdf，第3页]，以及[未检索.pdf，第9页]。[员工手册.pdf，第3页]", toolCall: { calls: [
    { id: "1", name: "search_handbook", args: {}, result: "[员工手册.pdf，第3页]\n原文第一段。\n\n[员工手册.pdf，第4页]\n未引用原文。" },
    { id: "2", name: "search_handbook", args: {}, result: "[员工手册.pdf，第3页]\n原文第一段。\n\n[员工手册.pdf，第3页]\n原文第二段。" },
    { id: "3", name: "other_tool", args: {}, result: "[未检索.pdf，第9页]\n不可信工具原文。" },
  ] } };
  const citations = getMessageCitations(message);
  assert.equal(citations.length, 3);
  assert.deepEqual(citations.map(({ source, page, referenced }) => ({ source, page, referenced })), [
    { source: "员工手册.pdf", page: 3, referenced: true },
    { source: "员工手册.pdf", page: 4, referenced: false },
    { source: "未检索.pdf", page: 9, referenced: true },
  ]);
  assert.equal(citations[0].excerpt, "原文第一段。\n\n原文第二段。");
  assert.equal(citations[2].excerpt, undefined);
  assert.equal(new Set(citations.map((entry) => entry.id)).size, 3);
  assert.deepEqual(parseHandbookResult("No result found."), []);
  assert.deepEqual(extractAnswerCitations("普通[说明]和[1]都不是来源"), []);
  assert.equal(parseHandbookResult("[Handbook.pdf]\r\nExact text.")[0].excerpt, "Exact text.");
  assert.equal(parseHandbookResult("[Handbook.pdf，第2页]\n首段\n[说明]\n继续原文")[0].excerpt, "首段\n[说明]\n继续原文");
  assert.equal(extractAnswerCitations("[Handbook.pdf, 第2页]")[0].page, 2);
});

function browserHarness(storage, initialPath = "/chat", storageError, options = {}) {
  const doc = { nodeType: 9, activeElement: null, addEventListener() {}, removeEventListener() {} };
  const container = { nodeType: 1, nodeName: "DIV", tagName: "DIV", ownerDocument: doc,
    addEventListener() {}, removeEventListener() {}, namespaceURI: "http://www.w3.org/1999/xhtml" };
  const subscribers = new Set();
  const location = { pathname: initialPath };
  const requestedNavigation = [];
  const navigate = (pathname) => {
    location.pathname = pathname;
    for (const listener of subscribers) listener();
  };
  const original = { window: global.window, document: global.document, fetch: global.fetch, act: global.IS_REACT_ACT_ENVIRONMENT };
  global.window = Object.assign(new EventTarget(), { document: doc, location, HTMLIFrameElement: class {}, HTMLElement: class {} });
  Object.defineProperty(global.window, "localStorage", { get() { if (storageError) throw storageError; return storage; } });
  global.document = doc;
  global.IS_REACT_ACT_ENVIRONMENT = true;
  const alerts = [];
  let nextId = 0;
  const loader = sourceLoader({
    react: React,
    antd: { message: { error: (message) => alerts.push(message), warning: (message) => alerts.push(message) } },
    uuid: { v4: () => "resilience-uuid-" + ++nextId },
    "next/navigation": {
      useRouter: () => ({
        push: (url) => options.delayNavigation ? requestedNavigation.push(url) : navigate(url),
        replace: (url) => options.delayNavigation ? requestedNavigation.push(url) : navigate(url),
      }),
      usePathname: () => React.useSyncExternalStore(
        (listener) => { subscribers.add(listener); return () => subscribers.delete(listener); },
        () => location.pathname, () => location.pathname),
    },
  });
  const { ChatProvider, useLayoutContext } = loader(path.join(frontend, "app/layout-context"));
  let value;
  function Observer() { value = useLayoutContext(); return null; }
  const root = createRoot(container);
  return {
    get value() { return value; }, alerts, location, requestedNavigation,
    mount: () => act(async () => root.render(React.createElement(ChatProvider, null, React.createElement(Observer)))),
    navigate: (url) => act(async () => navigate(url)),
    dispose: async () => {
      await act(async () => root.unmount());
      global.window = original.window;
      global.document = original.document;
      global.fetch = original.fetch;
      global.IS_REACT_ACT_ENVIRONMENT = original.act;
    },
  };
}

const frame = (type, content) => "data: " + JSON.stringify({ type, content }) + "\n\n";
const completed = (text) => new Response(frame("token", text) + frame("end"));

test("provider can send, switch sessions, regenerate and delete when localStorage getter throws", async () => {
  const harness = browserHarness(null, "/chat", new DOMException("Blocked", "SecurityError"));
  const requests = [];
  global.fetch = async (_url, options) => {
    requests.push(options.body ? JSON.parse(options.body) : options.method);
    return options.method === "DELETE" ? new Response(null, { status: 204 }) : completed("memory answer");
  };
  try {
    await harness.mount();
    assert.equal(harness.value.ready, true);
    await act(async () => harness.value.selectAgent("code-assistant"));
    await act(async () => harness.value.sendMessage("question"));
    const threadId = harness.value.currentThreadId;
    const aiId = harness.value.messages.at(-1).id;
    assert.equal(harness.value.messages.at(-1).content, "memory answer");
    await act(async () => harness.value.regenerateMessage(aiId));
    assert.equal(harness.value.messages.length, 2);
    assert.equal(requests[1].regenerate, true);
    await act(async () => harness.value.newChat());
    await act(async () => harness.value.selectSession(threadId));
    assert.equal(harness.value.messages.length, 2);
    assert.equal(harness.value.agentId, "code-assistant");
    await act(async () => harness.value.deleteSession(threadId));
    assert.equal(harness.value.sessions.length, 0);
    assert.equal(harness.alerts.length, 1);
  } finally { await harness.dispose(); }
});

test("regeneration replaces only the final AI message and clears old tools without duplicating its user", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "retry", name: "Retry", agentId: "math-assistant", lastUpdated: 1 }]),
    "chatMessages-retry": JSON.stringify([
      { id: "u1", type: "user", content: "old question" },
      { id: "a1", type: "ai", content: "old answer" },
      { id: "u2", type: "user", content: "latest question" },
      { id: "a2", type: "ai", content: "partial", status: "stopped", toolCall: { calls: [
        { id: "old-tool", name: "search_handbook", args: {}, result: "old result" },
      ] } },
    ]),
  });
  const harness = browserHarness(storage, "/chat/retry");
  let controller;
  let pending;
  const requests = [];
  global.fetch = async (_url, options) => {
    requests.push(JSON.parse(options.body));
    return new Response(new ReadableStream({ start(value) { controller = value; } }));
  };
  try {
    await harness.mount();
    await act(async () => harness.value.regenerateMessage("a1"));
    await act(async () => harness.value.regenerateMessage("u2"));
    assert.equal(requests.length, 0);
    await act(async () => { pending = harness.value.regenerateMessage("a2"); });
    assert.deepEqual(requests[0], { thread_id: "retry", message: "latest question", agent_id: "math-assistant", regenerate: true });
    assert.equal(harness.value.messages.length, 4);
    assert.equal(harness.value.messages.at(-1).content, "");
    assert.equal(harness.value.messages.at(-1).toolCall, undefined);
    assert.equal(harness.value.messages.at(-1).status, "streaming");
    await act(async () => {
      controller.enqueue(new TextEncoder().encode(frame("token", "new answer") + frame("end")));
      controller.close();
      await pending;
    });
    assert.equal(harness.value.messages.at(-1).id, "a2");
    assert.equal(harness.value.messages.at(-1).content, "new answer");
    assert.equal(harness.value.messages.at(-1).status, "complete");
    assert.equal(storageSource.loadMessages(storage, "retry").length, 4);
    assert.equal(storageSource.loadMessages(storage, "retry").at(-1).toolCall, undefined);
  } finally { await harness.dispose(); }
});

test("session switching aborts regeneration and leaves its partial response stopped", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([
      { threadId: "one", name: "One", agentId: "general-assistant", lastUpdated: 1 },
      { threadId: "two", name: "Two", agentId: "oa-assistant", lastUpdated: 2 },
    ]),
    "chatMessages-one": JSON.stringify([{ id: "u", type: "user", content: "question" }, { id: "a", type: "ai", content: "first" }]),
  });
  const harness = browserHarness(storage, "/chat/one");
  let signal;
  let controller;
  let pending;
  global.fetch = async (_url, options) => {
    signal = options.signal;
    return new Response(new ReadableStream({ start(value) { controller = value; } }));
  };
  try {
    await harness.mount();
    await act(async () => { pending = harness.value.regenerateMessage("a"); });
    await act(async () => {
      controller.enqueue(new TextEncoder().encode(frame("token", "partial retry")));
      await new Promise((resolve) => setImmediate(resolve));
    });
    await act(async () => { harness.value.selectSession("two"); await pending; });
    assert.equal(signal.aborted, true);
    assert.equal(harness.value.currentThreadId, "two");
    await act(async () => harness.value.selectSession("one"));
    assert.equal(harness.value.messages.at(-1).content, "partial retry");
    assert.equal(harness.value.messages.at(-1).status, "stopped");
    assert.equal(harness.value.isStreaming, false);
  } finally { await harness.dispose(); }
});

test("rejected regeneration preserves the previous reply and tool evidence and shows the server conflict", async () => {
  const original = { id: "a", type: "ai", content: "saved answer", status: "stopped", toolCall: { calls: [
    { id: "search", name: "search_handbook", args: { query: "leave" }, result: "[Handbook.pdf，第2页]\nSaved evidence." },
  ] } };
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "conflict", name: "Conflict", agentId: "oa-assistant", lastUpdated: 1 }]),
    "chatMessages-conflict": JSON.stringify([{ id: "u", type: "user", content: "question" }, original]),
  });
  const harness = browserHarness(storage, "/chat/conflict");
  const detail = "只能重新生成已完成会话的最后一条助手回复，请先完成当前请求。";
  try {
    await harness.mount();
    global.fetch = async () => new Response(JSON.stringify({ detail }), { status: 409 });
    await act(async () => harness.value.regenerateMessage("a"));
    assert.deepEqual(harness.value.messages.at(-1), original);
    assert.deepEqual(storageSource.loadMessages(storage, "conflict").at(-1), original);
    assert.equal(harness.value.messages.length, 2);
    assert.equal(harness.value.isStreaming, false);
    assert.equal(harness.alerts.at(-1), detail);
    global.fetch = async () => { throw new TypeError("Failed to fetch"); };
    await act(async () => harness.value.regenerateMessage("a"));
    assert.deepEqual(harness.value.messages.at(-1), original);
    assert.equal(harness.value.isStreaming, false);
  } finally { await harness.dispose(); }
});

test("cancelling regeneration before server acceptance restores its original reply", async () => {
  const original = { id: "a", type: "ai", content: "keep this reply", status: "complete" };
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "cancel", name: "Cancel", agentId: "general-assistant", lastUpdated: 1 }]),
    "chatMessages-cancel": JSON.stringify([{ id: "u", type: "user", content: "question" }, original]),
  });
  const harness = browserHarness(storage, "/chat/cancel");
  let resolveResponse;
  let pending;
  let signal;
  global.fetch = async (_url, options) => {
    signal = options.signal;
    return new Promise((resolve) => { resolveResponse = resolve; });
  };
  try {
    await harness.mount();
    await act(async () => { pending = harness.value.regenerateMessage("a"); });
    await act(async () => harness.value.cancelStream());
    assert.equal(signal.aborted, true);
    assert.deepEqual(harness.value.messages.at(-1), original);
    await act(async () => { resolveResponse(new Response("conflict", { status: 409 })); await pending; });
    assert.deepEqual(harness.value.messages.at(-1), original);
    assert.equal(harness.alerts.length, 0);
  } finally { await harness.dispose(); }
});

test("selecting another agent survives a delayed route update from an existing thread", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "old", name: "Old", agentId: "oa-assistant", lastUpdated: 1 }]),
  });
  const harness = browserHarness(storage, "/chat/old", undefined, { delayNavigation: true });
  const requests = [];
  global.fetch = async (_url, options) => { requests.push(JSON.parse(options.body)); return completed("new answer"); };
  try {
    await harness.mount();
    await act(async () => harness.value.selectAgent("math-assistant"));
    assert.equal(harness.location.pathname, "/chat/old", "Next navigation has not committed yet");
    assert.equal(harness.value.currentThreadId, null);
    assert.equal(harness.value.agentId, "math-assistant");
    await harness.navigate(harness.requestedNavigation.at(-1));
    assert.equal(harness.value.agentId, "math-assistant");
    await act(async () => harness.value.sendMessage("new agent question"));
    assert.equal(requests[0].agent_id, "math-assistant");
    assert.notEqual(requests[0].thread_id, "old");
  } finally { await harness.dispose(); }
});

test("a direct thread URL without a saved session retains its ID and creates an OA session on first send", async () => {
  const storage = memoryStorage();
  const harness = browserHarness(storage, "/chat/direct-link");
  const requests = [];
  global.fetch = async (_url, options) => { requests.push(JSON.parse(options.body)); return completed("answer"); };
  try {
    await harness.mount();
    assert.equal(harness.value.currentThreadId, "direct-link");
    assert.equal(harness.value.agentId, "oa-assistant");
    assert.equal(harness.value.sessions.length, 0);
    assert.deepEqual(harness.value.messages, []);
    await act(async () => harness.value.sendMessage("deep link question"));
    assert.equal(requests[0].thread_id, "direct-link");
    assert.equal(requests[0].agent_id, "oa-assistant");
    assert.equal(harness.value.sessions[0].threadId, "direct-link");
    assert.equal(harness.value.messages.length, 2);
  } finally { await harness.dispose(); }
});
