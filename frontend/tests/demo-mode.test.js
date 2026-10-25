const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class Element {
  constructor() {
    this.listeners = {};
    this.style = {};
    this.children = [];
    this.value = '';
    this.textContent = '';
    this.disabled = false;
    this.hidden = false;
    this.classList = { add() {}, remove() {} };
  }

  addEventListener(event, callback) { this.listeners[event] = callback; }
  appendChild(child) { this.children.push(child); }
  replaceChildren(...children) {
    this.children = children;
    this.innerHTML = '';
  }
  remove() { this.removed = true; }
  removeAttribute(name) { delete this[name]; }
  focus() {}
}

function setup() {
  const elements = new Map();
  for (const id of [
    'chat-textarea',
    'btn-send',
    'screenshot-file-input',
    'btn-attach',
    'btn-screen-share',
    'btn-sidebar-scan',
    'btn-sidebar-attach',
    'btn-remove-attachment',
    'btn-mobile-sidebar',
    'troubleshoot-mode',
    'btn-reset-demo',
    'demo-mode-indicator',
    'input-safety-message',
    'messages-inner',
    'welcome-hero',
    'sidebar-session-id',
    'sidebar-session-status',
    'sidebar-device-badge',
    'spec-model',
    'spec-os',
    'spec-cpu',
    'spec-ram',
    'spec-arch',
    'spec-gpu-row',
    'spec-storage-row',
    'fix-modal-body',
    'manual-modal-body',
  ]) elements.set(id, new Element());
  elements.get('troubleshoot-mode').value = 'live';
  const viewport = new Element();
  const apiCalls = { chat: 0, demo: 0, cancel: [], fix: 0, diagnostic: 0, device: 0 };
  let demoCounter = 0;
  const repairsCalls = [];
  const toasts = [];
  const scanCalls = [];
  let cancelError = null;
  let cancelDeferred = null;
  let liveSessionId = null;
  let liveFixPending = false;
  const api = {
    async startDemoSession() {
      apiCalls.demo += 1;
      demoCounter += 1;
      return { session_id: `demo-${demoCounter}`, status: 'active', demo_mode: true };
    },
    async sendChatMessage() {
      apiCalls.chat += 1;
      return { response: 'Live response.', sources: [] };
    },
    async cancelSession(id) {
      apiCalls.cancel.push(id);
      if (cancelError) throw cancelError;
      if (cancelDeferred) await cancelDeferred.promise;
    },
    async approveFix() { apiCalls.fix += 1; },
    async runDiagnostic() { apiCalls.diagnostic += 1; },
    async collectDeviceProfile() { apiCalls.device += 1; },
  };
  const media = {
    getPendingFile: () => null,
    isSharingScreen: () => false,
    handleFileSelect() {},
    removeAttachment() {},
    startScreenShare() {},
    stopScreenShare() {},
  };
  const techFixApp = {
    escapeHtml: value => String(value ?? ''),
    formatMarkdown: value => String(value ?? ''),
    showToast(...args) { toasts.push(args); },
    closeModal() {},
  };
  const techFixScan = {
    resetSessionState() {
      scanCalls.push('reset');
      liveSessionId = null;
    },
    getSessionId: () => liveSessionId,
    hasPendingFixApproval: () => liveFixPending,
  };
  const context = {
    TechFixApp: techFixApp,
    TechFixAPI: api,
    TechFixScan: techFixScan,
    TechFixRepairs: {
      async markUnresolved(...args) {
        repairsCalls.push(args);
        return true;
      },
    },
    TechFixMedia: media,
    document: {
      getElementById: id => elements.get(id),
      querySelector: () => viewport,
      querySelectorAll: () => [],
      addEventListener() {},
      createElement: () => new Element(),
      body: { appendChild() {} },
    },
    window: {
      location: { search: '' },
      TechFixMedia: media,
      TechFixApp: techFixApp,
      TechFixScan: techFixScan,
    },
    URLSearchParams,
    console,
  };
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, '..', 'js', 'chat.js'), 'utf8'),
    context
  );
  context.window.TechFixChat.init();
  return {
    chat: context.window.TechFixChat,
    elements,
    apiCalls,
    repairsCalls,
    api,
    scanCalls,
    toasts,
    setCancelError(error) { cancelError = error; },
    setCancelDeferred(promise) { cancelDeferred = promise; },
    setLiveSession(id) { liveSessionId = id; },
    setLiveFixPending(value) { liveFixPending = value; },
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

test('completes the deterministic Wi-Fi demo without live chat, diagnostics, or fixes', async () => {
  const ui = setup();
  await ui.chat.setMode('demo');
  assert.equal(ui.elements.get('demo-mode-indicator').hidden, false);
  assert.equal(ui.elements.get('btn-reset-demo').hidden, false);
  assert.equal(ui.elements.get('btn-attach').disabled, true);
  assert.equal(ui.elements.get('btn-screen-share').disabled, true);
  assert.equal(ui.elements.get('btn-sidebar-scan').disabled, true);
  assert.equal(ui.elements.get('btn-sidebar-attach').disabled, true);
  ui.elements.get('chat-textarea').value =
    'Wi-Fi is connected but the internet is not working.';
  await ui.chat.sendMessage();

  assert.equal(ui.apiCalls.demo, 1);
  assert.equal(ui.apiCalls.chat, 0);
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Diagnostic question/);
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /DEMO · SIMULATED/);

  ui.chat.chooseDemoResponse('other-device-works');
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Refresh the laptop’s network connection/);
  ui.chat.confirmDemoFix();
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /SIMULATED VERIFICATION — NOT A REAL TEST/);

  await ui.chat.markDemoUnresolved(new Element());
  assert.equal(ui.repairsCalls.length, 1);
  assert.equal(ui.repairsCalls[0][0], 'demo-1');
  assert.equal(ui.repairsCalls[0][2].demo, true);
  assert.equal(ui.apiCalls.fix, 0);
  assert.equal(ui.apiCalls.diagnostic, 0);
  assert.equal(ui.apiCalls.device, 0);
});

