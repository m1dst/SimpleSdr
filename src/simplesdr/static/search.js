/* Bookmark search helpers (FR-022). Pure functions: used by app.js and testable in Node. */
(function (root) {
  "use strict";

  // Lower-case and strip accents so "Köln" matches "koln".
  function normalize(text) {
    var s = String(text == null ? "" : text).toLowerCase();
    if (s.normalize) s = s.normalize("NFD").replace(/[̀-ͯ]/g, "");
    return s;
  }

  function tokens(query) {
    var q = normalize(query).trim();
    return q ? q.split(/\s+/) : [];
  }

  // True when every word of the query occurs somewhere in the haystack.
  function matches(haystack, query) {
    var words = tokens(query);
    if (!words.length) return true;
    var h = normalize(haystack);
    for (var i = 0; i < words.length; i++) {
      if (h.indexOf(words[i]) === -1) return false;
    }
    return true;
  }

  var api = { normalize: normalize, tokens: tokens, matches: matches };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.SimpleSdrSearch = api;
})(this);
