const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class FakeElement {
  constructor() {
    this.listeners = {};
    this.textContent = '';
    this.value = '';
    this.disabled = false;
    this.hidden = false;
    this.children = [];
    this.classList = { add() {}, remove() {} };
  }

  addEventListener(event, callback) { this.listeners[event] = callback; }
  click() { return this.listeners.click?.(); }
  focus() {}
  setAttribute() {}
  replaceChildren() { this.children = []; }
  appendChild(child) { this.children.push(child); }
}

function setup({ shops = [], error = null, geolocationError = null } = {}) {
  const elements = new Map();
  const sectionElements = {
    '[data-repair-toggle]': new FakeElement(),
    '[data-repair-options]': new FakeElement(),
    '[data-repair-geolocation]': new FakeElement(),
    '[data-repair-search]': new FakeElement(),
    '[data-repair-pin]': new FakeElement(),
    '[data-repair-state]': new FakeElement(),
    '[data-repair-results]': new FakeElement(),
  };
  const host = new FakeElement();
  const apiCalls = [];
  const context = {
    TechFixApp: { escapeHtml: value => String(value) },
    TechFixAPI: {
      findRepairShops: async (sessionId, area) => {
        apiCalls.push({ sessionId, area });
        if (error) throw new Error(error);
        return {
          shops,
          radius_meters: 5000,
          fallback_search_url: 'https://www.google.com/maps/search/?api=1&query=computer',
        };
      },
      markSessionUnresolved: async () => ({ status: 'unresolved' }),
    },
    document: {
      getElementById: id => elements.get(id),
      createElement: () => {
        const element = new FakeElement();
        element.querySelector = selector => sectionElements[selector];
        return element;
      },
    },
    navigator: {
      geolocation: {
        getCurrentPosition: (success, failure) => {
          if (geolocationError) failure(geolocationError);
          else success({ coords: { latitude: 12.97, longitude: 77.59 } });
        },
      },
    },
    window: {},
    console,
    encodeURIComponent,
    Map,
    Set,
    Promise,
  };
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, '..', 'js', 'repair-shops.js'), 'utf8'),
    context
  );
  const originalAppend = host.appendChild.bind(host);
  host.appendChild = child => {
    originalAppend(child);
    elements.set(child.id, child);
  };
  return {
    repairs: context.window.TechFixRepairs,
    host,
    elements,
    sectionElements,
    apiCalls,
  };
}

test('reveals both location choices only after the user selects the fallback', () => {
  const ui = setup();
  ui.repairs.offer('session-1', ui.host);
  assert.match(ui.host.children[0].innerHTML, /Not satisfied with the fixes\? Try a repair shop instead\./);
  assert.equal(ui.sectionElements['[data-repair-options]'].hidden, true);
  ui.sectionElements['[data-repair-toggle]'].click();
  assert.equal(ui.sectionElements['[data-repair-options]'].hidden, false);
  assert.equal(ui.apiCalls.length, 0);
});

test('validates PIN code before sending a search', async () => {
  const ui = setup();
  ui.repairs.offer('session-1', ui.host);
  ui.sectionElements['[data-repair-toggle]'].click();
  ui.sectionElements['[data-repair-pin]'].value = '012345';
  await ui.sectionElements['[data-repair-search]'].click();
  assert.equal(ui.apiCalls.length, 0);
  assert.match(ui.sectionElements['[data-repair-state]'].textContent, /valid six-digit/i);
});

test('location permission denial offers PIN fallback', async () => {
  const ui = setup({ geolocationError: { code: 1, PERMISSION_DENIED: 1 } });
  ui.repairs.offer('session-1', ui.host);
  ui.sectionElements['[data-repair-toggle]'].click();
  await ui.sectionElements['[data-repair-geolocation]'].click();
  assert.match(ui.sectionElements['[data-repair-state]'].textContent, /permission was denied/i);
});

test('search URL helper points to search rather than a verified business listing', () => {
  assert.equal(
    uiUrl(),
    'https://www.google.com/maps/search/?api=1&query=Repair%20Shop%2C%2012%20Main%20Road'
  );

  function uiUrl() {
    return setup().repairs.mapsSearchUrl('Repair Shop, 12 Main Road');
  }
});

test('results show provider fields and omit an absent phone number', async () => {
  const ui = setup({
    shops: [
      { name: 'Repair Shop', address: '12 Main Road', phone_number: '+91 1234567890' },
      { name: 'Computer Center', address: 'Market Road', phone_number: null },
    ],
  });
  ui.repairs.offer('session-1', ui.host);
  ui.sectionElements['[data-repair-toggle]'].click();
  ui.sectionElements['[data-repair-pin]'].value = '560001';
  await ui.sectionElements['[data-repair-search]'].click();
  const html = ui.sectionElements['[data-repair-results]'].children[0].innerHTML;
  assert.match(html, /Repair Shop/);
  assert.match(html, /\+91 1234567890/);
  assert.match(html, /Computer Center/);
  assert.match(html, /Open in Google Maps/);
  assert.match(html, /query=Repair%20Shop%2C%2012%20Main%20Road/);
  assert.equal((html.match(/<p>/g) || []).length, 3);
});

test('empty results show a broader Google Maps fallback', async () => {
  const ui = setup();
  ui.repairs.offer('session-1', ui.host);
  ui.sectionElements['[data-repair-toggle]'].click();
  ui.sectionElements['[data-repair-pin]'].value = '560001';
  await ui.sectionElements['[data-repair-search]'].click();
  assert.match(ui.sectionElements['[data-repair-state]'].textContent, /No OpenStreetMap/);
  assert.match(ui.sectionElements['[data-repair-results]'].innerHTML, /Search computer\/laptop repair shops/);
});

test('provider errors show manual Google Maps search fallback', async () => {
  const ui = setup({ error: 'OpenStreetMap search is temporarily unavailable.' });
  ui.repairs.offer('session-1', ui.host);
  ui.sectionElements['[data-repair-toggle]'].click();
  ui.sectionElements['[data-repair-pin]'].value = '560001';
  await ui.sectionElements['[data-repair-search]'].click();
  assert.match(ui.sectionElements['[data-repair-state]'].textContent, /temporarily unavailable/);
  assert.match(ui.sectionElements['[data-repair-results]'].innerHTML, /google\.com\/maps\/search/);
});

test('duplicate fallback offer is not rendered twice', () => {
  const ui = setup();
  ui.repairs.offer('session-1', ui.host);
  ui.repairs.offer('session-1', ui.host);
  assert.equal(ui.host.children.length, 1);
});

test('Demo Mode opens the fallback without location or provider search controls', () => {
  const ui = setup();
  ui.repairs.offer('demo-session', ui.host, { demo: true });

  assert.equal(ui.host.children.length, 1);
  assert.match(ui.host.children[0].innerHTML, /Repair-shop fallback · Demo Mode/);
  assert.match(ui.host.children[0].innerHTML, /does not request your location/);
  assert.doesNotMatch(ui.host.children[0].innerHTML, /data-repair-geolocation|data-repair-search/);
  assert.equal(ui.apiCalls.length, 0);
});
