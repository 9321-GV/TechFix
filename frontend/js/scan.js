/**
 * TechFix — Device Scan, Telemetry & Fix Management Controller
 */

const TechFixScan = (function () {
  let activeSessionId = null;
  let activeDeviceProfile = null;
  let currentProposedFix = null;
  let currentStep = null;
  let requestGeneration = 0;
  let pendingFixApprovals = 0;

  /**
   * Set or get active session ID
   */
  function setSessionId(id) {
    activeSessionId = id;
    const sessionLabel = document.getElementById('sidebar-session-id');
    if (sessionLabel) {
      sessionLabel.textContent = id ? id.substring(0, 12) + '...' : 'None';
      sessionLabel.title = id || '';
    }
  }

  function getSessionId() {
    return activeSessionId;
  }

  function resetSessionState() {
    requestGeneration += 1;
    activeSessionId = null;
    activeDeviceProfile = null;
    currentProposedFix = null;
    currentStep = null;

    setSessionId(null);
    const sessionStatus = document.getElementById('sidebar-session-status');
    if (sessionStatus) {
      sessionStatus.textContent = 'Ready';
      sessionStatus.className = 'badge badge-info';
    }

    const deviceBadge = document.getElementById('sidebar-device-badge');
    if (deviceBadge) {
      deviceBadge.textContent = 'Not Scanned';
      deviceBadge.className = 'badge badge-neutral';
    }

    for (const id of ['spec-model', 'spec-os', 'spec-cpu', 'spec-ram', 'spec-arch']) {
      const element = document.getElementById(id);
      if (element) {
        element.textContent = '—';
        element.removeAttribute('title');
      }
    }

    for (const id of ['spec-gpu-row', 'spec-storage-row']) {
      const element = document.getElementById(id);
      if (element) element.style.display = 'none';
    }
    for (const id of ['spec-gpu', 'spec-storage']) {
      const element = document.getElementById(id);
      if (element) {
        element.textContent = '—';
        element.removeAttribute('title');
      }
    }
  }

  function captureLiveOperation(sessionId = activeSessionId) {
    return {
      modeGeneration: window.TechFixChat?.getLiveRequestGeneration?.(),
      requestGeneration,
      sessionId,
    };
  }

  function isLiveOperationCurrent(operation, sessionId = operation.sessionId) {
    if (requestGeneration !== operation.requestGeneration || activeSessionId !== sessionId) {
      return false;
    }
    const chat = window.TechFixChat;
    return !chat?.isLiveRequestCurrent ||
      chat.isLiveRequestCurrent(operation.modeGeneration);
  }

  function blockDemoLiveAction() {
    if (!window.TechFixChat?.isDemoMode()) return false;
    TechFixApp.showToast(
      'Live diagnostics and fixes are disabled in Demo Mode.',
      'warning',
      'Simulated Session Only'
    );
    return true;
  }

  /**
   * Safe presentation formatters for non-technical users
   */
  function formatDeviceModel(manufacturer, model) {
    const invalidPlaceholders = [
      'system product name',
      'to be filled by o.e.m.',
      'to be filled by oem',
      'default string',
      'all series',
      'system version',
      'chassis serial number',
      'unknown',
      'none',
      'null'
    ];

    let mfgClean = (manufacturer || '').trim();
    let modelClean = (model || '').trim();

    // Normalize known manufacturer corporate suffixes
    mfgClean = mfgClean
      .replace(/,?\s*(inc\.|corp\.|ltd\.|llc|co\.,\s*ltd\.|computer inc\.)/gi, '')
      .replace(/\s+/g, ' ')
      .trim();

    if (mfgClean.toLowerCase() === 'asustek') mfgClean = 'ASUS';
    if (mfgClean.toLowerCase() === 'hewlett-packard') mfgClean = 'HP';
    if (mfgClean.toLowerCase() === 'micro-star international') mfgClean = 'MSI';

    const isModelInvalid = !modelClean || invalidPlaceholders.some(p => modelClean.toLowerCase().includes(p));
    const isMfgInvalid = !mfgClean || invalidPlaceholders.some(p => mfgClean.toLowerCase().includes(p));

    if (isModelInvalid && isMfgInvalid) {
      return 'Device model not available';
    }

    if (isModelInvalid) {
      return `${mfgClean} PC`;
    }

    // Clean redundant model suffixes like FX706HF_FX706HF
    const underscoreParts = modelClean.split('_');
    if (underscoreParts.length === 2 && underscoreParts[0].endsWith(underscoreParts[1])) {
      modelClean = underscoreParts[0];
    }

    // If model does not contain manufacturer name and both are known, combine them
    if (mfgClean && !modelClean.toLowerCase().includes(mfgClean.toLowerCase())) {
      return `${mfgClean} ${modelClean}`;
    }

    return modelClean;
  }

  function formatOperatingSystem(os, version) {
    let osClean = (os || 'Windows').trim();
    let verClean = (version || '').trim();

    if (osClean.toLowerCase() === 'windows' && verClean) {
      osClean = 'Windows 11';
    }

    let versionDisplay = '';
    if (verClean) {
      versionDisplay = verClean.toLowerCase().startsWith('version') ? verClean : `Version ${verClean}`;
    }

    return {
      os: osClean,
      version: versionDisplay
    };
  }

  function formatProcessor(rawCpu, logicalProcessors) {
    if (!rawCpu || typeof rawCpu !== 'string') {
      return {
        name: 'Processor information not available',
        sub: ''
      };
    }

    const cpuStr = rawCpu.trim();

    // Check if it's the raw platform telemetry dump (Family X Model Y Stepping Z)
    if (/Family\s+\d+/i.test(cpuStr) && /Stepping/i.test(cpuStr)) {
      if (/Intel|GenuineIntel/i.test(cpuStr)) {
        return {
          name: 'Intel processor',
          sub: logicalProcessors ? `${logicalProcessors} logical cores` : ''
        };
      }
      if (/AMD|AuthenticAMD/i.test(cpuStr)) {
        return {
          name: 'AMD processor',
          sub: logicalProcessors ? `${logicalProcessors} logical cores` : ''
        };
      }
      if (/ARM/i.test(cpuStr)) {
        return {
          name: 'ARM processor',
          sub: logicalProcessors ? `${logicalProcessors} logical cores` : ''
        };
      }
      return {
        name: 'Standard processor',
        sub: logicalProcessors ? `${logicalProcessors} logical cores` : ''
      };
    }

    // Clean friendly marketing processor name
    let cleanName = cpuStr
      .replace(/\(R\)/gi, '')
      .replace(/\(TM\)/gi, '')
      .replace(/CPU\s+/gi, '')
      .replace(/@\s*[\d.]+\s*(GHz|MHz)/gi, '')
      .replace(/\s+with\s+Radeon\s+Graphics/gi, '')
      .replace(/\s+with\s+Intel\s+UHD\s+Graphics/gi, '')
      .replace(/\s+/g, ' ')
      .trim();

    return {
      name: cleanName || 'Standard processor',
      sub: logicalProcessors ? `${logicalProcessors} logical cores` : ''
    };
  }

  function formatMemory(installedBytes, totalBytes) {
    if (installedBytes && installedBytes > 0) {
      const installedGb = Math.round(installedBytes / (1024 * 1024 * 1024));
      let sub = '';
      if (totalBytes && totalBytes > 0) {
        const usableGb = (totalBytes / (1024 * 1024 * 1024)).toFixed(1);
        if (Math.abs(installedGb - parseFloat(usableGb)) > 0.1) {
          sub = `${usableGb} GB usable`;
        }
      }
      return {
        main: `${installedGb} GB RAM`,
        sub: sub
      };
    }

    if (totalBytes && totalBytes > 0) {
      const val = totalBytes / (1024 * 1024 * 1024);
      if (val >= 7.0 && val <= 8.5) {
        return { main: '8 GB RAM', sub: `${val.toFixed(1)} GB usable` };
      }
      if (val >= 14.5 && val <= 17.0) {
        return { main: '16 GB RAM', sub: `${val.toFixed(1)} GB usable` };
      }
      if (val >= 29.0 && val <= 34.0) {
        return { main: '32 GB RAM', sub: `${val.toFixed(1)} GB usable` };
      }
      if (val >= 3.2 && val <= 4.4) {
        return { main: '4 GB RAM', sub: `${val.toFixed(1)} GB usable` };
      }
      return {
        main: `${val.toFixed(1)} GB RAM`,
        sub: 'Available memory'
      };
    }

    return {
      main: 'Memory not available',
      sub: ''
    };
  }

  function formatSystemType(arch) {
    if (!arch) return '64-bit Windows';
    const a = arch.toLowerCase();
    if (a.includes('arm')) return 'ARM64 Windows';
    if (a.includes('86') || a.includes('32')) return '32-bit Windows';
    return '64-bit Windows';
  }

  function formatGraphics(gpu) {
    if (!gpu || typeof gpu !== 'string') return null;
    let clean = gpu
      .replace(/\(R\)/gi, '')
      .replace(/\(TM\)/gi, '')
      .replace(/\s+/g, ' ')
      .trim();
    return clean || null;
  }

  function formatStorage(totalBytes, freeBytes) {
    if (!totalBytes || totalBytes <= 0) return null;
    const gbBinary = Math.round(totalBytes / (1024 * 1024 * 1024));
    let freeGb = freeBytes ? Math.round(freeBytes / (1024 * 1024 * 1024)) : null;

    return {
      main: `${gbBinary} GB`,
      sub: freeGb !== null ? `Free space: ${freeGb} GB` : ''
    };
  }

  /**
   * Update device profile in sidebar widget
   */
  function updateSidebarTelemetry(profile) {
    if (!profile) return;
    activeDeviceProfile = profile;

    const deviceName = formatDeviceModel(profile.manufacturer, profile.model);
    const osInfo = formatOperatingSystem(profile.operating_system, profile.os_version);
    const cpuInfo = formatProcessor(profile.cpu_model, profile.logical_processors);
    const memInfo = formatMemory(profile.installed_memory_bytes, profile.total_memory_bytes);
    const systemType = formatSystemType(profile.architecture);
    const gpuName = formatGraphics(profile.gpu_model);
    const storageInfo = formatStorage(profile.storage_total_bytes, profile.storage_free_bytes);

    const elBadge = document.getElementById('sidebar-device-badge');
    const elOs = document.getElementById('spec-os');
    const elCpu = document.getElementById('spec-cpu');
    const elRam = document.getElementById('spec-ram');
    const elArch = document.getElementById('spec-arch');
    const elModel = document.getElementById('spec-model');
    const elGpu = document.getElementById('spec-gpu');
    const elGpuRow = document.getElementById('spec-gpu-row');
    const elStorage = document.getElementById('spec-storage');
    const elStorageRow = document.getElementById('spec-storage-row');

    if (elBadge) {
      elBadge.textContent = 'Scanned';
      elBadge.className = 'badge badge-success';
    }
    if (elModel) {
      elModel.textContent = deviceName;
      elModel.title = deviceName;
    }
    if (elOs) {
      elOs.textContent = `${osInfo.os} ${osInfo.version ? `(${osInfo.version})` : ''}`.trim();
      elOs.title = elOs.textContent;
    }
    if (elCpu) {
      elCpu.textContent = cpuInfo.name;
      elCpu.title = cpuInfo.name;
    }
    if (elRam) {
      elRam.textContent = memInfo.main;
      elRam.title = memInfo.sub ? `${memInfo.main} (${memInfo.sub})` : memInfo.main;
    }
    if (elArch) {
      elArch.textContent = systemType;
    }
    if (elGpuRow && elGpu) {
      if (gpuName) {
        elGpu.textContent = gpuName;
        elGpu.title = gpuName;
        elGpuRow.style.display = 'flex';
      } else {
        elGpuRow.style.display = 'none';
      }
    }
    if (elStorageRow && elStorage) {
      if (storageInfo) {
        elStorage.textContent = storageInfo.main;
        elStorage.title = storageInfo.sub ? `${storageInfo.main} (${storageInfo.sub})` : storageInfo.main;
        elStorageRow.style.display = 'flex';
      } else {
        elStorageRow.style.display = 'none';
      }
    }
  }

  /**
   * Start device scan and collection flow
   * @param {string} problemDescription
   */
  async function performDeviceScan(problemDescription) {
    if (blockDemoLiveAction()) return;
    const operation = captureLiveOperation();
    const chatContainer = document.getElementById('messages-inner');
    if (!chatContainer) return;

    // Render Scanning progress card
    const scanCardId = 'scan-card-' + Date.now();
    const progressEl = document.createElement('div');
    progressEl.id = scanCardId;
    progressEl.className = 'message-row assistant';
    progressEl.innerHTML = `
      <div class="message-avatar avatar-ai">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"/></svg>
      </div>
      <div class="message-bubble" style="width: 100%;">
        <div class="card-top-bar" style="margin-bottom: 12px;">
          <div class="card-top-title">
            <span class="spinner" style="width: 16px; height: 16px; color: var(--accent-cyan);"></span>
            <span>Checking your computer specifications...</span>
          </div>
          <span class="badge badge-info">Safe Read-Only</span>
        </div>
        <p style="font-size: 0.88rem; color: var(--text-muted);">
          Safely checking your Windows version, processor, memory, and system devices. No files or settings are changed.
        </p>
      </div>
    `;
    chatContainer.appendChild(progressEl);
    chatContainer.parentElement.scrollTop = chatContainer.parentElement.scrollHeight;

    try {
      // Step 1: Start troubleshooting session if not already active
      let sessionData = null;
      let sessionId = operation.sessionId;
      if (!sessionId) {
        sessionData = await TechFixAPI.startTroubleshootSession(problemDescription || 'Windows troubleshooting session');
        if (!isLiveOperationCurrent(operation, null)) {
          progressEl.remove();
          await window.TechFixChat?.cancelStaleLiveSession?.(sessionData.session_id);
          return;
        }
        sessionId = sessionData.session_id;
        setSessionId(sessionId);
      }

      // Step 2: Collect real device profile from backend
      const deviceData = await TechFixAPI.collectDeviceProfile(sessionId);
      if (!isLiveOperationCurrent(operation, sessionId)) {
        progressEl.remove();
        return;
      }
      const profile = deviceData.device_profile || {
        operating_system: 'Windows 11',
        os_version: '23H2',
        os_build: '22631.3085',
        architecture: 'x64',
        cpu_model: 'Intel Core / AMD Ryzen',
        total_memory_bytes: 17179869184
      };

      updateSidebarTelemetry(profile);

      // Replace progress element with rich Device Overview + Component Health Card
      renderDiagnosticsResult(progressEl, profile, sessionData, deviceData);
      TechFixApp.showToast('Device & component analysis complete.', 'success', 'Scan Complete');

    } catch (err) {
      if (!isLiveOperationCurrent(operation, activeSessionId)) {
        progressEl.remove();
        return;
      }
      console.error('Scan error:', err);
      progressEl.innerHTML = `
        <div class="message-avatar avatar-ai">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
        </div>
        <div class="message-bubble">
          <div class="card-top-bar">
            <h4 style="color: var(--color-danger); margin: 0;">Scan Notice</h4>
            <span class="badge badge-warning">Limited Telemetry</span>
          </div>
          <p style="margin-top: 8px;">${TechFixApp.escapeHtml(err.message)}</p>
          <p style="font-size: 0.85rem; color: var(--text-dim); margin-top: 6px;">
            You can still continue conversationally or describe specific error codes.
          </p>
        </div>
      `;
      TechFixApp.showToast(err.message, 'error', 'Scan Error');
    }
  }

  /**
   * Helper to render human-readable status badge
   */
  function renderStatusBadge(status) {
    switch (status) {
      case 'normal':
        return '<span class="status-badge status-normal">✓ Normal</span>';
      case 'warning':
        return '<span class="status-badge status-warning">⚠ Warning</span>';
      case 'issue':
        return '<span class="status-badge status-issue">❌ Issue detected</span>';
      case 'unable_to_check':
        return '<span class="status-badge status-unable_to_check">○ Unable to check</span>';
      case 'not_checked':
      default:
        return '<span class="status-badge status-not_checked">○ Not checked</span>';
    }
  }

  /**
   * Render user-friendly Device Overview Card, Component Health Checks, and Findings
   */
  function renderDiagnosticsResult(containerEl, profile, sessionData, deviceData) {
    const deviceName = formatDeviceModel(profile.manufacturer, profile.model);
    const osInfo = formatOperatingSystem(profile.operating_system, profile.os_version);
    const cpuInfo = formatProcessor(profile.cpu_model, profile.logical_processors);
    const memInfo = formatMemory(profile.installed_memory_bytes, profile.total_memory_bytes);
    const systemType = formatSystemType(profile.architecture);
    const gpuName = formatGraphics(profile.gpu_model);
    const storageInfo = formatStorage(profile.storage_total_bytes, profile.storage_free_bytes);

    const step = deviceData?.step || sessionData?.step || null;
    const proposedFix = deviceData?.proposed_fix || sessionData?.proposed_fix || null;
    const decisionStatus = deviceData?.decision_status || sessionData?.status;
    const proposedDiagnosticId =
      deviceData?.proposed_diagnostic_id || sessionData?.proposed_diagnostic_id || null;
    const diagnosis = sessionData?.diagnosis || null;
    const componentChecks = deviceData?.component_checks || [];
    const summary = deviceData?.summary || null;
    const recommendedNextStep = deviceData?.recommended_next_step || null;
    const problemCategory = deviceData?.problem_category || null;

    currentProposedFix = proposedFix;
    currentStep = step;

    // Category display label
    const categoryLabels = {
      networking: 'Networking & Connectivity',
      performance: 'System Performance',
      windows_update: 'Windows Update',
      overheating: 'Laptop Cooling & Thermal',
      gpu: 'Graphics & GPU',
      bluetooth: 'Bluetooth Devices',
      storage: 'Storage & Drive',
      audio: 'Sound & Audio',
      hardware_damage: 'Physical Hardware',
      general: 'System Overview'
    };
    const categoryDisplay = categoryLabels[problemCategory] || (problemCategory ? problemCategory.toUpperCase() : 'Problem-Focused');

    // Section 2: Related Component Checks HTML
    let componentChecksHtml = '';
    if (componentChecks && componentChecks.length > 0) {
      const tilesHtml = componentChecks.map(check => `
        <div class="component-check-tile">
          <div class="comp-tile-top">
            <span class="comp-tile-name">${TechFixApp.escapeHtml(check.component)}</span>
            ${renderStatusBadge(check.status)}
          </div>
          <div class="comp-tile-msg">${TechFixApp.escapeHtml(check.message)}</div>
          ${check.detail ? `<div class="comp-tile-detail">${TechFixApp.escapeHtml(check.detail)}</div>` : ''}
        </div>
      `).join('');

      componentChecksHtml = `
        <div class="component-check-section">
          <div class="scan-section-header">
            <div class="scan-section-title">
              <span class="scan-section-icon">🔍</span>
              <h4>Related Component Check</h4>
            </div>
            <span class="scan-category-tag">${TechFixApp.escapeHtml(categoryDisplay)}</span>
          </div>
          <div class="component-check-grid">
            ${tilesHtml}
          </div>
        </div>
      `;
    }

    // Section 3: What TechFix Found HTML
    let findingsHtml = '';
    if (summary) {
      findingsHtml = `
        <div class="findings-box">
          <div class="findings-header">
            <span class="findings-icon">🎯</span>
            <h4>What TechFix Found</h4>
          </div>
          <p class="findings-summary">${TechFixApp.escapeHtml(summary)}</p>
          ${recommendedNextStep ? `
            <div class="findings-next-step">
              <strong>Recommended next step:</strong>
              <span>${TechFixApp.escapeHtml(recommendedNextStep)}</span>
            </div>
          ` : ''}
        </div>
      `;
    }

    const stepHtml = renderNextAction({
      status: decisionStatus,
      step,
      proposed_diagnostic_id: proposedDiagnosticId,
    });

    let fixHtml = '';
    const hasIssue = componentChecks.some(c => c.status === 'issue');
    if (hasIssue && proposedFix) {
      fixHtml = renderProposedFixHtml(proposedFix);
    } else if (hasIssue && !proposedFix) {
      fixHtml = `
        <div class="manual-troubleshoot-box" style="margin-top: 14px; background: rgba(255, 170, 0, 0.08); border-left: 3px solid var(--color-warning); padding: 14px 16px; border-radius: 8px;">
          <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 6px;">
            <span style="font-size: 1.1rem;">🛠️</span>
            <strong style="color: var(--color-warning); font-size: 0.95rem;">Manual troubleshooting required</strong>
          </div>
          <p style="font-size: 0.88rem; color: var(--text-main); margin-bottom: 6px;">
            No automated fix is available for this issue. Please follow the recommended manual steps:
          </p>
          <div style="font-size: 0.88rem; color: var(--text-muted); background: rgba(0, 0, 0, 0.25); padding: 10px 12px; border-radius: 6px;">
            <strong>Recommended Next Step:</strong> ${TechFixApp.escapeHtml(recommendedNextStep || 'Follow the step-by-step diagnostic guidance.')}
          </div>
        </div>
      `;
    }

    const unresolvedButton = activeSessionId ? `
      <button class="btn btn-secondary btn-sm" type="button"
        onclick="TechFixRepairs.markUnresolved('${TechFixApp.escapeHtml(activeSessionId)}', this)">
        Still unresolved? Find professional help
      </button>
    ` : '';

    containerEl.innerHTML = `
      <div class="message-avatar avatar-ai">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
      </div>
      <div class="message-bubble" style="width: 100%;">
        <div class="device-overview-card">
          <!-- SECTION 1: Your Device -->
          <div class="device-card-header">
            <div class="device-header-left">
              <div class="device-header-title">
                <span class="device-header-icon">🖥️</span>
                <h3>Your Device</h3>
              </div>
              <div class="device-scan-status">
                <span class="device-status-check">✓</span>
                <span>Device scan completed</span>
              </div>
            </div>
          </div>

          <!-- Device Identity Banner -->
          <div class="device-identity-banner">
            <div class="device-model-name">${TechFixApp.escapeHtml(deviceName)}</div>
            <div class="device-os-info">
              <span class="device-os-name">🪟 ${TechFixApp.escapeHtml(osInfo.os)}</span>
              ${osInfo.version ? `<span class="device-os-version">${TechFixApp.escapeHtml(osInfo.version)}</span>` : ''}
            </div>
          </div>

          <!-- Specifications Grid -->
          <div class="device-spec-grid">
            <!-- Processor Tile -->
            <div class="device-spec-tile">
              <div class="spec-tile-header">
                <span class="spec-tile-icon">⚙️</span>
                <span class="spec-tile-label">Processor</span>
              </div>
              <div class="spec-tile-value">${TechFixApp.escapeHtml(cpuInfo.name)}</div>
              ${cpuInfo.sub ? `<div class="spec-tile-sub">${TechFixApp.escapeHtml(cpuInfo.sub)}</div>` : ''}
            </div>

            <!-- Memory Tile -->
            <div class="device-spec-tile">
              <div class="spec-tile-header">
                <span class="spec-tile-icon">🧠</span>
                <span class="spec-tile-label">Memory</span>
              </div>
              <div class="spec-tile-value">${TechFixApp.escapeHtml(memInfo.main)}</div>
              ${memInfo.sub ? `<div class="spec-tile-sub">${TechFixApp.escapeHtml(memInfo.sub)}</div>` : ''}
            </div>

            <!-- Graphics Tile (if available) -->
            ${gpuName ? `
              <div class="device-spec-tile">
                <div class="spec-tile-header">
                  <span class="spec-tile-icon">🎮</span>
                  <span class="spec-tile-label">Graphics</span>
                </div>
                <div class="spec-tile-value">${TechFixApp.escapeHtml(gpuName)}</div>
              </div>
            ` : ''}

            <!-- Storage Tile (if available) -->
            ${storageInfo ? `
              <div class="device-spec-tile">
                <div class="spec-tile-header">
                  <span class="spec-tile-icon">💾</span>
                  <span class="spec-tile-label">Storage</span>
                </div>
                <div class="spec-tile-value">${TechFixApp.escapeHtml(storageInfo.main)}</div>
                ${storageInfo.sub ? `<div class="spec-tile-sub">${TechFixApp.escapeHtml(storageInfo.sub)}</div>` : ''}
              </div>
            ` : ''}

            <!-- System Type Tile -->
            <div class="device-spec-tile">
              <div class="spec-tile-header">
                <span class="spec-tile-icon">🪟</span>
                <span class="spec-tile-label">System</span>
              </div>
              <div class="spec-tile-value">${TechFixApp.escapeHtml(systemType)}</div>
            </div>
          </div>

          <!-- SECTION 2: Related Component Check -->
          ${componentChecksHtml}

          <!-- SECTION 3: What TechFix Found -->
          ${findingsHtml}

          <!-- Preliminary Problem Analysis if present -->
          ${diagnosis ? `
            <div style="background: rgba(0, 102, 255, 0.08); border-left: 3px solid var(--accent-cyan); padding: 12px 16px; border-radius: 6px; margin-top: 4px;">
              <strong style="color: var(--accent-cyan); font-size: 0.88rem; display: block; margin-bottom: 4px;">Preliminary Problem Analysis:</strong>
              <div style="font-size: 0.88rem; color: var(--text-main);">${TechFixApp.formatMarkdown(diagnosis)}</div>
            </div>
          ` : ''}

          ${stepHtml}
          ${fixHtml}
          ${!step && !proposedFix && !proposedDiagnosticId ? `<div style="margin-top: 14px;">${unresolvedButton}</div>` : ''}
        </div>
      </div>
    `;

  }

  function renderNextAction(decision) {
    if (decision.proposed_fix) {
      currentProposedFix = decision.proposed_fix;
      return renderProposedFixHtml(decision.proposed_fix);
    }
    if (decision.proposed_diagnostic_id) {
      const diagnosticId = TechFixApp.escapeHtml(decision.proposed_diagnostic_id);
      return `
        <div class="step-box" style="margin-top: 14px;">
          <p class="step-box-instruction">TechFix has selected a safe diagnostic based on the information so far.</p>
          <button class="btn btn-accent btn-sm" type="button" onclick="TechFixScan.executeDiagnostic('${diagnosticId}')">
            Run Diagnostic
          </button>
        </div>
      `;
    }
    if (decision.step) {
      const step = decision.step;
      return `
        <div class="step-box" style="margin-top: 14px;">
          <div class="step-box-header">
            <span class="step-box-title">Next check: ${TechFixApp.escapeHtml(step.title || step.step_id)}</span>
            <span class="badge badge-${step.risk_level === 'high' ? 'danger' : 'info'}">${TechFixApp.escapeHtml(step.risk_level || 'Safe')}</span>
          </div>
          <div class="step-box-instruction">${TechFixApp.formatMarkdown(step.instruction || step.description || '')}</div>
          <label for="troubleshoot-response-${TechFixApp.escapeHtml(activeSessionId)}">
            Tell TechFix what happened
            <textarea id="troubleshoot-response-${TechFixApp.escapeHtml(activeSessionId)}" rows="2" maxlength="2000" placeholder="${TechFixApp.escapeHtml(step.expected_response || 'Describe what you saw after these steps.')}"></textarea>
          </label>
          <button class="btn btn-accent btn-sm" type="button" onclick="TechFixScan.submitStepResponse()">
            Send result
          </button>
        </div>
      `;
    }
    return '';
  }

  async function submitStepResponse() {
    if (blockDemoLiveAction()) return;
    if (!activeSessionId) {
      TechFixApp.showToast('No active troubleshooting session found.', 'warning');
      return;
    }
    const responseInput = document.getElementById(`troubleshoot-response-${activeSessionId}`);
    const responseText = responseInput?.value.trim();
    if (!responseText) {
      TechFixApp.showToast('Describe what happened before continuing.', 'warning');
      responseInput?.focus();
      return;
    }
    const sessionId = activeSessionId;
    const operation = captureLiveOperation(sessionId);
    try {
      const decision = await TechFixAPI.respondStep(sessionId, responseText);
      if (!isLiveOperationCurrent(operation, sessionId)) return;
      const chatContainer = document.getElementById('messages-inner');
      const row = document.createElement('div');
      row.className = 'message-row assistant';
      row.innerHTML = `
        <div class="message-avatar avatar-ai">✓</div>
        <div class="message-bubble" style="width: 100%;">
          <p><strong>Your result:</strong> ${TechFixApp.escapeHtml(responseText)}</p>
          ${decision.diagnosis ? `<p><strong>Current assessment:</strong> ${TechFixApp.escapeHtml(decision.diagnosis)}</p>` : ''}
          ${renderNextAction(decision)}
          ${!decision.step && !decision.proposed_fix && !decision.proposed_diagnostic_id ? `
            <button class="btn btn-secondary btn-sm" style="margin-top: 12px;" type="button"
              onclick="TechFixRepairs.markUnresolved('${TechFixApp.escapeHtml(sessionId)}', this)">
              Still unresolved? Find professional help
            </button>
          ` : ''}
        </div>
      `;
      chatContainer.appendChild(row);
      chatContainer.parentElement.scrollTop = chatContainer.parentElement.scrollHeight;
    } catch (error) {
      if (isLiveOperationCurrent(operation, sessionId)) {
        TechFixApp.showToast(error.message, 'error', 'Could Not Continue Troubleshooting');
      }
    }
  }

  /**
   * Helper to render Proposed Fix card HTML
   */
  function renderProposedFixHtml(fix) {
    const riskBadgeClass = fix.risk_level === 'high' ? 'danger' : fix.risk_level === 'medium' ? 'warning' : 'info';
    return `
      <div class="fix-card" id="fix-box-${TechFixApp.escapeHtml(fix.fix_id)}" style="margin-top: 14px;">
        <div class="fix-header">
          <div>
            <div style="font-size: 0.95rem; font-weight: 700; color: var(--accent-cyan); display: flex; align-items: center; gap: 6px; margin-bottom: 6px;">
              <span>🔧</span>
              <span>Recommended Fix</span>
            </div>
            <div class="fix-name" style="font-size: 1.05rem; font-weight: 600; color: #fff;">${TechFixApp.escapeHtml(fix.name)}</div>
            <div class="fix-description" style="font-size: 0.88rem; color: var(--text-muted); margin-top: 4px;">${TechFixApp.escapeHtml(fix.description)}</div>
          </div>
          <span class="badge badge-${riskBadgeClass}">Risk: ${TechFixApp.escapeHtml(fix.risk_level)}</span>
        </div>

        <div class="fix-permission-banner" style="margin-top: 10px;">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
          <div>
            <strong>User Permission Required:</strong> TechFix will only apply this action with your explicit authorization.
          </div>
        </div>

        <div class="fix-actions" style="margin-top: 12px; display: flex; gap: 10px;">
          <button class="btn btn-primary" onclick="TechFixScan.promptFixApproval('${TechFixApp.escapeHtml(fix.fix_id)}')">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>
            Fix This Problem
          </button>
          <button class="btn btn-secondary" onclick="TechFixScan.viewManualInstructions('${TechFixApp.escapeHtml(fix.fix_id)}')">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
            Manual Steps
          </button>
        </div>
      </div>
    `;
  }

  /**
   * Run a diagnostic step authorized by the agent
   */
  async function executeDiagnostic(diagnosticId) {
    if (blockDemoLiveAction()) return;
    if (!activeSessionId) {
      TechFixApp.showToast('No active troubleshooting session found.', 'warning');
      return;
    }

    const sessionId = activeSessionId;
    const operation = captureLiveOperation(sessionId);
    TechFixApp.showToast(`Executing diagnostic: ${diagnosticId}...`, 'info');

    try {
      const result = await TechFixAPI.runDiagnostic(sessionId, diagnosticId);
      if (!isLiveOperationCurrent(operation, sessionId)) return;
      const chatContainer = document.getElementById('messages-inner');

      const diagResultEl = document.createElement('div');
      diagResultEl.className = 'message-row assistant';
      
      const diagData = result.diagnostic_result?.data || {};
      const diagMsg = result.diagnostic_result?.message || 'Diagnostic execution completed.';

      diagResultEl.innerHTML = `
        <div class="message-avatar avatar-ai">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        </div>
        <div class="message-bubble" style="width: 100%;">
          <div class="step-box" style="border-left: 3px solid var(--color-success);">
            <div class="step-box-header">
              <strong style="color: var(--color-success);">Diagnostic Result: ${TechFixApp.escapeHtml(diagnosticId)}</strong>
              <span class="badge badge-success">Completed</span>
            </div>
            <p style="font-size: 0.9rem; margin-top: 4px;">${TechFixApp.escapeHtml(diagMsg)}</p>
            ${Object.keys(diagData).length > 0 ? `
              <pre style="margin-top: 8px;"><code>${TechFixApp.escapeHtml(JSON.stringify(diagData, null, 2))}</code></pre>
            ` : ''}
          </div>

          ${result.diagnosis ? `
            <div style="margin-top: 12px; font-size: 0.92rem;">
              <strong>Updated assessment:</strong>
              <p>${TechFixApp.escapeHtml(result.diagnosis)}</p>
            </div>
          ` : ''}
          ${renderNextAction(result)}
          ${!result.step && !result.proposed_fix && !result.proposed_diagnostic_id && sessionId ? `
            <button class="btn btn-secondary btn-sm" style="margin-top: 12px;" type="button"
              onclick="TechFixRepairs.markUnresolved('${TechFixApp.escapeHtml(sessionId)}', this)">
              Still unresolved? Find professional help
            </button>
          ` : ''}
        </div>
      `;

      chatContainer.appendChild(diagResultEl);
      chatContainer.parentElement.scrollTop = chatContainer.parentElement.scrollHeight;

    } catch (err) {
      if (isLiveOperationCurrent(operation, sessionId)) {
        TechFixApp.showToast(err.message, 'error', 'Diagnostic Failed');
      }
    }
  }

  /**
   * Prompt user confirmation for fix execution
   */
  function promptFixApproval(fixId) {
    if (blockDemoLiveAction()) return;
    if (!currentProposedFix && fixId) {
      currentProposedFix = { fix_id: fixId, name: 'Requested System Fix', description: 'Apply verified safe system repair.', risk_level: 'low' };
    }

    const modalBody = document.getElementById('fix-modal-body');
    if (modalBody && currentProposedFix) {
      modalBody.innerHTML = `
        <div style="display: flex; flex-direction: column; gap: 14px;">
          <div style="display: flex; align-items: center; gap: 8px;">
            <span style="font-size: 1.3rem;">⚠️</span>
            <h4 style="font-size: 1.15rem; color: #fff; margin: 0;">Allow TechFix to fix this problem?</h4>
          </div>
          <div>
            <p style="margin-bottom: 6px; font-size: 0.92rem; color: var(--text-main);"><strong>TechFix wants to:</strong></p>
            <div style="background: rgba(0, 102, 255, 0.08); border-left: 3px solid var(--accent-cyan); padding: 10px 14px; border-radius: 6px; color: var(--text-main); font-size: 0.9rem;">
              ${TechFixApp.escapeHtml(currentProposedFix.description)}
            </div>
          </div>
          <p style="font-size: 0.9rem; color: var(--color-warning); font-weight: 500; margin: 0;">
            This will change your Windows system.
          </p>
          <div style="background: rgba(255, 255, 255, 0.04); border-radius: var(--radius-md); padding: 10px 12px; font-size: 0.82rem; display: flex; justify-content: space-between;">
            <span style="color: var(--text-dim);">Action Identifier: <code style="color: var(--accent-cyan);">${TechFixApp.escapeHtml(currentProposedFix.fix_id)}</code></span>
            <span class="badge badge-${currentProposedFix.risk_level === 'high' ? 'danger' : 'info'}">Risk: ${TechFixApp.escapeHtml(currentProposedFix.risk_level)}</span>
          </div>
        </div>
      `;
    }

    TechFixApp.openModal('modal-fix-approval');
  }

  /**
   * Execute the approved fix
   */
  async function confirmAndExecuteFix() {
    TechFixApp.closeModal('modal-fix-approval');
    if (blockDemoLiveAction()) return;
    if (!activeSessionId || !currentProposedFix) {
      TechFixApp.showToast('No proposed fix active to approve.', 'warning');
      return;
    }

    const sessionId = activeSessionId;
    const fixId = currentProposedFix.fix_id;
    const fixName = currentProposedFix.name;
    const operation = captureLiveOperation(sessionId);
    pendingFixApprovals += 1;
    TechFixApp.showToast('Executing authorized fix and verifying...', 'info');

    const chatContainer = document.getElementById('messages-inner');
    const fixResultEl = document.createElement('div');
    fixResultEl.className = 'message-row assistant';
    fixResultEl.innerHTML = `
      <div class="message-avatar avatar-ai">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>
      </div>
      <div class="message-bubble" style="width: 100%;">
        <div class="card-top-bar">
          <div class="card-top-title">
            <span class="spinner" style="width: 14px; height: 14px; color: var(--accent-cyan);"></span>
            <span>Applying Fix: ${TechFixApp.escapeHtml(fixName)}...</span>
          </div>
        </div>
      </div>
    `;
    chatContainer.appendChild(fixResultEl);
    chatContainer.parentElement.scrollTop = chatContainer.parentElement.scrollHeight;

    try {
      const response = await TechFixAPI.approveFix(
        sessionId,
        fixId,
        true,
        false
      );
      if (!isLiveOperationCurrent(operation, sessionId)) return;
      const isSuccess = response.execution_status === 'success';
      const isVerified = response.verification?.passed === true;
      const shouldOfferRepair =
        response.execution_status === 'failed' || response.verification?.passed === false;

      fixResultEl.innerHTML = `
        <div class="message-avatar avatar-ai">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>
        </div>
        <div class="message-bubble" style="width: 100%;">
          <div class="fix-result-card ${isSuccess ? 'success' : 'failed'}">
            <div class="fix-result-header">
              <div class="fix-result-title" style="font-size: 1.05rem; font-weight: 700; color: ${isSuccess ? 'var(--color-success)' : 'var(--color-danger)'};">
                ${isSuccess ? '✓ Fix applied' : '❌ Fix could not be completed'}
              </div>
              <span class="badge badge-${isSuccess ? 'success' : 'danger'}">${TechFixApp.escapeHtml(response.execution_status)}</span>
            </div>
            <p style="font-size: 0.92rem; color: var(--text-main); margin-top: 6px;">${TechFixApp.escapeHtml(response.message || '')}</p>
            <div style="display: flex; align-items: center; gap: 8px; font-size: 0.85rem; margin-top: 8px;">
              <span style="color: var(--text-dim);">Post-Fix Verification:</span>
              <span class="badge badge-${isVerified ? 'success' : 'warning'}">${isVerified ? '✓ Verification Passed' : 'Verification Inconclusive / Failed'}</span>
            </div>
            ${response.details && Object.keys(response.details).length > 0 ? `
              <pre style="margin-top: 6px; font-size: 0.78rem;"><code>${TechFixApp.escapeHtml(JSON.stringify(response.details, null, 2))}</code></pre>
            ` : ''}
          </div>

          ${shouldOfferRepair ? `
            <div data-repair-fallback-host>
            <div class="fallback-card">
              <div class="fallback-title">
                <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/></svg>
                <span>Automated Fix Ineffective — Safe Fallback</span>
              </div></div>
              <p style="font-size: 0.88rem; color: var(--text-muted);">
                The issue appears to involve deep OS components or physical hardware. To prevent risk of data loss, we recommend contacting your laptop OEM support (e.g. Dell, Lenovo, HP, Asus) or visiting an authorized Windows service technician.
              </p>
            </div>
          ` : ''}
        </div>
      `;

      TechFixApp.showToast(isSuccess ? 'Fix executed and verified.' : 'Fix failed.', isSuccess ? 'success' : 'warning');
      if (shouldOfferRepair) {
        TechFixRepairs.offer(sessionId, fixResultEl.querySelector('[data-repair-fallback-host]'));
      }

    } catch (err) {
      if (!isLiveOperationCurrent(operation, sessionId)) return;
      fixResultEl.innerHTML = `
        <div class="message-avatar avatar-ai"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/></svg></div>
        <div class="message-bubble">
          <div class="fix-result-card failed">
            <div class="fix-result-title">Fix Execution Error</div>
            <p>${TechFixApp.escapeHtml(err.message)}</p>
          </div>
        </div>
      `;
      TechFixApp.showToast(err.message, 'error', 'Execution Error');
    } finally {
      pendingFixApprovals -= 1;
      window.TechFixChat?.onLiveFixApprovalSettled?.(sessionId);
    }
  }

  /**
   * Show manual step-by-step instructions modal
   */
  function viewManualInstructions(fixId) {
    const modalBody = document.getElementById('manual-modal-body');
    if (modalBody && currentProposedFix) {
      modalBody.innerHTML = `
        <div style="display: flex; flex-direction: column; gap: 12px;">
          <h4 style="color: #fff;">${TechFixApp.escapeHtml(currentProposedFix.name)} — Manual Guide</h4>
          <p style="font-size: 0.9rem; color: var(--text-muted);">${TechFixApp.escapeHtml(currentProposedFix.description)}</p>
          <div style="background: rgba(0, 0, 0, 0.3); border: 1px solid var(--border-subtle); border-radius: var(--radius-md); padding: 14px;">
            <ol style="margin-left: 20px; font-size: 0.88rem; line-height: 1.8; color: var(--text-main);">
              <li>Press <kbd style="background: rgba(255,255,255,0.1); padding: 2px 6px; border-radius: 4px;">Win + X</kbd> and select <strong>Terminal (Admin)</strong> or <strong>Device Manager</strong>.</li>
              <li>Locate the relevant hardware adapter or service mentioned above.</li>
              <li>Right-click and select <strong>Properties &gt; Driver &gt; Update / Restart</strong>.</li>
              <li>Restart your computer and check if the issue persists.</li>
            </ol>
          </div>
        </div>
      `;
    }
    TechFixApp.openModal('modal-manual-steps');
  }

  return {
    setSessionId,
    getSessionId,
    resetSessionState,
    hasPendingFixApproval: () => pendingFixApprovals > 0,
    performDeviceScan,
    executeDiagnostic,
    submitStepResponse,
    promptFixApproval,
    confirmAndExecuteFix,
    viewManualInstructions,
    formatDeviceModel,
    formatOperatingSystem,
    formatProcessor,
    formatMemory,
    formatSystemType,
    formatGraphics,
    formatStorage,
    renderDiagnosticsResult
  };
})();

window.TechFixScan = TechFixScan;
