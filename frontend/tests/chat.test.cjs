const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");

// FRONTEND_DEPENDENCIES lets an isolated checkout reuse an installed dependency
// tree. A normal checkout uses its own package.json and needs no extra setup.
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
      compilerOptions: {
        target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.CommonJS,
        esModuleInterop: true,
        jsx: ts.JsxEmit.React,
      },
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
  const writes = [];
  return {
    get length() { return values.size; },
    key: (index) => [...values.keys()][index] ?? null,
    writes,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => { writes.push(key); values.set(key, String(value)); },
    removeItem: (key) => values.delete(key),
  };
}

const encode = new TextEncoder();
const frame = (type, content) => "data: " + JSON.stringify({ type, content }) + "\n\n";
function response(chunks, status = 200) {
  return new Response(new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(typeof chunk === "string" ? encode.encode(chunk) : chunk);
      controller.close();
    },
  }), { status, headers: { "Content-Type": "text/event-stream" } });
}
const completeResponse = (text = "Answer") => response([frame("token", text) + frame("end")]);
const storageSource = sourceLoader()(path.join(frontend, "app/chat/storage"));
const streamSource = sourceLoader()(path.join(frontend, "app/chat/stream"));

test("storage tolerates corrupt and legacy entries and restores interrupted messages", () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([
      { threadId: "old", name: "Legacy", lastUpdated: 1 },
      { threadId: "team", name: "Team", agentId: "multi-agent-supervisor", lastUpdated: 2 },
      { threadId: "team", name: "duplicate" },
      { threadId: "bad-agent", agentId: "untrusted" },
      null, { threadId: 3 },
    ]),
    "chatMessages-old": JSON.stringify([
      { id: "u", type: "user", content: "hello" },
      { id: "a", type: "ai", content: "partial", status: "streaming" },
      { id: 2, type: "ai", content: "invalid" },
    ]),
    "chatMessages-team": "not json",
    "chatMessages-direct": JSON.stringify([{ id: "d", type: "ai", content: "direct" }]),
  });
  const sessions = storageSource.loadSessions(storage);
  assert.deepEqual(sessions.map((item) => [item.threadId, item.agentId]), [
    ["old", "oa-assistant"], ["team", "multi-agent-supervisor"], ["bad-agent", "oa-assistant"],
  ]);
  const history = storageSource.loadHistory(storage, sessions, "direct");
  assert.equal(history.old.length, 2);
  assert.equal(history.old[1].status, "stopped");
  assert.deepEqual(history.team, []);
  assert.equal(history.direct[0].content, "direct");
  assert.deepEqual(storageSource.loadSessions(memoryStorage({ chatSessions: "{" })), []);
  assert.deepEqual(storageSource.loadSessions(memoryStorage({ chatSessions: "{}" })), []);
  assert.equal(storageSource.threadFromPath("/chat/abc%20def"), "abc def");
  assert.equal(storageSource.threadFromPath("/chat/%ZZ"), null);
  assert.equal(storageSource.threadFromPath("/chat"), null);
});

test("SSE preserves split UTF-8, CRLF frames, multiline data, and tool updates", async () => {
  const wire = ": heartbeat\r\n\r\ndata: {\"type\":\"token\",\r\ndata: \"content\":\"你好🙂\"}\r\n\r\n" + frame("end");
  const bytes = encode.encode(wire);
  const events = [];
  // One-byte chunks exercise UTF-8 characters as well as SSE delimiters.
  await streamSource.readChatStream(response(Array.from(bytes, (byte) => Uint8Array.of(byte))), (event) => events.push(event), new AbortController().signal);
  assert.deepEqual(events, [{ type: "token", content: "你好🙂" }]);
  let message = { id: "ai", type: "ai", content: "" };
  message = streamSource.applyChatEvent(message, events[0]);
  message = streamSource.applyChatEvent(message, { type: "message", content: { type: "ai", tool_calls: [{ id: "tool-1", name: "search", args: { q: "one" } }] } });
  message = streamSource.applyChatEvent(message, { type: "message", content: { type: "ai", tool_calls: [{ id: "tool-1", name: "search", args: { q: "two" } }] } });
  message = streamSource.applyChatEvent(message, { type: "message", content: { type: "tool", tool_call_id: "tool-1", content: "result" } });
  assert.equal(message.content, "你好🙂");
  assert.equal(message.toolCall.calls.length, 1);
  assert.deepEqual(message.toolCall.calls[0], { id: "tool-1", name: "search", args: { q: "two" }, result: "result" });
});

