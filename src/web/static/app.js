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
    car_straddling: "Xe đỗ đè 2 ô",
  };

  let lastSlotsPayload = null;
  const alertsHistory = [];
  const eventsHistory = [];
  let sessionsList = [];
  let activeBySlot = {};

  // DOM helpers
  const $ = (id) => document.getElementById(id);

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
    return `${time} (${date})`;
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

  function renderSlotTimers() {
    for (let i = 0; i < 4; i++) {
      const el = $(`slot-timer-${i}`);
      if (!el) continue;
      const active = activeBySlot[String(i + 1)];
      if (active && active.status === "parked") {
        el.textContent = `${active.id} • ${formatMmSs(liveElapsedSeconds(active))}`;
      } else if (active && active.status === "paused") {
        el.textContent = `${active.id} • Tạm dừng (${formatMmSs(active.duration_seconds)})`;
      } else {
        el.textContent = "—";
      }
    }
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
      tbody.innerHTML = `<tr><td colspan="7" class="empty-state">Chưa có lượt đỗ xe phù hợp bộ lọc.</td></tr>`;
      return;
    }

    tbody.innerHTML = filtered
      .map((s) => {
        const isParked = s.status === "parked";
        const isPaused = s.status === "paused";
        const sec = liveElapsedSeconds(s);
        const durText = isParked ? formatDurationVi(sec) : (s.duration_text || formatDurationVi(sec));
        const pillCls = isParked ? "status-parked" : (isPaused ? "status-paused" : "status-completed");
        const pillText = isParked ? "Đang đỗ" : (isPaused ? "Tạm dừng (mất cam)" : "Đã rời đi");
        const leftText = isParked ? "Đang giữ chỗ" : (isPaused ? "Tạm dừng đồng hồ" : formatDateTime(s.left_at));
        const noteText = s.end_reason_text || s.note || "—";
        return `
          <tr>
            <td><span class="id-pill">${s.id}</span></td>
            <td><strong>Ô ${s.slot}</strong></td>
            <td><span class="status-pill ${pillCls}">${pillText}</span></td>
            <td>${formatDateTime(s.arrived_at)}</td>
            <td>${leftText}</td>
            <td class="duration-cell" data-session-id="${s.id}">${durText}</td>
            <td class="note-cell">${noteText}</td>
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
      // Ignore transient poll failure
    }
  }

  function setBadge(badgeId, textId, statusClass, text) {
    const badge = $(badgeId);
    const label = $(textId);
    if (!badge || !label) return;
    badge.className = `badge ${statusClass}`;
    label.textContent = text;
  }

  function showToast(message, isError = false) {
    const toast = $("action-toast");
    if (!toast) return;
    toast.textContent = message;
    toast.className = isError ? "toast error" : "toast";
    setTimeout(() => toast.classList.add("hidden"), 4500);
  }

  function renderSlots(payload, recordEvents = true) {
    if (!payload || payload.length !== 4 || /[^01]/.test(payload)) return;

    let freeCount = 0;
    for (let i = 0; i < 4; i++) {
      const isFree = payload[i] === "1";
      if (isFree) freeCount++;

      const card = $(`slot-card-${i}`);
      const icon = $(`slot-icon-${i}`);
      const state = $(`slot-state-${i}`);
      const led = $(`slot-led-${i}`);
      if (!card) continue;

      card.className = `slot-card ${isFree ? "slot-free" : "slot-occupied"}`;
      icon.textContent = isFree ? "✓" : "🚗";
      state.textContent = isFree ? "Trống" : "Có xe";
      led.textContent = isFree ? "LED: BẬT" : "LED: TẮT";

      // Record arrival/departure event when comparing against previous MQTT state
      if (recordEvents && lastSlotsPayload !== null && lastSlotsPayload[i] !== payload[i]) {
        const arrived = !isFree;
        const prevActive = activeBySlot[String(i + 1)];
        let msg = arrived ? `Xe vào Ô ${i + 1}` : `Xe rời Ô ${i + 1}`;
        if (!arrived && prevActive) {
          const held = formatDurationVi(liveElapsedSeconds(prevActive));
          msg = `[${prevActive.id}] Xe rời Ô ${i + 1} — Giữ chỗ ${held}`;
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
    $("free-count").textContent = String(freeCount);
    const counter = $("free-counter");
    if (counter) {
      counter.className = freeCount === 0 ? "free-counter full" : "free-counter";
    }
  }

  function addAlert(alert) {
    alertsHistory.unshift(alert);
    if (alertsHistory.length > 40) alertsHistory.pop();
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
          <div class="alert-item ${danger ? "danger" : ""}">
            <div>
              <span class="alert-type">${title}</span>
              <span>${a.message || ""}</span>
            </div>
            <span class="item-time">${formatTime(a.timestamp)}</span>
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
        const cls = ev.action === "arrived" ? "event-arrived" : "event-left";
        const icon = ev.action === "arrived" ? "↘" : "↗";
        return `
          <div class="event-item ${cls}">
            <span><strong>${icon}</strong> ${ev.message}</span>
            <span class="item-time">${formatTime(ev.timestamp)}</span>
          </div>
        `;
      })
      .join("");
  }

  function renderEsp32Status(stateStr) {
    const online = String(stateStr).trim().toLowerCase() === "online";
    setBadge(
      "badge-esp32",
      "esp32-state-text",
      online ? "badge-online" : "badge-offline",
      online ? "Trực tuyến" : "Ngoại tuyến"
    );
  }

  // Hydrate initial state from server snapshot before live MQTT messages arrive
  if (initial.slots_payload) {
    renderSlots(initial.slots_payload, false);
  }
  if (initial.mqtt && initial.mqtt.esp32_status) {
    renderEsp32Status(initial.mqtt.esp32_status);
  }
  if (Array.isArray(initial.alert_history)) {
    initial.alert_history.forEach((a) => alertsHistory.push(a));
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
  renderSlotTimers();
  renderSessionsTable();

  // Connect directly to HiveMQ over WebSocket TLS for live slot states, ESP32 status, and alerts
  function initMqtt() {
    if (typeof window.mqtt === "undefined") {
      setBadge("badge-mqtt", "mqtt-state-text", "badge-offline", "Lỗi tải mqtt.js");
      return;
    }

    const clientId = `web_dashboard_${Math.random().toString(16).slice(2, 10)}`;
    const client = window.mqtt.connect(wsUrl, {
      clientId,
      reconnectPeriod: 3000,
      connectTimeout: 10000,
    });

    client.on("connect", () => {
      setBadge("badge-mqtt", "mqtt-state-text", "badge-online", "Đã kết nối");
      client.subscribe([topicSlots, topicStatus, topicAlerts], { qos: 0 });
    });

    client.on("reconnect", () => {
      setBadge("badge-mqtt", "mqtt-state-text", "badge-warn", "Đang kết nối lại...");
    });

    client.on("close", () => {
      setBadge("badge-mqtt", "mqtt-state-text", "badge-offline", "Mất kết nối");
    });

    client.on("error", () => {
      setBadge("badge-mqtt", "mqtt-state-text", "badge-offline", "Lỗi kết nối");
    });

    client.on("message", (topic, rawPayload) => {
      const text = rawPayload.toString("utf-8").trim();
      if (topic === topicSlots) {
        const changed = lastSlotsPayload !== null && lastSlotsPayload !== text;
        renderSlots(text, true);
        if (changed) {
          // Immediately sync new vehicle IDs & final hold durations from backend
          setTimeout(refreshSessions, 150);
        }
      } else if (topic === topicStatus) {
        renderEsp32Status(text);
      } else if (topic === topicAlerts) {
        try {
          const alert = JSON.parse(text);
          addAlert(alert);
        } catch {
          addAlert({ type: "alert", message: text, timestamp: new Date().toISOString() });
        }
      }
    });
  }

  // Poll lightweight local telemetry (camera FPS, ArUco count, per-slot % diff)
  async function pollTelemetry() {
    try {
      const resp = await fetch("/api/status");
      if (!resp.ok) return;
      const data = await resp.json();

      const cam = data.camera || {};
      setBadge(
        "badge-camera",
        "camera-state-text",
        cam.connected ? "badge-online" : "badge-offline",
        cam.connected ? `${cam.fps} FPS` : "Mất tín hiệu"
      );

      const aruco = data.aruco || {};
      const foundLen = (aruco.found_ids || []).length;
      setBadge(
        "badge-aruco",
        "aruco-state-text",
        aruco.all_found ? "badge-online" : "badge-warn",
        aruco.all_found ? "4/4 mã" : `${foundLen}/4 mã`
      );

      const det = data.detector || {};
      $("detector-mode").textContent = det.type === "yolo" ? "YOLO11n" : "So sánh ảnh mẫu";
      $("ref-status").textContent = det.type === "yolo"
        ? (det.ready ? "Model sẵn sàng" : "Chưa có model")
        : (det.has_reference ? "Đã sẵn sàng" : "Chưa chụp ảnh mẫu");

      const scores = (data.scores || [0, 0, 0, 0]).map((s) => `${(s * 100).toFixed(1)}%`);
      $("slot-scores").textContent = scores.join(" / ");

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
            .map((a) => `<div class="active-alert-banner">⚠ ${a.message || ALERT_LABELS[a.type] || a.type}</div>`)
            .join("");
        }
      }
    } catch {
      // Ignore transient poll failure
    }
  }

  // Video view switcher
  document.querySelectorAll(".view-tabs .btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".view-tabs .btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const view = btn.dataset.view;
      $("video-stream").src = `/video_feed?view=${view}&t=${Date.now()}`;
    });
  });

  // Capture empty-lot reference image
  $("btn-capture-ref").addEventListener("click", async () => {
    try {
      const resp = await fetch("/api/capture_reference", { method: "POST" });
      const data = await resp.json();
      showToast(data.message || "Hoàn tất", !resp.ok);
      pollTelemetry();
    } catch {
      showToast("Không thể gửi yêu cầu chụp ảnh mẫu.", true);
    }
  });

  // Sliders display update
  $("slider-diff").addEventListener("input", (e) => {
    $("val-diff").textContent = e.target.value;
  });
  $("slider-ratio").addEventListener("input", (e) => {
    $("val-ratio").textContent = `${e.target.value}%`;
  });
  $("slider-debounce").addEventListener("input", (e) => {
    $("val-debounce").textContent = `${Number(e.target.value).toFixed(1)}s`;
  });

  // Save thresholds
  $("btn-save-config").addEventListener("click", async () => {
    const payload = {
      diff_threshold: Number($("slider-diff").value),
      occupied_ratio: Number($("slider-ratio").value) / 100.0,
      debounce_seconds: Number($("slider-debounce").value),
    };
    try {
      const resp = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      showToast(data.message || "Đã lưu thông số!", !resp.ok);
    } catch {
      showToast("Lỗi khi lưu thông số.", true);
    }
  });

  // Clear buttons
  $("btn-clear-alerts").addEventListener("click", () => {
    alertsHistory.length = 0;
    renderAlerts();
  });
  $("btn-clear-events").addEventListener("click", () => {
    eventsHistory.length = 0;
    renderEvents();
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
        showToast(data.message || "Đã xóa lịch sử hoàn tất.", !resp.ok);
        refreshSessions();
      } catch {
        showToast("Không thể xóa lịch sử lượt đỗ.", true);
      }
    });
  }

  initMqtt();
  pollTelemetry();
  setInterval(pollTelemetry, 1500);
  // Tick live hold timers every second for parked vehicles
  setInterval(() => {
    renderSlotTimers();
    if (sessionsList.some((s) => s.status === "parked")) {
      renderSessionsTable();
    }
  }, 1000);
})();
