/* ==========================================================================
   Comfee AC Control — Frontend Application Logic
   ========================================================================== */

const MODE_LABELS = {
  auto: "Tự động",
  cool: "Làm lạnh",
  dry: "Hút ẩm",
  heat: "Sưởi ấm",
  fan_only: "Chỉ quạt",
};

const FAN_LABELS = {
  silent: "Êm (20%)",
  low: "Thấp (40%)",
  medium: "Vừa (60%)",
  high: "Cao (80%)",
  turbo: "Turbo (100%)",
  auto: "Tự động",
};

const SWING_LABELS = {
  off: "Tắt",
  vertical: "Đảo dọc",
  horizontal: "Đảo ngang",
  both: "Cả hai chiều",
};

const CONN_LABELS = {
  lan: "Wi-Fi / LAN",
  uart: "UART 9600",
  mock: "Giả lập",
};

const DAY_LABELS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"];

const state = {
  devices: [],
  activeDeviceId: null,
  activeTab: "control",
  telemetryHours: 24,
  telemetryPoints: [],
  schedules: [],
  timers: [],
  dialDragging: false,
  pendingTemp: null,
};

// ---------------- Helpers ----------------

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function showToast(msg, isError = false) {
  const box = $("#toast-container");
  const el = document.createElement("div");
  el.className = "toast" + (isError ? " toast-error" : "");
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s";
    setTimeout(() => el.remove(), 260);
  }, 3200);
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    let detail = `Lỗi HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

function getActiveDevice() {
  return state.devices.find((d) => d.id === state.activeDeviceId) || null;
}

function formatTemp(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return "--.-";
  return Number(val).toFixed(1);
}

function formatDuration(sec) {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  if (h > 0) return `${h}g ${String(m).padStart(2, "0")}p ${String(r).padStart(2, "0")}s`;
  return `${m}p ${String(r).padStart(2, "0")}s`;
}

// ---------------- Theme ----------------

function initTheme() {
  const saved = localStorage.getItem("comfee_theme") || "light";
  document.documentElement.setAttribute("data-theme", saved);
  updateThemeIcons(saved);

  $("#btn-theme-toggle").addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    const next = current === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("comfee_theme", next);
    updateThemeIcons(next);
  });
}

function updateThemeIcons(theme) {
  $("#theme-icon-sun").style.display = theme === "dark" ? "none" : "block";
  $("#theme-icon-moon").style.display = theme === "dark" ? "block" : "none";
}

// ---------------- Thermostat SVG Dial ----------------

const DIAL_CX = 130;
const DIAL_CY = 130;
const DIAL_R = 104;
const DIAL_START_DEG = 135; // bottom-left
const DIAL_SWEEP_DEG = 270; // clockwise to bottom-right (405 deg)
const MIN_TEMP = 16.0;
const MAX_TEMP = 30.0;

function polarToCartesian(cx, cy, r, angleDeg) {
  const rad = (angleDeg * Math.PI) / 180;
  return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
}

function describeArc(cx, cy, r, startDeg, endDeg) {
  const start = polarToCartesian(cx, cy, r, startDeg);
  const end = polarToCartesian(cx, cy, r, endDeg);
  const sweep = endDeg - startDeg;
  const largeArc = sweep > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

function initDialGraphics() {
  $("#dial-track").setAttribute("d", describeArc(DIAL_CX, DIAL_CY, DIAL_R, DIAL_START_DEG, DIAL_START_DEG + DIAL_SWEEP_DEG));

  const ticksGroup = $("#dial-ticks");
  ticksGroup.innerHTML = "";
  for (let t = MIN_TEMP; t <= MAX_TEMP; t += 1) {
    const frac = (t - MIN_TEMP) / (MAX_TEMP - MIN_TEMP);
    const deg = DIAL_START_DEG + frac * DIAL_SWEEP_DEG;
    const p1 = polarToCartesian(DIAL_CX, DIAL_CY, DIAL_R - 17, deg);
    const p2 = polarToCartesian(DIAL_CX, DIAL_CY, DIAL_R - 11, deg);
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", p1.x.toFixed(1));
    line.setAttribute("y1", p1.y.toFixed(1));
    line.setAttribute("x2", p2.x.toFixed(1));
    line.setAttribute("y2", p2.y.toFixed(1));
    line.setAttribute("class", "dial-tick");
    ticksGroup.appendChild(line);
  }
}

function renderDial(temp, indoorTemp) {
  const clamped = Math.max(MIN_TEMP, Math.min(MAX_TEMP, Number(temp) || 25.0));
  const frac = (clamped - MIN_TEMP) / (MAX_TEMP - MIN_TEMP);
  const endDeg = DIAL_START_DEG + Math.max(0.01, frac) * DIAL_SWEEP_DEG;
  $("#dial-progress").setAttribute("d", describeArc(DIAL_CX, DIAL_CY, DIAL_R, DIAL_START_DEG, endDeg));

  const thumb = polarToCartesian(DIAL_CX, DIAL_CY, DIAL_R, DIAL_START_DEG + frac * DIAL_SWEEP_DEG);
  $("#dial-thumb").setAttribute("cx", thumb.x.toFixed(2));
  $("#dial-thumb").setAttribute("cy", thumb.y.toFixed(2));

  $("#dial-temp-value").innerHTML = `${clamped.toFixed(1)}<span class="unit">°C</span>`;
  $("#thermostat-dial").setAttribute("aria-valuenow", clamped.toFixed(1));

  if (indoorTemp !== null && indoorTemp !== undefined) {
    const diff = indoorTemp - clamped;
    const sign = diff > 0.1 ? "+" : "";
    const diffLabel = Math.abs(diff) < 0.2 ? "Đạt mục tiêu" : `Chênh ${sign}${diff.toFixed(1)}°C`;
    $("#dial-delta-text").textContent = `Phòng ${formatTemp(indoorTemp)}°C · ${diffLabel}`;
  } else {
    $("#dial-delta-text").textContent = "Chưa có cảm biến phòng";
  }
}

function tempFromPointerEvent(evt) {
  const rect = $("#dial-svg").getBoundingClientRect();
  const clientX = evt.touches ? evt.touches[0].clientX : evt.clientX;
  const clientY = evt.touches ? evt.touches[0].clientY : evt.clientY;
  const x = ((clientX - rect.left) / rect.width) * 260 - DIAL_CX;
  const y = ((clientY - rect.top) / rect.height) * 260 - DIAL_CY;
  let deg = (Math.atan2(y, x) * 180) / Math.PI;
  if (deg < 0) deg += 360;
  let rel = deg - DIAL_START_DEG;
  if (rel < 0) rel += 360;
  // Dead zone at bottom (270..360)
  if (rel > DIAL_SWEEP_DEG) {
    rel = rel > DIAL_SWEEP_DEG + (360 - DIAL_SWEEP_DEG) / 2 ? 0 : DIAL_SWEEP_DEG;
  }
  const frac = Math.max(0, Math.min(1, rel / DIAL_SWEEP_DEG));
  const rawTemp = MIN_TEMP + frac * (MAX_TEMP - MIN_TEMP);
  return Math.round(rawTemp * 2) / 2;
}

function bindDialEvents() {
  const dial = $("#thermostat-dial");

  const onMove = (evt) => {
    if (!state.dialDragging) return;
    evt.preventDefault();
    const dev = getActiveDevice();
    if (!dev) return;
    const t = tempFromPointerEvent(evt);
    state.pendingTemp = t;
    renderDial(t, dev.state.indoor_temperature);
  };

  const onEnd = () => {
    if (!state.dialDragging) return;
    state.dialDragging = false;
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onEnd);
    window.removeEventListener("touchmove", onMove);
    window.removeEventListener("touchend", onEnd);
    if (state.pendingTemp !== null) {
      const target = state.pendingTemp;
      state.pendingTemp = null;
      sendControl({ target_temperature: target });
    }
  };

  const onStart = (evt) => {
    const dev = getActiveDevice();
    if (!dev) return;
    state.dialDragging = true;
    const t = tempFromPointerEvent(evt);
    state.pendingTemp = t;
    renderDial(t, dev.state.indoor_temperature);
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onEnd);
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onEnd);
  };

  dial.addEventListener("mousedown", onStart);
  dial.addEventListener("touchstart", onStart, { passive: true });
  dial.addEventListener("keydown", (e) => {
    const dev = getActiveDevice();
    if (!dev) return;
    if (e.key === "ArrowUp" || e.key === "ArrowRight") {
      e.preventDefault();
      stepTemp(0.5);
    } else if (e.key === "ArrowDown" || e.key === "ArrowLeft") {
      e.preventDefault();
      stepTemp(-0.5);
    }
  });
}

function stepTemp(delta) {
  const dev = getActiveDevice();
  if (!dev) return;
  const next = Math.max(MIN_TEMP, Math.min(MAX_TEMP, Math.round((dev.state.target_temperature + delta) * 2) / 2));
  if (next !== dev.state.target_temperature) {
    sendControl({ target_temperature: next });
  }
}

// ---------------- Render Devices & Active Control View ----------------

function renderDeviceList() {
  const list = $("#device-list");
  $("#device-count").textContent = String(state.devices.length);
  list.innerHTML = "";

  if (state.devices.length === 0) {
    $("#empty-state").hidden = false;
    $("#device-workspace").hidden = true;
    return;
  }

  $("#empty-state").hidden = true;
  $("#device-workspace").hidden = false;

  if (!state.activeDeviceId || !state.devices.some((d) => d.id === state.activeDeviceId)) {
    state.activeDeviceId = state.devices[0].id;
  }

  state.devices.forEach((dev) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "device-item" + (dev.id === state.activeDeviceId ? " active" : "");
    btn.setAttribute("role", "option");
    btn.setAttribute("aria-selected", String(dev.id === state.activeDeviceId));
    const indoorStr = dev.state.indoor_temperature !== null ? `${formatTemp(dev.state.indoor_temperature)}°C` : `${formatTemp(dev.state.target_temperature)}°C`;
    const statusText = dev.state.power ? `${MODE_LABELS[dev.state.mode] || dev.state.mode} · ${formatTemp(dev.state.target_temperature)}°` : "Đang tắt";

    btn.innerHTML = `
      <div class="device-item-top">
        <span class="device-item-name">${escapeHtml(dev.name)}</span>
        <span class="device-item-temp mono">${indoorStr}</span>
      </div>
      <div class="device-item-meta">
        <span class="device-item-room">
          <i class="power-dot ${dev.state.power ? "on" : ""}"></i>
          ${escapeHtml(dev.room)}
        </span>
        <span>${statusText}</span>
      </div>
    `;
    btn.addEventListener("click", () => selectDevice(dev.id));
    list.appendChild(btn);
  });

  renderActiveDevice();
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderActiveDevice() {
  const dev = getActiveDevice();
  if (!dev) return;
  const st = dev.state;

  // Apply thermal theme to body
  document.body.setAttribute("data-mode", st.mode || "cool");
  document.body.setAttribute("data-power", st.power ? "on" : "off");

  $("#active-device-name").textContent = dev.name;

  const badge = $("#active-conn-badge");
  badge.className = `badge badge-${dev.connection_type}`;
  badge.textContent = CONN_LABELS[dev.connection_type] || dev.connection_type;

  const onlineBadge = $("#active-online-badge");
  onlineBadge.className = `status-pill ${st.online ? "status-online" : "status-offline"}`;
  onlineBadge.textContent = st.online ? "Trực tuyến" : "Mất kết nối";

  let connDetail = `${dev.room}`;
  if (dev.connection_type === "lan") {
    connDetail += ` · IP ${dev.ip || "?"}:${dev.port} (V${dev.protocol_version})`;
  } else if (dev.connection_type === "uart") {
    connDetail += ` · Cổng ${dev.serial_port || "?"} (${dev.baudrate} 8N1)`;
  } else {
    connDetail += " · Mô phỏng nhiệt & khung UART thật";
  }
  $("#active-device-meta").textContent = connDetail;

  // Power & Hero caption
  const powerBtn = $("#btn-power-toggle");
  powerBtn.classList.toggle("is-on", Boolean(st.power));
  powerBtn.setAttribute("aria-pressed", String(Boolean(st.power)));
  $("#power-switch-text").textContent = st.power ? "Đang bật" : "Đang tắt";
  $("#hero-mode-caption").textContent = st.power
    ? `Chế độ ${MODE_LABELS[st.mode] || st.mode}`
    : "Máy lạnh đang ở trạng thái tắt";

  if (!state.dialDragging) {
    renderDial(st.target_temperature, st.indoor_temperature);
  }

  $("#metric-indoor").textContent = `${formatTemp(st.indoor_temperature)}°C`;
  $("#metric-outdoor").textContent = `${formatTemp(st.outdoor_temperature)}°C`;
  $("#metric-fan").textContent = FAN_LABELS[st.fan_speed] || st.fan_speed;

  // Mode, Fan, Swing active states
  $$("#mode-selector .mode-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === st.mode));
  $$("#fan-selector .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.fan === st.fan_speed));
  $$("#swing-selector .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.swing === st.swing_mode));

  // Feature toggles
  $$(".feature-toggle").forEach((b) => {
    const key = b.dataset.feature;
    b.classList.toggle("active", Boolean(st[key]));
  });

  // Live UART frames
  $("#live-tx-hex").textContent = st.last_tx_hex || "Chưa có gói TX nào";
  $("#live-rx-hex").textContent = st.last_rx_hex || "Chưa có gói RX nào";
}

async function selectDevice(deviceId) {
  state.activeDeviceId = deviceId;
  renderDeviceList();
  await Promise.all([loadAutomations(), loadTelemetry()]);
}

// ---------------- Control API ----------------

async function loadDevices() {
  try {
    state.devices = await api("/api/devices");
    renderDeviceList();
  } catch (err) {
    showToast(err.message, true);
  }
}

async function sendControl(patch) {
  const dev = getActiveDevice();
  if (!dev) return;
  try {
    const updated = await api(`/api/devices/${dev.id}/control`, {
      method: "POST",
      body: JSON.stringify(patch),
    });
    const idx = state.devices.findIndex((d) => d.id === updated.id);
    if (idx >= 0) state.devices[idx] = updated;
    renderDeviceList();
    if (state.activeTab === "telemetry") {
      loadTelemetry();
    }
  } catch (err) {
    showToast(err.message, true);
  }
}

async function refreshActiveDevice() {
  const dev = getActiveDevice();
  if (!dev) return;
  const btn = $("#btn-refresh-device");
  btn.disabled = true;
  try {
    const updated = await api(`/api/devices/${dev.id}/refresh`, { method: "POST" });
    const idx = state.devices.findIndex((d) => d.id === updated.id);
    if (idx >= 0) state.devices[idx] = updated;
    renderDeviceList();
    if (state.activeTab === "telemetry") await loadTelemetry();
    showToast("Đã cập nhật trạng thái mới nhất");
  } catch (err) {
    showToast(err.message, true);
  } finally {
    btn.disabled = false;
  }
}

// ---------------- Automations (Timers & Schedules) ----------------

async function loadAutomations() {
  const dev = getActiveDevice();
  if (!dev) return;
  try {
    const [schedules, timers] = await Promise.all([
      api(`/api/schedules?device_id=${dev.id}`),
      api(`/api/timers?device_id=${dev.id}`),
    ]);
    state.schedules = schedules;
    state.timers = timers;
    renderTimers();
    renderSchedules();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderTimers() {
  const list = $("#timers-list");
  const banner = $("#active-timer-banner");
  list.innerHTML = "";

  if (!state.timers.length) {
    banner.hidden = true;
    list.innerHTML = `<div class="card-hint">Không có hẹn giờ đếm ngược nào đang chạy.</div>`;
    return;
  }

  const first = state.timers[0];
  banner.hidden = false;
  const actionStr = first.action_power
    ? `Bật (${MODE_LABELS[first.action_mode] || "Lạnh"} ${first.action_target_temp || 26}°C)`
    : "Tắt máy lạnh";
  $("#timer-banner-label").textContent = `Hẹn giờ: ${actionStr} sau ${formatDuration(first.remaining_seconds)}`;

  state.timers.forEach((t) => {
    const label = t.action_power
      ? `Bật · ${MODE_LABELS[t.action_mode] || "Làm lạnh"} ${t.action_target_temp ? t.action_target_temp + "°C" : ""}`
      : "Tắt máy lạnh";
    const row = document.createElement("div");
    row.className = "list-card";
    row.innerHTML = `
      <div>
        <div class="list-card-title">${escapeHtml(label)}</div>
        <div class="list-card-sub mono">Còn lại: ${formatDuration(t.remaining_seconds)}</div>
      </div>
      <button type="button" class="btn-sm btn-ghost-danger">Hủy</button>
    `;
    row.querySelector("button").addEventListener("click", () => cancelTimer(t.id));
    list.appendChild(row);
  });
}

async function cancelTimer(timerId) {
  try {
    await api(`/api/timers/${timerId}`, { method: "DELETE" });
    showToast("Đã hủy hẹn giờ");
    await loadAutomations();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderSchedules() {
  const list = $("#schedules-list");
  list.innerHTML = "";

  if (!state.schedules.length) {
    list.innerHTML = `<div class="card-hint">Chưa có lịch chạy tự động cho máy lạnh này.</div>`;
    return;
  }

  state.schedules.forEach((s) => {
    const daysText =
      s.days_of_week.length === 7
        ? "Hàng ngày"
        : s.days_of_week.map((d) => DAY_LABELS[d]).join(", ");
    const actionParts = [s.action_power ? "Bật" : "Tắt"];
    if (s.action_power) {
      if (s.action_mode) actionParts.push(MODE_LABELS[s.action_mode] || s.action_mode);
      if (s.action_target_temp) actionParts.push(`${s.action_target_temp}°C`);
      if (s.action_fan_speed) actionParts.push(FAN_LABELS[s.action_fan_speed] || s.action_fan_speed);
      if (s.action_sleep) actionParts.push("Ngủ êm");
      if (s.action_eco) actionParts.push("ECO");
    }

    const row = document.createElement("div");
    row.className = "list-card";
    row.innerHTML = `
      <div>
        <div class="list-card-title"><span class="mono">${escapeHtml(s.time_hm)}</span> · ${escapeHtml(s.name)}</div>
        <div class="list-card-sub">${daysText} — ${actionParts.join(" · ")}</div>
      </div>
      <div style="display:flex;align-items:center;gap:8px">
        <button type="button" class="switch-pill ${s.enabled ? "on" : ""}" aria-label="Bật/tắt lịch"></button>
        <button type="button" class="btn-sm btn-ghost-danger">Xóa</button>
      </div>
    `;
    const [toggleBtn, delBtn] = row.querySelectorAll("button");
    toggleBtn.addEventListener("click", async () => {
      try {
        await api(`/api/schedules/${s.id}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: !s.enabled }),
        });
        await loadAutomations();
      } catch (err) {
        showToast(err.message, true);
      }
    });
    delBtn.addEventListener("click", async () => {
      try {
        await api(`/api/schedules/${s.id}`, { method: "DELETE" });
        showToast("Đã xóa lịch chạy");
        await loadAutomations();
      } catch (err) {
        showToast(err.message, true);
      }
    });
    list.appendChild(row);
  });
}

