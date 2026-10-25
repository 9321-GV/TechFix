const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function loadApp() {
  const document = {
    addEventListener() {},
    createElement() {
      let text = '';
      return {
        set textContent(value) { text = String(value); },
        get innerHTML() {
          return text
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
        },
      };
    },
  };
  const context = { document, window: {}, console };
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, '..', 'js', 'app.js'), 'utf8'),
    context
  );
  return context.window.TechFixApp;
}

test('renders headings, numbered and bulleted lists, emphasis, and code safely', () => {
  const app = loadApp();
  const rendered = app.formatMarkdown(
    '# Troubleshooting\n\n' +
    '1. **Check** the connection.\n' +
    '2. Open `Settings & privacy`.\n\n' +
    '- Report what you see.\n\n' +
    '```powershell\nWrite-Output "**literal** <text>"\n```'
  );

  assert.match(rendered, /<h2>Troubleshooting<\/h2>/);
  assert.match(rendered, /<ol><li><strong>Check<\/strong> the connection\.<\/li><li>Open <code>Settings &amp; privacy<\/code>\.<\/li><\/ol>/);
  assert.match(rendered, /<ul><li>Report what you see\.<\/li><\/ul>/);
  assert.match(rendered, /<pre><code class="language-powershell">Write-Output &quot;\*\*literal\*\* &lt;text&gt;&quot;<\/code><\/pre>/);
  assert.doesNotMatch(rendered, /<br>/);
});

test('normalizes escaped Markdown, line endings, and excessive blank lines', () => {
  const app = loadApp();
  const rendered = app.formatMarkdown(
    'First line\r\n\r\n\r\n\\*\\*Important\\*\\* next step.'
  );

  assert.match(rendered, /<p>First line<\/p>/);
  assert.match(rendered, /<p><strong>Important<\/strong> next step\.<\/p>/);
  assert.doesNotMatch(rendered, /\\\*/);
  assert.doesNotMatch(rendered, /<br>/);
});

test('escapes raw HTML in normal text and inline code', () => {
  const app = loadApp();
  const rendered = app.formatMarkdown('Do not run `<script>` or <img src=x>.');

  assert.match(rendered, /<code>&lt;script&gt;<\/code>/);
  assert.match(rendered, /&lt;img src=x&gt;/);
  assert.doesNotMatch(rendered, /<img src=x>/);
});

test('normalizes escaped newlines in prose but preserves them in fenced code', () => {
  const app = loadApp();
  const rendered = app.formatMarkdown(
    'First step\\nSecond step\n```text\nliteral\\ninside code\n```'
  );

  assert.match(rendered, /<p>First step Second step<\/p>/);
  assert.doesNotMatch(rendered, /First step\\nSecond step/);
  assert.match(rendered, /<pre><code class="language-text">literal\\ninside code<\/code><\/pre>/);
});
