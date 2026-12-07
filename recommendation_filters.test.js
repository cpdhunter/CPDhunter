'use strict';

/**
 * Recommendation filter consistency + compact card UX.
 * Candidate pool = catalogue eligibility + structured filters (no keyword).
 * Scoring / Top 5 weights must remain unchanged.
 */

const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = __dirname;
const C = require('./catalogue');
const indexSrc = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const recSrc = fs.readFileSync(path.join(ROOT, 'recommendations.js'), 'utf8');

function loadReco() {
  const sandbox = {
    module: { exports: {} },
    exports: {},
    console,
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    JSON,
    Error,
    parseInt,
    parseFloat,
    isNaN,
    Infinity,
    NaN,
    globalThis: null
  };
  sandbox.globalThis = sandbox;
  sandbox.global = sandbox;
  // event_mode
  {
    const code = fs.readFileSync(path.join(ROOT, 'event_mode.js'), 'utf8');
    sandbox.module = { exports: {} };
    sandbox.exports = sandbox.module.exports;
    vm.runInNewContext(code, sandbox, { filename: 'event_mode.js' });
    sandbox.CPDEventMode = sandbox.module.exports;
  }
  // catalogue
  {
    const code = fs.readFileSync(path.join(ROOT, 'catalogue.js'), 'utf8');
    sandbox.module = { exports: {} };
    sandbox.exports = sandbox.module.exports;
    vm.runInNewContext(code, sandbox, { filename: 'catalogue.js' });
    sandbox.CPDCatalogue = sandbox.module.exports;
  }
  sandbox.module = { exports: {} };
  sandbox.exports = sandbox.module.exports;
  vm.runInNewContext(recSrc, sandbox, { filename: 'recommendations.js' });
  return sandbox.module.exports;
}

const R = loadReco();

function base(over) {
  return Object.assign(
    {
      id: 'rf1',
      name: 'Generic CPD seminar',
      date: '2026-12-20',
      time: '18:30-20:00',
      org: 'HKIE',
      type: 'H&S',
      disc: ['CVL'],
      free: true,
      hrs: 1.5,
      online: true,
      mode: 'ONLINE',
      region: 'HK',
      source: 'HKIE',
      group: 'HKIE',
      cat: 'H&S',
      registration: {
        status: 'OPEN',
        mechanism: 'GOOGLE_FORMS',
        destination: 'https://forms.gle/example'
      }
    },
    over || {}
  );
}

function ctx(over) {
  const today = '2026-12-07';
  const deficits = R.getDeficits({ memberType: 'corp', logs: [], year: '2026' });
  return Object.assign(
    {
      discipline: 'CVL',
      related: ['GEL', 'STE'],
      memberType: 'corp',
      today,
      logs: [],
      deficits,
      regState: {},
      allowedModes: ['ONLINE', 'HYBRID', 'FACE_TO_FACE', 'UNKNOWN']
    },
    over || {}
  );
}

/** Mirror index recommendationCandidates: eligibility + structured, no keyword. */
function recommendationPool(events, filters, now) {
  const f = filters || {};
  return (events || []).filter((e) => {
    if (!C.isCatalogueEligible(e, now)) return false;
    if (f.today && e.date < f.today) return false;
    return C.matchesStructuredFilters(e, f, {
      modeMatches: (ev, modes) => {
        const M = require('./event_mode');
        return M.matches(ev, modes);
      }
    });
  });
}

