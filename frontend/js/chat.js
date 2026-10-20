/**
 * TechFix — Chat Workspace Controller
 */

const TechFixChat = (function () {
  let isSending = false;
  let userMessageCount = 0;
  let firstUserMessage = '';
  let hasShownScanPrompt = false;

  /**
   * Initialize chat UI elements and event listeners
   */
  function init() {
    const textarea = document.getElementById('chat-textarea');
    const sendBtn = document.getElementById('btn-send');
    const fileInput = document.getElementById('screenshot-file-input');
    const attachBtn = document.getElementById('btn-attach');
    const screenBtn = document.getElementById('btn-screen-share');
    const removeAttachBtn = document.getElementById('btn-remove-attachment');
    const mobileToggle = document.getElementById('btn-mobile-sidebar');

    if (!textarea || !sendBtn) return;

    // Auto-grow textarea
    textarea.addEventListener('input', () => {
      textarea.style.height = 'auto';
      textarea.style.height = Math.min(textarea.scrollHeight, 140) + 'px';
      sendBtn.disabled = !textarea.value.trim() && !TechFixMedia.getPendingFile();
    });

    // Enter to send (Shift+Enter for newline)
    textarea.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });

    // Send button click
    sendBtn.addEventListener('click', () => {
      sendMessage();
    });

    // Attachment handlers
    if (attachBtn && fileInput) {
      attachBtn.addEventListener('click', () => fileInput.click());
      fileInput.addEventListener('change', (e) => {
        if (e.target.files && e.target.files[0]) {
          TechFixMedia.handleFileSelect(e.target.files[0]);
          sendBtn.disabled = false;
        }
      });
    }

    if (removeAttachBtn) {
      removeAttachBtn.addEventListener('click', () => {
        TechFixMedia.removeAttachment();
        sendBtn.disabled = !textarea.value.trim();
      });
    }

    // Screen share button
    if (screenBtn) {
      screenBtn.addEventListener('click', () => {
        if (TechFixMedia.isSharingScreen()) {
          TechFixMedia.stopScreenShare();
        } else {
          const sessionId = TechFixScan.getSessionId();
          TechFixMedia.startScreenShare(sessionId);
        }
      });
    }

    // Mobile sidebar toggle
    if (mobileToggle) {
      mobileToggle.addEventListener('click', () => {
        const sidebar = document.querySelector('.chat-sidebar');
        if (sidebar) sidebar.classList.toggle('mobile-open');
      });
    }

    // Drag and drop screenshot on main chat
    const chatContainer = document.querySelector('.chat-messages');
    if (chatContainer) {
      chatContainer.addEventListener('dragover', (e) => {
        e.preventDefault();
      });
      chatContainer.addEventListener('drop', (e) => {
        e.preventDefault();
        if (e.dataTransfer.files && e.dataTransfer.files[0]) {
          TechFixMedia.handleFileSelect(e.dataTransfer.files[0]);
          sendBtn.disabled = false;
        }
      });
    }

    // Check for problem URL query param (e.g. from landing page)
    const urlParams = new URLSearchParams(window.location.search);
    const initialQuery = urlParams.get('problem');
    if (initialQuery) {
      textarea.value = initialQuery;
      sendMessage();
    }
  }

  /**
   * Handle user clicking a suggested quick chip
   */
  function handleChipClick(chipText) {
    const textarea = document.getElementById('chat-textarea');
    if (textarea) {
      textarea.value = chipText;
      sendMessage();
    }
  }

  /**
   * Main Send Message handler
   */
  async function sendMessage() {
    if (isSending) return;

    const textarea = document.getElementById('chat-textarea');
    const sendBtn = document.getElementById('btn-send');
    const chatInner = document.getElementById('messages-inner');
    const welcomeHero = document.getElementById('welcome-hero');

    const messageText = textarea.value.trim();
    const pendingFile = TechFixMedia.getPendingFile();

    if (!messageText && !pendingFile) return;

    // First message tracking
    userMessageCount++;
    if (userMessageCount === 1) {
      firstUserMessage = messageText;
    }

    // Hide welcome hero on first message
    if (welcomeHero) {
      welcomeHero.style.display = 'none';
    }

    // Append User Message to UI
    appendUserMessage(messageText, pendingFile);

    // Reset input
    textarea.value = '';
    textarea.style.height = 'auto';
    sendBtn.disabled = true;
    isSending = true;

    // Show Typing Indicator
    const typingIndicator = showTypingIndicator();

    try {
      // 1. Send conversational RAG-grounded query
      const chatResponse = await TechFixAPI.sendChatMessage(messageText || 'Attached screenshot for diagnosis.');

      // Remove typing indicator
      typingIndicator.remove();

      // 2. Render Assistant Response
      appendAssistantMessage(chatResponse.response, chatResponse.sources);

      // 3. If there was a pending screenshot, analyze it
      if (pendingFile) {
        const sessionId = TechFixScan.getSessionId();
        await TechFixMedia.uploadScreenshot(pendingFile, sessionId);
      }

      // 4. CRITICAL FLOW REQUIREMENT:
      // "After the first AI response, a 'Scan My Device' button appears, leading to device diagnostics..."
      if (userMessageCount === 1 && !hasShownScanPrompt) {
        hasShownScanPrompt = true;
        renderScanPromptCard(firstUserMessage);
      }

    } catch (err) {
      typingIndicator.remove();
      appendErrorMessage(err.message);
    } finally {
      isSending = false;
      sendBtn.disabled = !textarea.value.trim();
    }
  }

  /**
   * Append User Message Row
   */
  function appendUserMessage(text, file) {
    const chatInner = document.getElementById('messages-inner');
    const row = document.createElement('div');
    row.className = 'message-row user';

    let filePreviewHtml = '';
    if (file) {
      filePreviewHtml = `
        <div style="margin-bottom: 8px; font-size: 0.82rem; display: flex; align-items: center; gap: 6px; color: var(--accent-cyan);">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>
          <span>Attached: ${TechFixApp.escapeHtml(file.name)}</span>
        </div>
      `;
    }

    row.innerHTML = `
      <div class="message-bubble">
        ${filePreviewHtml}
        ${text ? TechFixApp.escapeHtml(text) : ''}
      </div>
      <div class="message-avatar avatar-user">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
      </div>
    `;

    chatInner.appendChild(row);
    scrollToBottom();
  }

  /**
   * Append Assistant Message Row with Sources Accordion
   */
  function appendAssistantMessage(responseText, sources = []) {
    const chatInner = document.getElementById('messages-inner');
    const row = document.createElement('div');
    row.className = 'message-row assistant';

    let sourcesHtml = '';
    if (sources && sources.length > 0) {
      const sourceItems = sources.map((s, idx) => `
        <div class="source-item">
          <div class="source-item-title">${TechFixApp.escapeHtml(s.title || `Document #${idx + 1}`)}</div>
          <div class="source-item-content">${TechFixApp.escapeHtml(s.content || s.snippet || '')}</div>
        </div>
      `).join('');

      sourcesHtml = `
        <div class="sources-card">
          <div class="sources-toggle" onclick="this.nextElementSibling.style.display = this.nextElementSibling.style.display === 'none' ? 'flex' : 'none'">
            <div style="display: flex; align-items: center; gap: 6px;">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>
              <span>Knowledge Sources Used (${sources.length})</span>
            </div>
            <span style="font-size: 0.75rem;">Toggle</span>
          </div>
          <div class="sources-list" style="display: none;">
            ${sourceItems}
          </div>
        </div>
      `;
    }

    row.innerHTML = `
      <div class="message-avatar avatar-ai">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
      </div>
      <div class="message-bubble" style="width: 100%;">
        ${TechFixApp.formatMarkdown(responseText)}
        ${sourcesHtml}
      </div>
    `;

    chatInner.appendChild(row);
    scrollToBottom();
  }

  /**
   * Render "Scan My Device" callout prompt after the first AI response
   */
  function renderScanPromptCard(problem) {
    const chatInner = document.getElementById('messages-inner');
    const promptEl = document.createElement('div');
    promptEl.className = 'message-row assistant';
    promptEl.id = 'scan-prompt-row';

    promptEl.innerHTML = `
      <div class="message-avatar avatar-ai">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg>
      </div>
      <div class="message-bubble" style="width: 100%;">
        <div class="scan-prompt-card">
          <div class="scan-prompt-content">
            <h4>Inspect System & Device Telemetry?</h4>
            <p>
              To pinpoint the exact root cause of your problem on Windows, TechFix can perform a safe, read-only diagnostic scan of your CPU, RAM, OS build, and adapters.
            </p>
          </div>
          <button class="btn btn-primary" id="btn-trigger-scan" onclick="TechFixChat.triggerScan()">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>
            Scan My Device
          </button>
        </div>
      </div>
    `;

    chatInner.appendChild(promptEl);
    scrollToBottom();
  }

  /**
   * Trigger device scan from the prompt button
   */
  function triggerScan() {
    const promptRow = document.getElementById('scan-prompt-row');
    if (promptRow) {
      promptRow.remove();
    }
    TechFixScan.performDeviceScan(firstUserMessage);
  }

  /**
   * Show typing indicator
   */
  function showTypingIndicator() {
    const chatInner = document.getElementById('messages-inner');
    const typing = document.createElement('div');
    typing.className = 'message-row assistant';
    typing.id = 'chat-typing-indicator';
    typing.innerHTML = `
      <div class="message-avatar avatar-ai">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 14 14"/></svg>
      </div>
      <div class="typing-indicator">
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
        <span style="margin-left: 8px;">Analyzing Windows knowledge base...</span>
      </div>
    `;
    chatInner.appendChild(typing);
    scrollToBottom();
    return typing;
  }

  /**
   * Append error message
   */
  function appendErrorMessage(errorMsg) {
    const chatInner = document.getElementById('messages-inner');
    const row = document.createElement('div');
    row.className = 'message-row assistant';
    row.innerHTML = `
      <div class="message-avatar avatar-ai" style="background: var(--color-danger);">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
      </div>
      <div class="message-bubble" style="border-color: var(--color-danger-border);">
        <h4 style="color: var(--color-danger); margin: 0 0 4px;">Service Communication Notice</h4>
        <p style="color: var(--text-main); font-size: 0.9rem;">${TechFixApp.escapeHtml(errorMsg)}</p>
        <p style="font-size: 0.8rem; color: var(--text-dim); margin-top: 6px;">
          Make sure your local TechFix FastAPI server is running with <code>uvicorn app.main:app --reload</code>.
        </p>
      </div>
    `;
    chatInner.appendChild(row);
    scrollToBottom();
  }

  function scrollToBottom() {
    const chatContainer = document.querySelector('.chat-messages');
    if (chatContainer) {
      chatContainer.scrollTop = chatContainer.scrollHeight;
    }
  }

  return {
    init,
    sendMessage,
    handleChipClick,
    triggerScan
  };
})();

window.TechFixChat = TechFixChat;

// Initialize on DOMContentLoaded
document.addEventListener('DOMContentLoaded', () => {
  TechFixChat.init();
});