test("SSE reports server errors, HTTP errors, malformed events and early EOF", async () => {
  const read = (input) => streamSource.readChatStream(input, () => {}, new AbortController().signal);
  await assert.rejects(read(response([frame("error", "model unavailable") + frame("end")])), /model unavailable/);
  await assert.rejects(read(response(["error body"], 422)), /422/);
  await assert.rejects(read(response([frame("token", "partial")])), /响应提前结束/);
  await assert.rejects(read(response(["data: {broken}\n\n"])), SyntaxError);
  await assert.rejects(read(new Response(null, { status: 200 })), /空响应/);
});

test("aborting an open SSE response cancels its reader without an error", async () => {
  let readerCancelled = false;
  const controller = new AbortController();
  const pending = streamSource.readChatStream(new Response(new ReadableStream({
    cancel() { readerCancelled = true; },
  })), () => assert.fail("aborted response delivered an event"), controller.signal);
  controller.abort();
  await pending;
  assert.equal(readerCancelled, true);
});

function browserHarness(storage, initialPath = "/chat") {
  const doc = { nodeType: 9, activeElement: null, addEventListener() {}, removeEventListener() {} };
  const container = {
    nodeType: 1, nodeName: "DIV", tagName: "DIV", ownerDocument: doc,
    addEventListener() {}, removeEventListener() {}, namespaceURI: "http://www.w3.org/1999/xhtml",
  };
  const subscribers = new Set();
  const location = { pathname: initialPath };
  const navigation = [];
  const navigate = (pathname, method) => {
    location.pathname = pathname;
    navigation.push({ method, pathname });
    for (const listener of subscribers) listener();
  };
  const original = { window: global.window, document: global.document, fetch: global.fetch, act: global.IS_REACT_ACT_ENVIRONMENT };
  global.window = Object.assign(new EventTarget(), { document: doc, location, localStorage: storage, HTMLIFrameElement: class {}, HTMLElement: class {} });
  global.document = doc;
  global.IS_REACT_ACT_ENVIRONMENT = true;
  const alerts = [];
  let nextId = 0;
  const loader = sourceLoader({
    react: React,
    antd: { message: { error: (message) => alerts.push(message), warning: (message) => alerts.push(message) } },
    uuid: { v4: () => "test-uuid-" + ++nextId },
    "next/navigation": {
      useRouter: () => ({ push: (url) => navigate(url, "push"), replace: (url) => navigate(url, "replace") }),
      usePathname: () => React.useSyncExternalStore(
        (listener) => { subscribers.add(listener); return () => subscribers.delete(listener); },
        () => location.pathname,
        () => location.pathname,
      ),
    },
  });
  const { ChatProvider, useLayoutContext } = loader(path.join(frontend, "app/layout-context"));
  let value;
  function Observer() { value = useLayoutContext(); return null; }
  const root = createRoot(container);
  return {
    get value() { return value; },
    storage, location, navigation, alerts, window: global.window,
    mount: () => act(async () => root.render(React.createElement(ChatProvider, null, React.createElement(Observer)))),
    navigate: (url) => act(async () => navigate(url, "browser")),
    dispose: async () => {
      await act(async () => root.unmount());
      global.window = original.window;
      global.document = original.document;
      global.fetch = original.fetch;
      global.IS_REACT_ACT_ENVIRONMENT = original.act;
    },
  };
}

