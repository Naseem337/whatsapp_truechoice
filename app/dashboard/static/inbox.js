/* True Choice — Unified WhatsApp Business Coexistence Inbox Client */
(function () {
  "use strict";

  var bootEl = document.getElementById("wa-boot-data");
  if (!bootEl) return;

  var BOOT = JSON.parse(bootEl.textContent || "{}");
  var BASE = BOOT.base;
  var CSRF = BOOT.csrf_token;

  var EMOJIS = [
    "🙏", "👍", "😊", "🚗", "✅", "📍",
    "📞", "🙌", "🤝", "✨", "📄", "🔑",
    "💯", "⏳", "👋", "❤️", "🎉", "ℹ️"
  ];

  var state = {
    filter: (BOOT.initial && BOOT.initial.filter) || "all",
    search: (BOOT.initial && BOOT.initial.search) || "",
    conversations: (BOOT.initial && BOOT.initial.conversations) || [],
    counts: (BOOT.initial && BOOT.initial.counts) || {},
    total: (BOOT.initial && BOOT.initial.total) || 0,
    selectedKey: BOOT.selected_key || "",
    activeHeader: null,
    messages: [],
    hasMoreOlder: false,
    oldestSeq: null,
    newestSeq: null,
    loadingOlder: false,
    sending: false,
    pendingFile: null,
    activeProfileTab: "profile",
    profileData: null,
    activityData: null,
    templatesCache: null,
    seq: BOOT.seq || 0,
    es: null,
    pollTimer: null,
    recorder: null,
    recChunks: [],
    recTimer: null,
    recStartedAt: 0
  };

  var root = document.getElementById("wa-inbox");
  var $ = function (id) { return document.getElementById(id); };

  // Default profile drawer closed on tablet/mobile so chat stays primary
  if (window.innerWidth < 1200) {
    root.setAttribute("data-profile-open", "false");
  }

  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatRichText(raw) {
    var safe = esc(raw);
    // Linkify http/https URLs safely
    safe = safe.replace(/(https?:\/\/[^\s<]+)/g, function (url) {
      return '<a href="' + url + '" target="_blank" rel="noopener noreferrer">' + url + "</a>";
    });
    // WhatsApp *bold* formatting
    safe = safe.replace(/\*([^*\n]+)\*/g, "<b>$1</b>");
    return safe;
  }

  function newClientId() {
    return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 9);
  }

  async function api(path, opts) {
    opts = opts || {};
    var headers = Object.assign({ "Accept": "application/json" }, opts.headers || {});
    if (opts.method && opts.method !== "GET") {
      headers["X-CSRF-Token"] = CSRF;
    }
    if (opts.json !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.json);
    }
    var resp = await fetch(BASE + path, Object.assign({}, opts, { headers: headers, credentials: "same-origin" }));
    var data = null;
    var ct = resp.headers.get("content-type") || "";
    if (ct.indexOf("application/json") !== -1) {
      data = await resp.json();
    }
    if (!resp.ok) {
      var err = new Error((data && (data.error || data.detail)) || ("Request failed (" + resp.status + ")"));
      err.status = resp.status;
      err.code = data && data.code;
      throw err;
    }
    return data;
  }

  /* ==================== PANEL 1: CONVERSATION LIST ==================== */

  function renderCounts() {
    $("wa-total-count").textContent = state.total;
    var keys = ["all", "unread", "read", "ai_active", "ai_paused", "handoff"];
    keys.forEach(function (k) {
      var el = document.querySelector('[data-fcount="' + k + '"]');
      if (el) el.textContent = state.counts[k] || 0;
    });
    var navBadge = document.querySelector("[data-nav-unread]");
    var unreadConvs = state.counts.unread || 0;
    if (navBadge) {
      navBadge.textContent = unreadConvs;
      navBadge.hidden = unreadConvs === 0;
    }
  }

  function statusTickHtml(status) {
    if (!status) return "";
    if (status === "sending") return '<span class="wa-tick" title="Sending">⏳</span>';
    if (status === "sent") return '<span class="wa-tick" title="Sent">✓</span>';
    if (status === "delivered") return '<span class="wa-tick" title="Delivered">✓✓</span>';
    if (status === "read") return '<span class="wa-tick read" title="Read">✓✓</span>';
    if (status === "failed") return '<span class="wa-tick" style="color:#d92d20" title="Failed">!</span>';
    return "";
  }

  function renderConversationList() {
    renderCounts();
    var listEl = $("wa-conv-list");
    if (!state.conversations.length) {
      var emptyMsg = state.search
        ? "No conversations match “" + esc(state.search) + "”."
        : "No conversations in this view yet.";
      listEl.innerHTML = '<div class="wa-list-empty">' + emptyMsg + "</div>";
      return;
    }

    var html = state.conversations.map(function (c) {
      var isSelected = c.key === state.selectedKey;
      var cls = "wa-conv-item" + (isSelected ? " active" : "") + (c.unread_count > 0 ? " unread" : "");
      var badges = [];
      if (c.handoff) {
        badges.push('<span class="wa-mini-tag handoff">Human Handoff</span>');
      } else if (c.bot_paused) {
        badges.push('<span class="wa-mini-tag paused">AI Paused</span>');
      }
      if (c.last_origin === "whatsapp_business_app") {
        badges.push('<span class="wa-mini-tag app">Business App</span>');
      }
      if (c.temp === "hot" || c.temp === "warm") {
        badges.push('<span class="wa-mini-tag ' + esc(c.temp) + '">' + esc(c.temp.charAt(0).toUpperCase() + c.temp.slice(1)) + "</span>");
      }

      var tick = (c.last_origin && c.last_origin !== "customer" && c.last_status)
        ? statusTickHtml(c.last_status) + " "
        : "";

      return (
        '<button type="button" class="' + cls + '" role="option" aria-selected="' + isSelected + '" data-key="' + esc(c.key) + '">' +
          '<span class="wa-conv-avatar-wrap">' +
            '<span class="avatar lg" style="--h:' + Number(c.hue || 180) + '">' + esc(c.initials) + "</span>" +
            (c.window_open ? '<span class="wa-window-dot" title="24h service window open"></span>' : "") +
          "</span>" +
          '<span class="wa-conv-body">' +
            '<span class="wa-conv-row1">' +
              '<span class="wa-conv-name">' + esc(c.name) + "</span>" +
              '<span class="wa-conv-time num">' + esc(c.last_at_label) + "</span>" +
            "</span>" +
            (c.name !== c.phone_display ? '<span class="wa-conv-phone num">' + esc(c.phone_display) + "</span>" : "") +
            '<span class="wa-conv-row2">' +
              '<span class="wa-conv-preview">' + tick + esc(c.preview || "No messages yet") + "</span>" +
              (c.unread_count > 0 ? '<span class="wa-unread-badge num">' + Number(c.unread_count) + "</span>" : "") +
            "</span>" +
            (badges.length ? '<span class="wa-conv-badges">' + badges.join("") + "</span>" : "") +
          "</span>" +
        "</button>"
      );
    }).join("");

    listEl.innerHTML = html;
  }

  async function refreshConversationList() {
    try {
      var q = "?filter=" + encodeURIComponent(state.filter) + "&q=" + encodeURIComponent(state.search);
      var data = await api("/api/conversations" + q);
      state.conversations = data.conversations || [];
      state.counts = data.counts || {};
      state.total = data.total || 0;
      renderConversationList();
    } catch (_) {
      // Keep existing list on transient error
    }
  }

  /* ==================== PANEL 2: CHAT HEADER & MESSAGES ==================== */

  function renderChatHeader(h) {
    state.activeHeader = h;
    if (!h) {
      $("wa-chat-empty").hidden = false;
      $("wa-chat-active").hidden = true;
      return;
    }
    $("wa-chat-empty").hidden = true;
    $("wa-chat-active").hidden = false;

    var av = $("wa-head-avatar");
    av.style.setProperty("--h", String(h.hue || 180));
    av.textContent = h.initials || "WA";
    $("wa-head-name").textContent = h.name;
    $("wa-head-phone").textContent = h.phone_display + (h.number_label ? " · via " + h.number_label : "");

    var roomEl = $("wa-head-room");
    if (h.showroom) {
      roomEl.textContent = h.showroom;
      roomEl.hidden = false;
    } else {
      roomEl.hidden = true;
    }

    var pill = $("wa-head-ai-pill");
    var label = $("wa-head-ai-label");
    pill.setAttribute("data-state", h.ai_state);
    if (h.ai_state === "handoff") {
      label.textContent = "Human Handoff";
    } else if (h.bot_paused) {
      label.textContent = "AI Paused";
    } else {
      label.textContent = "AI Active";
    }
    $("wa-ai-toggle-label").textContent = h.bot_paused ? "Resume AI" : "Pause AI";

    // Context banner
    var banner = $("wa-state-banner");
    if (h.bot_paused) {
      banner.hidden = false;
      banner.setAttribute("data-kind", h.ai_state === "handoff" ? "handoff" : "paused");
      $("wa-banner-title").textContent = h.ai_state === "handoff" ? "Human Handoff:" : "AI Paused:";
      var details = [];
      if (h.paused_reason && h.paused_reason !== "dashboard") details.push("Reason: " + h.paused_reason);
      if (h.handoff_summary) details.push("Summary: " + h.handoff_summary);
      if (h.staff_notification_status) details.push("(" + h.staff_notification_status + ")");
      if (!details.length) details.push("Automatic AI replies are paused for this customer.");
      $("wa-banner-detail").textContent = details.join(" · ");
    } else {
      banner.hidden = true;
    }

    // 24-hour window enforcement in composer
    var winOpen = h.window && h.window.open;
    if (state.recorder) {
      $("wa-window-closed").hidden = true;
      $("wa-composer").hidden = true;
    } else if (winOpen) {
      $("wa-window-closed").hidden = true;
      $("wa-composer").hidden = false;
    } else {
      $("wa-composer").hidden = true;
      $("wa-window-closed").hidden = false;
      $("wa-window-closed-reason").textContent = (h.window && h.window.reason) ||
        "More than 24 hours have passed since the customer's last message. Use an approved WhatsApp template.";
    }
    updateSendButtonState();
  }

  function renderMediaBlock(m) {
    var media = m.media;
    if (!media) return "";
    if (media.type === "image" && media.url) {
      return (
        '<img class="wa-media-img" src="' + esc(media.url) + '" alt="' + esc(media.caption || "Image") + '" ' +
        'loading="lazy" data-lightbox-url="' + esc(media.url) + '" data-lightbox-caption="' + esc(media.caption || "") + '">'
      );
    }
    if (media.type === "audio") {
      if (media.url) {
        return (
          '<div class="wa-media-audio">' +
            '<audio controls preload="metadata" src="' + esc(media.url) + '"></audio>' +
          "</div>"
        );
      }
      return "";
    }
    if (media.url) {
      var fname = media.filename || "Document";
      var dlUrl = media.url + (media.url.indexOf("?") === -1 ? "?download=1" : "&download=1");
      return (
        '<a class="wa-media-doc" href="' + esc(dlUrl) + '" target="_blank" rel="noopener">' +
          "<span>📄</span>" +
          '<span class="wa-media-doc-meta">' +
            "<b>" + esc(fname) + "</b>" +
            (media.file_size_label ? "<small>" + esc(media.file_size_label) + "</small>" : "") +
          "</span>" +
          "<span>⬇</span>" +
        "</a>"
      );
    }
    return "";
  }

  function renderSingleMessageHtml(m) {
    if (m.origin === "system" && m.text.indexOf("restarted") !== -1) {
      return '<div class="wa-sys-pill" data-msg-id="' + esc(m.id) + '">' + esc(m.text) + "</div>";
    }
    var cls = "wa-msg " + (m.direction === "in" ? "in" : "out") +
      (m.status === "failed" ? " failed" : "") +
      (m.revoked ? " revoked" : "");

    var showBody = m.text || "";
    if (m.media && m.media.type === "document" && showBody === m.media.filename) {
      showBody = "";
    }
    if (m.media && (showBody === "[Image]" || showBody === "[Audio]" || showBody === "[Voice note]" || showBody === "[Document]")) {
      showBody = "";
    }
    if (m.media && m.media.car_id && showBody.indexOf("[photo]") === 0) {
      showBody = showBody.replace(/^\[photo\]\s*/, "");
    }

    var failBar = "";
    if (m.status === "failed") {
      failBar =
        '<div class="wa-msg-fail-bar">' +
          "<span>Failed" + (m.error ? ": " + esc(m.error) : "") + "</span>" +
          (m.can_retry ? '<button type="button" class="wa-retry-btn" data-retry-id="' + esc(m.id) + '">Retry</button>' : "") +
        "</div>";
    }

    return (
      '<article class="' + cls + '" data-msg-id="' + esc(m.id) + '" data-origin="' + esc(m.origin) + '">' +
        '<div class="wa-msg-source">' + esc(m.origin_label) + "</div>" +
        renderMediaBlock(m) +
        (showBody ? '<div class="wa-msg-text">' + formatRichText(showBody) + "</div>" : "") +
        '<div class="wa-msg-foot">' +
          (m.edited ? "<span>edited · </span>" : "") +
          '<time class="num" title="' + esc(m.full_ist) + '">' + esc(m.time_ist) + "</time>" +
          (m.direction === "out" ? statusTickHtml(m.status) : "") +
        "</div>" +
        failBar +
      "</article>"
    );
  }

  function renderMessagesList() {
    var listEl = $("wa-messages-list");
    $("wa-load-older").hidden = !state.hasMoreOlder;

    if (!state.messages.length) {
      listEl.innerHTML = '<div class="wa-sys-pill">No messages in this conversation yet.</div>';
      return;
    }

    var chunks = [];
    var lastDate = "";
    state.messages.forEach(function (m) {
      if (m.date_key !== lastDate) {
        lastDate = m.date_key;
        chunks.push('<div class="wa-day-sep"><span>' + esc(m.date_label) + "</span></div>");
      }
      chunks.push(renderSingleMessageHtml(m));
    });
    listEl.innerHTML = chunks.join("");
  }

  function isNearBottom() {
    var vp = $("wa-messages-viewport");
    return vp.scrollHeight - vp.scrollTop - vp.clientHeight < 110;
  }

  function scrollToBottom() {
    var vp = $("wa-messages-viewport");
    vp.scrollTop = vp.scrollHeight;
    $("wa-jump-bottom").hidden = true;
  }

  function mergeMessages(incoming, prepend) {
    var byId = {};
    state.messages.forEach(function (m) { byId[m.id] = m; });
    incoming.forEach(function (m) { byId[m.id] = m; });
    var all = Object.keys(byId).map(function (k) { return byId[k]; });
    all.sort(function (a, b) {
      if (a.ts < b.ts) return -1;
      if (a.ts > b.ts) return 1;
      return (a.seq || 0) - (b.seq || 0);
    });
    state.messages = all;
    if (all.length) {
      state.oldestSeq = all[0].seq;
      state.newestSeq = all[all.length - 1].seq;
    }
  }

  async function selectConversation(key, pushHistory) {
    if (!key) return;
    state.selectedKey = key;
    hideError();
    root.setAttribute("data-mobile-view", "chat");
    if (pushHistory !== false && window.history && window.history.pushState) {
      var targetUrl = BASE + "/inbox/" + encodeURIComponent(key);
      if (window.location.pathname !== targetUrl) {
        window.history.pushState({ key: key }, "", targetUrl);
      }
    }
    renderConversationList();

    try {
      var data = await api("/api/conversations/" + encodeURIComponent(key) + "/messages?limit=50");
      state.messages = data.messages || [];
      state.hasMoreOlder = Boolean(data.has_more);
      state.oldestSeq = data.oldest_seq;
      state.newestSeq = data.newest_seq;
      renderChatHeader(data.conversation);
      renderMessagesList();
      scrollToBottom();

      // Mark read asynchronously
      api("/api/conversations/" + encodeURIComponent(key) + "/read", { method: "POST" })
        .then(function () { refreshConversationList(); })
        .catch(function () {});

      // Load profile & activity for right panel
      loadProfile(key);
      if (state.activeProfileTab === "activity") {
        loadActivity(key);
      } else {
        state.activityData = null;
      }
    } catch (err) {
      showError(err.message || "Could not load conversation.");
    }
  }

  async function loadOlderMessages() {
    if (state.loadingOlder || !state.hasMoreOlder || !state.selectedKey || !state.oldestSeq) return;
    state.loadingOlder = true;
    var btn = $("wa-load-older-btn");
    btn.disabled = true;
    btn.textContent = "Loading…";

    var vp = $("wa-messages-viewport");
    var prevHeight = vp.scrollHeight;
    var prevTop = vp.scrollTop;

    try {
      var url = "/api/conversations/" + encodeURIComponent(state.selectedKey) +
        "/messages?limit=40&before_seq=" + encodeURIComponent(state.oldestSeq);
      var data = await api(url);
      state.hasMoreOlder = Boolean(data.has_more);
      mergeMessages(data.messages || [], true);
      renderMessagesList();
      // Preserve exact scroll position after prepending historical messages
      vp.scrollTop = vp.scrollHeight - prevHeight + prevTop;
    } catch (err) {
      showError(err.message || "Could not load older messages.");
    } finally {
      state.loadingOlder = false;
      btn.disabled = false;
      btn.textContent = "Load older messages";
    }
  }

  async function syncActiveDelta() {
    if (!state.selectedKey) return;
    var wasNearBottom = isNearBottom();
    try {
      var qs = state.newestSeq ? ("?limit=50&after_seq=" + encodeURIComponent(state.newestSeq)) : "?limit=50";
      var data = await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/messages" + qs);
      renderChatHeader(data.conversation);
      var incoming = data.messages || [];
      if (incoming.length) {
        mergeMessages(incoming, false);
        renderMessagesList();
        if (wasNearBottom) {
          scrollToBottom();
        } else {
          $("wa-jump-bottom").hidden = false;
        }
        api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/read", { method: "POST" }).catch(function () {});
      }
    } catch (_) {}
  }

  async function refreshSingleChatStatuses() {
    if (!state.selectedKey) return;
    try {
      var data = await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/messages?limit=50");
      renderChatHeader(data.conversation);
      mergeMessages(data.messages || [], false);
      renderMessagesList();
    } catch (_) {}
  }

  /* ==================== COMPOSER, ATTACHMENTS & VOICE ==================== */

  function showError(msg) {
    $("wa-composer-error-text").textContent = msg;
    $("wa-composer-error").hidden = false;
  }

  function hideError() {
    $("wa-composer-error").hidden = true;
  }

  function autoResizeInput() {
    var ta = $("wa-input");
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 132) + "px";
  }

  function updateSendButtonState() {
    var hasText = $("wa-input").value.trim().length > 0;
    var hasFile = Boolean(state.pendingFile);
    $("wa-send-btn").disabled = state.sending || (!hasText && !hasFile) || !state.selectedKey;

    var micBtn = $("wa-mic-btn");
    if (BOOT.voice_recording_supported && window.MediaRecorder && navigator.mediaDevices) {
      micBtn.hidden = hasText || hasFile;
    } else {
      micBtn.hidden = true;
    }
  }

  function setPendingFile(file) {
    state.pendingFile = file;
    var bar = $("wa-attach-preview");
    if (!file) {
      bar.hidden = true;
      $("wa-file-input").value = "";
      updateSendButtonState();
      return;
    }
    $("wa-attach-name").textContent = file.name;
    var kb = file.size < 1048576 ? (file.size / 1024).toFixed(1) + " KB" : (file.size / 1048576).toFixed(1) + " MB";
    $("wa-attach-size").textContent = kb;
    var thumb = $("wa-attach-thumb");
    if (file.type && file.type.indexOf("image/") === 0) {
      var reader = new FileReader();
      reader.onload = function (e) {
        thumb.innerHTML = '<img src="' + esc(e.target.result) + '" alt="">';
      };
      reader.readAsDataURL(file);
    } else {
      thumb.textContent = "📎";
    }
    bar.hidden = false;
    updateSendButtonState();
  }

  async function submitComposer(e) {
    if (e) e.preventDefault();
    if (state.sending || !state.selectedKey) return;
    var ta = $("wa-input");
    var text = ta.value.trim();
    var file = state.pendingFile;
    if (!text && !file) return;

    state.sending = true;
    hideError();
    updateSendButtonState();

    try {
      var res;
      if (file) {
        var fd = new FormData();
        fd.append("file", file);
        fd.append("caption", text);
        fd.append("voice", "0");
        res = await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/attachments", {
          method: "POST",
          body: fd
        });
        setPendingFile(null);
      } else {
        res = await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/messages", {
          method: "POST",
          json: { text: text, client_msg_id: newClientId() }
        });
      }
      // Clear input ONLY after successful submission
      ta.value = "";
      autoResizeInput();
      if (res && res.message) {
        mergeMessages([res.message], false);
        renderMessagesList();
        scrollToBottom();
      }
      refreshConversationList();
    } catch (err) {
      showError(err.message || "Failed to send message.");
      if (err.code === "window_closed") {
        syncActiveDelta();
      } else {
        // Refresh messages so any failed message bubble with Retry appears
        refreshSingleChatStatuses();
      }
    } finally {
      state.sending = false;
      updateSendButtonState();
      ta.focus();
    }
  }

  async function retryFailedMessage(msgId) {
    if (!state.selectedKey || !msgId) return;
    hideError();
    try {
      var res = await api(
        "/api/conversations/" + encodeURIComponent(state.selectedKey) + "/retry/" + encodeURIComponent(msgId),
        { method: "POST" }
      );
      if (res && res.message) {
        mergeMessages([res.message], false);
        renderMessagesList();
      }
      refreshConversationList();
    } catch (err) {
      showError(err.message || "Retry failed.");
    }
  }

  /* ==================== VOICE RECORDING ==================== */

  async function startVoiceRecording() {
    if (!navigator.mediaDevices || !window.MediaRecorder || state.recorder) return;
    hideError();
    try {
      var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      var mime = MediaRecorder.isTypeSupported("audio/ogg;codecs=opus")
        ? "audio/ogg;codecs=opus"
        : (MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "");
      var rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      state.recorder = rec;
      state.recChunks = [];
      state.recStartedAt = Date.now();

      rec.ondataavailable = function (ev) {
        if (ev.data && ev.data.size > 0) state.recChunks.push(ev.data);
      };

      rec.start();
      $("wa-composer").hidden = true;
      $("wa-voice-rec-bar").hidden = false;
      $("wa-rec-timer").textContent = "0:00";
      state.recTimer = setInterval(function () {
        var sec = Math.floor((Date.now() - state.recStartedAt) / 1000);
        var m = Math.floor(sec / 60);
        var s = sec % 60;
        $("wa-rec-timer").textContent = m + ":" + (s < 10 ? "0" + s : s);
        if (sec >= 60) finishVoiceRecording(true);
      }, 500);
    } catch (_) {
      showError("Microphone permission was denied or unavailable.");
    }
  }

  function finishVoiceRecording(shouldSend) {
    var rec = state.recorder;
    if (!rec) return;
    if (state.recTimer) {
      clearInterval(state.recTimer);
      state.recTimer = null;
    }
    rec.onstop = async function () {
      rec.stream.getTracks().forEach(function (t) { t.stop(); });
      var chunks = state.recChunks;
      var mime = rec.mimeType || "audio/webm";
      state.recorder = null;
      state.recChunks = [];
      $("wa-voice-rec-bar").hidden = true;
      renderChatHeader(state.activeHeader);

      if (!shouldSend || !chunks.length || !state.selectedKey) return;
      state.sending = true;
      try {
        var blob = new Blob(chunks, { type: mime });
        var fd = new FormData();
        fd.append("file", blob, "voice.webm");
        fd.append("caption", "");
        fd.append("voice", "1");
        var res = await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/attachments", {
          method: "POST",
          body: fd
        });
        if (res && res.message) {
          mergeMessages([res.message], false);
          renderMessagesList();
          scrollToBottom();
        }
        refreshConversationList();
      } catch (err) {
        showError(err.message || "Could not send voice note.");
      } finally {
        state.sending = false;
        updateSendButtonState();
      }
    };
    rec.stop();
  }

  /* ==================== APPROVED WHATSAPP TEMPLATES ==================== */

  async function openTemplateModal() {
    if (!state.selectedKey) return;
    var modal = $("wa-tpl-modal");
    var body = $("wa-tpl-modal-body");
    modal.hidden = false;
    body.innerHTML = '<p class="muted-d">Loading approved templates from WhatsApp Business Account…</p>';

    try {
      var data = await api("/api/templates");
      state.templatesCache = data.templates || [];
      if (!data.available) {
        body.innerHTML = '<div class="alert">' + esc(data.reason) + "</div>";
        return;
      }
      if (!state.templatesCache.length) {
        body.innerHTML = '<p class="muted-d">No approved WhatsApp templates were found for this WhatsApp Business Account.</p>';
        return;
      }
      renderTemplateForm(0);
    } catch (err) {
      body.innerHTML = '<div class="alert">' + esc(err.message) + "</div>";
    }
  }

  function renderTemplateForm(idx) {
    var tpls = state.templatesCache || [];
    var t = tpls[idx] || tpls[0];
    if (!t) return;
    var body = $("wa-tpl-modal-body");

    var opts = tpls.map(function (item, i) {
      return '<option value="' + i + '"' + (i === idx ? " selected" : "") + ">" +
        esc(item.name + " (" + item.language + " · " + item.category + ")") + "</option>";
    }).join("");

    var paramInputs = "";
    for (var p = 1; p <= (t.param_count || 0); p++) {
      paramInputs +=
        '<label class="field">' +
          '<span class="lbl">Parameter {{' + p + '}}</span>' +
          '<input type="text" data-tpl-param="' + p + '" required placeholder="Value for {{' + p + '}}">' +
        "</label>";
    }

    var headerInput = "";
    if (t.header_type === "IMAGE") {
      headerInput =
        '<label class="field">' +
          '<span class="lbl">Stock Car ID for Image Header (e.g. TC-1002)</span>' +
          '<input type="text" id="wa-tpl-car-id" required placeholder="TC-1002">' +
        "</label>";
    }

    body.innerHTML =
      '<form id="wa-tpl-send-form" class="form">' +
        '<label class="field"><span class="lbl">Approved Template</span>' +
          '<select id="wa-tpl-select">' + opts + "</select>" +
        "</label>" +
        headerInput +
        paramInputs +
        '<div class="field"><span class="lbl">Message Preview</span>' +
          '<div class="wa-tpl-preview" id="wa-tpl-preview">' + esc(t.body_text) + "</div>" +
        "</div>" +
        '<div id="wa-tpl-err" class="alert" hidden></div>' +
        '<button type="submit" class="btn primary" id="wa-tpl-submit">Send Approved Template</button>' +
      "</form>";

    var updatePreview = function () {
      var text = t.body_text || "";
      for (var k = 1; k <= (t.param_count || 0); k++) {
        var inp = body.querySelector('[data-tpl-param="' + k + '"]');
        var val = (inp && inp.value.trim()) || ("{{" + k + "}}");
        text = text.replace(new RegExp("\\{\\{\\s*" + k + "\\s*\\}\\}", "g"), val);
      }
      $("wa-tpl-preview").textContent = text;
    };

    $("wa-tpl-select").addEventListener("change", function (e) {
      renderTemplateForm(Number(e.target.value));
    });
    body.addEventListener("input", updatePreview);

    $("wa-tpl-send-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      var submitBtn = $("wa-tpl-submit");
      var errEl = $("wa-tpl-err");
      errEl.hidden = true;
      submitBtn.disabled = true;

      var params = [];
      for (var k = 1; k <= (t.param_count || 0); k++) {
        var inp = body.querySelector('[data-tpl-param="' + k + '"]');
        params.push(inp ? inp.value.trim() : "");
      }
      var carIdEl = $("wa-tpl-car-id");
      try {
        var res = await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/templates", {
          method: "POST",
          json: {
            template_name: t.name,
            language: t.language,
            body_params: params,
            car_id: carIdEl ? carIdEl.value.trim() : null,
            client_msg_id: newClientId()
          }
        });
        $("wa-tpl-modal").hidden = true;
        if (res && res.message) {
          mergeMessages([res.message], false);
          renderMessagesList();
          scrollToBottom();
        }
        refreshConversationList();
      } catch (err) {
        errEl.textContent = err.message || "Could not send template.";
        errEl.hidden = false;
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  /* ==================== PANEL 3: PROFILE, NOTES & ACTIVITY ==================== */

  function kvRow(label, value) {
    if (value == null || value === "") return "";
    return '<div class="wa-kv"><span>' + esc(label) + "</span><b>" + esc(value) + "</b></div>";
  }

  function renderProfile() {
    var data = state.profileData;
    if (!data) {
      $("wa-profile-empty").hidden = false;
      $("wa-profile-content").hidden = true;
      return;
    }
    $("wa-profile-empty").hidden = true;
    $("wa-profile-content").hidden = false;

    var h = data.header;
    var p = data.profile;
    var pills = [];
    if (p.lead_rating_raw) {
      pills.push('<span class="pill ' + esc(p.lead_rating_raw) + '"><i></i>' + esc(p.lead_rating) + "</span>");
    }
    if (p.lead_stage) {
      pills.push('<span class="tag">' + esc(p.lead_stage) + "</span>");
    }
    if (p.showroom) {
      pills.push('<span class="tag">' + esc(p.showroom) + "</span>");
    }

    $("wa-profile-hero").innerHTML =
      '<span class="avatar xl" style="--h:' + Number(h.hue || 180) + '">' + esc(h.initials) + "</span>" +
      "<h3>" + esc(p.name) + "</h3>" +
      '<div class="wa-p-phone num">' + esc(p.phone_display) + "</div>" +
      (pills.length ? '<div class="wa-p-pills">' + pills.join("") + "</div>" : "") +
      (h.lead_url ? '<div style="margin-top:10px"><a class="btn sm" href="' + esc(h.lead_url) + '">Open Lead Workspace</a></div>' : "");

    var aiLabel = h.ai_state === "handoff" ? "Human Handoff" : (h.bot_paused ? "AI Paused" : "AI Active");
    var aiSection =
      '<div class="wa-p-section">' +
        "<h4>AI &amp; Handoff</h4>" +
        kvRow("AI Status", aiLabel) +
        kvRow("Handoff / Pause Reason", h.paused_reason) +
        kvRow("Staff Notification", h.staff_notification_status) +
        kvRow("Latest Staff Sender", h.latest_staff_sender) +
        (p.ai_summary ? '<div class="wa-summary-box"><b>Summary:</b> ' + esc(p.ai_summary) + "</div>" : "") +
      "</div>";

    var custSection =
      '<div class="wa-p-section">' +
        "<h4>Customer Profile</h4>" +
        kvRow("Preferred Language", p.language) +
        kvRow("First Conversation", p.first_conversation_at) +
        kvRow("Last Interaction", p.last_interaction_at) +
        kvRow("24h Window", h.window && h.window.open ? "Open" : "Closed (Template only)") +
        kvRow("Alert Consent", p.consent_detail) +
        kvRow("Opt-Out Status", p.opted_out_detail) +
      "</div>";

    var reqHtml = "";
    if (p.preferred_models || p.budget || (p.requirements && p.requirements.length) || p.follow_up_at || p.last_call) {
      var listItems = (p.requirements || []).map(function (r) { return "<li>" + esc(r) + "</li>"; }).join("");
      reqHtml =
        '<div class="wa-p-section">' +
          "<h4>Lead &amp; Requirements</h4>" +
          kvRow("Preferred Model", p.preferred_models) +
          kvRow("Budget", p.budget) +
          kvRow("Follow-up", p.follow_up_at) +
          kvRow("Last Call", p.last_call) +
          (listItems ? '<ul class="wa-req-list">' + listItems + "</ul>" : "") +
        "</div>";
    }

    $("wa-profile-sections").innerHTML = aiSection + custSection + reqHtml;
    renderNotesList(data.notes || []);
  }

  function renderNotesList(notes) {
    $("wa-notes-count").textContent = notes.length;
    var el = $("wa-notes-list");
    if (!notes.length) {
      el.innerHTML = '<p class="muted-d">No internal notes yet.</p>';
      return;
    }
    el.innerHTML = notes.map(function (n) {
      var actions = [];
      if (n.can_edit) {
        actions.push('<button type="button" data-note-edit="' + esc(n.id) + '">Edit</button>');
      }
      if (n.can_delete) {
        actions.push('<button type="button" class="danger" data-note-del="' + esc(n.id) + '">Delete</button>');
      }
      return (
        '<div class="wa-note-card" data-note-id="' + esc(n.id) + '">' +
          '<div class="wa-note-text">' + esc(n.text) + "</div>" +
          '<div class="wa-note-meta">' +
            "<span>" + esc(n.author) + " · " + esc(n.created_at) + (n.updated_at ? " (edited)" : "") + "</span>" +
            (actions.length ? '<span class="wa-note-actions">' + actions.join("") + "</span>" : "") +
          "</div>" +
        "</div>"
      );
    }).join("");
  }

  async function loadProfile(key) {
    if (!key) return;
    try {
      var data = await api("/api/conversations/" + encodeURIComponent(key) + "/profile");
      if (state.selectedKey !== key) return;
      state.profileData = data;
      renderProfile();
    } catch (_) {}
  }

  async function loadActivity(key) {
    if (!key) return;
    var el = $("wa-activity-list");
    el.innerHTML = '<p class="muted-d">Loading activity…</p>';
    try {
      var data = await api("/api/conversations/" + encodeURIComponent(key) + "/activity");
      if (state.selectedKey !== key) return;
      state.activityData = data.activity || [];
      if (!state.activityData.length) {
        el.innerHTML = '<p class="muted-d">No activity recorded yet.</p>';
        return;
      }
      el.innerHTML = state.activityData.map(function (a) {
        return (
          '<div class="wa-act-item" data-kind="' + esc(a.kind) + '">' +
            '<span class="wa-act-dot"></span>' +
            '<div class="wa-act-body">' +
              "<div>" + esc(a.summary) + "</div>" +
              "<small>" + esc(a.actor) + " · " + esc(a.ts_label) + "</small>" +
            "</div>" +
          "</div>"
        );
      }).join("");
    } catch (_) {
      el.innerHTML = '<p class="muted-d">Could not load activity.</p>';
    }
  }

  function setProfileOpen(open) {
    root.setAttribute("data-profile-open", open ? "true" : "false");
    var backdrop = $("wa-drawer-backdrop");
    backdrop.hidden = !(open && window.innerWidth < 900);
  }

  /* ==================== REAL-TIME SSE + FALLBACK POLLING ==================== */

  function setConnStatus(st, text) {
    $("wa-conn-status").setAttribute("data-state", st);
    $("wa-conn-label").textContent = text;
  }

  function startFallbackPolling() {
    if (state.pollTimer) return;
    setConnStatus("polling", "Syncing");
    state.pollTimer = setInterval(function () {
      if (document.hidden) return;
      refreshConversationList();
      if (state.selectedKey) syncActiveDelta();
    }, 5000);
  }

  function stopFallbackPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function connectSSE() {
    if (!window.EventSource) {
      startFallbackPolling();
      return;
    }
    var url = BASE + "/api/events?last_event_id=" + encodeURIComponent(state.seq);
    var es = new EventSource(url, { withCredentials: true });
    state.es = es;

    es.addEventListener("open", function () {
      stopFallbackPolling();
      setConnStatus("live", "Live");
    });

    var onEvent = function (ev) {
      if (ev.lastEventId) state.seq = Number(ev.lastEventId) || state.seq;
      refreshConversationList();
      if (!state.selectedKey) return;
      if (ev.type === "message.updated") {
        refreshSingleChatStatuses();
      } else if (ev.type === "message.created") {
        syncActiveDelta();
        if (state.activeProfileTab === "activity") loadActivity(state.selectedKey);
      } else if (ev.type === "conversation.updated" || ev.type === "resync") {
        syncActiveDelta();
        loadProfile(state.selectedKey);
        if (state.activeProfileTab === "activity") loadActivity(state.selectedKey);
      }
    };

    ["message.created", "message.updated", "conversation.updated", "resync"].forEach(function (name) {
      es.addEventListener(name, onEvent);
    });

    es.addEventListener("connected", function (ev) {
      if (ev.lastEventId) state.seq = Number(ev.lastEventId) || state.seq;
      setConnStatus("live", "Live");
    });

    es.onerror = function () {
      setConnStatus("reconnecting", "Reconnecting…");
      startFallbackPolling();
    };
  }

  /* ==================== EVENT LISTENERS ==================== */

  // Conversation click
  $("wa-conv-list").addEventListener("click", function (e) {
    var item = e.target.closest(".wa-conv-item");
    if (!item) return;
    selectConversation(item.dataset.key, true);
  });

  // Filters
  $("wa-filters").addEventListener("click", function (e) {
    var btn = e.target.closest(".wa-filter");
    if (!btn) return;
    state.filter = btn.dataset.filter;
    Array.prototype.forEach.call(document.querySelectorAll(".wa-filter"), function (b) {
      b.classList.toggle("on", b === btn);
    });
    refreshConversationList();
  });

  // Debounced search
  var searchTimer = null;
  $("wa-search").addEventListener("input", function (e) {
    var val = e.target.value;
    $("wa-search-clear").hidden = !val;
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(function () {
      state.search = val.trim();
      refreshConversationList();
    }, 220);
  });

  $("wa-search-clear").addEventListener("click", function () {
    $("wa-search").value = "";
    $("wa-search-clear").hidden = true;
    state.search = "";
    refreshConversationList();
  });

  // Mobile back button & history popstate
  $("wa-back-btn").addEventListener("click", function () {
    root.setAttribute("data-mobile-view", "list");
    setProfileOpen(false);
    if (window.history && window.history.pushState) {
      window.history.pushState({}, "", BASE + "/inbox");
    }
  });

  window.addEventListener("popstate", function () {
    var m = window.location.pathname.match(/\/inbox\/([a-f0-9]+)$/);
    if (m && m[1]) {
      selectConversation(m[1], false);
    } else {
      root.setAttribute("data-mobile-view", "list");
    }
  });

  // Toggle right profile panel
  $("wa-info-toggle-btn").addEventListener("click", function () {
    var open = root.getAttribute("data-profile-open") === "true";
    setProfileOpen(!open);
  });
  $("wa-head-identity").addEventListener("click", function () {
    setProfileOpen(true);
  });
  $("wa-profile-close-btn").addEventListener("click", function () {
    setProfileOpen(false);
  });
  $("wa-drawer-backdrop").addEventListener("click", function () {
    setProfileOpen(false);
  });

  // Pause / Resume AI
  async function toggleAiPause(forceResume) {
    if (!state.selectedKey || !state.activeHeader) return;
    var endpoint = (forceResume || state.activeHeader.bot_paused) ? "/resume-ai" : "/pause-ai";
    try {
      var data = await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + endpoint, {
        method: "POST"
      });
      if (data && data.conversation) renderChatHeader(data.conversation);
      loadProfile(state.selectedKey);
      refreshConversationList();
    } catch (err) {
      showError(err.message || "Could not update AI status.");
    }
  }

  $("wa-ai-toggle-btn").addEventListener("click", function () { toggleAiPause(false); });
  $("wa-banner-resume-btn").addEventListener("click", function () { toggleAiPause(true); });

  // Scroll upward to load older messages & jump-to-bottom button
  $("wa-messages-viewport").addEventListener("scroll", function (e) {
    var vp = e.target;
    if (vp.scrollTop < 60 && state.hasMoreOlder && !state.loadingOlder) {
      loadOlderMessages();
    }
    if (isNearBottom()) {
      $("wa-jump-bottom").hidden = true;
    }
  });
  $("wa-load-older-btn").addEventListener("click", loadOlderMessages);
  $("wa-jump-bottom").addEventListener("click", scrollToBottom);

  // Message list delegated actions (image lightbox + retry failed)
  $("wa-messages-list").addEventListener("click", function (e) {
    var img = e.target.closest("[data-lightbox-url]");
    if (img) {
      $("wa-lightbox-img").src = img.dataset.lightboxUrl;
      $("wa-lightbox-caption").textContent = img.dataset.lightboxCaption || "";
      $("wa-lightbox").hidden = false;
      return;
    }
    var retryBtn = e.target.closest("[data-retry-id]");
    if (retryBtn) {
      retryFailedMessage(retryBtn.dataset.retryId);
    }
  });

  $("wa-lightbox-close").addEventListener("click", function () { $("wa-lightbox").hidden = true; });
  $("wa-lightbox").addEventListener("click", function (e) {
    if (e.target === $("wa-lightbox")) $("wa-lightbox").hidden = true;
  });

  // Composer input & Enter vs Shift+Enter
  $("wa-input").addEventListener("input", function () {
    autoResizeInput();
    updateSendButtonState();
  });

  $("wa-input").addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submitComposer();
    }
  });

  $("wa-composer").addEventListener("submit", submitComposer);
  $("wa-composer-error-close").addEventListener("click", hideError);

  // Attachments
  $("wa-attach-btn").addEventListener("click", function () { $("wa-file-input").click(); });
  $("wa-file-input").addEventListener("change", function (e) {
    var file = e.target.files && e.target.files[0];
    if (file) setPendingFile(file);
  });
  $("wa-attach-clear").addEventListener("click", function () { setPendingFile(null); });

  // Emoji popover
  var emojiPop = $("wa-emoji-popover");
  emojiPop.innerHTML = EMOJIS.map(function (em) {
    return '<button type="button" class="wa-emoji-item" data-emoji="' + em + '">' + em + "</button>";
  }).join("");

  $("wa-emoji-btn").addEventListener("click", function (e) {
    e.stopPropagation();
    emojiPop.hidden = !emojiPop.hidden;
  });

  emojiPop.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-emoji]");
    if (!btn) return;
    var ta = $("wa-input");
    var start = ta.selectionStart || ta.value.length;
    var end = ta.selectionEnd || ta.value.length;
    ta.value = ta.value.slice(0, start) + btn.dataset.emoji + ta.value.slice(end);
    ta.focus();
    ta.selectionStart = ta.selectionEnd = start + btn.dataset.emoji.length;
    emojiPop.hidden = true;
    autoResizeInput();
    updateSendButtonState();
  });

  document.addEventListener("click", function (e) {
    if (!emojiPop.hidden && !e.target.closest(".wa-emoji-wrap")) {
      emojiPop.hidden = true;
    }
  });

  // Voice recording controls
  $("wa-mic-btn").addEventListener("click", startVoiceRecording);
  $("wa-rec-cancel-btn").addEventListener("click", function () { finishVoiceRecording(false); });
  $("wa-rec-send-btn").addEventListener("click", function () { finishVoiceRecording(true); });

  // Template modal triggers
  $("wa-tpl-btn").addEventListener("click", openTemplateModal);
  $("wa-open-templates-closed-btn").addEventListener("click", openTemplateModal);
  $("wa-tpl-close-btn").addEventListener("click", function () { $("wa-tpl-modal").hidden = true; });
  $("wa-tpl-modal").addEventListener("click", function (e) {
    if (e.target === $("wa-tpl-modal")) $("wa-tpl-modal").hidden = true;
  });

  // Right panel tabs (Profile | Notes | Activity)
  document.querySelector(".wa-ptabs").addEventListener("click", function (e) {
    var tab = e.target.closest("[data-ptab]");
    if (!tab) return;
    var name = tab.dataset.ptab;
    state.activeProfileTab = name;
    Array.prototype.forEach.call(document.querySelectorAll(".wa-ptab"), function (t) {
      var on = t === tab;
      t.classList.toggle("on", on);
      t.setAttribute("aria-selected", String(on));
    });
    $("wa-pane-profile").hidden = name !== "profile";
    $("wa-pane-notes").hidden = name !== "notes";
    $("wa-pane-activity").hidden = name !== "activity";
    if (name === "activity" && state.selectedKey && !state.activityData) {
      loadActivity(state.selectedKey);
    }
  });

  // Add / Edit / Delete Notes
  $("wa-note-form").addEventListener("submit", async function (e) {
    e.preventDefault();
    if (!state.selectedKey) return;
    var inp = $("wa-note-input");
    var text = inp.value.trim();
    if (!text) return;
    var btn = $("wa-note-submit-btn");
    btn.disabled = true;
    try {
      await api("/api/conversations/" + encodeURIComponent(state.selectedKey) + "/notes", {
        method: "POST",
        json: { text: text }
      });
      inp.value = "";
      loadProfile(state.selectedKey);
    } catch (err) {
      showError(err.message || "Could not save note.");
    } finally {
      btn.disabled = false;
    }
  });

  $("wa-notes-list").addEventListener("click", async function (e) {
    var editBtn = e.target.closest("[data-note-edit]");
    if (editBtn && state.selectedKey) {
      var noteId = editBtn.dataset.noteEdit;
      var notes = (state.profileData && state.profileData.notes) || [];
      var current = notes.filter(function (n) { return n.id === noteId; })[0];
      if (!current) return;
      var updated = window.prompt("Edit internal note:", current.text);
      if (updated == null || updated.trim() === "" || updated.trim() === current.text) return;
      try {
        await api(
          "/api/conversations/" + encodeURIComponent(state.selectedKey) + "/notes/" + encodeURIComponent(noteId),
          { method: "PATCH", json: { text: updated.trim() } }
        );
        loadProfile(state.selectedKey);
      } catch (err) {
        showError(err.message || "Could not edit note.");
      }
      return;
    }
    var delBtn = e.target.closest("[data-note-del]");
    if (delBtn && state.selectedKey) {
      var delId = delBtn.dataset.noteDel;
      if (!window.confirm("Delete this internal note?")) return;
      try {
        await api(
          "/api/conversations/" + encodeURIComponent(state.selectedKey) + "/notes/" + encodeURIComponent(delId),
          { method: "DELETE" }
        );
        loadProfile(state.selectedKey);
      } catch (err) {
        showError(err.message || "Could not delete note.");
      }
    }
  });

  // Escape closes modals & drawers
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      $("wa-lightbox").hidden = true;
      $("wa-tpl-modal").hidden = true;
      emojiPop.hidden = true;
      if (window.innerWidth < 1200) setProfileOpen(false);
    }
  });

  // Keyboard-aware mobile viewport adjustment
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", function () {
      if (window.innerWidth < 900 && root.getAttribute("data-mobile-view") === "chat") {
        var appEl = document.querySelector(".app.app--inbox");
        if (appEl) appEl.style.height = window.visualViewport.height + "px";
      }
    });
  }

  /* ==================== BOOTSTRAP ==================== */
  renderConversationList();
  updateSendButtonState();
  if (state.selectedKey) {
    selectConversation(state.selectedKey, false);
  }
  connectSSE();
})();
