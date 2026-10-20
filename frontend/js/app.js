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
   * Simple light Markdown parser for AI responses:
   * Handles **bold**, *italics*, `code`, ```blocks```, and lists
   */
  function formatMarkdown(text) {
    if (!text) return '';
    let escaped = escapeHtml(text);

    // Code blocks ```code```
    escaped = escaped.replace(/```([\s\S]*?)```/g, function (match, p1) {
      return `<pre><code>${p1.trim()}</code></pre>`;
    });

    // Inline code `code`
    escaped = escaped.replace(/`([^`]+)`/g, '<code>$1</code>');

    // Bold **text**
    escaped = escaped.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');

    // Italics *text*
    escaped = escaped.replace(/\*([^*]+)\*/g, '<em>$1</em>');

    // Headings #, ##, ###
    escaped = escaped.replace(/^###\s*(.*)$/gm, '<h4>$1</h4>');
    escaped = escaped.replace(/^##\s*(.*)$/gm, '<h3>$1</h3>');
    escaped = escaped.replace(/^#\s*(.*)$/gm, '<h2>$1</h2>');

    // Bullet points
    const lines = escaped.split('\n');
    let inList = false;
    const processedLines = [];

    for (const line of lines) {
      if (line.trim().startsWith('- ') || line.trim().startsWith('* ')) {
        if (!inList) {
          processedLines.push('<ul>');
          inList = true;
        }
        processedLines.push(`<li>${line.trim().substring(2)}</li>`);
      } else {
        if (inList) {
          processedLines.push('</ul>');
          inList = false;
        }
        processedLines.push(line);
      }
    }
    if (inList) {
      processedLines.push('</ul>');
    }

    return processedLines.join('\n').replace(/\n\n+/g, '<br><br>');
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
