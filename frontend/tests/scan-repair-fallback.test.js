const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function setup(approvalResponse = null, nextDecision = null, demoMode = false) {
  const repairOffers = [];
  const approvalCalls = [];
  const responseCalls = [];
  const liveActionCalls = [];
  const sessionLabel = { textContent: '', title: '' };
  const repairHost = {};
  const responseInput = { value: '' };
  let currentDemoMode = demoMode;
  let modeGeneration = 0;
  const settledApprovals = [];
  const liveChat = {
    isDemoMode: () => currentDemoMode,
    getLiveRequestGeneration: () => modeGeneration,
    isLiveRequestCurrent: generation => !currentDemoMode && generation === modeGeneration,
    cancelStaleLiveSession: async id => liveActionCalls.push(['cancel', id]),
    onLiveFixApprovalSettled: id => settledApprovals.push(id),
  };
  const api = {
    approveFix: async (...args) => {
      approvalCalls.push(args);
      return approvalResponse;
    },
    respondStep: async (...args) => {
      responseCalls.push(args);
      return nextDecision;
    },
    collectDeviceProfile: async (...args) => liveActionCalls.push(['device', ...args]),
    runDiagnostic: async (...args) => liveActionCalls.push(['diagnostic', ...args]),
  };
  const chatContainer = {
    children: [],
    parentElement: { scrollTop: 0, scrollHeight: 100 },
    appendChild(child) { this.children.push(child); },
  };
  const context = {
    TechFixApp: {
      escapeHtml: value => String(value ?? ''),
      formatMarkdown: value => String(value ?? ''),
      closeModal() {},
      showToast() {},
    },
    TechFixChat: liveChat,
    TechFixAPI: api,
    TechFixRepairs: {
      markUnresolved() {},
      offer: (...args) => repairOffers.push(args),
    },
    document: {
      getElementById(id) {
        if (id === 'sidebar-session-id') return sessionLabel;
        if (id === 'messages-inner') return chatContainer;
        if (id === 'troubleshoot-response-demo-session') return responseInput;
        return null;
      },
      createElement() {
        return {
          className: '',
          innerHTML: '',
          remove() { this.removed = true; },
          querySelector(selector) {
            return selector === '[data-repair-fallback-host]' ? repairHost : null;
          },
        };
      },
    },
    window: { TechFixChat: liveChat },
    console,
    Set,
    Promise,
  };

  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, '..', 'js', 'scan.js'), 'utf8'),
    context
  );

  const scan = context.window.TechFixScan;
  scan.setSessionId('demo-session');
  return {
    scan,
    repairOffers,
    approvalCalls,
    responseCalls,
    liveActionCalls,
    responseInput,
    chatContainer,
    settledApprovals,
    api,
    switchToDemo() {
      currentDemoMode = true;
      modeGeneration += 1;
      scan.resetSessionState();
      chatContainer.children = [];
    },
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

test('renders the explicit unresolved repair-shop action when no next step remains', () => {
  const { scan } = setup();
  const result = { innerHTML: '' };

  scan.renderDiagnosticsResult(result, {}, {}, {});

  assert.match(result.innerHTML, /Still unresolved\? Find professional help/);
  assert.match(result.innerHTML, /TechFixRepairs\.markUnresolved\('demo-session'/);
});

test('submits the user result and renders the next adaptive troubleshooting step', async () => {
  const nextDecision = {
    status: 'needs_user_input',
    step: {
      step_id: 'check_network_status',
      title: 'Check the network status',
      instruction: '1. Open the network menu.\n2. Tell me whether it says connected.',
      expected_response: 'Describe the connection status.',
      risk_level: 'none',
    },
  };
  const { scan, responseCalls, responseInput, chatContainer } = setup(null, nextDecision);
  const result = { innerHTML: '' };
  scan.renderDiagnosticsResult(
    result,
    {},
    { status: 'needs_user_input' },
    {
      step: {
        step_id: 'check_power',
        title: 'Check the power indicator',
        instruction: '1. Look at the power indicator.\n2. Report whether it is on.',
        expected_response: 'Was the indicator on?',
        risk_level: 'none',
      },
      decision_status: 'needs_user_input',
    }
  );

  assert.match(result.innerHTML, /Tell TechFix what happened/);
  assert.match(result.innerHTML, /Send result/);
  responseInput.value = 'The light is on, but Wi-Fi still shows disconnected.';
  await scan.submitStepResponse();

  assert.deepEqual(responseCalls, [[
    'demo-session',
    'The light is on, but Wi-Fi still shows disconnected.',
  ]]);
  assert.equal(chatContainer.children.length, 1);
  assert.match(chatContainer.children[0].innerHTML, /Check the network status/);
  assert.match(chatContainer.children[0].innerHTML, /Open the network menu/);
});

test('renders only the registered diagnostic selected by the session response', () => {
  const { scan } = setup();
  const result = { innerHTML: '' };
  scan.renderDiagnosticsResult(
    result,
    {},
    { status: 'needs_diagnostic' },
    {
      decision_status: 'needs_diagnostic',
      proposed_diagnostic_id: 'network_status',
    }
  );

  assert.match(result.innerHTML, /TechFixScan\.executeDiagnostic\('network_status'\)/);
  assert.match(result.innerHTML, /Run Diagnostic/);
});

test('resetSessionState clears the active session and pending fix proposal', async () => {
  const { scan, approvalCalls } = setup();
  scan.renderDiagnosticsResult(
    { innerHTML: '' },
    {},
    {},
    {
      proposed_fix: {
        fix_id: 'test-only-fix',
        name: 'Stubbed test fix',
        description: 'No real fix will run in this test.',
        risk_level: 'low',
      },
    }
  );

  scan.resetSessionState();
  await scan.confirmAndExecuteFix();

  assert.equal(scan.getSessionId(), null);
  assert.deepEqual(approvalCalls, []);
});

test('Demo Mode blocks direct device diagnostics, step responses, and fix execution', async () => {
  const { scan, approvalCalls, responseCalls, liveActionCalls } = setup(null, null, true);

  await scan.performDeviceScan('User triggered direct scan');
  await scan.executeDiagnostic('network_status');
  await scan.submitStepResponse();
  scan.promptFixApproval('flush_dns_cache');
  await scan.confirmAndExecuteFix();

  assert.deepEqual(approvalCalls, []);
  assert.deepEqual(responseCalls, []);
  assert.deepEqual(liveActionCalls, []);
});

test('a pending device scan cannot restore its session or results after switching to Demo Mode', async () => {
  const { scan, liveActionCalls, chatContainer, switchToDemo, api } = setup();
  const profile = deferred();
  api.collectDeviceProfile = async (...args) => {
    liveActionCalls.push(['device', ...args]);
    return profile.promise;
  };

  const pendingScan = scan.performDeviceScan('Network troubleshooting');
  assert.deepEqual(liveActionCalls, [['device', 'demo-session']]);
  switchToDemo();
  profile.resolve({
    device_profile: { model: 'Should not render' },
    status: 'completed',
  });

  await pendingScan;
  assert.equal(scan.getSessionId(), null);
  assert.equal(chatContainer.children.length, 0);
});

test('pending Live diagnostics and responses do not render after switching to Demo Mode', async () => {
  const diagnosticResult = deferred();
  const responseResult = deferred();
  const {
    scan,
    api,
    responseInput,
    chatContainer,
    switchToDemo,
  } = setup();
  api.runDiagnostic = async () => diagnosticResult.promise;
  api.respondStep = async () => responseResult.promise;
  responseInput.value = 'The same error remains.';

  const pendingDiagnostic = scan.executeDiagnostic('network_status');
  const pendingResponse = scan.submitStepResponse();
  switchToDemo();
  diagnosticResult.resolve({
    diagnostic_result: { message: 'Stale diagnostic result.', data: {} },
  });
  responseResult.resolve({ diagnosis: 'Stale response result.' });
  await Promise.all([pendingDiagnostic, pendingResponse]);

  assert.equal(chatContainer.children.length, 0);
  assert.equal(scan.getSessionId(), null);
});

test('a Live fix approval already in flight is hidden after switching modes and then cleaned up', async () => {
  const approval = deferred();
  const {
    scan,
    api,
    chatContainer,
    settledApprovals,
    switchToDemo,
  } = setup();
  api.approveFix = async (...args) => {
    apiCalls.push(args);
    return approval.promise;
  };
  const apiCalls = [];
  scan.renderDiagnosticsResult(
    { innerHTML: '' },
    {},
    {},
    {
      proposed_fix: {
        fix_id: 'test-only-fix',
        name: 'Stubbed test fix',
        description: 'No real fix will run in this test.',
        risk_level: 'low',
      },
    }
  );

  const pendingApproval = scan.confirmAndExecuteFix();
  assert.equal(scan.hasPendingFixApproval(), true);
  switchToDemo();
  approval.resolve({
    execution_status: 'success',
    verification: { passed: true },
    message: 'Live result that must not be displayed in Demo Mode.',
  });
  await pendingApproval;

  assert.equal(scan.hasPendingFixApproval(), false);
  assert.deepEqual(apiCalls, [['demo-session', 'test-only-fix', true, false]]);
  assert.deepEqual(settledApprovals, ['demo-session']);
  assert.equal(chatContainer.children.length, 0);
});

for (const [name, response] of [
  ['fix execution fails', {
    execution_status: 'failed',
    verification: { passed: false },
    message: 'The test fix failed.',
  }],
  ['fix verification fails', {
    execution_status: 'success',
    verification: { passed: false },
    message: 'The test fix did not resolve the issue.',
  }],
]) {
  test(`offers the repair-shop fallback when ${name}`, async () => {
    const { scan, repairOffers, approvalCalls } = setup(response);
    scan.renderDiagnosticsResult(
      { innerHTML: '' },
      {},
      {},
      {
        proposed_fix: {
          fix_id: 'test-only-fix',
          name: 'Stubbed test fix',
          description: 'No real fix will run in this test.',
          risk_level: 'low',
        },
      }
    );

    await scan.confirmAndExecuteFix();

    assert.deepEqual(approvalCalls, [['demo-session', 'test-only-fix', true, false]]);
    assert.equal(repairOffers.length, 1);
    assert.equal(repairOffers[0][0], 'demo-session');
    assert.ok(repairOffers[0][1]);
  });
}
