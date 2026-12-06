// Executes the generated dashboard script against a minimal DOM shim.
//
// This catches the class of bug that a syntax check cannot: the app parses but
// throws at runtime (e.g. an undefined identifier in the boot path), leaving a
// blank page on the user's phone.
//
// Usage: node tests/dashboard_smoke.mjs path/to/index.html

import fs from 'node:fs';

const html = fs.readFileSync(process.argv[2], 'utf8');
const start = html.indexOf('<script>') + '<script>'.length;
const end = html.lastIndexOf('</script>');
const code = html.slice(start, end);

// ---------------------------------------------------------------- DOM shim --
class El {
  constructor(tag) {
    this.tagName = (tag || 'div').toUpperCase();
    this.children = [];
    this.dataset = {};
    this.style = {};
    this._text = '';
    this._html = '';
    this.classList = {
      add: () => {}, remove: () => {}, toggle: () => {}, contains: () => false,
    };
  }
  appendChild(c) { this.children.push(c); c.parentNode = this; return c; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener() {}
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); }
  get innerHTML() { return this._html; }
  set innerHTML(v) { this._html = String(v); if (v === '') this.children = []; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}

const registry = new Map();
function get(sel) {
  if (!registry.has(sel)) registry.set(sel, new El(sel.replace(/^#/, '')));
  return registry.get(sel);
}

global.document = {
  createElement: (t) => new El(t),
  querySelector: (sel) => get(sel),
  querySelectorAll: (sel) => (sel === '#nav' ? [get('#nav')] : []),
  addEventListener: () => {},
  documentElement: new El('html'),
  body: new El('body'),
  scripts: [],
};
global.window = {
  addEventListener: () => {}, scrollTo: () => {}, innerWidth: 412,
  location: { hash: '' }, document: global.document,
};
global.location = { hash: '', replace: () => {} };
global.requestAnimationFrame = (f) => f();

// ------------------------------------------------------------------- run ----
let failed = null;
try {
  // eslint-disable-next-line no-new-func
  new Function(code)();
} catch (e) {
  failed = e;
}

const nav = get('#nav');
const main = get('#main');
const problems = [];

if (failed) problems.push(`runtime error: ${failed.name}: ${failed.message}`);
if (nav.children.length !== 12) {
  problems.push(`expected 12 nav tabs, got ${nav.children.length}`);
}
if (!main.children.length) problems.push('main content did not render');

if (problems.length) {
  console.error('dashboard smoke test FAILED:\n  - ' + problems.join('\n  - '));
  process.exit(1);
}
console.log(`dashboard smoke test OK (${nav.children.length} tabs, ${main.children.length} sections)`);