test("provider keeps one UUID, agent and durable history across navigation, cancellation, reload and delete", async () => {
  const storage = memoryStorage();
  let harness = browserHarness(storage);
  const requests = [];
  global.fetch = async (url, options) => {
    requests.push({ url, options, body: options.body ? JSON.parse(options.body) : null });
    return options.method === "DELETE" ? new Response(null, { status: 204 }) : completeResponse();
  };
  try {
    await harness.mount();
    assert.equal(harness.value.ready, true);
    await act(async () => harness.value.sendMessage("   "));
    assert.equal(requests.length, 0);
    await act(async () => harness.value.sendMessage("first question"));
    const first = harness.value.currentThreadId;
    assert.ok(first);
    assert.equal(requests[0].body.thread_id, first);
    assert.equal(harness.value.sessions[0].threadId, first);
    assert.equal(harness.location.pathname, "/chat/" + first);
    assert.equal(harness.value.messages[1].content, "Answer");
    assert.equal(harness.value.messages[1].status, "complete");
    assert.equal(storage.getItem("chatMessages-null"), null);
    assert.equal(JSON.parse(storage.getItem("chatMessages-" + first)).length, 2);

    await act(async () => harness.value.sendMessage("follow up"));
    assert.equal(requests[1].body.thread_id, first);
    assert.equal(harness.value.sessions.length, 1);
    assert.equal(harness.value.messages.length, 4);
    await act(async () => harness.value.selectAgent("multi-agent-supervisor"));
    assert.equal(harness.value.currentThreadId, null);
    await act(async () => harness.value.sendMessage("team question"));
    const second = harness.value.currentThreadId;
    assert.notEqual(first, second);
    assert.equal(requests[2].body.agent_id, "multi-agent-supervisor");
    assert.equal(JSON.parse(storage.getItem("chatSessions")).find((item) => item.threadId === second).agentId, "multi-agent-supervisor");

    await harness.dispose();
    harness = browserHarness(storage, "/chat/" + second);
    global.fetch = async (url, options) => {
      requests.push({ url, options, body: options.body ? JSON.parse(options.body) : null });
      return options.method === "DELETE" ? new Response(null, { status: 204 }) : completeResponse();
    };
    await harness.mount();
    assert.equal(harness.value.agentId, "multi-agent-supervisor");
    assert.equal(harness.value.messages[0].content, "team question");
    await act(async () => harness.value.selectSession(first));
    assert.equal(harness.value.agentId, "oa-assistant");
    assert.equal(harness.value.messages.length, 4);

    let resolveOld;
    let oldSignal;
    global.fetch = async (_url, options) => {
      oldSignal = options.signal;
      return new Promise((resolve) => { resolveOld = resolve; });
    };
    let oldPending;
    await act(async () => { oldPending = harness.value.sendMessage("slow first"); });
    assert.equal(harness.value.isStreaming, true);
    await act(async () => harness.value.selectSession(second));
    assert.equal(oldSignal.aborted, true);
    assert.equal(harness.value.isStreaming, false);
    assert.equal(harness.value.messages.length, 2);
    assert.equal(JSON.parse(storage.getItem("chatMessages-" + first)).at(-1).status, "stopped");

    let resolveNew;
    global.fetch = async () => new Promise((resolve) => { resolveNew = resolve; });
    let newPending;
    await act(async () => { newPending = harness.value.sendMessage("slow second"); });
    assert.equal(harness.value.isStreaming, true);
    await act(async () => { resolveOld(completeResponse("LATE")); await oldPending; });
    assert.equal(harness.value.isStreaming, true, "an older request must not clear newer loading state");
    assert.equal(harness.value.messages.at(-1).content, "");
    await act(async () => { resolveNew(completeResponse("Second response")); await newPending; });
    assert.equal(harness.value.messages.at(-1).content, "Second response");
    assert.equal(harness.value.isStreaming, false);
    assert.ok(!storage.getItem("chatMessages-" + first).includes("LATE"));

    await harness.navigate("/chat/" + first);
    assert.equal(harness.value.currentThreadId, first);
    assert.equal(harness.value.agentId, "oa-assistant");
    await harness.navigate("/chat/" + second);
    global.fetch = async (url, options) => {
      requests.push({ url, options });
      return new Response(null, { status: 204 });
    };
    await act(async () => harness.value.deleteSession(second));
    assert.equal(harness.value.currentThreadId, first);
    assert.equal(harness.location.pathname, "/chat/" + first);
    assert.equal(harness.navigation.at(-1).method, "replace");
    assert.equal(storage.getItem("chatMessages-" + second), null);
    assert.match(requests.at(-1).url, /agent_id=multi-agent-supervisor/);
    assert.deepEqual(JSON.parse(storage.getItem("chatSessions")).map((item) => item.threadId), [first]);
    await act(async () => harness.value.deleteSession(first));
    assert.equal(harness.value.currentThreadId, null);
    assert.equal(harness.location.pathname, "/chat");
    assert.deepEqual(harness.value.messages, []);
    assert.deepEqual(harness.alerts, []);
  } finally {
    await harness.dispose();
  }
});