// ---------------- Telemetry Chart (Crisp Interactive SVG) ----------------

async function loadTelemetry() {
  const dev = getActiveDevice();
  if (!dev) return;
  try {
    state.telemetryPoints = await api(`/api/devices/${dev.id}/telemetry?hours=${state.telemetryHours}`);
    renderTelemetryChart();
  } catch (err) {
    showToast(err.message, true);
  }
}

function renderTelemetryChart() {
  const pts = state.telemetryPoints;
  const svg = $("#temp-chart-svg");
  const tooltip = $("#chart-tooltip");
  tooltip.hidden = true;

  if (!pts.length) {
    svg.innerHTML = `<text x="430" y="160" text-anchor="middle" fill="currentColor" opacity="0.55" font-size="14">Chưa có dữ liệu nhiệt độ trong khung giờ này</text>`;
    $("#kpi-indoor").textContent = "-- / -- °C";
    $("#kpi-indoor-range").textContent = "-- – -- °C";
    $("#kpi-outdoor").textContent = "-- / -- °C";
    $("#kpi-runtime").textContent = "--%";
    return;
  }

  // Compute KPIs
  const indoors = pts.map((p) => p.indoor_temp).filter((v) => v !== null && v !== undefined);
  const outdoors = pts.map((p) => p.outdoor_temp).filter((v) => v !== null && v !== undefined);
  const avg = (arr) => (arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : null);

  if (indoors.length) {
    $("#kpi-indoor").textContent = `${indoors[indoors.length - 1].toFixed(1)} / ${avg(indoors).toFixed(1)} °C`;
    $("#kpi-indoor-range").textContent = `${Math.min(...indoors).toFixed(1)} – ${Math.max(...indoors).toFixed(1)} °C`;
  } else {
    $("#kpi-indoor").textContent = "-- / -- °C";
    $("#kpi-indoor-range").textContent = "-- – -- °C";
  }

  if (outdoors.length) {
    $("#kpi-outdoor").textContent = `${avg(outdoors).toFixed(1)} / ${Math.max(...outdoors).toFixed(1)} °C`;
  } else {
    $("#kpi-outdoor").textContent = "-- / -- °C";
  }

  const runtimePct = Math.round((pts.filter((p) => p.power).length / pts.length) * 100);
  $("#kpi-runtime").textContent = `${runtimePct}%`;

  // Plot geometry
  const W = 860;
  const H = 320;
  const pad = { top: 20, right: 24, bottom: 42, left: 48 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const allVals = [];
  pts.forEach((p) => {
    if (p.indoor_temp !== null) allVals.push(p.indoor_temp);
    if (p.outdoor_temp !== null) allVals.push(p.outdoor_temp);
    if (p.target_temp !== null) allVals.push(p.target_temp);
  });
  const minVal = Math.floor((allVals.length ? Math.min(...allVals) : 16) - 1.5);
  const maxVal = Math.ceil((allVals.length ? Math.max(...allVals) : 36) + 1.5);
  const span = Math.max(4, maxVal - minVal);

  const xOf = (i) => pad.left + (pts.length === 1 ? plotW / 2 : (i / (pts.length - 1)) * plotW);
  const yOf = (v) => pad.top + ((maxVal - v) / span) * plotH;

  let html = "";

  // Horizontal grid lines & Y axis labels
  const steps = 5;
  for (let i = 0; i <= steps; i++) {
    const val = minVal + (span * i) / steps;
    const y = yOf(val);
    html += `<line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${W - pad.right}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-width="1" />`;
    html += `<text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="var(--text-muted)" font-size="11" font-family="var(--font-mono)">${val.toFixed(0)}°</text>`;
  }

  // Power-on activity bars along bottom
  const barW = Math.max(4, plotW / Math.max(1, pts.length));
  pts.forEach((p, i) => {
    if (p.power) {
      const x = xOf(i) - barW / 2;
      html += `<rect x="${Math.max(pad.left, x).toFixed(1)}" y="${H - pad.bottom - 10}" width="${barW.toFixed(1)}" height="10" fill="rgba(2, 132, 199, 0.25)" />`;
    }
  });

  // Helper to build SVG path
  const buildPath = (getter) => {
    let d = "";
    pts.forEach((p, i) => {
      const v = getter(p);
      if (v === null || v === undefined) return;
      d += `${d ? " L " : "M "}${xOf(i).toFixed(1)} ${yOf(v).toFixed(1)}`;
    });
    return d;
  };

  // Indoor subtle area fill
  const indoorPath = buildPath((p) => p.indoor_temp);
  if (indoorPath && indoors.length > 1) {
    const firstIdx = pts.findIndex((p) => p.indoor_temp !== null);
    let lastIdx = pts.length - 1;
    while (lastIdx > 0 && pts[lastIdx].indoor_temp === null) lastIdx--;
    const areaD = `${indoorPath} L ${xOf(lastIdx).toFixed(1)} ${H - pad.bottom} L ${xOf(firstIdx).toFixed(1)} ${H - pad.bottom} Z`;
    html += `<path d="${areaD}" fill="rgba(2, 132, 199, 0.09)" />`;
  }

  const targetPath = buildPath((p) => p.target_temp);
  const outdoorPath = buildPath((p) => p.outdoor_temp);

  if (targetPath) {
    html += `<path d="${targetPath}" fill="none" stroke="#059669" stroke-width="2" stroke-dasharray="6 4" />`;
  }
  if (outdoorPath) {
    html += `<path d="${outdoorPath}" fill="none" stroke="#ea580c" stroke-width="2.2" stroke-linejoin="round" />`;
  }
  if (indoorPath) {
    html += `<path d="${indoorPath}" fill="none" stroke="#0284c7" stroke-width="2.6" stroke-linejoin="round" />`;
  }

  // X axis labels (~6 evenly spaced)
  const labelCount = Math.min(6, pts.length);
  for (let k = 0; k < labelCount; k++) {
    const idx = labelCount === 1 ? 0 : Math.round((k * (pts.length - 1)) / (labelCount - 1));
    const dt = new Date(pts[idx].timestamp);
    const label =
      state.telemetryHours > 24
        ? `${dt.getDate()}/${dt.getMonth() + 1} ${String(dt.getHours()).padStart(2, "0")}:00`
        : `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
    html += `<text x="${xOf(idx).toFixed(1)}" y="${H - 14}" text-anchor="middle" fill="var(--text-muted)" font-size="11" font-family="var(--font-mono)">${label}</text>`;
  }

  // Crosshair line + interactive overlay
  html += `<line id="chart-crosshair" x1="0" y1="${pad.top}" x2="0" y2="${H - pad.bottom}" stroke="var(--text-muted)" stroke-dasharray="3 3" stroke-width="1" style="display:none" />`;
  html += `<rect id="chart-hit-area" x="${pad.left}" y="${pad.top}" width="${plotW}" height="${plotH}" fill="transparent" style="cursor:crosshair" />`;

  svg.innerHTML = html;

  const hit = $("#chart-hit-area");
  const crosshair = $("#chart-crosshair");

  const handleHover = (evt) => {
    const rect = svg.getBoundingClientRect();
    const relX = ((evt.clientX - rect.left) / rect.width) * W;
    const norm = Math.max(0, Math.min(1, (relX - pad.left) / plotW));
    const idx = Math.round(norm * (pts.length - 1));
    const p = pts[idx];
    const cx = xOf(idx);

    crosshair.setAttribute("x1", cx.toFixed(1));
    crosshair.setAttribute("x2", cx.toFixed(1));
    crosshair.style.display = "block";

    const dt = new Date(p.timestamp);
    const timeStr = dt.toLocaleString("vi-VN", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit" });

    tooltip.hidden = false;
    tooltip.innerHTML = `
      <div class="mono" style="font-weight:700;margin-bottom:4px">${timeStr}</div>
      <div>Phòng: <strong class="mono">${formatTemp(p.indoor_temp)}°C</strong></div>
      <div>Ngoài trời: <strong class="mono">${formatTemp(p.outdoor_temp)}°C</strong></div>
      <div>Đặt: <strong class="mono">${formatTemp(p.target_temp)}°C</strong> · ${p.power ? "Bật" : "Tắt"}</div>
    `;
    const leftPct = (cx / W) * 100;
    tooltip.style.left = leftPct > 68 ? `calc(${leftPct}% - 178px)` : `calc(${leftPct}% + 12px)`;
    tooltip.style.top = "14px";
  };

  hit.addEventListener("mousemove", handleHover);
  hit.addEventListener("mouseleave", () => {
    crosshair.style.display = "none";
    tooltip.hidden = true;
  });
}

// ---------------- UART Protocol Lab ----------------

async function inspectHexFrame(hexStr) {
  const out = $("#inspect-result");
  try {
    const res = await api("/api/protocol/inspect", {
      method: "POST",
      body: JSON.stringify({ hex_string: hexStr }),
    });
    out.hidden = false;

    const pill = (ok, text) => `<span class="check-pill ${ok ? "check-ok" : "check-fail"}">${ok ? "✓" : "✕"} ${text}</span>`;
    let html = `
      <div class="check-badges">
        ${pill(res.valid, res.valid ? "Khung hợp lệ" : "Khung lỗi")}
        ${res.xor_valid !== null ? pill(res.xor_valid, "Byte 3 XOR") : ""}
        ${res.crc8_valid !== null ? pill(res.crc8_valid, `CRC-8 (${res.crc8_actual})`) : ""}
        ${res.checksum_valid !== null ? pill(res.checksum_valid, `Checksum (${res.checksum_actual})`) : ""}
      </div>
    `;
    if (res.errors.length) {
      html += `<div style="color:var(--danger);font-size:0.82rem;margin-bottom:8px">${res.errors.map(escapeHtml).join("<br/>")}</div>`;
    }
    html += `
      <table class="inspect-table">
        <tr><th>Tổng độ dài</th><td class="mono">${res.length_total} byte (Byte 1 = ${res.length_field ?? "—"})</td></tr>
        <tr><th>Loại thiết bị</th><td class="mono">${escapeHtml(res.device_type || "—")}</td></tr>
        <tr><th>Loại lệnh (Byte 9)</th><td>${escapeHtml(res.command_type || "—")}</td></tr>
        <tr><th>Loại dữ liệu (Byte 10)</th><td>${escapeHtml(res.payload_type || "—")}</td></tr>
      </table>
    `;

    if (res.decoded_state) {
      const d = res.decoded_state;
      html += `
        <div class="sub-list-head" style="margin-top:12px">Giải mã trạng thái C0</div>
        <table class="inspect-table">
          <tr><th>Nguồn</th><td><strong>${d.power ? "Bật (ON)" : "Tắt (OFF)"}</strong></td></tr>
          <tr><th>Chế độ</th><td>${MODE_LABELS[d.mode] || d.mode}</td></tr>
          <tr><th>Nhiệt độ đặt</th><td class="mono">${d.target_temperature}°C</td></tr>
          <tr><th>Quạt</th><td>${FAN_LABELS[d.fan_speed] || d.fan_speed} (raw ${d.fan_speed_raw})</td></tr>
          <tr><th>Đảo gió</th><td>${SWING_LABELS[d.swing_mode] || d.swing_mode}</td></tr>
          <tr><th>Nhiệt độ phòng / Ngoài trời</th><td class="mono">${formatTemp(d.indoor_temperature)}°C / ${formatTemp(d.outdoor_temperature)}°C</td></tr>
          <tr><th>ECO / Turbo / Ngủ</th><td>${d.eco ? "ECO " : ""}${d.turbo ? "Turbo " : ""}${d.sleep ? "Ngủ êm" : ""}${!d.eco && !d.turbo && !d.sleep ? "Không" : ""}</td></tr>
        </table>
      `;
    }

    out.innerHTML = html;
  } catch (err) {
    showToast(err.message, true);
  }
}

// ---------------- Modals: Add / Discover / Edit ----------------

function openAddModal(defaultTab = "discover") {
  $("#device-modal").hidden = false;
  switchModalTab(defaultTab);
  scanSerialPorts();
}

function closeAddModal() {
  $("#device-modal").hidden = true;
}

function switchModalTab(name) {
  $$("#modal-tabs .mtab").forEach((b) => b.classList.toggle("active", b.dataset.mtab === name));
  $$(".mtab-panel").forEach((p) => p.classList.toggle("active", p.id === `mtab-${name}`));
}

async function scanSerialPorts() {
  const select = $("#uart-port-select");
  try {
    const ports = await api("/api/serial-ports");
    select.innerHTML = "";
    if (!ports.length) {
      select.innerHTML = `<option value="">Không tìm thấy cổng Serial</option>`;
      return;
    }
    ports.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.device;
      opt.textContent = `${p.device} — ${p.description}`;
      select.appendChild(opt);
    });
  } catch (_) {
    select.innerHTML = `<option value="">Không quét được cổng</option>`;
  }
}

function openEditModal() {
  const dev = getActiveDevice();
  if (!dev) return;
  $("#edit-name").value = dev.name;
  $("#edit-room").value = dev.room;
  $("#edit-conn-type").value = dev.connection_type;
  $("#edit-ip").value = dev.ip || "";
  $("#edit-port").value = dev.port || 6444;
  $("#edit-dev-id").value = dev.device_id || "";
  $("#edit-proto").value = String(dev.protocol_version || 3);
  $("#edit-token").value = dev.token || "";
  $("#edit-key").value = dev.key || "";
  $("#edit-serial-port").value = dev.serial_port || "";
  $("#edit-baudrate").value = dev.baudrate || 9600;
  toggleEditGroups(dev.connection_type);
  $("#edit-modal").hidden = false;
}

function toggleEditGroups(connType) {
  $("#edit-lan-group").hidden = connType !== "lan";
  $("#edit-uart-group").hidden = connType !== "uart";
}

// ---------------- Event Wiring ----------------

function bindEvents() {
  // Primary tabs
  $$(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeTab = btn.dataset.tab;
      $$(".tab-btn").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${state.activeTab}`));
      if (state.activeTab === "telemetry") loadTelemetry();
      if (state.activeTab === "automation") loadAutomations();
    });
  });

  // Topbar actions
  $("#btn-refresh-device").addEventListener("click", refreshActiveDevice);
  $("#btn-edit-device").addEventListener("click", openEditModal);
  $("#btn-delete-device").addEventListener("click", async () => {
    const dev = getActiveDevice();
    if (!dev) return;
    if (!confirm(`Xóa máy lạnh "${dev.name}" cùng lịch chạy và biểu đồ nhiệt độ của nó?`)) return;
    try {
      await api(`/api/devices/${dev.id}`, { method: "DELETE" });
      showToast("Đã xóa thiết bị");
      state.activeDeviceId = null;
      await loadDevices();
      if (state.activeDeviceId) await Promise.all([loadAutomations(), loadTelemetry()]);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Power & Temp controls
  $("#btn-power-toggle").addEventListener("click", () => {
    const dev = getActiveDevice();
    if (!dev) return;
    sendControl({ power: !dev.state.power });
  });
  $("#btn-temp-down").addEventListener("click", () => stepTemp(-0.5));
  $("#btn-temp-up").addEventListener("click", () => stepTemp(0.5));
  $$(".temp-presets .preset-chip").forEach((chip) => {
    chip.addEventListener("click", () => sendControl({ target_temperature: Number(chip.dataset.temp) }));
  });

  // Mode, Fan, Swing, Feature buttons
  $$("#mode-selector .mode-btn").forEach((b) => {
    b.addEventListener("click", () => sendControl({ mode: b.dataset.mode, power: true }));
  });
  $$("#fan-selector .seg-btn").forEach((b) => {
    b.addEventListener("click", () => sendControl({ fan_speed: b.dataset.fan }));
  });
  $$("#swing-selector .seg-btn").forEach((b) => {
    b.addEventListener("click", () => sendControl({ swing_mode: b.dataset.swing }));
  });
  $$(".feature-toggle").forEach((b) => {
    b.addEventListener("click", () => {
      const dev = getActiveDevice();
      if (!dev) return;
      const key = b.dataset.feature;
      sendControl({ [key]: !dev.state[key] });
    });
  });

  // Banner timer cancel
  $("#btn-cancel-banner-timer").addEventListener("click", () => {
    if (state.timers[0]) cancelTimer(state.timers[0].id);
  });

  // Countdown timer form
  $("#timer-action").addEventListener("change", (e) => {
    $("#timer-on-options").hidden = e.target.value !== "on";
  });
  $$(".quick-minutes .preset-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("#timer-minutes").value = btn.dataset.mins;
    });
  });
  $("#timer-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const dev = getActiveDevice();
    if (!dev) return;
    const isOn = $("#timer-action").value === "on";
    const payload = {
      device_id: dev.id,
      action_power: isOn,
      duration_minutes: Number($("#timer-minutes").value),
      action_mode: isOn ? $("#timer-mode").value : null,
      action_target_temp: isOn ? Number($("#timer-temp").value) : null,
    };
    try {
      await api("/api/timers", { method: "POST", body: JSON.stringify(payload) });
      showToast("Đã đặt hẹn giờ thành công");
      await loadAutomations();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Schedule drawer & form
  $("#btn-toggle-schedule-form").addEventListener("click", () => {
    $("#schedule-form").hidden = !$("#schedule-form").hidden;
  });
  $("#btn-cancel-schedule").addEventListener("click", () => {
    $("#schedule-form").hidden = true;
  });
  $("#sched-power").addEventListener("change", (e) => {
    const isOff = e.target.value === "off";
    $$(".sched-on-only").forEach((el) => (el.hidden = isOff));
  });
  $$("#sched-days .day-chip").forEach((chip) => {
    chip.addEventListener("click", () => chip.classList.toggle("active"));
  });
  $("#schedule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const dev = getActiveDevice();
    if (!dev) return;
    const days = $$("#sched-days .day-chip.active").map((c) => Number(c.dataset.day));
    if (!days.length) {
      showToast("Hãy chọn ít nhất một ngày trong tuần", true);
      return;
    }
    const isOn = $("#sched-power").value === "on";
    const payload = {
      device_id: dev.id,
      name: $("#sched-name").value.trim(),
      time_hm: $("#sched-time").value,
      days_of_week: days,
      enabled: true,
      action_power: isOn,
      action_mode: isOn ? $("#sched-mode").value : null,
      action_target_temp: isOn ? Number($("#sched-temp").value) : null,
      action_fan_speed: isOn ? $("#sched-fan").value : null,
      action_sleep: isOn ? $("#sched-sleep").checked : null,
      action_eco: isOn ? $("#sched-eco").checked : null,
    };
    try {
      await api("/api/schedules", { method: "POST", body: JSON.stringify(payload) });
      $("#schedule-form").reset();
      $("#schedule-form").hidden = true;
      showToast("Đã lưu lịch chạy tự động");
      await loadAutomations();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Telemetry range buttons
  $$("#telemetry-range .range-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.telemetryHours = Number(btn.dataset.hours);
      $$("#telemetry-range .range-btn").forEach((b) => b.classList.toggle("active", b === btn));
      loadTelemetry();
    });
  });

  // Protocol lab
  $("#btn-inspect-tx").addEventListener("click", () => {
    const hex = $("#live-tx-hex").textContent;
    if (hex && hex.startsWith("AA")) {
      $("#inspect-hex-input").value = hex;
      inspectHexFrame(hex);
    }
  });
  $("#btn-inspect-rx").addEventListener("click", () => {
    const hex = $("#live-rx-hex").textContent;
    if (hex && hex.startsWith("AA")) {
      $("#inspect-hex-input").value = hex;
      inspectHexFrame(hex);
    }
  });
  $("#btn-load-query-sample").addEventListener("click", async () => {
    const dev = getActiveDevice();
    const data = await api(`/api/protocol/sample-frames${dev ? `?device_id=${dev.id}` : ""}`);
    $("#inspect-hex-input").value = data.query_status_hex;
    inspectHexFrame(data.query_status_hex);
  });
  $("#btn-load-control-sample").addEventListener("click", async () => {
    const dev = getActiveDevice();
    const data = await api(`/api/protocol/sample-frames${dev ? `?device_id=${dev.id}` : ""}`);
    const hex = data.current_control_hex || data.query_status_hex;
    $("#inspect-hex-input").value = hex;
    inspectHexFrame(hex);
  });
  $("#inspect-form").addEventListener("submit", (e) => {
    e.preventDefault();
    inspectHexFrame($("#inspect-hex-input").value);
  });

  // Add Device Modal
  $("#btn-open-add-modal").addEventListener("click", () => openAddModal("discover"));
  $("#btn-empty-add").addEventListener("click", () => openAddModal("mock"));
  $("#btn-close-modal").addEventListener("click", closeAddModal);
  $("#device-modal").addEventListener("click", (e) => {
    if (e.target === $("#device-modal")) closeAddModal();
  });
  $$("#modal-tabs .mtab").forEach((b) => {
    b.addEventListener("click", () => switchModalTab(b.dataset.mtab));
  });
  $("#btn-scan-serial").addEventListener("click", scanSerialPorts);

  // Discover LAN
  $("#discover-lan-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#btn-run-discover");
    const box = $("#discover-results");
    btn.disabled = true;
    btn.textContent = "Đang dò tìm trên mạng Wi-Fi...";
    box.innerHTML = "";
    try {
      const found = await api("/api/discover/lan", {
        method: "POST",
        body: JSON.stringify({
          target: $("#disc-target").value.trim() || "255.255.255.255",
          timeout: Number($("#disc-timeout").value) || 4,
          account: $("#disc-account").value.trim() || null,
          password: $("#disc-password").value || null,
        }),
      });
      if (!found.length) {
        box.innerHTML = `<div class="card-hint">Không phát hiện máy lạnh Comfee/Midea nào trong mạng này. Hãy chắc chắn máy lạnh và máy chủ cùng mạng Wi-Fi, hoặc thêm thủ công / tạo máy giả lập.</div>`;
        return;
      }
      found.forEach((d) => {
        const card = document.createElement("div");
        card.className = "list-card";
        card.innerHTML = `
          <div>
            <div class="list-card-title">${escapeHtml(d.name)} (V${d.protocol_version})</div>
            <div class="list-card-sub mono">IP: ${escapeHtml(d.ip)}:${d.port} · ID: ${escapeHtml(d.device_id)} ${d.token ? "· Có Token" : ""}</div>
          </div>
          <button type="button" class="btn-primary btn-sm">Thêm máy</button>
        `;
        card.querySelector("button").addEventListener("click", async () => {
          try {
            const created = await api("/api/devices", {
              method: "POST",
              body: JSON.stringify({
                name: d.name,
                room: "Phòng mới",
                connection_type: "lan",
                ip: d.ip,
                port: d.port,
                device_id: d.device_id,
                protocol_version: d.protocol_version,
                token: d.token,
                key: d.key,
              }),
            });
            closeAddModal();
            showToast(`Đã thêm ${created.name}`);
            await loadDevices();
            await selectDevice(created.id);
          } catch (err) {
            showToast(err.message, true);
          }
        });
        box.appendChild(card);
      });
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Bắt đầu dò máy trên Wi-Fi";
    }
  });

  // Add UART
  $("#add-uart-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const port = $("#uart-port-manual").value.trim() || $("#uart-port-select").value;
    if (!port) {
      showToast("Hãy chọn hoặc nhập đường dẫn cổng Serial (ví dụ /dev/ttyUSB0)", true);
      return;
    }
    try {
      const created = await api("/api/devices", {
        method: "POST",
        body: JSON.stringify({
          name: $("#uart-name").value.trim(),
          room: $("#uart-room").value.trim(),
          connection_type: "uart",
          serial_port: port,
          baudrate: Number($("#uart-baudrate").value) || 9600,
        }),
      });
      e.target.reset();
      closeAddModal();
      showToast(`Đã thêm máy UART: ${created.name}`);
      await loadDevices();
      await selectDevice(created.id);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Add Manual LAN
  $("#add-lan-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const created = await api("/api/devices", {
        method: "POST",
        body: JSON.stringify({
          name: $("#lan-name").value.trim(),
          room: $("#lan-room").value.trim(),
          connection_type: "lan",
          ip: $("#lan-ip").value.trim(),
          port: Number($("#lan-port").value) || 6444,
          device_id: $("#lan-device-id").value.trim(),
          protocol_version: Number($("#lan-version").value) || 3,
          token: $("#lan-token").value.trim() || null,
          key: $("#lan-key").value.trim() || null,
        }),
      });
      e.target.reset();
      closeAddModal();
      showToast(`Đã thêm máy Wi-Fi/LAN: ${created.name}`);
      await loadDevices();
      await selectDevice(created.id);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Add Mock
  $("#add-mock-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const created = await api("/api/devices", {
        method: "POST",
        body: JSON.stringify({
          name: $("#mock-name").value.trim(),
          room: $("#mock-room").value.trim(),
          connection_type: "mock",
          initial_indoor_temp: Number($("#mock-indoor").value),
          initial_outdoor_temp: Number($("#mock-outdoor").value),
        }),
      });
      e.target.reset();
      closeAddModal();
      showToast(`Đã tạo máy giả lập: ${created.name}`);
      await loadDevices();
      await selectDevice(created.id);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Edit Device Modal
  $("#edit-conn-type").addEventListener("change", (e) => toggleEditGroups(e.target.value));
  $("#btn-close-edit-modal").addEventListener("click", () => ($("#edit-modal").hidden = true));
  $("#btn-cancel-edit").addEventListener("click", () => ($("#edit-modal").hidden = true));
  $("#edit-device-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const dev = getActiveDevice();
    if (!dev) return;
    const connType = $("#edit-conn-type").value;
    const payload = {
      name: $("#edit-name").value.trim(),
      room: $("#edit-room").value.trim(),
      connection_type: connType,
    };
    if (connType === "lan") {
      payload.ip = $("#edit-ip").value.trim() || null;
      payload.port = Number($("#edit-port").value) || 6444;
      payload.device_id = $("#edit-dev-id").value.trim() || null;
      payload.protocol_version = Number($("#edit-proto").value) || 3;
      payload.token = $("#edit-token").value.trim() || null;
      payload.key = $("#edit-key").value.trim() || null;
    } else if (connType === "uart") {
      payload.serial_port = $("#edit-serial-port").value.trim() || null;
      payload.baudrate = Number($("#edit-baudrate").value) || 9600;
    }
    try {
      await api(`/api/devices/${dev.id}`, { method: "PATCH", body: JSON.stringify(payload) });
      $("#edit-modal").hidden = true;
      showToast("Đã cập nhật cấu hình thiết bị");
      await loadDevices();
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

// ---------------- Live Clock & Periodic Sync ----------------

function startTimersAndSync() {
  const tickClock = () => {
    $("#server-clock").textContent = new Date().toLocaleTimeString("vi-VN", { hour12: false });
    if (state.timers.length) {
      let expired = false;
      state.timers.forEach((t) => {
        if (t.remaining_seconds > 0) t.remaining_seconds -= 1;
        else expired = true;
      });
      renderTimers();
      if (expired) {
        setTimeout(() => {
          loadDevices();
          loadAutomations();
        }, 1200);
      }
    }
  };
  tickClock();
  setInterval(tickClock, 1000);

  // Periodic background sync from server every 12 seconds
  setInterval(async () => {
    if (state.dialDragging) return;
    await loadDevices();
    if (state.activeTab === "telemetry") await loadTelemetry();
  }, 12000);
}

// ---------------- Bootstrap ----------------

async function init() {
  initTheme();
  initDialGraphics();
  bindDialEvents();
  bindEvents();
  await loadDevices();
  if (state.activeDeviceId) {
    await Promise.all([loadAutomations(), loadTelemetry()]);
  }
  startTimersAndSync();
}

document.addEventListener("DOMContentLoaded", init);
