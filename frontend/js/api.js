/**
 * TechFix API Client
 * Centralized service layer for communicating with the FastAPI backend.
 *
 * Confirmed Endpoints in FastAPI backend:
 * - POST /api/chat
 * - GET  /api/health
 * - POST /api/troubleshoot/start
 * - POST /api/troubleshoot/{session_id}/device
 * - POST /api/troubleshoot/{session_id}/diagnostic
 * - POST /api/troubleshoot/{session_id}/respond
 * - POST /api/troubleshoot/{session_id}/fix/approve
 * - POST /api/troubleshoot/{session_id}/cancel
 * - POST /api/troubleshoot/{session_id}/unresolved
 * - GET  /api/troubleshoot/{session_id}/repair-shops
 * - POST /api/troubleshoot/{session_id}/image
 * - POST /api/media/image/analyze
 * - WS   /api/troubleshoot/{session_id}/stream
 */

const TechFixAPI = (function () {
  // Default to localhost:8000 where FastAPI runs, configurable via window.TECHFIX_API_BASE
  const API_BASE = window.TECHFIX_API_BASE || 'http://127.0.0.1:8000';

  /**
   * Helper function for standard JSON fetch requests with error handling
   */
  async function request(endpoint, options = {}) {
    const url = `${API_BASE}${endpoint}`;
    const headers = {
      'Content-Type': 'application/json',
      ...options.headers,
    };

    try {
      const response = await fetch(url, {
        ...options,
        headers,
      });

      if (!response.ok) {
        let errorData = null;
        try {
          errorData = await response.json();
        } catch (e) {
          // Non-JSON error response
        }

        const errorMessage = errorData?.detail || errorData?.message || `HTTP ${response.status}: ${response.statusText}`;
        const error = new Error(errorMessage);
        error.status = response.status;
        error.data = errorData;
        throw error;
      }

      return await response.json();
    } catch (err) {
      if (err.name === 'TypeError' && err.message.includes('fetch')) {
        const connErr = new Error('Cannot connect to TechFix backend at ' + API_BASE + '. Please ensure the FastAPI server is running.');
        connErr.status = 0;
        throw connErr;
      }
      throw err;
    }
  }

  /**
   * Helper function for multipart/form-data upload requests
   */
  async function uploadRequest(endpoint, file) {
    const url = `${API_BASE}${endpoint}`;
    const formData = new FormData();
    formData.append('file', file);

    try {
      const response = await fetch(url, {
        method: 'POST',
        body: formData,
      });

      if (!response.ok) {
        let errorData = null;
        try {
          errorData = await response.json();
        } catch (e) {}
        const errorMessage = errorData?.detail || errorData?.message || `Upload failed (HTTP ${response.status})`;
        const error = new Error(errorMessage);
        error.status = response.status;
        throw error;
      }

      return await response.json();
    } catch (err) {
      if (err.name === 'TypeError' && err.message.includes('fetch')) {
        const connErr = new Error('Cannot connect to TechFix backend at ' + API_BASE);
        connErr.status = 0;
        throw connErr;
      }
      throw err;
    }
  }

  return {
    /**
     * Check backend health
     * GET /api/health
     */
    async checkHealth() {
      return await request('/api/health', { method: 'GET' });
    },

    /**
     * Send message to conversational RAG-grounded chat
     * POST /api/chat
     * @param {string} message User message
     * @returns {Promise<{response: string, sources: Array<{title: string, content: string}>}>}
     */
    async sendChatMessage(message) {
      return await request('/api/chat', {
        method: 'POST',
        body: JSON.stringify({ message }),
      });
    },

    /**
     * Start a formal troubleshooting session with adaptive agent
     * POST /api/troubleshoot/start
     * @param {string} problem Problem description
     * @returns {Promise<{session_id: string, status: string, diagnosis: string|null, step: object|null, sources: Array, proposed_fix: object|null}>}
     */
    async startTroubleshootSession(problem) {
      return await request('/api/troubleshoot/start', {
        method: 'POST',
        body: JSON.stringify({ problem }),
      });
    },

    /**
     * Create an owner-bound deterministic demo session without invoking the LLM.
     * POST /api/troubleshoot/demo/start
     */
    async startDemoSession() {
      return await request('/api/troubleshoot/demo/start', {
        method: 'POST',
      });
    },

    /**
     * Collect sanitized read-only Windows device information for active session
     * POST /api/troubleshoot/{session_id}/device
     * @param {string} sessionId
     * @returns {Promise<{session_id: string, device_profile: object, status: string, error: string|null}>}
     */
    async collectDeviceProfile(sessionId) {
      return await request(`/api/troubleshoot/${encodeURIComponent(sessionId)}/device`, {
        method: 'POST',
      });
    },

    /**
     * Execute registered diagnostic authorized by agent
     * POST /api/troubleshoot/{session_id}/diagnostic
     * @param {string} sessionId
     * @param {string} diagnosticId
     * @returns {Promise<object>}
     */
    async runDiagnostic(sessionId, diagnosticId) {
      return await request(`/api/troubleshoot/${encodeURIComponent(sessionId)}/diagnostic`, {
        method: 'POST',
        body: JSON.stringify({ diagnostic_id: diagnosticId }),
      });
    },

    /**
     * Record user response and advance to next adaptive step
     * POST /api/troubleshoot/{session_id}/respond
     * @param {string} sessionId
     * @param {string} responseText
     * @returns {Promise<object>}
     */
    async respondStep(sessionId, responseText) {
      return await request(`/api/troubleshoot/${encodeURIComponent(sessionId)}/respond`, {
        method: 'POST',
        body: JSON.stringify({ response: responseText }),
      });
    },

    /**
     * Approve a registered fix; Demo Mode requests are simulated by the backend.
     * POST /api/troubleshoot/{session_id}/fix/approve
     * @param {string} sessionId
     * @param {string} fixId
     * @param {boolean} confirmed
     * @param {boolean} demoMode Request simulation only; cannot enable live execution.
     * @returns {Promise<object>}
     */
    async approveFix(sessionId, fixId, confirmed = true, demoMode = false) {
      return await request(`/api/troubleshoot/${encodeURIComponent(sessionId)}/fix/approve`, {
        method: 'POST',
        body: JSON.stringify({ fix_id: fixId, confirmed, demo_mode: demoMode }),
      });
    },

    /**
     * Cancel active session
     * POST /api/troubleshoot/{session_id}/cancel
     * @param {string} sessionId
     * @returns {Promise<object>}
     */
    async cancelSession(sessionId) {
      return await request(`/api/troubleshoot/${encodeURIComponent(sessionId)}/cancel`, {
        method: 'POST',
      });
    },

    async markSessionUnresolved(sessionId) {
      return await request(`/api/troubleshoot/${encodeURIComponent(sessionId)}/unresolved`, {
        method: 'POST',
      });
    },

    async findRepairShops(sessionId, search, radius = 5000) {
      const params = new URLSearchParams({ radius: String(radius) });
      if (search.latitude !== undefined && search.longitude !== undefined) {
        params.set('latitude', String(search.latitude));
        params.set('longitude', String(search.longitude));
      } else if (search.pinCode) {
        params.set('pin_code', search.pinCode);
      }
      return await request(
        `/api/troubleshoot/${encodeURIComponent(sessionId)}/repair-shops?${params.toString()}`,
        { method: 'GET' }
      );
    },


    /**
     * Analyze uploaded screenshot in session memory
     * POST /api/troubleshoot/{session_id}/image
     * @param {string} sessionId
     * @param {File|Blob} file
     * @returns {Promise<object>}
     */
    async uploadSessionImage(sessionId, file) {
      return await uploadRequest(`/api/troubleshoot/${encodeURIComponent(sessionId)}/image`, file);
    },

    /**
     * Analyze standalone screenshot or image
     * POST /api/media/image/analyze
     * @param {File|Blob} file
     * @returns {Promise<object>}
     */
    async analyzeStandaloneImage(file) {
      return await uploadRequest('/api/media/image/analyze', file);
    },

    /**
     * Get WebSocket endpoint for screen sharing stream
     * WS /api/troubleshoot/{session_id}/stream
     * @param {string} sessionId
     * @returns {string}
     */
    getScreenShareWsUrl(sessionId) {
      const base = API_BASE.replace(/^http/, 'ws');
      return `${base}/api/troubleshoot/${encodeURIComponent(sessionId)}/stream`;
    },

    /**
     * Get Base URL
     */
    getBaseUrl() {
      return API_BASE;
    }
  };
})();

// Expose globally
window.TechFixAPI = TechFixAPI;