test('Restart Demo cancels the session and resets the conversation and scenario', async () => {
  const ui = setup();
  await ui.chat.setMode('demo');
  ui.elements.get('chat-textarea').value = 'Start the Wi-Fi demo.';
  await ui.chat.sendMessage();
  assert.equal(ui.apiCalls.demo, 1);
  ui.chat.chooseDemoResponse('other-device-works');
  ui.chat.confirmDemoFix();
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /SIMULATED VERIFICATION/);
  ui.elements.get('fix-modal-body').innerHTML = 'Old fix details';
  ui.elements.get('manual-modal-body').innerHTML = 'Old manual steps';

  assert.equal(await ui.elements.get('btn-reset-demo').listeners.click(), true);
  assert.deepEqual(ui.apiCalls.cancel, ['demo-1']);
  assert.equal(ui.elements.get('messages-inner').children.length, 2);
  assert.equal(ui.elements.get('welcome-hero').style.display, '');
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Wi-Fi demo ready/);
  assert.doesNotMatch(ui.elements.get('messages-inner').children.at(-1).innerHTML, /VERIFICATION/);
  assert.equal(ui.elements.get('fix-modal-body').innerHTML, '');
  assert.equal(ui.elements.get('manual-modal-body').innerHTML, '');
  assert.equal(ui.elements.get('chat-textarea').value, '');
  assert.deepEqual(ui.scanCalls, ['reset', 'reset']);
  assert.equal(ui.chat.isDemoMode(), true);
  assert.equal(ui.elements.get('troubleshoot-mode').value, 'demo');

  ui.elements.get('chat-textarea').value = 'Start again.';
  await ui.chat.sendMessage();
  assert.equal(ui.apiCalls.demo, 2);
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Diagnostic question/);
});

test('reset failure is shown and leaves Demo Mode active', async () => {
  const ui = setup();
  await ui.chat.setMode('demo');
  ui.elements.get('chat-textarea').value = 'Start the Wi-Fi demo.';
  await ui.chat.sendMessage();
  ui.setCancelError(new Error('Session cancellation failed.'));

  assert.equal(await ui.elements.get('btn-reset-demo').listeners.click(), false);

  assert.equal(ui.chat.isDemoMode(), true);
  assert.equal(ui.elements.get('troubleshoot-mode').value, 'demo');
  assert.match(
    ui.elements.get('messages-inner').children.at(-1).innerHTML,
    /Could not reset the Demo Mode session: Session cancellation failed\./
  );
  assert.deepEqual(ui.toasts.at(-1), [
    'Session cancellation failed.',
    'error',
    'Could Not Reset Demo Session',
  ]);
});

test('a reset during session startup discards the stale start response', async () => {
  const ui = setup();
  await ui.chat.setMode('demo');
  let finishStart;
  ui.api.startDemoSession = () => new Promise(resolve => { finishStart = resolve; });
  ui.elements.get('chat-textarea').value = 'Start the Wi-Fi demo.';

  const pendingSend = ui.chat.sendMessage();
  assert.equal(await ui.elements.get('btn-reset-demo').listeners.click(), true);
  finishStart({
    session_id: 'stale-demo-session',
    status: 'active',
    demo_mode: true,
  });
  await pendingSend;

  assert.deepEqual(ui.apiCalls.cancel, ['stale-demo-session']);
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Wi-Fi demo ready/);
  assert.doesNotMatch(
    ui.elements.get('messages-inner').children.map(row => row.innerHTML).join(' '),
    /Diagnostic question/
  );
});