test("failed deletion retains the selected conversation and its saved messages", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "keep", name: "Keep", agentId: "oa-assistant", lastUpdated: 1 }]),
    "chatMessages-keep": JSON.stringify([{ id: "1", type: "user", content: "saved" }]),
  });
  const harness = browserHarness(storage, "/chat/keep");
  global.fetch = async () => new Response("failed", { status: 500 });
  try {
    await harness.mount();
    await act(async () => harness.value.deleteSession("keep"));
    assert.equal(harness.value.currentThreadId, "keep");
    assert.equal(harness.value.sessions.length, 1);
    assert.equal(harness.value.messages[0].content, "saved");
    assert.ok(storage.getItem("chatMessages-keep"));
    assert.equal(harness.alerts.length, 1);
  } finally {
    await harness.dispose();
  }
});

test("request failures release loading state, preserve partial output and permit retry", async () => {
  const harness = browserHarness(memoryStorage());
  try {
    await harness.mount();
    const failures = [
      { reply: () => response(["failed"], 503), expected: /503/ },
      { reply: () => response([frame("error", "model error")]), expected: /model error/ },
      { reply: () => response([frame("token", "partial answer")]), expected: /^partial answer$/ },
    ];
    for (const { reply, expected } of failures) {
      global.fetch = async () => reply();
      await act(async () => harness.value.sendMessage("question"));
      assert.equal(harness.value.isStreaming, false);
      assert.equal(harness.value.messages.at(-1).status, "error");
      assert.match(harness.value.messages.at(-1).content, expected);
    }
    assert.equal(harness.alerts.length, failures.length);
    global.fetch = async () => completeResponse("retry worked");
    await act(async () => harness.value.sendMessage("retry"));
    assert.equal(harness.value.isStreaming, false);
    assert.equal(harness.value.messages.at(-1).status, "complete");
    assert.equal(harness.value.messages.at(-1).content, "retry worked");
    assert.equal(harness.value.sessions.length, 1);
  } finally {
    await harness.dispose();
  }
});

