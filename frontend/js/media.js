/**
 * TechFix — Media & Live Screen Sharing Controller
 */

const TechFixMedia = (function () {
  let pendingFile = null;
  let screenStream = null;
  let screenSocket = null;
  let frameIntervalId = null;

  /**
   * Handle selected screenshot file
   */
  function handleFileSelect(file) {
    if (!file) return;
    if (window.TechFixChat?.isDemoMode()) {
      TechFixApp.showToast(
        'Screenshots are disabled in Demo Mode.',
        'warning',
        'Simulated Session Only'
      );
      return;
    }

    // Validate image MIME type
    const validTypes = ['image/png', 'image/jpeg', 'image/webp'];
    if (!validTypes.includes(file.type)) {
      TechFixApp.showToast('Please select a PNG, JPEG, or WebP screenshot.', 'warning', 'Invalid Format');
      return;
    }

    // Validate size (max 5MB)
    if (file.size > 5 * 1024 * 1024) {
      TechFixApp.showToast('Image exceeds 5MB maximum upload limit.', 'warning', 'File Too Large');
      return;
    }

    pendingFile = file;

    // Show preview pill above input bar
    const previewBar = document.getElementById('attachment-preview-bar');
    const previewName = document.getElementById('attachment-preview-name');
    if (previewBar && previewName) {
      previewName.textContent = file.name;
      previewBar.style.display = 'flex';
    }

    TechFixApp.showToast(`Screenshot attached: ${file.name}`, 'info');
  }

  /**
   * Remove attached screenshot
   */
  function removeAttachment() {
    pendingFile = null;
    const previewBar = document.getElementById('attachment-preview-bar');
    const fileInput = document.getElementById('screenshot-file-input');
    if (previewBar) previewBar.style.display = 'none';
    if (fileInput) fileInput.value = '';
  }

  function getPendingFile() {
    return pendingFile;
  }

  /**
   * Upload screenshot to active session or standalone image analyzer
   */
  async function uploadScreenshot(fileToUpload, sessionId, isCurrent = () => true) {
    if (!fileToUpload) return null;
    if (window.TechFixChat?.isDemoMode()) {
      TechFixApp.showToast(
        'Image analysis is disabled in Demo Mode.',
        'warning',
        'Simulated Session Only'
      );
      return null;
    }

    try {
      TechFixApp.showToast('Analyzing screenshot for visual clues & error text...', 'info');

      let analysisResult = null;
      if (sessionId) {
        analysisResult = await TechFixAPI.uploadSessionImage(sessionId, fileToUpload);
      } else {
        analysisResult = await TechFixAPI.analyzeStandaloneImage(fileToUpload);
      }

      if (!isCurrent()) return null;
      removeAttachment();
      return analysisResult;
    } catch (err) {
      if (!isCurrent()) return null;
      TechFixApp.showToast(err.message, 'error', 'Image Analysis Failed');
      throw err;
    }
  }

  /**
   * Start Screen Sharing via getDisplayMedia and WebSocket stream
   */
  async function startScreenShare(sessionId) {
    if (window.TechFixChat?.isDemoMode()) {
      TechFixApp.showToast(
        'Screen sharing is disabled in Demo Mode.',
        'warning',
        'Simulated Session Only'
      );
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      TechFixApp.showToast('Screen sharing is not supported in this browser.', 'warning');
      return;
    }

    if (!sessionId) {
      TechFixApp.showToast('Please start a troubleshooting chat session first before sharing screen.', 'info');
      return;
    }

    try {
      // 1. Request user screen display media
      screenStream = await navigator.mediaDevices.getDisplayMedia({
        video: {
          cursor: 'always',
          frameRate: { max: 5 }
        },
        audio: false
      });

      // 2. Open screen drawer and attach video
      const drawer = document.getElementById('screen-stream-drawer');
      const videoEl = document.getElementById('screen-stream-video');
      const btnShare = document.getElementById('btn-screen-share');

      if (drawer && videoEl) {
        videoEl.srcObject = screenStream;
        videoEl.play();
        drawer.style.display = 'block';
      }

      if (btnShare) {
        btnShare.classList.add('active');
        btnShare.title = 'Stop Screen Share';
      }

      // Handle stream end by user (e.g. Chrome stop sharing floating button)
      screenStream.getVideoTracks()[0].onended = () => {
        stopScreenShare();
      };

      // 3. Connect to WebSocket stream
      const wsUrl = TechFixAPI.getScreenShareWsUrl(sessionId);
      screenSocket = new WebSocket(wsUrl);

      screenSocket.onopen = () => {
        TechFixApp.showToast('Screen share connected. Live frame analysis active.', 'success');
        startFrameCapture();
      };

      screenSocket.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          handleScreenSocketMessage(data);
        } catch (e) {
          console.error('Error parsing screen socket message:', e);
        }
      };

      screenSocket.onerror = (err) => {
        console.error('Screen stream WS error:', err);
      };

      screenSocket.onclose = () => {
        stopScreenShare();
      };

    } catch (err) {
      if (err.name !== 'NotAllowedError') {
        TechFixApp.showToast(err.message, 'error', 'Screen Share Error');
      }
    }
  }

  /**
   * Capture frame canvas and send binary blob over WebSocket
   */
  function startFrameCapture() {
    const videoEl = document.getElementById('screen-stream-video');
    if (!videoEl) return;

    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');

    // Interval: send 1 frame every 1.5 seconds (respecting 2fps limit in backend)
    frameIntervalId = setInterval(() => {
      if (!screenSocket || screenSocket.readyState !== WebSocket.OPEN) return;
      if (!videoEl.videoWidth || !videoEl.videoHeight) return;

      // Downscale if too large to conserve bandwidth & keep within 2MB frame limit
      const maxWidth = 1280;
      let width = videoEl.videoWidth;
      let height = videoEl.videoHeight;

      if (width > maxWidth) {
        height = Math.round((height * maxWidth) / width);
        width = maxWidth;
      }

      canvas.width = width;
      canvas.height = height;
      ctx.drawImage(videoEl, 0, 0, width, height);

      canvas.toBlob((blob) => {
        if (blob && screenSocket && screenSocket.readyState === WebSocket.OPEN) {
          blob.arrayBuffer().then((buf) => {
            screenSocket.send(buf);
          });
        }
      }, 'image/jpeg', 0.75);

    }, 1500);
  }

  /**
   * Handle server visual observation message
   */
  function handleScreenSocketMessage(data) {
    if (data.type === 'analysis' && data.observation) {
      const obs = data.observation;
      const infoEl = document.getElementById('screen-stream-info');
      if (infoEl) {
        const findings = obs.findings || obs.observations || [];
        const errorMsgs = obs.error_messages || [];
        if (errorMsgs.length > 0) {
          infoEl.innerHTML = `<span style="color: var(--color-danger); font-weight: 600;">Detected Error:</span> ${TechFixApp.escapeHtml(errorMsgs[0])}`;
        } else if (findings.length > 0) {
          infoEl.innerHTML = `<span style="color: var(--accent-cyan); font-weight: 600;">Observation:</span> ${TechFixApp.escapeHtml(findings[0])}`;
        }
      }
    } else if (data.type === 'error') {
      TechFixApp.showToast(data.detail || data.error, 'warning', 'Stream Analysis Notice');
    }
  }

  /**
   * Stop screen sharing and close WebSocket
   */
  function stopScreenShare() {
    if (frameIntervalId) {
      clearInterval(frameIntervalId);
      frameIntervalId = null;
    }

    if (screenSocket) {
      if (screenSocket.readyState === WebSocket.OPEN) {
        screenSocket.close();
      }
      screenSocket = null;
    }

    if (screenStream) {
      screenStream.getTracks().forEach((track) => track.stop());
      screenStream = null;
    }

    const drawer = document.getElementById('screen-stream-drawer');
    const videoEl = document.getElementById('screen-stream-video');
    const btnShare = document.getElementById('btn-screen-share');

    if (drawer) drawer.style.display = 'none';
    if (videoEl) videoEl.srcObject = null;
    if (btnShare) {
      btnShare.classList.remove('active');
      btnShare.title = 'Share Screen';
    }

    TechFixApp.showToast('Screen sharing stopped.', 'info');
  }

  return {
    handleFileSelect,
    removeAttachment,
    getPendingFile,
    uploadScreenshot,
    startScreenShare,
    stopScreenShare,
    isSharingScreen: () => screenStream !== null
  };
})();

window.TechFixMedia = TechFixMedia;