test('a pending Live chat response cannot update the conversation after switching to Demo Mode', async () => {
  const ui = setup();
  const response = deferred();
  ui.api.sendChatMessage = () => {
    ui.apiCalls.chat += 1;
    return response.promise;
  };
  ui.elements.get('chat-textarea').value = 'A pending Live question.';

  const pendingSend = ui.chat.sendMessage();
  await ui.chat.setMode('demo');
  response.resolve({ response: 'Stale Live answer.', sources: [] });
  await pendingSend;

  const conversation = ui.elements.get('messages-inner').children
    .map(row => row.innerHTML)
    .join(' ');
  assert.match(conversation, /Wi-Fi demo ready/);
  assert.doesNotMatch(conversation, /Stale Live answer|Scan My Device/);
});

test('rapid Restart Demo clicks share one cancellation and one reset', async () => {
  const ui = setup();
  await ui.chat.setMode('demo');
  ui.elements.get('chat-textarea').value = 'Start the Wi-Fi demo.';
  await ui.chat.sendMessage();
  const cancellation = deferred();
  ui.setCancelDeferred(cancellation);

  const resetButton = ui.elements.get('btn-reset-demo');
  const firstReset = resetButton.listeners.click();
  const secondReset = resetButton.listeners.click();

  assert.equal(resetButton.disabled, true);
  assert.deepEqual(ui.apiCalls.cancel, ['demo-1']);
  cancellation.resolve();
  assert.equal(await firstReset, true);
  assert.equal(await secondReset, true);
  assert.deepEqual(ui.apiCalls.cancel, ['demo-1']);
  assert.equal(ui.elements.get('messages-inner').children.length, 2);
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Wi-Fi demo ready/);
});

test('switching to Demo defers Live session cancellation until an in-flight fix settles', async () => {
  const ui = setup();
  ui.setLiveSession('live-session-1');
  ui.setLiveFixPending(true);

  assert.equal(await ui.chat.setMode('demo'), true);
  assert.deepEqual(ui.apiCalls.cancel, []);
  assert.match(
    ui.elements.get('messages-inner').children.at(-1).innerHTML,
    /Switching to Demo Mode cannot undo an action the backend has already started/
  );

  ui.setLiveFixPending(false);
  await ui.chat.onLiveFixApprovalSettled('live-session-1');
  assert.deepEqual(ui.apiCalls.cancel, ['live-session-1']);
});

test('rapid mode changes share pending Live session cancellation', async () => {
  const ui = setup();
  const cancellation = deferred();
  ui.setLiveSession('live-session-2');
  ui.setCancelDeferred(cancellation);

  const enterDemo = ui.chat.setMode('demo');
  const returnToLive = ui.chat.setMode('live');
  assert.deepEqual(ui.apiCalls.cancel, ['live-session-2']);

  cancellation.resolve();
  assert.equal(await enterDemo, true);
  assert.equal(await returnToLive, true);
  assert.equal(ui.chat.isDemoMode(), false);
  assert.deepEqual(ui.apiCalls.cancel, ['live-session-2']);
});

test('switching modes clears old sessions and starts a fresh demo scenario', async () => {
  const ui = setup();
  await ui.chat.setMode('demo');
  ui.elements.get('chat-textarea').value = 'Start demo one.';
  await ui.chat.sendMessage();

  assert.equal(await ui.chat.setMode('live'), true);
  assert.equal(ui.chat.isDemoMode(), false);
  assert.deepEqual(ui.apiCalls.cancel, ['demo-1']);
  assert.equal(ui.elements.get('troubleshoot-mode').value, 'live');
  assert.deepEqual(ui.scanCalls, ['reset', 'reset']);

  assert.equal(await ui.chat.setMode('demo'), true);
  assert.equal(ui.chat.isDemoMode(), true);
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Wi-Fi demo ready/);
  ui.elements.get('chat-textarea').value = 'Start demo two.';
  await ui.chat.sendMessage();
  assert.equal(ui.apiCalls.demo, 2);
  assert.match(ui.elements.get('messages-inner').children.at(-1).innerHTML, /Diagnostic question/);
});

test('Live Mode continues to use the existing chat endpoint', async () => {
  const ui = setup();
  ui.elements.get('chat-textarea').value = 'Live troubleshooting question.';

  await ui.chat.sendMessage();

  assert.equal(ui.apiCalls.chat, 1);
  assert.equal(ui.apiCalls.demo, 0);
  assert.equal(ui.chat.isDemoMode(), false);
});