test("message input handles Enter, IME, multiline shortcuts, disabled state and Stop", async () => {
  const doc = { nodeType: 9, activeElement: null, addEventListener() {}, removeEventListener() {} };
  const container = {
    nodeType: 1, nodeName: "DIV", tagName: "DIV", ownerDocument: doc,
    addEventListener() {}, removeEventListener() {}, namespaceURI: "http://www.w3.org/1999/xhtml",
  };
  const original = {
    window: global.window, document: global.document,
    act: global.IS_REACT_ACT_ENVIRONMENT, requestAnimationFrame: global.requestAnimationFrame,
  };
  global.window = { document: doc, HTMLIFrameElement: class {}, HTMLElement: class {} };
  global.document = doc;
  global.IS_REACT_ACT_ENVIRONMENT = true;
  global.requestAnimationFrame = (callback) => { callback(); return 1; };
  const MessageInput = sourceLoader({
    react: React,
    antd: { Button: "button", Input: { TextArea: "textarea" } },
  })(path.join(frontend, "app/chat/components/MessageInput")).default;
  let sends = 0;
  let cancellations = 0;
  let changed;
  let props = {
    input: "question", isStreaming: false, disabled: false,
    setInput: (value) => { changed = value; },
    handleSend: () => { sends++; },
    onCancel: () => { cancellations++; },
  };
  let input;
  let button;
  function Probe() {
    const view = MessageInput(props);
    [input, button] = view.props.children.props.children;
    return null;
  }
  const root = createRoot(container);
  const render = (next = {}) => act(async () => {
    props = { ...props, ...next };
    root.render(React.createElement(Probe));
  });
  const key = (overrides = {}) => {
    let prevented = false;
    input.props.onKeyDown({
      key: "Enter", nativeEvent: {},
      preventDefault() { prevented = true; },
      ...overrides,
    });
    return prevented;
  };
  try {
    await render();
    assert.equal(key(), true);
    assert.equal(sends, 1);
    input.props.onChange({ target: { value: "edited" } });
    assert.equal(changed, "edited");
    for (const modifier of ["shiftKey", "altKey", "metaKey"]) {
      assert.equal(key({ [modifier]: true }), false, modifier + " must preserve native multiline behavior");
    }
    let caret;
    const field = { selectionStart: 2, selectionEnd: 6, setSelectionRange: (start, end) => { caret = [start, end]; } };
    assert.equal(key({ ctrlKey: true, currentTarget: field }), true);
    assert.equal(changed, "qu\non", "Ctrl+Enter replaces the current selection with a newline");
    assert.deepEqual(caret, [3, 3]);
    assert.equal(key({ key: "a" }), false);
    assert.equal(sends, 1);
    input.props.onCompositionStart();
    assert.equal(key(), false, "composition Enter must confirm the IME character");
    changed = undefined;
    assert.equal(key({ ctrlKey: true, currentTarget: field }), false);
    assert.equal(changed, undefined, "Ctrl+Enter must leave the value unchanged during IME composition");
    input.props.onCompositionEnd();
    assert.equal(key({ nativeEvent: { isComposing: true } }), false);
    assert.equal(key({ keyCode: 229 }), false);
    assert.equal(sends, 1);
    assert.equal(key(), true);
    assert.equal(sends, 2);

    await render({ input: " \n " });
    assert.equal(key(), true);
    assert.equal(sends, 2);
    assert.equal(button.props.disabled, true);
    await render({ input: "question", disabled: true });
    assert.equal(key(), true);
    assert.equal(key({ ctrlKey: true, currentTarget: field }), true);
    assert.equal(changed, undefined);
    assert.equal(sends, 2);
    assert.equal(input.props.disabled, true);
    assert.equal(button.props.disabled, true);
    await render({ disabled: false, isStreaming: true });
    assert.equal(key(), true);
    assert.equal(key({ ctrlKey: true, currentTarget: field }), true);
    assert.equal(changed, undefined);
    assert.equal(sends, 2);
    assert.equal(input.props.disabled, true);
    assert.equal(button.props.disabled, false);
    assert.equal(button.props.children, "停止");
    button.props.onClick();
    assert.equal(cancellations, 1);
    await render({ isStreaming: false });
    assert.equal(button.props.children, "发送");
    button.props.onClick();
    assert.equal(sends, 3);
  } finally {
    await act(async () => root.unmount());
    global.window = original.window;
    global.document = original.document;
    global.IS_REACT_ACT_ENVIRONMENT = original.act;
    global.requestAnimationFrame = original.requestAnimationFrame;
  }
});

test("storage validates nested tool calls before restoring messages", () => {
  const storage = memoryStorage({
    "chatMessages-tools": JSON.stringify([
      { id: "object", type: "ai", content: "a", toolCall: { calls: {} } },
      { id: "string", type: "ai", content: "b", toolCall: { calls: "bad" } },
      { id: "array", type: "ai", content: "c", toolCall: { calls: [null, {},
        { id: "bad", name: "bad", args: [] }, { id: "null", name: "bad", args: null },
        { id: "good", name: "search", args: { q: "query" }, result: "answer" },
      ] } },
    ]),
  });
  const messages = storageSource.loadMessages(storage, "tools");
  assert.equal(messages.length, 3);
  assert.equal(messages[0].toolCall, undefined);
  assert.equal(messages[1].toolCall, undefined);
  assert.deepEqual(messages[2].toolCall.calls, [
    { id: "good", name: "search", args: { q: "query" }, result: "answer" },
  ]);
});

