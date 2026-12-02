'use strict';

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const indexSrc = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');

function loadIndexHelpers() {
  const start = indexSrc.indexOf('function effectiveHrs(e){');
  const end = indexSrc.indexOf('function toast(m){');
  assert.ok(start >= 0 && end > start, 'hours helpers present in index.html');
  const sandbox = {
    console,
    parseTimeRangeClient() { return null; },
    hoursFromRangeClient() { return null; }
  };
  vm.createContext(sandbox);
  vm.runInContext(indexSrc.slice(start, end), sandbox);
  return sandbox;
}

function loadRecommendations() {
  const recSrc = fs.readFileSync(path.join(__dirname, 'recommendations.js'), 'utf8');
  const emSrc = fs.readFileSync(path.join(__dirname, 'event_mode.js'), 'utf8');
  const sandbox = {
    module: { exports: {} },
    exports: {},
    console,
    Date, Math, Number, String, Array, Object, JSON, Error,
    parseInt, parseFloat, isNaN, Infinity, NaN,
  };
  sandbox.globalThis = sandbox;
  sandbox.global = sandbox;
  sandbox.module = { exports: {} };
  sandbox.exports = sandbox.module.exports;
  vm.runInNewContext(emSrc, sandbox, { filename: 'event_mode.js' });
  sandbox.CPDEventMode = sandbox.module.exports;
  sandbox.module = { exports: {} };
  sandbox.exports = sandbox.module.exports;
  vm.runInNewContext(recSrc, sandbox, { filename: 'recommendations.js' });
  return sandbox.module.exports;
}

describe('CPD hours card display', () => {
  const H = loadIndexHelpers();

  it('event card official display', () => {
    const p = H.hrsCardParts({ hrs: 2, hrs_est: false });
    assert.equal(p.kind, 'official');
    assert.equal(p.main, '2 CPD 小時');
    assert.equal(p.sub, '主辦方列明');
    assert.match(indexSrc, /主辦方列明/);
  });

  it('estimated uses a leading tilde', () => {
    const p = H.hrsCardParts({ hrs: 1.5, hrs_est: true });
    assert.equal(p.kind, 'estimated');
    assert.equal(p.main, '~1.5 CPD 小時');
    assert.equal(p.sub, '按活動時長估算');
    assert.equal(p.main.startsWith('~'), true);
  });

  it('unknown display', () => {
    const p = H.hrsCardParts({ hrs: null });
    assert.equal(p.kind, 'unknown');
    assert.equal(p.main, 'CPD 時數未註明');
    assert.match(indexSrc, /CPD 時數未註明/);
  });

  it('recommendation hour quality still works', () => {
    const rec = loadRecommendations();
    const base = {
      id: 't1',
      name: 'Technical Seminar on Structural Safety',
      date: '2026-12-20',
      type: 'Technical',
      disc: ['Civil'],
      free: true,
      url: 'https://example.com/x',
    };
    const official = rec.scoreEvent({ ...base, hrs: 2, hrs_est: false }, { disc: 'Civil', now: '2026-12-02', logs: [] });
    const estimated = rec.scoreEvent({ ...base, hrs: 2, hrs_est: true }, { disc: 'Civil', now: '2026-12-02', logs: [] });
    const unknown = rec.scoreEvent({ ...base, hrs: null }, { disc: 'Civil', now: '2026-12-02', logs: [] });
    assert.equal(official.flags.hoursKind, 'official');
    assert.equal(estimated.flags.hoursKind, 'estimated');
    assert.equal(unknown.flags.hoursKind, 'unknown');
    assert.ok(official.score - estimated.score === 5);
    assert.ok(estimated.score - unknown.score === 5);
  });
});
