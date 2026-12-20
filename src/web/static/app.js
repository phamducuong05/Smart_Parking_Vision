(() => {
  const initial = window.INITIAL_STATE || {};
  const mqttCfg = initial.mqtt || {};
  const wsUrl = mqttCfg.ws_url || "wss://broker.hivemq.com:8884/mqtt";
  const prefix = (mqttCfg.prefix || "baido_spv_8842").replace(/\/+$/, "");

  const topicSlots = `${prefix}/slots`;
  const topicStatus = `${prefix}/status`;
  const topicAlerts = `${prefix}/alerts`;

  const ALERT_LABELS = {
    lot_full: "Bãi đỗ đã đầy",
    camera_lost: "Mất tín hiệu camera",
    markers_missing: "Thiếu mã ArUco",
    car_straddling: "Xe đỗ đè lên 2 ô",
  };

  let lastSlotsPayload = null;
  let currentDetectorType = (initial.detector || {}).type || "reference";
  let currentOccupiedRatio = Number((initial.detector || {}).occupied_ratio) || 0.14;
  let currentYoloConf = Number((initial.detector || {}).yolo_confidence) || 0.25;
  let activeTab = "events";
  const alertsHistory = [];
  const eventsHistory = [];
  let sessionsList = [];
  let activeBySlot = {};

  const $ = (id) => document.getElementById(id);

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatTime(isoStr) {
    if (!isoStr) {
      return new Date().toLocaleTimeString("vi-VN", { hour12: false });
    }
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleTimeString("vi-VN", { hour12: false });
  }

  function formatDateTime(isoStr) {
    if (!isoStr) return "—";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    const time = d.toLocaleTimeString("vi-VN", { hour12: false });
    const date = d.toLocaleDateString("vi-VN");
    return `${time} · ${date}`;
  }

  function formatDurationVi(totalSeconds) {
    const sec = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    const hours = Math.floor(sec / 3600);
    const minutes = Math.floor((sec % 3600) / 60);
    const rem = sec % 60;
    const pad = (n) => String(n).padStart(2, "0");
    if (hours > 0) return `${hours} giờ ${pad(minutes)} phút ${pad(rem)} giây`;
    if (minutes > 0) return `${minutes} phút ${pad(rem)} giây`;
    return `${rem} giây`;
  }

  function formatMmSs(totalSeconds) {
    const sec = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    const hours = Math.floor(sec / 3600);
    const minutes = Math.floor((sec % 3600) / 60);
    const rem = sec % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return hours > 0 ? `${hours}:${pad(minutes)}:${pad(rem)}` : `${pad(minutes)}:${pad(rem)}`;
  }

  function liveElapsedSeconds(session) {
    if (!session) return 0;
    if (session.status !== "parked") return Number(session.duration_seconds) || 0;
    const arrivedMs = Date.parse(session.arrived_at);
    if (Number.isNaN(arrivedMs)) return Number(session.duration_seconds) || 0;
    const pausedSec = Number(session.paused_seconds) || 0;
    return Math.max(0, Math.floor((Date.now() - arrivedMs) / 1000) - pausedSec);
  }

  function setTelemetry(itemId, textId, statusClass, text) {
    const item = $(itemId);
    const label = $(textId);
    if (!item || !label) return;
    item.className = `telemetry-item ${statusClass}`;
    label.textContent = text;
  }

  function showNotice(message, isError = false) {
    const box = $("action-toast");
    if (!box) return;
    box.textContent = message;
    box.className = isError ? "inline-notice is-error" : "inline-notice";
    setTimeout(() => box.classList.add("hidden"), 4500);
  }

  function renderSlotTimers() {
    for (let i = 0; i < 4; i++) {
      const card = $(`slot-card-${i}`);
      const timerEl = $(`slot-timer-${i}`);
      const stateEl = $(`slot-state-${i}`);
      if (!card || !timerEl) continue;

      const active = activeBySlot[String(i + 1)];
      if (active && active.status === "paused") {
        card.className = "bay is-paused";
        if (stateEl) stateEl.textContent = "Tạm dừng";
        timerEl.textContent = `${active.id} · ${formatMmSs(active.duration_seconds)}`;
      } else if (active && active.status === "parked") {
        card.className = "bay is-occupied";
        if (stateEl) stateEl.textContent = "Có xe";
        timerEl.textContent = `${active.id} · ${formatMmSs(liveElapsedSeconds(active))}`;
      } else {
        const isFree = !lastSlotsPayload || lastSlotsPayload[i] === "1";
        card.className = `bay ${isFree ? "is-free" : "is-occupied"}`;
        if (stateEl) stateEl.textContent = isFree ? "Trống" : "Có xe";
        timerEl.textContent = "—";
      }
    }
  }

  function renderSlots(payload, recordEvents = true) {
    if (!payload || payload.length !== 4 || /[^01]/.test(payload)) return;

    let freeCount = 0;
    for (let i = 0; i < 4; i++) {
      const isFree = payload[i] === "1";
      if (isFree) freeCount++;

      const card = $(`slot-card-${i}`);
      const state = $(`slot-state-${i}`);
      const led = $(`slot-led-${i}`);
      if (!card) continue;

      const active = activeBySlot[String(i + 1)];
      if (!isFree && active && active.status === "paused") {
        card.className = "bay is-paused";
        if (state) state.textContent = "Tạm dừng";
      } else {
        card.className = `bay ${isFree ? "is-free" : "is-occupied"}`;
        if (state) state.textContent = isFree ? "Trống" : "Có xe";
      }
      if (led) {
        led.title = isFree ? "LED trên ESP32: Đang BẬT (Trống)" : "LED trên ESP32: Đang TẮT (Có xe)";
      }

      if (recordEvents && lastSlotsPayload !== null && lastSlotsPayload[i] !== payload[i]) {
        const arrived = !isFree;
        const prevActive = activeBySlot[String(i + 1)];
        let msg = arrived ? `Xe vào Ô ${i + 1}` : `Xe rời Ô ${i + 1}`;
        if (!arrived && prevActive) {
          const held = formatDurationVi(liveElapsedSeconds(prevActive));
          msg = `[${prevActive.id}] Xe rời Ô ${i + 1} · Giữ chỗ ${held}`;
        }
        addEvent({
          slot: i + 1,
          action: arrived ? "arrived" : "left",
          message: msg,
          timestamp: new Date().toISOString(),
        });
      }
    }

    lastSlotsPayload = payload;
    if ($("free-count")) $("free-count").textContent = String(freeCount);
    const chip = $("free-counter");
    if (chip) {
      chip.className = freeCount === 0 ? "availability-chip is-full" : "availability-chip";
    }
  }

  function syncDetectorUi(detType) {
    currentDetectorType = detType === "yolo" ? "yolo" : "reference";
    const isYolo = currentDetectorType === "yolo";
    document.querySelectorAll("[data-detector]").forEach((b) => {
      b.classList.toggle("active", b.dataset.detector === currentDetectorType);
    });
    if ($("btn-capture-ref")) $("btn-capture-ref").classList.toggle("hidden", isYolo);
    if ($("field-diff")) $("field-diff").classList.toggle("hidden", isYolo);
    if ($("field-ratio")) $("field-ratio").classList.toggle("hidden", isYolo);
    if ($("field-yolo-conf")) $("field-yolo-conf").classList.toggle("hidden", !isYolo);
    if ($("detector-hint")) {
      $("detector-hint").textContent = isYolo
        ? "Chế độ YOLO11n chỉ nhận diện phương tiện (xe hơi/xe tải/xe buýt), bỏ qua tay người và vật lạ."
        : "Dọn trống cả 4 ô trước khi chụp ảnh mẫu. Vạch nhỏ trên thanh đo là ngưỡng nhận diện.";
    }
  }

  function renderSignalBars(scores) {
    const activeThresh = currentDetectorType === "yolo" ? currentYoloConf : currentOccupiedRatio;
    const threshPct = Math.min(100, Math.max(5, Math.round(activeThresh * 100)));
    for (let i = 0; i < 4; i++) {
      const ratio = Number(scores[i] || 0);
      const pct = Math.min(100, Math.max(0, ratio * 100));
      const pctEl = $(`score-pct-${i}`);
      const barEl = $(`score-bar-${i}`);
      const threshEl = $(`score-thresh-${i}`);
      if (pctEl) pctEl.textContent = `${pct.toFixed(1)}%`;
      if (barEl) {
        barEl.style.width = `${pct.toFixed(1)}%`;
        barEl.className = ratio >= activeThresh ? "signal-fill is-hot" : "signal-fill";
      }
      if (threshEl) threshEl.style.left = `${threshPct}%`;
    }
  }

  function updateAlertBadge() {
    const pill = $("alert-count-pill");
    if (!pill) return;
    if (alertsHistory.length === 0) {
      pill.classList.add("hidden");
    } else {
      pill.classList.remove("hidden");
      pill.textContent = String(alertsHistory.length);
    }
  }

  function addAlert(alert) {
    alertsHistory.unshift(alert);
    if (alertsHistory.length > 40) alertsHistory.pop();
    updateAlertBadge();
    renderAlerts();
  }

  function renderAlerts() {
    const container = $("alert-list");
    if (!container) return;
    if (alertsHistory.length === 0) {
      container.innerHTML = `<div class="empty-state">Chưa có cảnh báo nào — hệ thống đang ổn định.</div>`;
      return;
    }
    container.innerHTML = alertsHistory
      .map((a) => {
        const danger = a.type === "lot_full" || a.type === "camera_lost";
        const title = ALERT_LABELS[a.type] || a.type;
        return `
          <div class="feed-row">
            <div class="feed-main">
              <span class="feed-dot ${danger ? "is-danger" : "is-warn"}"></span>
              <div>
                <span class="feed-title">${escapeHtml(title)}</span>
                <span class="feed-desc">${escapeHtml(a.message || "")}</span>
              </div>
            </div>
            <span class="feed-time">${formatTime(a.timestamp)}</span>
          </div>
        `;
      })
      .join("");
  }

  function addEvent(ev) {
    eventsHistory.unshift(ev);
    if (eventsHistory.length > 80) eventsHistory.pop();
    renderEvents();
  }

  function renderEvents() {
    const container = $("event-list");
    if (!container) return;
    if (eventsHistory.length === 0) {
      container.innerHTML = `<div class="empty-state">Chưa ghi nhận lượt xe vào/ra nào.</div>`;
      return;
    }
    container.innerHTML = eventsHistory
      .map((ev) => {
        const dotCls = ev.action === "arrived" ? "is-arrived" : "is-left";
        return `
          <div class="feed-row">
            <div class="feed-main">
              <span class="feed-dot ${dotCls}"></span>
              <span class="feed-title">${escapeHtml(ev.message)}</span>
            </div>
            <span class="feed-time">${formatTime(ev.timestamp)}</span>
          </div>
        `;
      })
      .join("");
  }

  function renderSessionsTable() {
    const tbody = $("session-tbody");
    if (!tbody) return;

    const statusFilter = $("filter-session-status") ? $("filter-session-status").value : "all";
    const slotFilter = $("filter-session-slot") ? $("filter-session-slot").value : "all";

    const filtered = sessionsList.filter((s) => {
      if (statusFilter !== "all" && s.status !== statusFilter) return false;
      if (slotFilter !== "all" && String(s.slot) !== slotFilter) return false;
      return true;
    });

    if (filtered.length === 0) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty-state">Chưa có lượt đỗ xe nào phù hợp bộ lọc.</td></tr>`;
      return;
    }

    tbody.innerHTML = filtered
      .map((s) => {
        const isParked = s.status === "parked";
        const isPaused = s.status === "paused";
        const sec = liveElapsedSeconds(s);
        const durText = isParked ? formatDurationVi(sec) : (s.duration_text || formatDurationVi(sec));
        const tagCls = isParked ? "is-parked" : (isPaused ? "is-paused" : "is-completed");
        const tagText = isParked ? "Đang đỗ" : (isPaused ? "Tạm dừng" : "Đã rời đi");
        const leftText = isParked ? "Đang giữ chỗ" : (isPaused ? "Tạm dừng đồng hồ" : formatDateTime(s.left_at));
        const reasonText = s.end_reason_text || s.note || "—";
        return `
          <tr>
            <td><span class="id-tag">${escapeHtml(s.id)}</span></td>
            <td><strong>Ô ${escapeHtml(s.slot)}</strong></td>
            <td><span class="state-tag ${tagCls}">${tagText}</span></td>
            <td class="mono">${formatDateTime(s.arrived_at)}</td>
            <td class="mono">${leftText}</td>
            <td class="duration-val">${durText}</td>
            <td class="reason-val">${escapeHtml(reasonText)}</td>
          </tr>
        `;
      })
      .join("");
  }

  function renderSessionSummary(summary) {
    if (!summary) return;
    if ($("sum-total")) $("sum-total").textContent = String(summary.total_sessions ?? 0);
    if ($("sum-active")) $("sum-active").textContent = String(summary.active_count ?? 0);
    if ($("sum-avg")) $("sum-avg").textContent = summary.avg_duration_text || "—";
  }

  function renderEsp32Status(stateStr) {
    const online = String(stateStr).trim().toLowerCase() === "online";
    setTelemetry(
      "badge-esp32",
      "esp32-state-text",
      online ? "is-online" : "is-offline",
      online ? "Trực tuyến" : "Ngoại tuyến"
    );
  }

  async function refreshSessions() {
    try {
      const resp = await fetch("/api/sessions");
      if (!resp.ok) return;
      const data = await resp.json();
      sessionsList = Array.isArray(data.sessions) ? data.sessions : [];
      activeBySlot = data.active_by_slot || {};
      renderSessionSummary(data.summary);
      renderSlotTimers();
      renderSessionsTable();
    } catch {
      // Ignore transient poll errors
    }
  }

  // Hydrate initial server snapshot
  if (initial.slots_payload) {
    renderSlots(initial.slots_payload, false);
  }
  if (initial.mqtt && initial.mqtt.esp32_status) {
    renderEsp32Status(initial.mqtt.esp32_status);
  }
  if (Array.isArray(initial.alert_history)) {
    initial.alert_history.forEach((a) => alertsHistory.push(a));
    updateAlertBadge();
    renderAlerts();
  }
  if (Array.isArray(initial.event_log)) {
    initial.event_log.forEach((e) => eventsHistory.push(e));
    renderEvents();
  }
  if (Array.isArray(initial.sessions)) {
    sessionsList = initial.sessions;
  }
  if (initial.active_sessions) {
    activeBySlot = initial.active_sessions;
  }
  if (initial.session_summary) {
    renderSessionSummary(initial.session_summary);
  }
  renderSignalBars(initial.scores || [0, 0, 0, 0]);
  renderSlotTimers();
  renderSessionsTable();

  // Direct MQTT over WSS for live slot states, ESP32 status, and alerts
  function initMqtt() {
    if (typeof window.mqtt === "undefined") {
      setTelemetry("badge-mqtt", "mqtt-state-text", "is-offline", "Lỗi mqtt.js");
      return;
    }

    const clientId = `web_dashboard_${Math.random().toString(16).slice(2, 10)}`;
    const client = window.mqtt.connect(wsUrl, {
      clientId,
      reconnectPeriod: 3000,
      connectTimeout: 10000,
    });

    client.on("connect", () => {
      setTelemetry("badge-mqtt", "mqtt-state-text", "is-online", "Đã kết nối");
      client.subscribe([topicSlots, topicStatus, topicAlerts], { qos: 0 });
    });

    client.on("reconnect", () => {
      setTelemetry("badge-mqtt", "mqtt-state-text", "is-warn", "Đang nối lại");
    });

    client.on("close", () => {
      setTelemetry("badge-mqtt", "mqtt-state-text", "is-offline", "Mất kết nối");
    });

    client.on("error", () => {
      setTelemetry("badge-mqtt", "mqtt-state-text", "is-offline", "Lỗi kết nối");
    });

    client.on("message", (topic, rawPayload) => {
      const text = rawPayload.toString("utf-8").trim();
      if (topic === topicSlots) {
        const changed = lastSlotsPayload !== null && lastSlotsPayload !== text;
        renderSlots(text, true);
        if (changed) {
          setTimeout(refreshSessions, 150);
        }
      } else if (topic === topicStatus) {
        renderEsp32Status(text);
      } else if (topic === topicAlerts) {
        try {
          addAlert(JSON.parse(text));
        } catch {
          addAlert({ type: "alert", message: text, timestamp: new Date().toISOString() });
        }
      }
    });
  }

  async function pollTelemetry() {
    try {
      const resp = await fetch("/api/status");
      if (!resp.ok) return;
      const data = await resp.json();

      const cam = data.camera || {};
      setTelemetry(
        "badge-camera",
        "camera-state-text",
        cam.connected ? "is-online" : "is-offline",
        cam.connected ? `${cam.fps} FPS` : "Mất tín hiệu"
      );

      const aruco = data.aruco || {};
      const foundLen = (aruco.found_ids || []).length;
      setTelemetry(
        "badge-aruco",
        "aruco-state-text",
        aruco.all_found ? "is-online" : "is-warn",
        aruco.all_found ? "4/4" : `${foundLen}/4`
      );

      const det = data.detector || {};
      currentOccupiedRatio = Number(det.occupied_ratio) || currentOccupiedRatio;
      currentYoloConf = Number(det.yolo_confidence) || currentYoloConf;
      if (det.type && det.type !== currentDetectorType) {
        syncDetectorUi(det.type);
      }
      if ($("ref-status")) {
        if (det.type === "yolo") {
          $("ref-status").textContent = det.ready ? "YOLO11n sẵn sàng" : "YOLO11n chưa có weight";
        } else {
          $("ref-status").textContent = det.has_reference ? "Đã có ảnh mẫu" : "Chưa chụp ảnh mẫu";
        }
      }

      renderSignalBars(data.scores || [0, 0, 0, 0]);

      if (Array.isArray(data.sessions)) {
        sessionsList = data.sessions;
      }
      if (data.active_sessions) {
        activeBySlot = data.active_sessions;
      }
      if (data.session_summary) {
        renderSessionSummary(data.session_summary);
      }
      renderSlotTimers();
      renderSessionsTable();

      const activeBox = $("active-alerts");
      const activeList = Array.isArray(data.active_alerts) ? data.active_alerts : [];
      if (activeBox) {
        if (activeList.length === 0) {
          activeBox.classList.add("hidden");
          activeBox.innerHTML = "";
        } else {
          activeBox.classList.remove("hidden");
          activeBox.innerHTML = activeList
            .map((a) => {
              const warn = a.type === "markers_missing" || a.type === "car_straddling";
              return `
                <div class="active-alert-row ${warn ? "is-warn" : ""}">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"></path>
                    <line x1="12" y1="9" x2="12" y2="13"></line>
                    <line x1="12" y1="17" x2="12.01" y2="17"></line>
                  </svg>
                  <span>${escapeHtml(a.message || ALERT_LABELS[a.type] || a.type)}</span>
                </div>
              `;
            })
            .join("");
        }
      }
    } catch {
      // Ignore transient poll errors
    }
  }

  // Video view switcher
  document.querySelectorAll("[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-view]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      $("video-stream").src = `/video_feed?view=${btn.dataset.view}&t=${Date.now()}`;
    });
  });

  // Activity / Alerts segmented tabs
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeTab = btn.dataset.tab;
      document.querySelectorAll("[data-tab]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      $("pane-events").classList.toggle("hidden", activeTab !== "events");
      $("pane-alerts").classList.toggle("hidden", activeTab !== "alerts");
    });
  });

  $("btn-clear-feed").addEventListener("click", () => {
    if (activeTab === "events") {
      eventsHistory.length = 0;
      renderEvents();
    } else {
      alertsHistory.length = 0;
      updateAlertBadge();
      renderAlerts();
    }
  });

  // Capture empty-lot reference image
  $("btn-capture-ref").addEventListener("click", async () => {
    try {
      const resp = await fetch("/api/capture_reference", { method: "POST" });
      const data = await resp.json();
      showNotice(data.message || "Hoàn tất", !resp.ok);
      pollTelemetry();
    } catch {
      showNotice("Không thể gửi yêu cầu chụp ảnh mẫu.", true);
    }
  });

  // Detector switcher (So sanh anh mau <-> YOLO11n)
  document.querySelectorAll("[data-detector]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = btn.dataset.detector;
      if (target === currentDetectorType) return;
      showNotice(target === "yolo" ? "Đang nạp model YOLO11n..." : "Đang chuyển sang so sánh ảnh mẫu...");
      try {
        const resp = await fetch("/api/detector", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ type: target }),
        });
        const data = await resp.json();
        syncDetectorUi(data.type || target);
        showNotice(data.message || "Đã chuyển chế độ nhận diện.", !resp.ok);
        pollTelemetry();
      } catch {
        showNotice("Không thể chuyển chế độ nhận diện.", true);
      }
    });
  });

  // Sliders live readout
  $("slider-diff").addEventListener("input", (e) => {
    $("val-diff").textContent = e.target.value;
  });
  $("slider-ratio").addEventListener("input", (e) => {
    const val = Number(e.target.value);
    $("val-ratio").textContent = `${val}%`;
    currentOccupiedRatio = val / 100.0;
    if (currentDetectorType !== "yolo") {
      for (let i = 0; i < 4; i++) {
        const t = $(`score-thresh-${i}`);
        if (t) t.style.left = `${val}%`;
      }
    }
  });
  if ($("slider-yolo-conf")) {
    $("slider-yolo-conf").addEventListener("input", (e) => {
      const val = Number(e.target.value);
      $("val-yolo-conf").textContent = `${val}%`;
      currentYoloConf = val / 100.0;
      if (currentDetectorType === "yolo") {
        for (let i = 0; i < 4; i++) {
          const t = $(`score-thresh-${i}`);
          if (t) t.style.left = `${val}%`;
        }
      }
    });
  }
  $("slider-debounce").addEventListener("input", (e) => {
    $("val-debounce").textContent = `${Number(e.target.value).toFixed(1)}s`;
  });

  // Save thresholds
  $("btn-save-config").addEventListener("click", async () => {
    const payload = {
      diff_threshold: Number($("slider-diff").value),
      occupied_ratio: Number($("slider-ratio").value) / 100.0,
      yolo_confidence: $("slider-yolo-conf") ? Number($("slider-yolo-conf").value) / 100.0 : currentYoloConf,
      debounce_seconds: Number($("slider-debounce").value),
    };
    try {
      const resp = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      showNotice(data.message || "Đã lưu cấu hình.", !resp.ok);
    } catch {
      showNotice("Lỗi khi lưu cấu hình.", true);
    }
  });

  if ($("filter-session-status")) {
    $("filter-session-status").addEventListener("change", renderSessionsTable);
  }
  if ($("filter-session-slot")) {
    $("filter-session-slot").addEventListener("change", renderSessionsTable);
  }
  if ($("btn-clear-sessions")) {
    $("btn-clear-sessions").addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/sessions/clear", { method: "POST" });
        const data = await resp.json();
        showNotice(data.message || "Đã xóa lịch sử hoàn tất.", !resp.ok);
        refreshSessions();
      } catch {
        showNotice("Không thể xóa lịch sử lượt đỗ.", true);
      }
    });
  }

  initMqtt();
  pollTelemetry();
  setInterval(pollTelemetry, 1500);
  setInterval(() => {
    renderSlotTimers();
    if (sessionsList.some((s) => s.status === "parked")) {
      renderSessionsTable();
    }
  }, 1000);
})();
