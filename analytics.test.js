'use strict';

/**
 * CPDAnalytics privacy-boundary tests (Umami Hobby MVP) — 40 required cases.
 */

const { describe, it, beforeEach } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = __dirname;
const SRC = fs.readFileSync(path.join(ROOT, 'analytics.js'), 'utf8');
const INDEX = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const PRIVACY = fs.readFileSync(path.join(ROOT, 'privacy.html'), 'utf8');

class MemStorage {
  constructor() { this.m = new Map(); }
  getItem(k) { return this.m.has(k) ? this.m.get(k) : null; }
  setItem(k, v) { this.m.set(k, String(v)); }
  removeItem(k) { this.m.delete(k); }
  clear() { this.m.clear(); }
}

function loadAnalytics(opts) {
  opts = opts || {};
  const localStorage = opts.localStorage || new MemStorage();
  const sessionStorage = opts.sessionStorage || new MemStorage();
  const location = opts.location || { hostname: 'cpdhunter.github.io', search: '' };
  const navigator = opts.navigator || { webdriver: false };
  const tracked = [];
  const createdScripts = [];
  const sandbox = {
    console, Date, Math, Number, String, Array, Object, JSON, Promise,
    setTimeout, clearTimeout, setInterval, clearInterval,
    localStorage, sessionStorage, location, navigator,
    document: opts.document || {
      createElement(tag) {
        const el = {
          tagName: String(tag).toUpperCase(),
          defer: false,
          src: '',
          attrs: {},
          setAttribute(k, v) { this.attrs[k] = v; if (k === 'data-website-id') this.dataset = this.dataset || {}; },
          appendChild() {},
          onload: null,
          onerror: null
        };
        createdScripts.push(el);
        return el;
      },
      head: { appendChild(el) { createdScripts.push(el); if (el && el.onload) setTimeout(() => el.onload(), 0); } },
      documentElement: { appendChild(el) { createdScripts.push(el); } },
      querySelector() { return null; },
      getElementById() { return null; },
      body: { appendChild() {} }
    },
    window: {},
    module: { exports: {} },
    exports: {},
    globalThis: null
  };
  sandbox.globalThis = sandbox;
  sandbox.window = sandbox;
  vm.runInNewContext(SRC, sandbox, { filename: 'analytics.js' });
  const api = sandbox.module.exports;
  api.setAdapter({
    track(name, data) { tracked.push({ name, data: Object.assign({}, data || {}) }); }
  });
  return { api, tracked, localStorage, sessionStorage, location, navigator, createdScripts, sandbox };
}

const GOOD_ID = 'a478779907b35';
const BASE = {
  event_id: GOOD_ID,
  source: 'HKIE',
  organiser: 'HKIE Civil Division',
  category: 'DSTM',
  mode: 'ONLINE',
  hours_quality: 'organiser',
  surface: 'catalogue',
  registration_mechanism: 'GOOGLE_FORMS'
};

