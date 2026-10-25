/**
 * User-initiated OpenStreetMap repair-shop fallback.
 */

const TechFixRepairs = (function () {
  const requests = new Set();

  function escape(value) {
    return TechFixApp.escapeHtml(String(value));
  }

  function mapsSearchUrl(query) {
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`;
  }

  function offer(sessionId, host, options = {}) {
    if (!sessionId || !host) return;
    const existing = document.getElementById(`repair-fallback-${sessionId}`);
    if (existing) return;

    const section = document.createElement('section');
    section.id = `repair-fallback-${sessionId}`;
    section.className = 'repair-fallback-card';
    if (options.demo) {
      section.innerHTML = `
        <strong>Repair-shop fallback · Demo Mode</strong>
        <p class="repair-state" role="status" aria-live="polite">
          This demo does not request your location, search OpenStreetMap, or display simulated business listings.
          To search real provider data, start a separate Live Mode session and choose a location method there.
        </p>
      `;
      host.appendChild(section);
      return;
    }
    section.innerHTML = `
      <button class="btn btn-accent btn-sm" type="button" data-repair-toggle>
        Not satisfied with the fixes? Try a repair shop instead.
      </button>
      <div class="repair-controls" data-repair-options hidden>
        <button class="btn btn-secondary btn-sm" type="button" data-repair-geolocation>Use My Location</button>
        <label class="repair-manual-label">
          Enter PIN Code
          <span class="repair-manual-row">
            <input type="text" inputmode="numeric" maxlength="6" autocomplete="postal-code" placeholder="6-digit PIN code" data-repair-pin>
            <button class="btn btn-secondary btn-sm" type="button" data-repair-search>Search</button>
          </span>
        </label>
      </div>
      <p class="repair-state" role="status" aria-live="polite" data-repair-state></p>
      <div class="repair-results" data-repair-results></div>
    `;
    host.appendChild(section);

    const toggle = section.querySelector('[data-repair-toggle]');
    const repairOptions = section.querySelector('[data-repair-options]');
    const geoButton = section.querySelector('[data-repair-geolocation]');
    const searchButton = section.querySelector('[data-repair-search]');
    const pinInput = section.querySelector('[data-repair-pin]');

    repairOptions.hidden = true;
    toggle.addEventListener('click', () => {
      repairOptions.hidden = false;
      toggle.hidden = true;
    });
    geoButton.addEventListener('click', () => {
      if (!navigator.geolocation) {
        showState(section, 'Location is unavailable in this browser. Enter your PIN code instead.');
        return;
      }
      showState(section, 'Allow location access to search nearby. Your coordinates are sent only after permission is granted.');
      geoButton.disabled = true;
      navigator.geolocation.getCurrentPosition(
        position => search(sessionId, section, {
          latitude: position.coords.latitude,
          longitude: position.coords.longitude,
          label: 'my location',
        }),
        error => {
          geoButton.disabled = false;
          showState(
            section,
            error.code === error.PERMISSION_DENIED
              ? 'Location permission was denied. Enter your PIN code instead.'
              : 'Could not get your location. Enter your PIN code instead.'
          );
        },
        { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 }
      );
    });
    searchButton.addEventListener('click', () => {
      const pinCode = pinInput.value.trim();
      if (!/^[1-9][0-9]{5}$/.test(pinCode)) {
        showState(section, 'Enter a valid six-digit Indian PIN code.');
        pinInput.focus();
        return;
      }
      return search(sessionId, section, { pinCode, label: pinCode });
    });
  }

  function showState(section, message) {
    section.querySelector('[data-repair-state]').textContent = message;
  }

  async function search(sessionId, section, area) {
    if (requests.has(sessionId)) return;
    requests.add(sessionId);
    const geoButton = section.querySelector('[data-repair-geolocation]');
    const searchButton = section.querySelector('[data-repair-search]');
    const results = section.querySelector('[data-repair-results]');
    geoButton.disabled = true;
    searchButton.disabled = true;
    results.replaceChildren();
    showState(section, 'Searching OpenStreetMap for nearby repair shops…');
    try {
      const response = await TechFixAPI.findRepairShops(sessionId, area);
      if (!response.shops.length) {
        showState(section, 'No OpenStreetMap repair-shop records were found nearby. Try this broader Google Maps search (results are not verified by TechFix).');
        results.innerHTML = `<a href="${escape(response.fallback_search_url)}" target="_blank" rel="noopener noreferrer">Search computer/laptop repair shops near ${escape(area.label)} on Google Maps</a>`;
        return;
      }
      showState(section, `${response.shops.length} nearby repair shop${response.shops.length === 1 ? '' : 's'} found in OpenStreetMap.`);
      renderShops(results, response.shops);
    } catch (error) {
      const fallback = mapsSearchUrl(`computer laptop repair shops near ${area.label}`);
      showState(section, `${error.message || 'Repair-shop search failed.'} You can try a Google Maps search instead; results are not verified by TechFix.`);
      results.innerHTML = `<a href="${escape(fallback)}" target="_blank" rel="noopener noreferrer">Search computer/laptop repair shops near ${escape(area.label)} on Google Maps</a>`;
    } finally {
      requests.delete(sessionId);
      geoButton.disabled = false;
      searchButton.disabled = false;
    }
  }

  function renderShops(container, shops) {
    const list = document.createElement('div');
    list.className = 'repair-shop-list';
    list.innerHTML = shops.map(shop => {
      const query = [shop.name, shop.address].filter(Boolean).join(', ');
      return `
        <article class="repair-shop-card">
          <h5>${escape(shop.name)}</h5>
          ${shop.address ? `<p>${escape(shop.address)}</p>` : ''}
          ${shop.phone_number ? `<p>${escape(shop.phone_number)}</p>` : ''}
          <a href="${escape(mapsSearchUrl(query))}" target="_blank" rel="noopener noreferrer">Open in Google Maps</a>
        </article>
      `;
    }).join('');
    container.appendChild(list);
  }

  async function markUnresolved(sessionId, button, options = {}) {
    if (!sessionId || button.disabled) return;
    button.disabled = true;
    try {
      await TechFixAPI.markSessionUnresolved(sessionId);
      offer(sessionId, button.closest('.message-bubble'), options);
      button.textContent = 'Issue marked unresolved';
      return true;
    } catch (error) {
      button.disabled = false;
      TechFixApp.showToast(error.message, 'error', 'Could Not Update Session');
      return false;
    }
  }

  return { offer, markUnresolved, mapsSearchUrl };
})();

window.TechFixRepairs = TechFixRepairs;