test("independent records survive racing tab snapshots and deletion cannot be revived", () => {
  const storage = memoryStorage();
  const first = { threadId: "first", name: "First", agentId: "oa-assistant", lastUpdated: 1 };
  const second = { threadId: "second", name: "Second", agentId: "multi-agent-supervisor", lastUpdated: 2 };
  const originalSet = storage.setItem;
  let race;
  storage.setItem = (key, value) => {
    if (race && key === race.key) {
      const callback = race.callback;
      race = undefined;
      callback();
    }
    originalSet(key, value);
  };
  race = { key: "chatSessions", callback: () => storageSource.saveSession(storage, second) };
  storageSource.saveSession(storage, first);
  assert.deepEqual(storageSource.loadSessions(storage).map((entry) => entry.threadId).sort(), ["first", "second"]);

  const one = { id: "one", type: "user", content: "from first tab" };
  const two = { id: "two", type: "user", content: "from second tab" };
  race = { key: "chatMessages-first", callback: () => storageSource.saveMessages(storage, "first", [two]) };
  storageSource.saveMessages(storage, "first", [one]);
  assert.deepEqual(storageSource.loadMessages(storage, "first").map((entry) => entry.id).sort(), ["one", "two"]);
  storageSource.saveMessages(storage, "first", [{ ...one, content: "updated" }]);
  assert.equal(storageSource.loadMessages(storage, "first").find((entry) => entry.id === "two").content, two.content);

  race = { key: "chatMessages-first", callback: () => storageSource.deleteStoredSession(storage, "first") };
  storageSource.saveMessages(storage, "first", [{ ...one, content: "stale write" }]);
  storageSource.saveSession(storage, first);
  storageSource.saveMessages(storage, "first", [two]);
  assert.deepEqual(storageSource.loadSessions(storage).map((entry) => entry.threadId), ["second"]);
  assert.deepEqual(storageSource.loadMessages(storage, "first"), []);
});

function notifyStorage(harness, key) {
  const event = new Event("storage");
  Object.defineProperties(event, { key: { value: key }, storageArea: { value: harness.storage } });
  harness.window.dispatchEvent(event);
}

test("provider receives other tabs' sessions and messages and cancels a remotely deleted thread", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "local", name: "Local", agentId: "oa-assistant", lastUpdated: 1 }]),
    "chatMessages-local": JSON.stringify([{ id: "legacy", type: "user", content: "saved" }]),
  });
  const harness = browserHarness(storage, "/chat/local");
  let pending;
  let signal;
  global.fetch = async (_url, options) => {
    signal = options.signal;
    return new Response(new ReadableStream());
  };
  try {
    await harness.mount();
    await act(async () => { pending = harness.value.sendMessage("local in progress"); });
    const ownMessageIds = harness.value.messages.map((entry) => entry.id);
    storageSource.saveSession(storage, { threadId: "remote", name: "Remote", agentId: "multi-agent-supervisor", lastUpdated: 2 });
    storageSource.saveMessages(storage, "local", [{ id: "remote-message", type: "ai", content: "other tab" }]);
    await act(async () => notifyStorage(harness, "chatMessages-local"));
    assert.equal(harness.value.sessions.length, 2);
    for (const id of [...ownMessageIds, "remote-message"]) assert.ok(harness.value.messages.some((entry) => entry.id === id));
    assert.equal(harness.value.messages.find((entry) => entry.status === "streaming").content, "");
    storageSource.deleteStoredSession(storage, "local");
    await act(async () => { notifyStorage(harness, "chatDeleted-v2-local"); await pending; });
    assert.equal(signal.aborted, true);
    assert.equal(harness.value.currentThreadId, "remote");
    assert.equal(harness.value.agentId, "multi-agent-supervisor");
    assert.deepEqual(storageSource.loadMessages(storage, "local"), []);
    await harness.navigate("/chat/local");
    assert.equal(harness.value.currentThreadId, null);
    assert.equal(harness.location.pathname, "/chat");
  } finally { await harness.dispose(); }
});

