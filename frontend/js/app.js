/**
 * TechFix — Common App Utilities & UI Helpers
 */

const TechFixApp = (function () {
  /**
   * Escape HTML to prevent XSS
   */
  function escapeHtml(str) {
    if (!str) return '';
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
  }

  /**
   * Render the Markdown used in TechFix responses without interpreting HTML.
   */
  function formatMarkdown(text) {
    if (!text) return '';
    const lines = normalizeMarkdownLines(text);
    const output = [];
    let paragraph = [];
    let listType = null;
    let listItems = [];
    let codeLines = null;
    let codeLanguage = '';

    function flushParagraph() {
      if (paragraph.length) {
        output.push(`<p>${formatInline(paragraph.join(' '))}</p>`);
        paragraph = [];
      }
    }

    function flushList() {
      if (listType && listItems.length) {
        output.push(`<${listType}>${listItems.map(item => `<li>${formatInline(item)}</li>`).join('')}</${listType}>`);
      }
      listType = null;
      listItems = [];
    }

    function flushTextBlocks() {
      flushParagraph();
      flushList();
    }

    for (const line of lines) {
      const fence = line.match(/^\s*```([A-Za-z0-9_-]*)\s*$/);
      if (codeLines) {
        if (fence) {
          const languageClass = codeLanguage ? ` class="language-${escapeHtml(codeLanguage)}"` : '';
          output.push(`<pre><code${languageClass}>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
          codeLines = null;
          codeLanguage = '';
        } else {
          codeLines.push(line);
        }
        continue;
      }
      if (fence) {
        flushTextBlocks();
        codeLines = [];
        codeLanguage = fence[1];
        continue;
      }

      const trimmed = line.trim();
      if (!trimmed) {
        flushTextBlocks();
        continue;
      }
      const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
      if (heading) {
        flushTextBlocks();
        const level = heading[1].length;
        output.push(`<h${level + 1}>${formatInline(heading[2])}</h${level + 1}>`);
        continue;
      }
      const unordered = trimmed.match(/^[-*+]\s+(.+)$/);
      const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);
      if (unordered || ordered) {
        flushParagraph();
        const nextListType = ordered ? 'ol' : 'ul';
        if (listType && listType !== nextListType) flushList();
        listType = nextListType;
        listItems.push((unordered || ordered)[1]);
        continue;
      }
      flushList();
      paragraph.push(trimmed);
    }

    if (codeLines) {
      const languageClass = codeLanguage ? ` class="language-${escapeHtml(codeLanguage)}"` : '';
      output.push(`<pre><code${languageClass}>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
    }
    flushTextBlocks();
    return output.join('\n');
  }

  function normalizeMarkdownLines(text) {
    const physicalLines = String(text).replace(/\r\n?/g, '\n').split('\n');
    const lines = [];
    let inCodeFence = false;
    for (const line of physicalLines) {
      if (inCodeFence) {
        lines.push(line);
      } else {
        lines.push(...line.replace(/\\r\\n|\\n/g, '\n').split('\n'));
      }
      if (/^\s*```/.test(line)) inCodeFence = !inCodeFence;
    }
    return lines;
  }

  function formatInline(text) {
    const inlineCode = [];
    const protectedText = text.replace(/`([^`\n]+)`/g, (_, code) => {
      const index = inlineCode.push(`<code>${escapeHtml(code)}</code>`) - 1;
      return `\u0000${index}\u0000`;
    });
    let formatted = escapeHtml(protectedText)
      .replace(/\\([\\`*_{}\[\]()#+\-.!>])/g, '$1')
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    formatted = formatted.replace(/\u0000(\d+)\u0000/g, (_, index) => inlineCode[Number(index)]);
    return formatted;
  }

  /**
   * Show toast notification
   * @param {string} message 
   * @param {'info'|'success'|'warning'|'error'} type 
   * @param {string} title 
   */
  function showToast(message, type = 'info', title = '') {
    let container = document.getElementById('toast-container');
    if (!container) {
      container = document.createElement('div');
      container.id = 'toast-container';
      document.body.appendChild(container);
    }

    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;

    let iconSvg = '';
    if (type === 'success') {
      iconSvg = `<svg class="toast-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>`;
    } else if (type === 'error') {
      iconSvg = `<svg class="toast-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>`;
    } else if (type === 'warning') {
      iconSvg = `<svg class="toast-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`;
    } else {
      iconSvg = `<svg class="toast-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>`;
    }

    toast.innerHTML = `
      ${iconSvg}
      <div class="toast-content">
        ${title ? `<div class="toast-title">${escapeHtml(title)}</div>` : ''}
        <div class="toast-message">${escapeHtml(message)}</div>
      </div>
    `;

    container.appendChild(toast);

    setTimeout(() => {
      toast.classList.add('toast-exit');
      setTimeout(() => toast.remove(), 250);
    }, 4500);
  }

  /**
   * Open Modal by ID
   */
  function openModal(modalId) {
    const modal = document.getElementById(modalId);
    if (modal) {
      modal.classList.add('active');
      document.body.style.overflow = 'hidden';
    }
  }

  /**
   * Close Modal by ID
   */
  function closeModal(modalId) {
    const modal = document.getElementById(modalId);
    if (modal) {
      modal.classList.remove('active');
      document.body.style.overflow = '';
    }
  }

  /**
   * Format bytes to human readable string (GB/MB)
   */
  function formatBytes(bytes) {
    if (!bytes || bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i];
  }

  /**
   * Check backend health and update UI status indicator if element exists
   */
  async function monitorBackendStatus() {
    const statusBadges = document.querySelectorAll('.backend-status-badge');
    if (!statusBadges || statusBadges.length === 0) return;

    try {
      if (window.TechFixAPI) {
        const health = await window.TechFixAPI.checkHealth();
        statusBadges.forEach(badge => {
          badge.innerHTML = `
            <span class="pulse-dot" style="color: var(--color-success)"></span>
            <span>FastAPI: ${escapeHtml(health.status || 'Connected')}</span>
          `;
        });
      }
    } catch (e) {
      statusBadges.forEach(badge => {
        badge.innerHTML = `
          <span class="pulse-dot" style="color: var(--color-danger)"></span>
          <span>FastAPI: Offline</span>
        `;
        badge.title = 'Backend server at ' + (window.TechFixAPI ? window.TechFixAPI.getBaseUrl() : 'localhost:8000') + ' is not reachable.';
      });
    }
  }

  // Setup click-outside listener for modals
  document.addEventListener('click', (e) => {
    if (e.target.classList.contains('modal-overlay')) {
      e.target.classList.remove('active');
      document.body.style.overflow = '';
    }
  });

  return {
    escapeHtml,
    formatMarkdown,
    showToast,
    openModal,
    closeModal,
    formatBytes,
    monitorBackendStatus
  };
})();

window.TechFixApp = TechFixApp;

// Auto-run status check after DOM load
document.addEventListener('DOMContentLoaded', () => {
  TechFixApp.monitorBackendStatus();
});