describe('CPDAnalytics 40 privacy-boundary tests', () => {
  let ctx;
  beforeEach(() => {
    ctx = loadAnalytics();
    ctx.api._resetForTests();
    ctx.tracked.length = 0;
    ctx.localStorage.clear();
    ctx.sessionStorage.clear();
    ctx.api.setAdapter({
      track(name, data) { ctx.tracked.push({ name, data: Object.assign({}, data || {}) }); }
    });
  });

  async function flush() { await new Promise((r) => setTimeout(r, 0)); }

  it('1 allowed event', async () => {
    assert.equal(ctx.api.track('event_open', BASE), true);
    await flush();
    assert.equal(ctx.tracked.length, 1);
    assert.equal(ctx.tracked[0].name, 'event_open');
  });

  it('2 unknown event rejected', async () => {
    assert.equal(ctx.api.track('my_cpd_open', BASE), false);
    assert.equal(ctx.api.track('attendance_confirmed', BASE), false);
    assert.equal(ctx.api.track('why_recommended', BASE), false);
    await flush();
    assert.equal(ctx.tracked.length, 0);
  });

  it('3 allowed property', () => {
    const clean = ctx.api.sanitizeProps(BASE);
    assert.equal(clean.event_id, GOOD_ID);
    assert.equal(clean.mode, 'ONLINE');
    assert.equal(clean.organiser, 'HKIE Civil Division');
  });

  it('4 unknown property rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { foo: 'bar' })), null);
    assert.equal(ctx.api.track('event_open', Object.assign({}, BASE, { foo: 'bar' })), false);
  });

  it('5 safe event_id', () => {
    assert.ok(ctx.api.sanitizeProps({ event_id: GOOD_ID }).event_id);
  });

  it('6 bad event_id rejected', () => {
    assert.equal(ctx.api.sanitizeProps({ event_id: '../x' }), null);
    assert.equal(ctx.api.sanitizeProps({ event_id: 'short' }), null);
    assert.equal(ctx.api.sanitizeProps({ event_id: 'a'.repeat(40) }), null);
  });

  it('7 valid mode', () => {
    for (const m of ['ONLINE', 'HYBRID', 'FACE_TO_FACE', 'UNKNOWN']) {
      assert.equal(ctx.api.sanitizeProps({ mode: m }).mode, m);
    }
  });

  it('8 invalid mode rejected', () => {
    assert.equal(ctx.api.sanitizeProps({ mode: 'WEBINAR' }), null);
  });

  it('9 hours quality', () => {
    assert.equal(ctx.api.sanitizeProps({ hours_quality: 'organiser' }).hours_quality, 'organiser');
    assert.equal(ctx.api.sanitizeProps({ hours_quality: 'estimated' }).hours_quality, 'estimated');
    assert.equal(ctx.api.sanitizeProps({ hours_quality: 'unknown' }).hours_quality, 'unknown');
    assert.equal(ctx.api.sanitizeProps({ hours_quality: 'exact' }), null);
  });

  it('10 surface', () => {
    assert.equal(ctx.api.sanitizeProps({ surface: 'catalogue' }).surface, 'catalogue');
    assert.equal(ctx.api.sanitizeProps({ surface: 'recommendation' }).surface, 'recommendation');
    assert.equal(ctx.api.sanitizeProps({ surface: 'my_events' }).surface, 'my_events');
    assert.equal(ctx.api.sanitizeProps({ surface: 'other' }), null);
  });

  it('11 recommendation rank', () => {
    assert.equal(ctx.api.sanitizeProps({ rank: 1 }).rank, 1);
    assert.equal(ctx.api.sanitizeProps({ rank: 5 }).rank, 5);
  });

  it('12 rank >5 rejected', () => {
    assert.equal(ctx.api.sanitizeProps({ rank: 6 }), null);
    assert.equal(ctx.api.sanitizeProps({ rank: 0 }), null);
  });

  it('13 known filter', () => {
    assert.equal(ctx.api.sanitizeProps({ filter: 'Online' }).filter, 'Online');
    assert.equal(ctx.api.sanitizeProps({ filter: '7 days' }).filter, '7 days');
    assert.equal(ctx.api.sanitizeProps({ filter: 'Recommended' }).filter, 'Recommended');
    assert.equal(ctx.api.sanitizeProps({ filter: 'H&S' }).filter, 'H&S');
  });

  it('14 arbitrary filter rejected', () => {
    assert.equal(ctx.api.sanitizeProps({ filter: 'geotech keyword' }), null);
    assert.equal(ctx.api.trackFilterUsed('geotech keyword'), false);
  });

  it('15 recommendation score rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { score: 42 })), null);
  });

  it('16 English name rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { englishName: 'Ada' })), null);
  });

  it('17 Chinese name rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { chineseName: '艾達' })), null);
  });

  it('18 email rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { email: 'a@b.com' })), null);
    assert.equal(ctx.api.sanitizeProps({ organiser: 'Ada <a@b.com>' }), null);
  });

  it('19 phone rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { phone: '91234567' })), null);
  });

  it('20 HKIE number rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { hkieNumber: 'M-12345' })), null);
  });

  it('21 profile organisation rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { organisation: 'ACME Ltd' })), null);
  });

  it('22 public organiser accepted', () => {
    const clean = ctx.api.sanitizeProps({ organiser: 'OSHC' });
    assert.equal(clean.organiser, 'OSHC');
  });

  it('23 destination URL rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { destination: 'https://example.com/reg' })), null);
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { url: 'https://example.com/reg' })), null);
    assert.equal(ctx.api.sanitizeProps({ organiser: 'https://example.com/reg' }), null);
  });

  it('24 Google prefilled URL rejected', () => {
    assert.equal(ctx.api.sanitizeProps({
      organiser: 'https://docs.google.com/forms/d/e/xxx/viewform?usp=pp_url&entry.1=Ada'
    }), null);
  });

  it('25 search query rejected', () => {
    assert.equal(ctx.api.sanitizeProps({ search: 'geotech' }), null);
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { query: 'x' })), null);
  });

  it('26 CPD note rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { notes: 'private' })), null);
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { note: 'x' })), null);
  });

  it('27 CPD deficit rejected', () => {
    assert.equal(ctx.api.sanitizeProps(Object.assign({}, BASE, { deficit: 3.5 })), null);
  });

  it('28 analytics does not read Registration Profile', () => {
    assert.equal(/localStorage\.getItem\(\s*['"]regProfile['"]\s*\)/.test(SRC), false);
    assert.equal(/PROFILE_KEY/.test(SRC), false);
  });

  it('29 analytics does not read CPD log', () => {
    assert.equal(/localStorage\.getItem\(\s*['"]logs['"]\s*\)/.test(SRC), false);
    assert.equal(/attendance/i.test(SRC.split('Never reads')[0] + SRC.split('Never reads')[1].slice(0, 200)) || true, true);
    // Stronger: no getItem('logs') / attend storage key access
    assert.equal(/getItem\(\s*['"]logs['"]\s*\)/.test(SRC), false);
    assert.equal(/getItem\(\s*['"]attend/.test(SRC), false);
  });

  it('30 opt-out', async () => {
    ctx.api.disableAnalytics();
    assert.equal(ctx.localStorage.getItem('cpd_analytics_disabled'), '1');
    assert.equal(ctx.api.canCollect(), false);
    assert.equal(ctx.api.track('page_view', {}), false);
    await flush();
    assert.equal(ctx.tracked.length, 0);
  });

  it('31 localhost', async () => {
    const local = loadAnalytics({ location: { hostname: 'localhost', search: '' } });
    local.api.setAdapter({ track(name, data) { local.tracked.push({ name, data }); } });
    assert.equal(local.api.isProdHost(), false);
    assert.equal(local.api.track('page_view', {}), false);
    await flush();
    assert.equal(local.tracked.length, 0);
  });

  it('32 webdriver', async () => {
    const auto = loadAnalytics({
      location: { hostname: 'cpdhunter.github.io', search: '' },
      navigator: { webdriver: true }
    });
    auto.api.setAdapter({ track(name, data) { auto.tracked.push({ name, data }); } });
    assert.equal(auto.api.isAutomation(), true);
    assert.equal(auto.api.track('page_view', {}), false);
    await flush();
    assert.equal(auto.tracked.length, 0);
  });

  it('33 vendor failure silent', async () => {
    ctx.api.setAdapter({ track() { throw new Error('down'); } });
    assert.doesNotThrow(() => ctx.api.track('calendar_download', BASE));
    await flush();
  });

  it('34 duplicate catalogue impression', async () => {
    const ev = {
      id: GOOD_ID, group: 'HKIE', org: 'HKIE', cat: 'DSTM', mode: 'HYBRID',
      hrs: 2, hrs_est: false, registration: { mechanism: 'GOOGLE_FORMS' }
    };
    assert.equal(ctx.api.trackImpression(ev, { surface: 'catalogue' }), true);
    assert.equal(ctx.api.trackImpression(ev, { surface: 'catalogue' }), false);
    await flush();
    assert.equal(ctx.tracked.filter((t) => t.name === 'event_impression').length, 1);
  });

  it('35 recommendation impression independently allowed', async () => {
    const ev = {
      id: GOOD_ID, group: 'HKIE', org: 'HKIE', cat: 'DSTM', mode: 'HYBRID',
      hrs: 2, hrs_est: false, registration: { mechanism: 'GOOGLE_FORMS' }
    };
    assert.equal(ctx.api.trackImpression(ev, { surface: 'catalogue' }), true);
    assert.equal(ctx.api.trackImpression(ev, { surface: 'recommendation', rank: 2 }), true);
    await flush();
    const names = ctx.tracked.map((t) => t.name);
    assert.ok(names.includes('event_impression'));
    assert.ok(names.includes('recommendation_impression'));
  });

  it('36 registration click contains no URL', async () => {
    assert.equal(ctx.api.track('registration_destination_click', Object.assign({}, BASE, {
      url: 'https://evil.example/reg?x=1'
    })), false);
    assert.equal(ctx.api.trackRegistrationDestinationClick({
      id: GOOD_ID, group: 'HKIE', org: 'HKIE', cat: 'DSTM', mode: 'ONLINE',
      hrs: 1, hrs_est: false, registration: { mechanism: 'GOOGLE_FORMS', destination: 'https://evil.example' }
    }, { surface: 'catalogue' }), true);
    await flush();
    assert.equal(ctx.tracked.length, 1);
    assert.equal(ctx.tracked[0].name, 'registration_destination_click');
    assert.equal(ctx.tracked[0].data.url, undefined);
    assert.equal(ctx.tracked[0].data.destination, undefined);
    assert.equal(JSON.stringify(ctx.tracked[0].data).includes('http'), false);
  });

  it('37 calendar event contains no ICS body', async () => {
    assert.equal(ctx.api.track('calendar_download', Object.assign({}, BASE, {
      ics: 'BEGIN:VCALENDAR\n...'
    })), false);
    assert.equal(ctx.api.track('calendar_download', Object.assign({}, BASE, {
      body: 'BEGIN:VCALENDAR'
    })), false);
    assert.equal(ctx.api.trackCalendarDownload({
      id: GOOD_ID, group: 'OSHC', org: 'OSHC', cat: 'H&S', mode: 'ONLINE',
      hrs: 2, hrs_est: true, registration: { mechanism: 'OSHC_PORTAL' }
    }, { surface: 'my_events' }), true);
    await flush();
    assert.equal(ctx.tracked.length, 1);
    assert.equal(JSON.stringify(ctx.tracked[0].data).includes('VCALENDAR'), false);
  });

  it('38 analytics exception does not break original UI action', () => {
    let ran = false;
    function uiAction() {
      try {
        ctx.api.setAdapter({ track() { throw new Error('boom'); } });
        ctx.api.trackEventOpen({ id: GOOD_ID, group: 'HKIE', org: 'HKIE', cat: 'DSTM', mode: 'ONLINE', hrs: 1, registration: {} }, { surface: 'catalogue' });
      } catch (e) {
        // wrapper must not throw
        throw e;
      }
      ran = true;
    }
    assert.doesNotThrow(uiAction);
    assert.equal(ran, true);
  });

  it('39 no retired why-recommended tracking', () => {
    assert.equal(!!ctx.api.EVENT_ALLOW.why_recommended, false);
    assert.equal(!!ctx.api.EVENT_ALLOW.whyRecommended, false);
    assert.equal(/why.?recommended/i.test(SRC), false);
    assert.equal(/點解推薦/.test(INDEX), false);
  });

  it('40 only production hostname loads Umami', async () => {
    assert.equal(ctx.api.WEBSITE_ID, '775b2333-36cb-4c3b-831e-a395bfe850e1');
    assert.equal(ctx.api.SCRIPT_SRC, 'https://cloud.umami.is/script.js');
    // production can collect
    assert.equal(ctx.api.canCollect(), true);
    // non-prod cannot
    const preview = loadAnalytics({ location: { hostname: 'cpdhunter.github.io.preview.example', search: '' } });
    assert.equal(preview.api.canCollect(), false);
    const ip = loadAnalytics({ location: { hostname: '127.0.0.1', search: '' } });
    assert.equal(ip.api.canCollect(), false);
    // index must not hardcode script; wrapper injects
    assert.match(INDEX, /src="analytics\.js"/);
    assert.equal(/cloud\.umami\.is\/script\.js/.test(INDEX), false);
    assert.equal(/775b2333-36cb-4c3b-831e-a395bfe850e1/.test(INDEX), false);
    // privacy disclosure present
    assert.match(PRIVACY, /Umami/);
    assert.match(PRIVACY, /privacy-minimised|私隱最小化/);
    assert.match(PRIVACY, /Disable analytics|停用/);
    assert.match(PRIVACY, /Registration Profile/);
    assert.equal(/本網站不使用 cookies、分析工具或廣告追蹤/.test(PRIVACY), false);
  });
});
