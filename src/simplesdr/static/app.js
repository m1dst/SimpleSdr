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

  var REASONS = {
    not_covered: "Not covered by any receiver band",
    unsupported_mode: "Data mode, no audio"
  };

  var sessionId = makeSessionId();
  var bookmarks = {};       // id -> bookmark json
  var current = null;       // selected bookmark
  var state = "stopped";    // stopped | connecting | playing | error
  var retryTimer = null;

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
      return;
    }
    groups.forEach(function (band) {
      var section = el("section", "band");
      var h = el("h2", null, band.name);
      if (band.current) h.appendChild(el("span", "tuned", "• tuned"));
      section.appendChild(h);
      band.bookmarks.forEach(function (bm) {
        bookmarks[bm.id] = bm;
        section.appendChild(renderRow(bm));
      });
      listEl.appendChild(section);
    });
    updateRows();
  }

  function renderRow(bm) {
    var row = el("button", "bm");
    row.type = "button";
    row.dataset.id = bm.id;
    var dot = el("span", "state-dot");
    var main = el("div", "bm-main");
    main.appendChild(el("div", "bm-name", bm.name));
    var sub = formatFreq(bm.frequency);
    if (!bm.playable) sub += " · " + (REASONS[bm.unplayable_reason] || "Not playable");
    main.appendChild(el("div", "bm-sub", sub));
    row.appendChild(dot);
    row.appendChild(main);
    row.appendChild(el("span", "badge", bm.mode_label || bm.modulation.toUpperCase()));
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
    var detail = formatFreq(current.frequency) + " · " + (current.mode_label || current.modulation);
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
          setState("error", "Tap the bookmark again to start audio.");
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