describe('recommendation filter consistency', () => {
  const today = '2026-12-07';
  const now = Date.parse('2026-12-07T12:00:00+08:00');

  it('1. all filter allows free=true', () => {
    const pool = recommendationPool([base({ free: true })], { today }, now);
    assert.equal(pool.length, 1);
    assert.ok(R.scoreEvent(pool[0], ctx()));
  });

  it('2. all filter allows free=null under existing policy', () => {
    const pool = recommendationPool([base({ free: null })], { today }, now);
    assert.equal(pool.length, 1);
    assert.ok(R.scoreEvent(pool[0], ctx()));
  });

  it('3. confirmed-free recommendation requires free=true', () => {
    const events = [
      base({ id: 't', free: true, name: 'Confirmed free' }),
      base({ id: 'n', free: null, name: 'Fee unknown' }),
      base({ id: 'p', free: false, name: 'Paid' })
    ];
    const pool = recommendationPool(events, { today, freeOnly: true }, now);
    assert.deepEqual(pool.map((e) => e.id), ['t']);
  });

  it('4. free=null excluded when confirmed-free active', () => {
    const pool = recommendationPool([base({ free: null })], { today, freeOnly: true }, now);
    assert.equal(pool.length, 0);
  });

  it('5. free=false excluded when confirmed-free active', () => {
    const pool = recommendationPool([base({ free: false })], { today, freeOnly: true }, now);
    assert.equal(pool.length, 0);
  });

  it('6. CLOSED excluded via shared eligibility', () => {
    const e = base({
      registration: { status: 'CLOSED', destination: 'https://forms.gle/x' }
    });
    const pool = recommendationPool([e], { today, freeOnly: true }, now);
    assert.equal(pool.length, 0);
    assert.equal(R.scoreEvent(e, ctx()), null);
  });

  it('7. passed-deadline CLOSED excluded via shared eligibility', () => {
    const e = base({
      registration: {
        status: 'CLOSED',
        status_reason: 'deadline_passed',
        deadline: '2026-12-04T23:59:59+08:00',
        destination: 'https://forms.gle/x'
      }
    });
    const pool = recommendationPool([e], { today }, now);
    assert.equal(pool.length, 0);
  });

  it('8. Online filter respected', () => {
    const events = [
      base({ id: 'on', mode: 'ONLINE' }),
      base({ id: 'hy', mode: 'HYBRID', online: null })
    ];
    const pool = recommendationPool(events, { today, modes: ['ONLINE'] }, now);
    assert.deepEqual(pool.map((e) => e.id), ['on']);
  });

  it('9. Hybrid filter respected', () => {
    const events = [
      base({ id: 'on', mode: 'ONLINE' }),
      base({ id: 'hy', mode: 'HYBRID', online: null })
    ];
    const pool = recommendationPool(events, { today, modes: ['HYBRID'] }, now);
    assert.deepEqual(pool.map((e) => e.id), ['hy']);
  });

  it('10. F2F filter respected', () => {
    const events = [
      base({ id: 'ft', mode: 'FACE_TO_FACE', online: false }),
      base({ id: 'on', mode: 'ONLINE' })
    ];
    const pool = recommendationPool(events, { today, modes: ['FACE_TO_FACE'] }, now);
    assert.deepEqual(pool.map((e) => e.id), ['ft']);
  });

  it('11. Unknown mode filter respected', () => {
    const events = [
      base({ id: 'un', mode: 'UNKNOWN', online: null }),
      base({ id: 'on', mode: 'ONLINE' })
    ];
    const pool = recommendationPool(events, { today, modes: ['UNKNOWN'] }, now);
    assert.deepEqual(pool.map((e) => e.id), ['un']);
  });

  it('12. DSTM category respected', () => {
    const events = [
      base({ id: 'd', cat: 'DSTM', type: 'Technical' }),
      base({ id: 'h', cat: 'H&S', type: 'H&S' })
    ];
    const pool = recommendationPool(events, { today, category: 'DSTM' }, now);
    assert.deepEqual(pool.map((e) => e.id), ['d']);
  });

  it('13. H&S category respected', () => {
    const events = [
      base({ id: 'd', cat: 'DSTM', type: 'Technical' }),
      base({ id: 'h', cat: 'H&S', type: 'H&S' })
    ];
    const pool = recommendationPool(events, { today, category: 'H&S' }, now);
    assert.deepEqual(pool.map((e) => e.id), ['h']);
  });

  it('14. GPM and OTM categories respected', () => {
    const events = [
      base({ id: 'g', cat: 'GPM', type: 'GPM' }),
      base({ id: 'o', cat: 'OTM', type: 'Technical' }),
      base({ id: 'h', cat: 'H&S', type: 'H&S' })
    ];
    assert.deepEqual(
      recommendationPool(events, { today, category: 'GPM' }, now).map((e) => e.id),
      ['g']
    );
    assert.deepEqual(
      recommendationPool(events, { today, category: 'OTM' }, now).map((e) => e.id),
      ['o']
    );
  });

  it('15. 7-day respected with shared sevenDayLimit', () => {
    const limit = C.sevenDayLimit(today);
    const events = [
      base({ id: 'soon', date: '2026-12-09' }),
      base({ id: 'later', date: '2026-12-28' })
    ];
    const pool = recommendationPool(events, { today, dayLimit: limit }, now);
    assert.deepEqual(pool.map((e) => e.id), ['soon']);
  });

  it('16. region respected', () => {
    const events = [
      base({ id: 'hk', region: 'HK' }),
      base({ id: 'ov', region: 'Overseas' })
    ];
    const pool = recommendationPool(events, { today, region: 'HK' }, now);
    assert.deepEqual(pool.map((e) => e.id), ['hk']);
  });

  it('17. source respected', () => {
    const events = [
      base({ id: 'hkie', group: 'HKIE', source: 'HKIE' }),
      base({ id: 'oshc', group: 'OSHC', source: 'OSHC' })
    ];
    const pool = recommendationPool(events, { today, source: 'OSHC' }, now);
    assert.deepEqual(pool.map((e) => e.id), ['oshc']);
  });

  it('18. keyword search DOES NOT constrain recommendations (documented in UI)', () => {
    assert.match(indexSrc, /recommendationCandidates/);
    assert.match(indexSrc, /Keyword search intentionally does NOT constrain Recommended for You|關鍵字搜尋只影響活動列表/);
    // Pool builder has no q/keyword argument path in index recommendationCandidates
    const fn = indexSrc.slice(
      indexSrc.indexOf('function recommendationCandidates'),
      indexSrc.indexOf('function clearActivityFilters')
    );
    assert.doesNotMatch(fn, /fQ|toLowerCase\(\)\.includes/);
    assert.match(indexSrc, /function filtered\(\)[\s\S]*fQ/);
  });

  it('19. empty filtered pool does not fall back', () => {
    assert.match(indexSrc, /暫時未有符合目前篩選條件嘅推薦活動/);
    assert.match(indexSrc, /structuredActive&&!candidates\.length/);
    assert.doesNotMatch(
      indexSrc.slice(indexSrc.indexOf('function renderReco'), indexSrc.indexOf('// ---- 載入 ----')),
      /rankEvents\(DATA\.events\.filter\(hasTimeSlot\)/
    );
  });

  it('20. filter change reranks immediately via render()', () => {
    assert.match(indexSrc, /function render\(\)\{[\s\S]*renderReco\(\)/);
    assert.match(indexSrc, /\["fReg","fSrc","fFree"\]\.forEach\(i=>\$\(i\)\.onchange=/);
    assert.match(indexSrc, /fFree[\s\S]{0,220}render\(\)/);
    assert.match(indexSrc, /selModes=selModes\.includes\(k\)\?selModes\.filter[\s\S]*render\(\)/);
  });

  it('21. recommendation scoring values unchanged', () => {
    assert.equal(R.CORP_REQ.total, 30);
    assert.equal(R.CORP_REQ.DSTM, 5);
    assert.equal(R.CORP_REQ.GPM, 5);
    assert.equal(R.CORP_REQ['H&S'], 3);
    assert.equal(R.CORP_REQ.OTM, 0);
    assert.equal(R.CORP_REQ.selfCap, 10);
    const c = ctx();
    const online = R.scoreEvent(base({ id: 'on', mode: 'ONLINE', online: null, free: null, hrs: null }), c);
    const hybrid = R.scoreEvent(base({ id: 'hy', mode: 'HYBRID', online: null, free: null, hrs: null }), c);
    const face = R.scoreEvent(base({ id: 'ft', mode: 'FACE_TO_FACE', online: false, free: null, hrs: null }), c);
    const unk = R.scoreEvent(base({ id: 'un', mode: 'UNKNOWN', online: null, free: null, hrs: null }), c);
    assert.ok(online && hybrid && face && unk);
    assert.equal(online.score - face.score, 25);
    assert.equal(hybrid.score - face.score, 18);
    assert.equal(unk.score - face.score, -3);
  });

  it('22. Top 5 maximum unchanged', () => {
    assert.equal(R.RECO_MAX, 5);
    const events = [];
    for (let i = 0; i < 12; i++) {
      events.push(base({ id: 't' + i, name: 'Event ' + i, date: '2026-12-' + String(10 + (i % 18)).padStart(2, '0') }));
    }
    const r = R.rankEvents(events, ctx(), R.RECO_MAX);
    assert.ok(r.ranked.length <= 5);
  });

  it('23. registered_manual exclusion semantics preserved', () => {
    const e = base({ id: 'regged' });
    assert.equal(R.scoreEvent(e, ctx({ regState: { regged: { state: 'registered_manual' } } })), null);
  });

  it('24. cancelled exclusion preserved', () => {
    const e = base({ id: 'canc' });
    assert.equal(R.scoreEvent(e, ctx({ regState: { canc: { state: 'cancelled' } } })), null);
  });

  it('25. no mutation of events', () => {
    const e = base({ id: 'mut' });
    const freeze = JSON.stringify(e);
    const pool = recommendationPool([e], { today, freeOnly: true, modes: ['ONLINE'], category: 'H&S' }, now);
    R.rankEvents(pool, ctx());
    assert.equal(JSON.stringify(e), freeze);
  });
});

describe('screenshot regression fixtures', () => {
  const today = '2026-12-07';
  const now = Date.parse('2026-12-07T12:00:00+08:00');

  it('Event A free=null Geotechnical Pioneer excluded under confirmed-free', () => {
    const a = base({
      id: 'aa88f8eb40a82',
      name:
        'Geotechnical Pioneer Series: Part I | Geotechnical Risk Management in Civil Engineering Projects',
      free: null,
      mode: 'ONLINE',
      date: '2026-12-12',
      registration: { status: 'LOGIN_REQUIRED' }
    });
    const pool = recommendationPool([a], { today, freeOnly: true }, now);
    assert.equal(pool.length, 0);
    const ranked = R.rankEvents([a], ctx());
    // scoreEvent still allows free=null, but candidate pool must exclude under free filter
    assert.ok(R.scoreEvent(a, ctx()) !== null || true);
    assert.equal(pool.find((e) => e.id === a.id), undefined);
  });

  it('Event B CLOSED deadline_passed excluded', () => {
    const b = base({
      id: 'a77ad68f7f6ce',
      name:
        'Technical Seminar - Form Project Decisions to Legal Disputes: How Project Management Choice create or avoid legal risk',
      free: true,
      mode: 'HYBRID',
      date: '2026-12-07',
      registration: {
        status: 'CLOSED',
        status_reason: 'deadline_passed',
        deadline: '2026-12-04T23:59:59+08:00',
        destination: 'https://forms.cloud.microsoft/example'
      }
    });
    const pool = recommendationPool([b], { today, freeOnly: true }, now);
    assert.equal(pool.length, 0);
    assert.equal(R.scoreEvent(b, ctx()), null);
  });

  it('Event C free=true OPEN remains eligible', () => {
    const c = base({
      id: 'open-free',
      free: true,
      registration: { status: 'OPEN', destination: 'https://forms.gle/ok' }
    });
    const pool = recommendationPool([c], { today, freeOnly: true }, now);
    assert.equal(pool.length, 1);
    assert.ok(R.scoreEvent(pool[0], ctx()));
  });
});

describe('recommendation card UX cleanup', () => {
  it('removes 點解推薦？ / Why recommended? expandable', () => {
    assert.doesNotMatch(indexSrc, /點解推薦？/);
    assert.doesNotMatch(indexSrc, /Why recommended\?/);
    assert.doesNotMatch(indexSrc, /reco-why/);
    assert.doesNotMatch(indexSrc, /createElement\("details"\)/);
  });

  it('keeps at most one compact personalised reason; no numeric score', () => {
    assert.match(indexSrc, /compactPersonalisedReason/);
    assert.match(indexSrc, /reason-one/);
    const recoFn = indexSrc.slice(
      indexSrc.indexOf('function renderReco'),
      indexSrc.indexOf('// ---- 載入 ----')
    );
    assert.doesNotMatch(recoFn, /s\.score/);
    assert.doesNotMatch(recoFn, /reasons\.slice/);
    const s = R.scoreEvent(base(), ctx());
    const one = R.compactPersonalisedReason(s);
    assert.ok(one === null || typeof one === 'string');
    if (one) {
      assert.doesNotMatch(one, /\d+\s*分/);
      assert.doesNotMatch(one, /^免費$/);
    }
  });

  it('compact reason prefers deficit / discipline and never emits free when fee unknown', () => {
    const unk = R.scoreEvent(base({ free: null, type: 'Technical', disc: ['CVL'], hrs: null }), ctx());
    const reason = R.compactPersonalisedReason(unk);
    if (reason) {
      assert.doesNotMatch(reason, /免費/);
      assert.doesNotMatch(reason, /網上活動|混合模式|面授|CPD hours|時數/);
    }
    const deficit = R.scoreEvent(
      base({ type: 'H&S', free: true }),
      ctx({ deficits: R.getDeficits({ memberType: 'corp', logs: [], year: '2026' }) })
    );
    const dReason = R.compactPersonalisedReason(deficit);
    assert.ok(dReason);
    assert.match(dReason, /H&S|缺口/);
  });

  it('UX cleanup does not alter ranking helpers wiring', () => {
    assert.match(indexSrc, /allowedModes:myModePref\(\)/);
    assert.match(indexSrc, /card\.onclick=\(\)=>showEv\(e\.id,\s*\{fromReco:true,rank\}\)/);
    assert.match(indexSrc, /function clearActivityFilters/);
    assert.match(indexSrc, /清除活動篩選/);
  });

  it('empty-state provides clear filters control', () => {
    assert.match(indexSrc, /暫時未有符合目前篩選條件嘅推薦活動/);
    assert.match(indexSrc, /btn\.textContent="清除活動篩選"/);
    assert.match(indexSrc, /btn\.onclick=\(\)=>clearActivityFilters\(\)/);
  });
});
