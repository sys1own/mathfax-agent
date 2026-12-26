"use strict";
/* The one display-formatting layer of the web UI. Its output is screen text only: it is never written into an
   input, never sent to the API and never applied to a sealed file.

     formatMetric   signed quantities (delta P, q values): 4 decimals, scientific below 1e-3 and from 1e5.
     formatProb     beliefs in [0, 1]: 2 decimals.
     formatExact    exact values (integers, rationals, decimals) shown as given, with "-0" removed.
     formatCount    whole numbers with thousands separators.
     formatUsd      spend: 4 decimals; caps: 2 decimals (4 when 2 would change the value).
     formatPercent  1 decimal.   formatClock: 02:15.   formatFactor: compression "1341x". */
(function (root) {
  const DASH = "\u2014";
  const SCI_BELOW = 1e-3;
  const SCI_FROM = 1e5;
  const NOISE = 1e-12;
  const NUMERIC = /^[-+]?(\d+(\.\d*)?|\.\d+)(e[-+]?\d+)?$/i;

  function toNumber(v) {
    if (typeof v === "number") return v;
    if (typeof v === "string" && NUMERIC.test(v.trim())) return Number(v);
    return NaN;
  }
  const unsignZero = (s) => (Number(s) === 0 ? s.replace(/^-/, "") : s);

  function formatMetric(value) {
    let x = toNumber(value);
    if (!Number.isFinite(x)) return DASH;
    if (Math.abs(x) < NOISE) x = 0;
    const a = Math.abs(x);
    if (x !== 0 && (a < SCI_BELOW || a >= SCI_FROM)) return x.toExponential(2);
    return unsignZero(x.toFixed(4));
  }
  function formatProb(value) {
    const x = toNumber(value);
    return Number.isFinite(x) ? unsignZero(x.toFixed(2)) : DASH;
  }
  // Exact arithmetic results arrive as strings such as "-7/3" or "1024": they are never turned into floats.
  function formatExact(value) {
    if (value === null || value === undefined || value === "") return DASH;
    const s = typeof value === "number" ? String(Object.is(value, -0) ? 0 : value) : String(value);
    return s === "-0" ? "0" : s;
  }
  function formatCount(value) {
    const x = toNumber(value);
    return Number.isFinite(x) ? String(Math.round(x)).replace(/\B(?=(\d{3})+(?!\d))/g, ",") : DASH;
  }
  function formatUsd(value, opts = {}) {
    let x = toNumber(value);
    if (!Number.isFinite(x)) return DASH;
    if (Math.abs(x) < NOISE) x = 0;
    const a = Math.abs(x);
    const sign = x < 0 ? "-" : "";
    if (a !== 0 && a < 0.00005) return `${sign}<$0.0001`;
    const cents = opts.kind === "cap" && Math.abs(a - Math.round(a * 100) / 100) < 1e-9;
    return `${sign}$${a.toFixed(cents ? 2 : 4)}`;
  }
  function formatPercent(value) {
    const x = toNumber(value);
    return Number.isFinite(x) ? `${unsignZero((x * 100).toFixed(1))}%` : DASH;
  }
  function formatClock(seconds) {
    const x = toNumber(seconds);
    if (!Number.isFinite(x)) return DASH;
    const t = Math.max(0, Math.floor(x));
    const two = (n) => String(n).padStart(2, "0");
    const h = Math.floor(t / 3600);
    return `${h ? `${h}:` : ""}${two(Math.floor((t % 3600) / 60))}:${two(t % 60)}`;
  }
  function formatFactor(value) {
    const x = toNumber(value);
    if (!Number.isFinite(x)) return DASH;
    return `${x >= 100 ? formatCount(x) : unsignZero(x.toFixed(2))}\u00D7`;
  }

  const api = { formatMetric, formatProb, formatExact, formatCount, formatUsd, formatPercent, formatClock, formatFactor };
  root.MathfaxFormat = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
