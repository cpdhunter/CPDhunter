/* CPD Hunter - catalogue eligibility. Uses official registration.status only. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CPDCatalogue = Object.freeze(api);
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  function hasTimeSlot(event) {
    return /\d{1,2}:\d{2}/.test(String((event && event.time) || ""));
  }

  function parseRegistrationDeadlineMs(event) {
    const reg = event && event.registration;
    if (!reg || typeof reg !== "object" || !reg.deadline) return null;
    const raw = String(reg.deadline).trim();
    if (!raw) return null;
    const ms = Date.parse(raw);
    return Number.isFinite(ms) ? ms : null;
  }

  /** HARD GUARD: passed registration.deadline must exclude the event. */
  function isRegistrationDeadlinePassed(event, now) {
    const ms = parseRegistrationDeadlineMs(event);
    if (ms == null) return false;
    const t = now instanceof Date ? now.getTime() : typeof now === "number" ? now : Date.now();
    return t > ms;
  }

  function isRegistrationClosed(event, now) {
    const reg = event && event.registration;
    if (reg && typeof reg === "object" && reg.status === "CLOSED") return true;
    // Passed official deadline closes eligibility even if status was left OPEN/UNKNOWN.
    return isRegistrationDeadlinePassed(event, now);
  }

  function isCatalogueEligible(event, now) {
    if (!event || !hasTimeSlot(event)) return false;
    if (isRegistrationClosed(event, now)) return false;
    // Hard error path: deadline past ⇒ never eligible.
    if (isRegistrationDeadlinePassed(event, now)) return false;
    return true;
  }

  function isVisibleFuture(event, today, now) {
    return isCatalogueEligible(event, now) && !!event.date && event.date >= String(today || "");
  }

  function catalogueEvents(events, today, now) {
    const list = Array.isArray(events) ? events : [];
    if (today) return list.filter((e) => isVisibleFuture(e, today, now));
    return list.filter((e) => isCatalogueEligible(e, now));
  }

  function searchCatalogue(events, query, today, now) {
    const q = String(query || "").trim().toLowerCase();
    return catalogueEvents(events, today, now).filter((e) => {
      if (!q) return true;
      const hay = `${e.name || ""} ${e.org || ""} ${e.source || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function canStartPrepareRegistration(event, now) {
    return !isRegistrationClosed(event, now);
  }

  function isLocallyRegistered(state) {
    const st = state && typeof state === "object" ? state.state : state;
    return st === "registered_manual";
  }

  function remainsInMyEvents(localState) {
    const st = localState && typeof localState === "object" ? localState.state : localState;
    return st === "registered_manual" || st === "opened";
  }

  function registrationNowClosedLabel(event, localState) {
    if (!isRegistrationClosed(event)) return "";
    const st = localState && typeof localState === "object" ? localState.state : localState;
    if (st === "opened" || st === "registered_manual") return "Registration now closed";
    return "Registration closed.";
  }

  return {
    hasTimeSlot,
    parseRegistrationDeadlineMs,
    isRegistrationDeadlinePassed,
    isRegistrationClosed,
    isCatalogueEligible,
    isVisibleFuture,
    catalogueEvents,
    searchCatalogue,
    canStartPrepareRegistration,
    isLocallyRegistered,
    remainsInMyEvents,
    registrationNowClosedLabel
  };
});
