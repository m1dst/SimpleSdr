/* SimpleSdr page. Every URL is relative so the app works under a reverse-proxy path prefix. */
(function () {
  "use strict";

  var audio = document.getElementById("audio");
  var listEl = document.getElementById("list");
  var bannerEl = document.getElementById("banner");
  var playerEl = document.getElementById("player");
  var nowName = document.getElementById("now-name");
  var nowDetail = document.getElementById("now-detail");
  var nowState = document.getElementById("now-state");
  var stopBtn = document.getElementById("stop");
  var volume = document.getElementById("volume");
  var volumeRow = document.getElementById("volume-row");
  var searchInput = document.getElementById("search");
  var topEl = document.querySelector(".top");
  var Search = window.SimpleSdrSearch;
  var tapOverlay = document.getElementById("tap-overlay");
  var tapPlayBtn = document.getElementById("tap-play");
  var tapName = document.getElementById("tap-name");
  var pinBtn = document.getElementById("pin");
  var pinSheet = document.getElementById("pin-sheet");
  var pinName = document.getElementById("pin-name");
  var pinSteps = document.getElementById("pin-steps");
  var pinLink = document.getElementById("pin-link");
  var manifestLink = document.getElementById("manifest-link");
  var appleTitle = document.querySelector('meta[name="apple-mobile-web-app-title"]');

  var REASONS = {
    not_covered: "Not covered by any receiver band",
    unsupported_mode: "Data mode, no audio"
  };

  var sessionId = makeSessionId();
  var bookmarks = {};       // id -> bookmark json
  var current = null;       // selected bookmark
  var state = "stopped";    // stopped | connecting | playing | error
  var retryTimer = null;
  var noMatchEl = null;
  var urlParams = new URLSearchParams(window.location.search);
  var pinnedId = urlParams.get("play");   // FR-023: station to start on open
  var pinPending = !!pinnedId;
  var tapTarget = null;

  function makeSessionId() {
    var bytes = new Uint8Array(12);
    (window.crypto || window.msCrypto).getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) {
      return ("0" + b.toString(16)).slice(-2);
    }).join("");
  }

  function formatFreq(hz) {
    if (hz >= 1e6) {
      var mhz = (hz / 1e6).toFixed(4).replace(/0+$/, "");
      if (mhz.slice(-1) === ".") mhz += "0";
      return mhz + " MHz";
    }
    return (hz / 1e3).toFixed(1).replace(/\.0$/, "") + " kHz";
  }

  // Row readout: "124.500" over "MHz", like a receiver display (at least 3 decimals).
  function freqParts(hz) {
    if (hz >= 1e6) {
      var mhz = (hz / 1e6).toFixed(4);
      if (mhz.slice(-1) === "0") mhz = mhz.slice(0, -1);
      return { num: mhz, unit: "MHz" };
    }
    return { num: (hz / 1e3).toFixed(1).replace(/\.0$/, ""), unit: "kHz" };
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // ---------------------------------------------------------------- list
  function showBanner(text, isError) {
    if (!text) { bannerEl.hidden = true; return; }
    bannerEl.textContent = text;
    bannerEl.className = "banner" + (isError ? " error" : "");
    bannerEl.hidden = false;
  }

  function scheduleRetry(ms) {
    clearTimeout(retryTimer);
    retryTimer = setTimeout(loadBookmarks, ms);
  }

  function loadBookmarks() {
    return fetch("api/bookmarks", { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(render)
      .catch(function () {
        showBanner("Cannot reach SimpleSdr. Retrying…", true);
        scheduleRetry(10000);
      });
  }

  function render(data) {
    var rx = data.receiver || {};
    if (!rx.reachable) {
      showBanner(rx.message || "Receiver offline. Retrying…", true);
      scheduleRetry(10000);
    } else {
      showBanner(rx.message, false);
    }

    bookmarks = {};
    listEl.textContent = "";
    var groups = (data.bands || []).slice();
    if (data.unassigned && data.unassigned.length) {
      groups.push({ name: "Other", bookmarks: data.unassigned });
    }
    if (!groups.length) {
      listEl.appendChild(el("p", "empty",
        "No bookmarks yet. Add bookmarks in OpenWebRX, then reload this page."));
      maybeAutostart(rx);
      return;
    }
    groups.forEach(function (band) {
      var section = el("section", "band");
      var h = el("h2", null, band.name);
      if (band.current) h.appendChild(el("span", "tuned", "Tuned"));
      section.appendChild(h);
      band.bookmarks.forEach(function (bm) {
        bookmarks[bm.id] = bm;
        var row = renderRow(bm);
        row.dataset.search = [
          bm.name, formatFreq(bm.frequency), freqParts(bm.frequency).num, bm.mode_label || "", bm.modulation, band.name
        ].join(" ");
        section.appendChild(row);
      });
      listEl.appendChild(section);
    });
    noMatchEl = el("div", "empty");
    noMatchEl.appendChild(el("span", null, "No bookmarks match your search."));
    var clear = el("button", null, "Clear search");
    clear.type = "button";
    clear.addEventListener("click", function () {
      searchInput.value = "";
      applySearch();
      searchInput.focus();
    });
    noMatchEl.appendChild(clear);
    noMatchEl.hidden = true;
    listEl.appendChild(noMatchEl);
    applySearch();
    updateRows();
    maybeAutostart(rx);
  }

  // ---------------------------------------------------------------- pinned station (FR-023)
  function maybeAutostart(rx) {
    if (!pinPending) return;
    if (!rx.reachable) return; // wait: render() runs again on the next retry
    pinPending = false;
    var bm = bookmarks[pinnedId];
    if (!bm) {
      showBanner("The pinned station no longer exists in OpenWebRX (renamed or deleted?). Pick one below.", true);
      return;
    }
    if (!bm.playable) {
      showBanner("The pinned station can't be played: " + (REASONS[bm.unplayable_reason] || "not playable") + ".", true);
      return;
    }
    var row = listEl.querySelector('.bm[data-id="' + bm.id + '"]');
    if (row && row.scrollIntoView) row.scrollIntoView({ block: "center" });
    play(bm);
  }

  function showTapToPlay(bm) {
    tapTarget = bm;
    tapName.textContent = bm.name;
    tapOverlay.hidden = false;
    tapPlayBtn.focus();
  }

  tapPlayBtn.addEventListener("click", function () {
    tapOverlay.hidden = true;
    if (tapTarget) play(tapTarget);  // a real tap: browsers allow sound now
  });

  // ---- pin to home screen
  var isStandalone = (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) ||
    window.navigator.standalone === true;
  if (isStandalone) pinBtn.hidden = true; // no "Add to Home Screen" inside an installed app
  var pinRestore = null;

  function pinInstructions() {
    var ua = navigator.userAgent || "";
    var ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
    if (ios) {
      return ["Tap the Share button (square with an arrow) in Safari's toolbar.",
              "Choose “Add to Home Screen”.", "Tap “Add”."];
    }
    if (/Android/.test(ua)) {
      return ["Open the browser menu (⋮ at the top right).",
              "Choose “Add to Home screen” or “Install app”.", "Confirm."];
    }
    return ["Use your browser's “Add to Home screen” / “Install” option, or bookmark the link below."];
  }

  function openPinSheet() {
    if (!current) return;
    var base = window.location.href.split(/[?#]/)[0];
    var link = base + "?play=" + encodeURIComponent(current.id);
    pinRestore = {
      url: window.location.href, manifest: manifestLink.getAttribute("href"),
      title: document.title, apple: appleTitle ? appleTitle.getAttribute("content") : null
    };
    // While the sheet is open, this page *is* the station: the browser's "Add to Home Screen"
    // picks up this URL, title and manifest.
    history.replaceState(null, "", "?play=" + encodeURIComponent(current.id));
    manifestLink.setAttribute("href", "manifest.webmanifest?play=" + encodeURIComponent(current.id));
    document.title = current.name + " · SimpleSdr";
    if (appleTitle) appleTitle.setAttribute("content", current.name);
    pinName.textContent = current.name;
    pinSteps.textContent = "";
    pinInstructions().forEach(function (step) { pinSteps.appendChild(el("li", null, step)); });
    pinLink.value = link;
    pinSheet.hidden = false;
  }

  function closePinSheet() {
    pinSheet.hidden = true;
    if (!pinRestore) return;
    history.replaceState(null, "", pinRestore.url);
    manifestLink.setAttribute("href", pinRestore.manifest);
    document.title = pinRestore.title;
    if (appleTitle && pinRestore.apple != null) appleTitle.setAttribute("content", pinRestore.apple);
    pinRestore = null;
  }

  pinBtn.addEventListener("click", openPinSheet);
  document.getElementById("pin-done").addEventListener("click", closePinSheet);
  pinLink.addEventListener("focus", function () { pinLink.select(); });

  // ---------------------------------------------------------------- search (FR-022)
  function applySearch() {
    var query = searchInput.value;
    var any = false;
    var sections = listEl.querySelectorAll(".band");
    Array.prototype.forEach.call(sections, function (section) {
      var visible = 0;
      Array.prototype.forEach.call(section.querySelectorAll(".bm"), function (row) {
        var hit = Search.matches(row.dataset.search, query);
        row.hidden = !hit;
        if (hit) visible++;
      });
      section.hidden = visible === 0;
      if (visible) any = true;
    });
    if (noMatchEl) noMatchEl.hidden = any || !sections.length;
  }

  // ?q=... pre-fills the search, so a filtered view can be bookmarked on the phone.
  try {
    searchInput.value = new URLSearchParams(window.location.search).get("q") || "";
  } catch (e) { /* very old browser */ }
  searchInput.addEventListener("input", applySearch);
  searchInput.addEventListener("keydown", function (e) {
    if (e.key === "Enter") searchInput.blur(); // close the phone keyboard
  });

  // Band headers stick just below the (taller) header with the search box.
  function syncHeaderHeight() {
    document.documentElement.style.setProperty("--header-h", topEl.offsetHeight + "px");
  }
  window.addEventListener("resize", syncHeaderHeight);
  syncHeaderHeight();

  function renderRow(bm) {
    var row = el("button", "bm");
    row.type = "button";
    row.dataset.id = bm.id;
    var parts = freqParts(bm.frequency);
    var freq = el("span", "bm-freq", parts.num);
    freq.appendChild(el("span", "bm-unit", parts.unit));
    var main = el("div", "bm-main");
    main.appendChild(el("div", "bm-name", bm.name));
    if (!bm.playable) {
      main.appendChild(el("div", "bm-sub", REASONS[bm.unplayable_reason] || "Not playable"));
    }
    row.appendChild(el("span", "state-dot"));
    row.appendChild(freq);
    row.appendChild(main);
    row.appendChild(el("span", "mode", bm.mode_label || bm.modulation.toUpperCase()));
    if (!bm.playable) {
      row.setAttribute("aria-disabled", "true");
    }
    row.addEventListener("click", function () {
      if (!bm.playable) return;
      if (current && current.id === bm.id && (state === "playing" || state === "connecting")) {
        stop();
      } else {
        play(bm);
      }
    });
    return row;
  }

  function updateRows() {
    var rows = listEl.querySelectorAll(".bm");
    Array.prototype.forEach.call(rows, function (row) {
      var selected = current && row.dataset.id === current.id && state !== "stopped";
      row.classList.toggle("selected", !!selected);
      row.querySelector(".state-dot").className = "state-dot" + (selected ? " state-" + state : "");
    });
  }

  // ---------------------------------------------------------------- player
  function setState(next, message) {
    state = next;
    updateRows();
    if (!current || next === "stopped") {
      playerEl.hidden = true;
      setMediaState("none");
      return;
    }
    playerEl.hidden = false;
    nowName.textContent = current.name;
    nowState.className = "state-dot state-" + next;
    var fp = freqParts(current.frequency);
    var detail = fp.num + " " + fp.unit + " · " + (current.mode_label || current.modulation);
    if (next === "connecting") detail = "Connecting… " + detail;
    if (next === "error") detail = message || "Playback failed. Tap the bookmark to retry.";
    nowDetail.textContent = detail;
    nowDetail.classList.toggle("error", next === "error");
    setMediaState(next === "playing" ? "playing" : "paused");
  }

  function play(bm) {
    current = bm;
    setState("connecting");
    // Fresh URL every time: live audio must never resume from a stale buffer.
    audio.src = "stream/" + encodeURIComponent(bm.id) + "?session=" + sessionId + "&t=" + Date.now();
    setMediaMetadata(bm);
    var p = audio.play();
    if (p && p.catch) {
      p.catch(function (err) {
        if (err && err.name === "NotAllowedError") {
          // Browser blocked sound without a tap (e.g. iOS opening a pinned station):
          // never leave a silent "playing" state; offer one big tap instead.
          stop();
          showTapToPlay(bm);
        }
        // other failures surface through the audio "error" event
      });
    }
  }

  function stop() {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    fetch("api/sessions/" + sessionId, { method: "DELETE" }).catch(function () {});
    setState("stopped");
  }

  function explainFailure() {
    if (!current) return;
    fetch("api/sessions/" + sessionId, { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (s) {
        setState("error", s.message || "Stream ended. Tap the bookmark to retry.");
        if (s.message && /offline|reach/i.test(s.message)) loadBookmarks();
      })
      .catch(function () { setState("error", "Cannot reach SimpleSdr."); });
  }

  audio.addEventListener("playing", function () { if (current) setState("playing"); });
  audio.addEventListener("waiting", function () { if (current && state === "playing") setState("connecting"); });
  audio.addEventListener("error", function () {
    if (!audio.getAttribute("src")) return; // we cleared it on purpose
    explainFailure();
  });
  audio.addEventListener("ended", explainFailure);
  audio.addEventListener("pause", function () {
    // Paused by the system (call, headphones unplugged, lock-screen) -> treat as stop.
    if (state === "playing" && audio.getAttribute("src")) stop();
  });

  stopBtn.addEventListener("click", stop);
  document.getElementById("refresh").addEventListener("click", loadBookmarks);

  // ---------------------------------------------------------------- volume
  (function setupVolume() {
    var saved = parseFloat(localStorage.getItem("simplesdr.volume"));
    if (!isNaN(saved)) volume.value = String(saved);
    audio.volume = parseFloat(volume.value);
    // iOS ignores audio.volume (hardware buttons only): hide the slider there.
    audio.volume = 0.5;
    var supported = Math.abs(audio.volume - 0.5) < 0.01;
    audio.volume = parseFloat(volume.value);
    if (!supported) volumeRow.hidden = true;
    volume.addEventListener("input", function () {
      audio.volume = parseFloat(volume.value);
      localStorage.setItem("simplesdr.volume", volume.value);
    });
  })();

  // ---------------------------------------------------------------- lock screen (Media Session)
  function setMediaMetadata(bm) {
    if (!("mediaSession" in navigator) || !window.MediaMetadata) return;
    navigator.mediaSession.metadata = new MediaMetadata({
      title: bm.name,
      artist: "SimpleSdr · " + formatFreq(bm.frequency),
      album: bm.mode_label || bm.modulation,
      artwork: [{ src: new URL("static/icon.svg", document.baseURI).href, sizes: "512x512", type: "image/svg+xml" }]
    });
  }

  function setMediaState(s) {
    if ("mediaSession" in navigator) {
      try { navigator.mediaSession.playbackState = s; } catch (e) { /* older browsers */ }
    }
  }

  if ("mediaSession" in navigator) {
    var handlers = {
      play: function () { if (current) play(current); },
      pause: stop,
      stop: stop
    };
    Object.keys(handlers).forEach(function (action) {
      try { navigator.mediaSession.setActionHandler(action, handlers[action]); } catch (e) { /* unsupported */ }
    });
  }

  // Coming back from background: resync UI with the server's view of the session.
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState !== "visible") return;
    loadBookmarks();
    if (current && state !== "stopped") {
      fetch("api/sessions/" + sessionId, { cache: "no-store" })
        .then(function (r) { return r.json(); })
        .then(function (s) {
          if (s.state === "error") setState("error", s.message);
          else if (s.state === "stopped" && audio.paused) setState("stopped");
        })
        .catch(function () {});
    }
  });

  loadBookmarks();
})();
