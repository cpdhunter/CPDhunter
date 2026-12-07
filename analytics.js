/**
 * CPDAnalytics — privacy-minimised Umami Cloud (Hobby) wrapper.
 * Opt-out model: on production host, load unless cpd_analytics_disabled=1.
 * Application code calls CPDAnalytics only — never umami.track directly.
 * Never reads Registration Profile, CPD log, attendance, or registration notes.
 */
(function (root) {
  'use strict';

  var PROD_HOST = 'cpdhunter.github.io';
  var SCRIPT_SRC = 'https://cloud.umami.is/script.js';
  var WEBSITE_ID = '775b2333-36cb-4c3b-831e-a395bfe850e1';
  var LS_DISABLED = 'cpd_analytics_disabled';
  var LS_NOTICE_OK = 'cpd_analytics_notice_ok';
  var SESSION_IMP = 'cpd_analytics_imp';

  var EVENT_ALLOW = {
    page_view: true,
    event_impression: true,
    event_open: true,
    recommendation_impression: true,
    recommendation_open: true,
    prepare_registration: true,
    registration_destination_click: true,
    calendar_download: true,
    filter_used: true,
    search_used: true
  };

  var PROP_ALLOW = {
    event_id: true,
    source: true,
    organiser: true,
    category: true,
    mode: true,
    hours_quality: true,
    registration_mechanism: true,
    surface: true,
    rank: true,
    filter: true
  };

  var FILTER_ALLOW = {
    Recommended: true,
    Online: true,
    Hybrid: true,
    'Face to Face': true,
    'Mode not confirmed': true,
    '7 days': true,
    Free: true,
    DSTM: true,
    'H&S': true,
    GPM: true,
    OTM: true
  };

  var CATEGORY_ALLOW = { DSTM: true, OTM: true, GPM: true, 'H&S': true };
  var MODE_ALLOW = {
    FACE_TO_FACE: true,
    ONLINE: true,
    HYBRID: true,
    UNKNOWN: true
  };
  var SURFACE_ALLOW = {
    catalogue: true,
    recommendation: true,
    my_events: true
  };
  var HOURS_QUALITY_ALLOW = {
    organiser: true,
    estimated: true,
    unknown: true
  };
  var SOURCE_ALLOW = {
    OSHC: true,
    'Labour Dept': true,
    CIC: true,
    HKIE: true,
    HKIS: true,
    HKGBC: true,
    IET: true,
    CIPHE: true,
    HKICM: true,
    ICE: true,
    IStructE: true,
    'CIC UK': true,
    TQM: true
  };
  var MECHANISM_ALLOW = {
    GOOGLE_FORMS: true,
    MICROSOFT_FORMS: true,
    EVENTBRITE: true,
    ZOOM: true,
    OSHC_PORTAL: true,
    CIC_PORTAL: true,
    HKIE_PORTAL: true,
    OTHER_PUBLIC_FORM: true,
    PLAIN_HTML_FORM: true,
    CAPTCHA_BLOCKED: true,
    LOGIN_REQUIRED: true,
    REGISTRATION_CLOSED: true,
    REGISTRATION_LINK_NOT_FOUND: true,
    UNKNOWN: true
  };

  var FORBIDDEN_PROP_KEYS = {
    name: true,
    englishName: true,
    chineseName: true,
    email: true,
    phone: true,
    hkieNumber: true,
    organisation: true,
    organization: true,
    position: true,
    title: true,
    preferredLanguage: true,
    notes: true,
    note: true,
    search: true,
    query: true,
    q: true,
    url: true,
    href: true,
    destination: true,
    prefill: true,
    score: true,
    hours: true,
    hrs: true,
    deficit: true,
    discipline: true,
    ics: true,
    body: true
  };

  var _adapter = null;
  var _scriptPromise = null;
  var _io = null;
  var _seenImp = Object.create(null);
  var _pageViewSent = false;
  var _searchTimer = null;

  function _storageGet(key) {
    try {
      if (typeof localStorage === 'undefined') return null;
      return localStorage.getItem(key);
    } catch (e) {
      return null;
    }
  }

  function _storageSet(key, val) {
    try {
      if (typeof localStorage === 'undefined') return;
      localStorage.setItem(key, val);
    } catch (e) {}
  }

  function _storageRemove(key) {
    try {
      if (typeof localStorage === 'undefined') return;
      localStorage.removeItem(key);
    } catch (e) {}
  }

  function _sessionGet(key) {
    try {
      if (typeof sessionStorage === 'undefined') return null;
      return sessionStorage.getItem(key);
    } catch (e) {
      return null;
    }
  }

  function _sessionSet(key, val) {
    try {
      if (typeof sessionStorage === 'undefined') return;
      sessionStorage.setItem(key, val);
    } catch (e) {}
  }

  function hostnameOf(loc) {
    try {
      return String((loc || (typeof location !== 'undefined' ? location : {})).hostname || '');
    } catch (e) {
      return '';
    }
  }

  function searchOf(loc) {
    try {
      return String((loc || (typeof location !== 'undefined' ? location : {})).search || '');
    } catch (e) {
      return '';
    }
  }

  function isProdHost(loc) {
    return hostnameOf(loc) === PROD_HOST;
  }

  function isAutomation(env) {
    env = env || (typeof navigator !== 'undefined' ? navigator : {});
    try {
      if (env && env.webdriver) return true;
    } catch (e) {}
    var q = searchOf();
    if (/(?:^|[?&])e2e=1(?:&|$)/.test(q)) return true;
    if (/(?:^|[?&])(?:playwright|test)=1(?:&|$)/.test(q)) return true;
    if (/playwright/i.test(q)) return true;
    return false;
  }

  function isOptedOut() {
    return _storageGet(LS_DISABLED) === '1';
  }

  function canCollect() {
    return isProdHost() && !isOptedOut() && !isAutomation();
  }

  function disableAnalytics() {
    _storageSet(LS_DISABLED, '1');
    _storageSet(LS_NOTICE_OK, '1');
    _adapter = null;
    _scriptPromise = null;
    try {
      var existing =
        typeof document !== 'undefined'
          ? document.querySelector('script[data-cpd-umami="1"]')
          : null;
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
    } catch (e) {}
  }

  function enableAnalytics() {
    _storageRemove(LS_DISABLED);
    _storageSet(LS_NOTICE_OK, '1');
    return ensureVendorLoaded().then(function () {
      pageView();
      return true;
    }).catch(function () {
      return false;
    });
  }

  function acknowledgeNotice() {
    _storageSet(LS_NOTICE_OK, '1');
  }

  function setAdapter(adapter) {
    _adapter = adapter || null;
  }

  function ensureVendorLoaded() {
    if (_adapter && typeof _adapter.track === 'function') {
      return Promise.resolve(_adapter);
    }
    if (!canCollect()) return Promise.resolve(null);
    if (typeof document === 'undefined') return Promise.resolve(null);
    if (_scriptPromise) return _scriptPromise;
    _scriptPromise = new Promise(function (resolve) {
      try {
        if (
          typeof window !== 'undefined' &&
          window.umami &&
          typeof window.umami.track === 'function'
        ) {
          _adapter = {
            track: function (name, data) {
              try {
                window.umami.track(name, data);
              } catch (e) {}
            }
          };
          resolve(_adapter);
          return;
        }
        var prev = document.querySelector('script[data-cpd-umami="1"]');
        if (prev) {
          // Script already injected; wait briefly for umami global
          var tries = 0;
          var t = setInterval(function () {
            tries++;
            try {
              if (window.umami && typeof window.umami.track === 'function') {
                clearInterval(t);
                _adapter = {
                  track: function (name, data) {
                    try {
                      window.umami.track(name, data);
                    } catch (e) {}
                  }
                };
                resolve(_adapter);
              } else if (tries > 40) {
                clearInterval(t);
                resolve(null);
              }
            } catch (e) {
              clearInterval(t);
              resolve(null);
            }
          }, 50);
          return;
        }
        // Exact production snippet attributes (defer + website id).
        var s = document.createElement('script');
        s.defer = true;
        s.src = SCRIPT_SRC;
        s.setAttribute('data-website-id', WEBSITE_ID);
        s.setAttribute('data-cpd-umami', '1');
        s.onload = function () {
          try {
            if (window.umami && typeof window.umami.track === 'function') {
              _adapter = {
                track: function (name, data) {
                  try {
                    window.umami.track(name, data);
                  } catch (e) {}
                }
              };
            }
          } catch (e) {}
          resolve(_adapter);
        };
        s.onerror = function () {
          resolve(null);
        };
        (document.head || document.documentElement).appendChild(s);
      } catch (e) {
        resolve(null);
      }
    });
    return _scriptPromise;
  }

  function isValidEventId(id) {
    return typeof id === 'string' && /^[a-zA-Z0-9]{8,32}$/.test(id);
  }

  function looksLikePii(val) {
    if (val == null) return false;
    var s = String(val);
    if (/@/.test(s)) return true;
    if (/(?:\+?852[-\s]?)?(?:[569]\d{3}|[2-9]\d{3})[-\s]?\d{4}/.test(s)) return true;
    if (/\bM-?\d{4,}\b/i.test(s)) return true;
    return false;
  }

  function looksLikeUrl(val) {
    if (val == null) return false;
    var s = String(val);
    if (/^https?:\/\//i.test(s)) return true;
    if (/[?&]entry\.\d+=/.test(s)) return true;
    if (/docs\.google\.com\/forms/i.test(s)) return true;
    if (/BEGIN:VCALENDAR/i.test(s)) return true;
    return false;
  }

  function sanitizeProps(raw) {
    if (!raw || typeof raw !== 'object') return {};
    var out = {};
    var keys = Object.keys(raw);
    for (var i = 0; i < keys.length; i++) {
      var k = keys[i];
      if (FORBIDDEN_PROP_KEYS[k]) return null;
      if (!PROP_ALLOW[k]) return null; // reject unknown properties entirely
      var v = raw[k];
      if (v == null || v === '') continue;
      if (typeof v === 'object') return null;

      if (k === 'event_id') {
        if (!isValidEventId(v)) return null;
        out.event_id = v;
        continue;
      }
      if (k === 'category') {
        if (!CATEGORY_ALLOW[v]) return null;
        out.category = v;
        continue;
      }
      if (k === 'mode') {
        if (!MODE_ALLOW[v]) return null;
        out.mode = v;
        continue;
      }
      if (k === 'hours_quality') {
        if (!HOURS_QUALITY_ALLOW[v]) return null;
        out.hours_quality = v;
        continue;
      }
      if (k === 'surface') {
        if (!SURFACE_ALLOW[v]) return null;
        out.surface = v;
        continue;
      }
      if (k === 'filter') {
        if (!FILTER_ALLOW[v]) return null;
        out.filter = v;
        continue;
      }
      if (k === 'source') {
        if (!SOURCE_ALLOW[v]) return null;
        out.source = v;
        continue;
      }
      if (k === 'registration_mechanism') {
        if (!MECHANISM_ALLOW[v]) return null;
        out.registration_mechanism = v;
        continue;
      }
      if (k === 'rank') {
        var n = Number(v);
        if (!Number.isInteger(n) || n < 1 || n > 5) return null;
        out.rank = n;
        continue;
      }
      if (k === 'organiser') {
        var org = String(v).trim();
        if (!org || org.length > 80) return null;
        if (looksLikePii(org) || looksLikeUrl(org)) return null;
        out.organiser = org;
        continue;
      }
    }
    return out;
  }

  function track(name, props) {
    try {
      if (!EVENT_ALLOW[name]) return false;
      if (!canCollect()) return false;
      var clean = sanitizeProps(props || {});
      if (clean === null) return false;
      ensureVendorLoaded()
        .then(function (adapter) {
          try {
            if (!adapter || typeof adapter.track !== 'function') return;
            adapter.track(name, clean);
          } catch (e) {}
        })
        .catch(function () {});
      return true;
    } catch (e) {
      return false;
    }
  }

  function hoursQualityOf(event) {
    if (!event) return 'unknown';
    if (event.hrs != null && event.hrs !== '' && !Number.isNaN(Number(event.hrs))) {
      return event.hrs_est ? 'estimated' : 'organiser';
    }
    return 'unknown';
  }

  function sourceOf(event) {
    if (!event) return null;
    var g = event.group || '';
    if (SOURCE_ALLOW[g]) return g;
    var s = event.source || '';
    if (SOURCE_ALLOW[s]) return s;
    return null;
  }

  function propsFromEvent(event, extra) {
    var p = {};
    if (event && isValidEventId(event.id)) p.event_id = event.id;
    var src = sourceOf(event);
    if (src) p.source = src;
    if (event && event.org) p.organiser = event.org;
    if (event && event.cat && CATEGORY_ALLOW[event.cat]) p.category = event.cat;
    var mode =
      (extra && extra.mode) ||
      (event && event.mode) ||
      null;
    if (mode && MODE_ALLOW[mode]) p.mode = mode;
    p.hours_quality = hoursQualityOf(event);
    var mech = event && event.registration && event.registration.mechanism;
    if (mech && MECHANISM_ALLOW[mech]) p.registration_mechanism = mech;
    if (extra) {
      if (extra.surface) p.surface = extra.surface;
      if (extra.rank != null) p.rank = extra.rank;
      if (extra.category && !p.category) p.category = extra.category;
    }
    return p;
  }

  function pageView() {
    try {
      if (!canCollect()) return false;
      if (_pageViewSent) return false;
      _pageViewSent = true;
      return track('page_view', {});
    } catch (e) {
      return false;
    }
  }

  function _impKey(eventId, surface) {
    return String(eventId || '') + '|' + String(surface || 'catalogue');
  }

  function _alreadyImpressed(eventId, surface) {
    var k = _impKey(eventId, surface);
    if (!eventId) return true;
    if (_seenImp[k]) return true;
    try {
      var raw = _sessionGet(SESSION_IMP);
      if (raw) {
        var arr = JSON.parse(raw);
        if (Array.isArray(arr) && arr.indexOf(k) >= 0) {
          _seenImp[k] = true;
          return true;
        }
      }
    } catch (e) {}
    return false;
  }

  function _markImpressed(eventId, surface) {
    var k = _impKey(eventId, surface);
    if (!eventId) return;
    _seenImp[k] = true;
    try {
      var arr = [];
      var raw = _sessionGet(SESSION_IMP);
      if (raw) {
        try {
          arr = JSON.parse(raw) || [];
        } catch (e) {
          arr = [];
        }
      }
      if (!Array.isArray(arr)) arr = [];
      if (arr.indexOf(k) < 0) {
        arr.push(k);
        if (arr.length > 800) arr = arr.slice(-800);
        _sessionSet(SESSION_IMP, JSON.stringify(arr));
      }
    } catch (e) {}
  }

  function trackImpression(event, extra) {
    try {
      if (!event || !isValidEventId(event.id)) return false;
      var surface = (extra && extra.surface) || 'catalogue';
      if (_alreadyImpressed(event.id, surface)) return false;
      var name =
        surface === 'recommendation'
          ? 'recommendation_impression'
          : 'event_impression';
      // Budget guard: skip catalogue event_impression by default flag if set by caller
      if (name === 'event_impression' && extra && extra.skipCatalogue) return false;
      var props = propsFromEvent(event, extra);
      var ok = track(name, props);
      if (ok) _markImpressed(event.id, surface);
      return ok;
    } catch (e) {
      return false;
    }
  }

  function observeImpressions(rootEl, opts) {
    try {
      if (typeof IntersectionObserver === 'undefined') return;
      if (!rootEl) return;
      opts = opts || {};
      // Prefer recommendation impressions; catalogue optional via opts.includeCatalogue
      if (!_io) {
        _io = new IntersectionObserver(
          function (entries) {
            entries.forEach(function (entry) {
              try {
                if (!entry.isIntersecting) return;
                var el = entry.target;
                var id = el.getAttribute('data-event-id');
                var surface = el.getAttribute('data-surface') || 'catalogue';
                if (!isValidEventId(id) || _alreadyImpressed(id, surface)) {
                  try {
                    _io.unobserve(el);
                  } catch (e) {}
                  return;
                }
                if (surface === 'catalogue' && opts.includeCatalogue === false) {
                  try {
                    _io.unobserve(el);
                  } catch (e) {}
                  return;
                }
                var rankAttr = el.getAttribute('data-rank');
                var extra = { surface: surface };
                if (rankAttr) extra.rank = Number(rankAttr);
                var mode = el.getAttribute('data-mode');
                if (mode) extra.mode = mode;
                var cat = el.getAttribute('data-category');
                if (cat) extra.category = cat;
                var event = {
                  id: id,
                  group: el.getAttribute('data-source') || '',
                  org: el.getAttribute('data-organiser') || '',
                  cat: cat || undefined,
                  mode: mode || undefined,
                  hrs: el.getAttribute('data-hrs') || null,
                  hrs_est: el.getAttribute('data-hrs-est') === '1',
                  registration: {
                    mechanism: el.getAttribute('data-mech') || ''
                  }
                };
                trackImpression(event, extra);
                try {
                  _io.unobserve(el);
                } catch (e) {}
              } catch (e) {}
            });
          },
          { threshold: 0.4 }
        );
      }
      var nodes = rootEl.querySelectorAll
        ? rootEl.querySelectorAll('[data-cpd-track="impression"][data-event-id]')
        : [];
      for (var i = 0; i < nodes.length; i++) {
        try {
          _io.observe(nodes[i]);
        } catch (e) {}
      }
    } catch (e) {}
  }

  function trackFilterUsed(filterName) {
    return track('filter_used', { filter: filterName });
  }

  function trackSearchUsed() {
    try {
      if (_searchTimer) clearTimeout(_searchTimer);
      _searchTimer = setTimeout(function () {
        track('search_used', {});
      }, 400);
      return true;
    } catch (e) {
      return false;
    }
  }

  function trackEventOpen(event, extra) {
    return track('event_open', propsFromEvent(event, extra));
  }

  function trackRecommendationOpen(event, extra) {
    var x = Object.assign({}, extra || {}, { surface: 'recommendation' });
    return track('recommendation_open', propsFromEvent(event, x));
  }

  function trackPrepareRegistration(event, extra) {
    return track('prepare_registration', propsFromEvent(event, extra));
  }

  function trackRegistrationDestinationClick(event, extra) {
    return track('registration_destination_click', propsFromEvent(event, extra));
  }

  function trackCalendarDownload(event, extra) {
    return track('calendar_download', propsFromEvent(event, extra));
  }

  function syncSettingsToggle(checkbox) {
    try {
      if (!checkbox) return;
      // checked = analytics enabled (not opted out)
      checkbox.checked = !isOptedOut();
    } catch (e) {}
  }

  function shouldShowNotice() {
    if (!canCollect()) return false;
    return _storageGet(LS_NOTICE_OK) !== '1';
  }

  function renderNotice(opts) {
    try {
      if (typeof document === 'undefined') return null;
      var existing = document.getElementById('cpdAnalyticsNotice');
      if (!shouldShowNotice()) {
        if (existing) existing.hidden = true;
        return null;
      }
      var el = existing;
      if (!el) {
        el = document.createElement('div');
        el.id = 'cpdAnalyticsNotice';
        el.className = 'analytics-notice';
        el.setAttribute('role', 'status');
        el.setAttribute('aria-live', 'polite');
        var host = (opts && opts.mount) || document.body;
        if (host) host.appendChild(el);
      }
      el.hidden = false;
      el.innerHTML = '';
      var msg = document.createElement('div');
      msg.className = 'analytics-notice-msg';
      msg.textContent =
        'CPD Hunter uses privacy-minimised usage analytics to understand which CPD events and features are useful. Registration Profile and CPD records are not sent.';
      var actions = document.createElement('div');
      actions.className = 'analytics-notice-actions';
      var okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'btn';
      okBtn.textContent = 'OK';
      okBtn.onclick = function () {
        acknowledgeNotice();
        el.hidden = true;
        if (opts && typeof opts.onChange === 'function') opts.onChange('ok');
      };
      var disableBtn = document.createElement('button');
      disableBtn.type = 'button';
      disableBtn.className = 'btn sec';
      disableBtn.textContent = 'Disable analytics';
      disableBtn.onclick = function () {
        disableAnalytics();
        el.hidden = true;
        if (opts && typeof opts.onChange === 'function') opts.onChange('disabled');
        if (opts && typeof opts.syncToggle === 'function') opts.syncToggle();
      };
      actions.appendChild(okBtn);
      actions.appendChild(disableBtn);
      el.appendChild(msg);
      el.appendChild(actions);
      return el;
    } catch (e) {
      return null;
    }
  }

  function init(opts) {
    try {
      if (!canCollect()) {
        renderNotice(opts); // hides if not applicable
        return;
      }
      ensureVendorLoaded()
        .then(function () {
          pageView();
        })
        .catch(function () {});
      renderNotice(opts);
    } catch (e) {}
  }

  function _resetForTests() {
    _adapter = null;
    _scriptPromise = null;
    _io = null;
    _seenImp = Object.create(null);
    _pageViewSent = false;
    if (_searchTimer) {
      clearTimeout(_searchTimer);
      _searchTimer = null;
    }
  }

  var api = {
    PROD_HOST: PROD_HOST,
    SCRIPT_SRC: SCRIPT_SRC,
    WEBSITE_ID: WEBSITE_ID,
    EVENT_ALLOW: EVENT_ALLOW,
    PROP_ALLOW: PROP_ALLOW,
    FILTER_ALLOW: FILTER_ALLOW,
    SOURCE_ALLOW: SOURCE_ALLOW,
    track: track,
    pageView: pageView,
    enableAnalytics: enableAnalytics,
    disableAnalytics: disableAnalytics,
    acknowledgeNotice: acknowledgeNotice,
    isOptedOut: isOptedOut,
    canCollect: canCollect,
    isProdHost: isProdHost,
    isAutomation: isAutomation,
    setAdapter: setAdapter,
    ensureVendorLoaded: ensureVendorLoaded,
    sanitizeProps: sanitizeProps,
    propsFromEvent: propsFromEvent,
    hoursQualityOf: hoursQualityOf,
    trackImpression: trackImpression,
    observeImpressions: observeImpressions,
    trackFilterUsed: trackFilterUsed,
    trackSearchUsed: trackSearchUsed,
    trackEventOpen: trackEventOpen,
    trackRecommendationOpen: trackRecommendationOpen,
    trackPrepareRegistration: trackPrepareRegistration,
    trackRegistrationDestinationClick: trackRegistrationDestinationClick,
    trackCalendarDownload: trackCalendarDownload,
    syncSettingsToggle: syncSettingsToggle,
    shouldShowNotice: shouldShowNotice,
    renderNotice: renderNotice,
    init: init,
    _resetForTests: _resetForTests,
    _alreadyImpressed: _alreadyImpressed,
    _markImpressed: _markImpressed
  };

  root.CPDAnalytics = api;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(
  typeof globalThis !== 'undefined'
    ? globalThis
    : typeof window !== 'undefined'
      ? window
      : typeof global !== 'undefined'
        ? global
        : this
);