test("stream persistence throttles changed messages and flushes on pagehide, completion and unmount", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "inactive", name: "Inactive", agentId: "oa-assistant", lastUpdated: 1 }]),
    "chatMessages-inactive": JSON.stringify([{ id: "saved", type: "user", content: "leave intact" }]),
  });
  const harness = browserHarness(storage);
  let controller;
  let pending;
  let disposed = false;
  global.fetch = async () => new Response(new ReadableStream({ start(value) { controller = value; } }));
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  try {
    await harness.mount();
    assert.equal(storage.writes.length, 0, "loading history must not rewrite it");
    await act(async () => { pending = harness.value.sendMessage("stream"); });
    const threadId = harness.value.currentThreadId;
    for (let index = 0; index < 20; index++) {
      await act(async () => { controller.enqueue(encode.encode(frame("token", "x"))); await tick(); });
    }
    assert.equal(storage.writes.filter((key) => key.startsWith("chatMessage-v2-")).length, 0);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 280)); });
    assert.equal(JSON.parse(storage.getItem("chatMessages-" + threadId)).at(-1).content, "x".repeat(20));
    assert.equal(storage.writes.filter((key) => key.startsWith("chatMessage-v2-")).length, 2);
    const beforePageHide = storage.writes.length;
    await act(async () => { controller.enqueue(encode.encode(frame("token", "hide"))); await tick(); });
    await act(async () => harness.window.dispatchEvent(new Event("pagehide")));
    assert.equal(storage.writes.length - beforePageHide, 2, "only changed AI message and its compatibility snapshot are written");
    assert.match(storage.getItem("chatMessages-" + threadId), /hide/);
    await act(async () => { controller.enqueue(encode.encode(frame("end"))); controller.close(); await pending; });
    assert.equal(JSON.parse(storage.getItem("chatMessages-" + threadId)).at(-1).status, "complete");
    assert.equal(storage.writes.filter((key) => key === "chatMessages-inactive").length, 0);
    assert.equal(storage.writes.filter((key) => key === "chatSessions").length, 1);

    await act(async () => { pending = harness.value.sendMessage("flush on unmount"); });
    await act(async () => { controller.enqueue(encode.encode(frame("token", "last partial"))); await tick(); });
    await harness.dispose();
    disposed = true;
    await pending;
    assert.equal(storageSource.loadMessages(storage, threadId).at(-1).content, "last partial");
    assert.equal(storageSource.loadMessages(storage, threadId).at(-1).status, "stopped");
  } finally { if (!disposed) await harness.dispose(); }
});

test("an unrelated storage event keeps restored interrupted messages stopped", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "interrupted", name: "Interrupted", agentId: "oa-assistant", lastUpdated: 1 }]),
    "chatMessages-interrupted": JSON.stringify([{ id: "old-ai", type: "ai", content: "partial", status: "streaming" }]),
  });
  const harness = browserHarness(storage, "/chat/interrupted");
  try {
    await harness.mount();
    assert.equal(harness.value.messages[0].status, "stopped");
    storageSource.saveSession(storage, { threadId: "other", name: "Other", agentId: "oa-assistant", lastUpdated: 2 });
    await act(async () => notifyStorage(harness, "chatSession-v2-other"));
    assert.equal(harness.value.messages[0].status, "stopped");
    assert.equal(harness.value.isStreaming, false);
  } finally { await harness.dispose(); }
});

test("sending in a restored thread keeps old interrupted replies stopped through every flush", async () => {
  const storage = memoryStorage({
    chatSessions: JSON.stringify([{ threadId: "continue", name: "Continue", agentId: "oa-assistant", lastUpdated: 1 }]),
    "chatMessages-continue": JSON.stringify([{ id: "old-ai", type: "ai", content: "old partial", status: "streaming" }]),
  });
  const harness = browserHarness(storage, "/chat/continue");
  let controller;
  let pending;
  global.fetch = async () => new Response(new ReadableStream({ start(value) { controller = value; } }));
  try {
    await harness.mount();
    assert.equal(harness.value.messages[0].status, "stopped");
    await act(async () => { pending = harness.value.sendMessage("continue"); });
    await act(async () => {
      controller.enqueue(encode.encode(frame("token", "new answer")));
      await new Promise((resolve) => setTimeout(resolve, 280));
    });
    assert.equal(harness.value.messages.find((item) => item.id === "old-ai").status, "stopped");
    assert.equal(harness.value.messages.at(-1).status, "streaming");
    assert.equal(harness.value.isStreaming, true);
    await act(async () => { controller.enqueue(encode.encode(frame("end"))); controller.close(); await pending; });
    assert.equal(harness.value.messages.find((item) => item.id === "old-ai").status, "stopped");
    assert.equal(harness.value.messages.at(-1).status, "complete");
    assert.equal(harness.value.isStreaming, false);
  } finally { await harness.dispose(); }
});
