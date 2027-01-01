const SCORE_COLORS = {
  1: "#dc2626",
  2: "#ef4444",
  3: "#f97316",
  4: "#fb923c",
  5: "#facc15",
  6: "#bef264",
  7: "#86efac",
  8: "#4ade80",
  9: "#22c55e",
  10: "#15803d",
};

const SCORE_TEXT_COLORS = {
  1: "#ffffff",
  2: "#ffffff",
  3: "#ffffff",
  4: "#0f172a",
  5: "#0f172a",
  6: "#0f172a",
  7: "#0f172a",
  8: "#0f172a",
  9: "#ffffff",
  10: "#ffffff",
};

const SCORE_LABELS = {
  1: "Brutal",
  2: "Rough",
  3: "Tough",
  4: "Below average",
  5: "Okay",
  6: "Decent",
  7: "Good",
  8: "Great",
  9: "Awesome",
  10: "Unforgettable",
};

const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const MONTH_SHORT = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun",
  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
const WEEKDAYS_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const appEl = document.getElementById("app");
const tooltipEl = document.getElementById("hover-tooltip");
const toastEl = document.getElementById("toast");
const btnLogToday = document.getElementById("btn-log-today");
const btnSyncDiscord = document.getElementById("btn-sync-discord");

const state = {
  viewMode: "year", // "year" | "month"
  selectedYear: new Date().getFullYear(),
  selectedMonth: new Date().getMonth(), // 0-11
  daysByDate: {},
  stats: null,
};

let toastTimer = null;

function todayISO() {
  const now = new Date();
  return formatISO(now.getFullYear(), now.getMonth() + 1, now.getDate());
}

function formatISO(y, m, d) {
  return `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function parseISO(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function shiftDate(iso, deltaDays) {
  const dt = parseISO(iso);
  dt.setDate(dt.getDate() + deltaDays);
  return formatISO(dt.getFullYear(), dt.getMonth() + 1, dt.getDate());
}

function formatLongDate(iso) {
  const dt = parseISO(iso);
  return dt.toLocaleDateString(undefined, {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}

function formatShortDate(iso) {
  const dt = parseISO(iso);
  return dt.toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(message, isError = false) {
  toastEl.textContent = message;
  toastEl.classList.toggle("error", isError);
  toastEl.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.add("hidden"), 3200);
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : null;
  if (!res.ok) {
    const detail = data?.detail || `Request failed (${res.status})`;
    throw new Error(detail);
  }
  return data;
}

function navigate(path) {
  hideTooltip();
  if (window.location.pathname !== path) {
    window.history.pushState({}, "", path);
  }
  renderRoute();
}

function updateNavActive(pathname) {
  document.getElementById("nav-calendar").classList.toggle(
    "active",
    pathname === "/" || pathname.startsWith("/day/")
  );
  document.getElementById("nav-settings").classList.toggle(
    "active",
    pathname === "/settings"
  );
}

/* Hover Tooltip */
function showTooltip(iso, event) {
  const entry = state.daysByDate[iso];
  const hasRating = entry && entry.rating != null;
  const scoreHtml = hasRating
    ? `<span class="tooltip-score" style="background:${SCORE_COLORS[entry.rating]};color:${SCORE_TEXT_COLORS[entry.rating]}">${entry.rating} / 10</span>`
    : `<span class="tooltip-score" style="background:#334155;color:#cbd5e1">Not logged</span>`;

  const notesText = hasRating
    ? (entry.notes.trim() ? escapeHtml(entry.notes.trim()) : "<em>No notes written</em>")
    : "<em>Click to rate this day</em>";

  const attachments = entry?.attachments || [];
  const firstImage = attachments.find((a) => (a.content_type || "").startsWith("image/"));
  const thumbHtml = firstImage
    ? `<img class="tooltip-thumb" src="${escapeHtml(firstImage.url)}" alt="" />`
    : "";

  const metaHtml = hasRating || attachments.length
    ? `<div class="tooltip-meta">
         <span>${hasRating ? (SCORE_LABELS[entry.rating] || "") : "Draft"}</span>
         <span>${attachments.length ? `${attachments.length} attachment${attachments.length > 1 ? "s" : ""}` : "Click to open"}</span>
       </div>`
    : "";

  tooltipEl.innerHTML = `
    <div class="tooltip-header">
      <span class="tooltip-date">${escapeHtml(formatShortDate(iso))}</span>
      ${scoreHtml}
    </div>
    <div class="tooltip-notes">${notesText}</div>
    ${thumbHtml}
    ${metaHtml}
  `;
  tooltipEl.classList.remove("hidden");
  positionTooltip(event);
}

function positionTooltip(event) {
  if (tooltipEl.classList.contains("hidden")) return;
  const pad = 14;
  const rect = tooltipEl.getBoundingClientRect();
  let x = event.clientX + 16;
  let y = event.clientY + 16;
  if (x + rect.width + pad > window.innerWidth) {
    x = Math.max(pad, event.clientX - rect.width - 16);
  }
  if (y + rect.height + pad > window.innerHeight) {
    y = Math.max(pad, event.clientY - rect.height - 16);
  }
  tooltipEl.style.left = `${x}px`;
  tooltipEl.style.top = `${y}px`;
}

function hideTooltip() {
  tooltipEl.classList.add("hidden");
}

function bindHoverAndClick(container) {
  container.querySelectorAll("[data-day]").forEach((el) => {
    const iso = el.getAttribute("data-day");
    el.addEventListener("mouseenter", (e) => showTooltip(iso, e));
    el.addEventListener("mousemove", (e) => positionTooltip(e));
    el.addEventListener("mouseleave", hideTooltip);
    el.addEventListener("click", () => navigate(`/day/${iso}`));
  });
}

/* Calendar & Grid View */
async function loadDays() {
  const data = await api("/api/days");
  state.daysByDate = {};
  for (const d of data.days) {
    state.daysByDate[d.date] = d;
  }
  state.stats = data.stats;
  const todayEntry = state.daysByDate[todayISO()];
  btnLogToday.textContent = todayEntry && todayEntry.rating != null ? `Today: ${todayEntry.rating}/10` : "Log Today";
}

function renderLegend() {
  const swatches = Object.entries(SCORE_COLORS)
    .map(
      ([score, color]) =>
        `<span class="legend-swatch" style="background:${color}" title="${score}/10 — ${SCORE_LABELS[score]}"></span>`
    )
    .join("");
  return `
    <div class="legend">
      <span>1 (Rough)</span>
      ${swatches}
      <span>10 (Amazing)</span>
    </div>
  `;
}

function renderYearGrid(year) {
  const jan1 = new Date(year, 0, 1);
  const dec31 = new Date(year, 11, 31);
  const start = new Date(jan1);
  start.setDate(start.getDate() - jan1.getDay()); // back to Sunday

  const end = new Date(dec31);
  end.setDate(end.getDate() + (6 - dec31.getDay())); // forward to Saturday

  const today = todayISO();
  const cells = [];
  const monthLabels = new Array(54).fill("");
  let weekIdx = 0;
  let lastMonthLabeled = -1;

  for (let dt = new Date(start); dt <= end; dt.setDate(dt.getDate() + 1)) {
    const dayOfWeek = dt.getDay();
    if (dayOfWeek === 0 && cells.length > 0) {
      weekIdx += 1;
    }
    const inYear = dt.getFullYear() === year;
    const iso = formatISO(dt.getFullYear(), dt.getMonth() + 1, dt.getDate());

    if (inYear && dt.getMonth() !== lastMonthLabeled && dt.getDate() <= 7) {
      monthLabels[weekIdx] = MONTH_SHORT[dt.getMonth()];
      lastMonthLabeled = dt.getMonth();
    }

    if (!inYear) {
      cells.push(`<div class="heat-cell outside"></div>`);
      continue;
    }

    const entry = state.daysByDate[iso];
    const hasRating = entry && entry.rating != null;
    const bg = hasRating ? SCORE_COLORS[entry.rating] : "var(--score-0)";
    const isToday = iso === today ? " today" : "";
    const aria = hasRating ? `${iso}: ${entry.rating} out of 10` : `${iso}: not logged`;
    cells.push(
      `<button type="button" class="heat-cell${isToday}" data-day="${iso}" style="background:${bg}" aria-label="${aria}"></button>`
    );
  }

  const totalWeeks = weekIdx + 1;
  const monthRow = monthLabels
    .slice(0, totalWeeks)
    .map((m) => `<span>${m}</span>`)
    .join("");

  return `
    <div class="heatmap-scroll">
      <div class="heatmap-wrapper">
        <div class="heatmap-months" style="grid-template-columns: 32px repeat(${totalWeeks}, 15px);">
          <span></span>
          ${monthRow}
        </div>
        <div class="heatmap-body">
          <div class="heatmap-weekdays">
            <span></span><span>Mon</span><span></span><span>Wed</span><span></span><span>Fri</span><span></span>
          </div>
          <div class="heatmap-weeks">
            ${cells.join("")}
          </div>
        </div>
      </div>
    </div>
    ${renderLegend()}
  `;
}

function renderMonthCalendar(year, month) {
  const firstDay = new Date(year, month, 1);
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const leadingBlanks = firstDay.getDay();
  const today = todayISO();

  const cells = [];
  for (let i = 0; i < leadingBlanks; i++) {
    cells.push(`<div class="cal-cell empty"></div>`);
  }

  for (let day = 1; day <= daysInMonth; day++) {
    const iso = formatISO(year, month + 1, day);
    const entry = state.daysByDate[iso];
    const hasRating = entry && entry.rating != null;
    const isToday = iso === today ? " today" : "";
    const style = hasRating
      ? `background:${SCORE_COLORS[entry.rating]};color:${SCORE_TEXT_COLORS[entry.rating]};border-color:rgba(15,23,42,0.12)`
      : "";
    const scorePill = hasRating
      ? `<span class="cal-score-pill">${entry.rating}/10</span>`
      : "";
    const snippet = entry && entry.notes.trim()
      ? `<div class="cal-note-snippet">${escapeHtml(entry.notes.trim())}</div>`
      : "";
    const attCount = entry?.attachments?.length || 0;
    const attBadge = attCount
      ? `<div class="cal-att-badge">${attCount} file${attCount > 1 ? "s" : ""}</div>`
      : "";

    cells.push(`
      <button type="button" class="cal-cell${isToday}" data-day="${iso}" style="${style}">
        <div>
          <div class="cal-cell-top">
            <span class="cal-day-num">${day}</span>
            ${scorePill}
          </div>
          ${snippet}
        </div>
        ${attBadge}
      </button>
    `);
  }

  return `
    <div class="month-weekdays">
      ${WEEKDAYS_SHORT.map((w) => `<span>${w}</span>`).join("")}
    </div>
    <div class="month-grid">
      ${cells.join("")}
    </div>
    ${renderLegend()}
  `;
}

async function renderCalendarPage() {
  await loadDays();
  const s = state.stats || {
    total_logged: 0,
    average_all: null,
    average_30d: null,
    current_streak: 0,
  };

  const periodTitle =
    state.viewMode === "year"
      ? String(state.selectedYear)
      : `${MONTH_NAMES[state.selectedMonth]} ${state.selectedYear}`;

  const gridHtml =
    state.viewMode === "year"
      ? renderYearGrid(state.selectedYear)
      : renderMonthCalendar(state.selectedYear, state.selectedMonth);

  appEl.innerHTML = `
    <section class="stats-grid">
      <div class="stat-card">
        <div class="stat-label">Current Streak</div>
        <div class="stat-value">${s.current_streak}d</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">30-Day Average</div>
        <div class="stat-value">${s.average_30d !== null ? `${s.average_30d}/10` : "—"}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">All-Time Average</div>
        <div class="stat-value">${s.average_all !== null ? `${s.average_all}/10` : "—"}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">Days Logged</div>
        <div class="stat-value">${s.total_logged}</div>
      </div>
    </section>

    <section class="card">
      <div class="toolbar">
        <div class="toolbar-group">
          <button type="button" class="btn btn-sm" id="btn-prev-period">&larr;</button>
          <span class="period-title">${escapeHtml(periodTitle)}</span>
          <button type="button" class="btn btn-sm" id="btn-next-period">&rarr;</button>
          <button type="button" class="btn btn-sm" id="btn-jump-today">Today</button>
        </div>
        <div class="segmented" role="tablist" aria-label="Calendar view">
          <button type="button" class="${state.viewMode === "year" ? "active" : ""}" data-view="year">Year Grid</button>
          <button type="button" class="${state.viewMode === "month" ? "active" : ""}" data-view="month">Month Calendar</button>
        </div>
      </div>
      <div id="calendar-body">${gridHtml}</div>
    </section>
  `;

  bindHoverAndClick(document.getElementById("calendar-body"));

  document.getElementById("btn-prev-period").addEventListener("click", () => {
    if (state.viewMode === "year") {
      state.selectedYear -= 1;
    } else {
      state.selectedMonth -= 1;
      if (state.selectedMonth < 0) {
        state.selectedMonth = 11;
        state.selectedYear -= 1;
      }
    }
    renderCalendarPage();
  });

  document.getElementById("btn-next-period").addEventListener("click", () => {
    if (state.viewMode === "year") {
      state.selectedYear += 1;
    } else {
      state.selectedMonth += 1;
      if (state.selectedMonth > 11) {
        state.selectedMonth = 0;
        state.selectedYear += 1;
      }
    }
    renderCalendarPage();
  });

  document.getElementById("btn-jump-today").addEventListener("click", () => {
    const now = new Date();
    state.selectedYear = now.getFullYear();
    state.selectedMonth = now.getMonth();
    renderCalendarPage();
  });

  appEl.querySelectorAll("[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.viewMode = btn.getAttribute("data-view");
      renderCalendarPage();
    });
  });
}

/* Day Detail Page */
async function renderDayPage(iso) {
  const day = await api(`/api/days/${iso}`);
  let selectedRating = day.rating ?? 7;
  let attachments = day.attachments || [];

  const prevIso = shiftDate(iso, -1);
  const nextIso = shiftDate(iso, 1);

  function renderAttachmentsHtml() {
    if (!attachments.length) {
      return `<p class="field-hint" style="margin-top:12px;">No attachments yet.</p>`;
    }
    return `
      <div class="attachments-grid">
        ${attachments
          .map((att) => {
            const isImg = (att.content_type || "").startsWith("image/");
            const ext = (att.filename.split(".").pop() || "FILE").slice(0, 6);
            const preview = isImg
              ? `<a href="${escapeHtml(att.url)}" target="_blank" rel="noopener" class="att-preview"><img src="${escapeHtml(att.url)}" alt="${escapeHtml(att.filename)}" /></a>`
              : `<a href="${escapeHtml(att.url)}" target="_blank" rel="noopener" class="att-preview"><span class="att-file-icon">${escapeHtml(ext)}</span></a>`;
            return `
              <div class="att-card">
                ${preview}
                <div class="att-body">
                  <a href="${escapeHtml(att.url)}" target="_blank" rel="noopener" class="att-name" title="${escapeHtml(att.filename)}">${escapeHtml(att.filename)}</a>
                  <div class="att-footer">
                    <span>${formatBytes(att.size_bytes)}</span>
                    <button type="button" class="att-delete" data-delete-att="${escapeHtml(att.id)}">Remove</button>
                  </div>
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    `;
  }

  appEl.innerHTML = `
    <div class="day-header">
      <div>
        <button type="button" class="btn btn-sm" id="btn-back-cal">&larr; Back to Calendar</button>
      </div>
      <div class="toolbar-group">
        <button type="button" class="btn btn-sm" id="btn-prev-day">&larr; ${prevIso}</button>
        <button type="button" class="btn btn-sm" id="btn-next-day">${nextIso} &rarr;</button>
      </div>
    </div>

    <section class="card">
      <h1 class="day-title">${escapeHtml(formatLongDate(iso))}</h1>
      <div class="day-subtitle">${iso === todayISO() ? "Today's check-in" : iso}</div>

      <form id="day-form" style="margin-top: 18px;">
        <div class="field">
          <label>How was your day? (1–10)</label>
          <div class="rating-picker" id="rating-picker">
            ${[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
              .map(
                (n) => `
                  <button
                    type="button"
                    class="rating-btn${n === selectedRating ? " selected" : ""}"
                    data-score="${n}"
                    style="background:${SCORE_COLORS[n]};color:${SCORE_TEXT_COLORS[n]}"
                  >${n}</button>
                `
              )
              .join("")}
          </div>
          <div class="rating-caption" id="rating-caption">
            Selected: <strong>${selectedRating}/10</strong> — ${SCORE_LABELS[selectedRating]}
          </div>
        </div>

        <div class="field">
          <label for="day-notes">Justification &amp; Notes</label>
          <textarea id="day-notes" placeholder="Why did today get this score? Highlights, moments, or reflections...">${escapeHtml(day.notes || "")}</textarea>
        </div>

        <div class="actions-row">
          <div class="toolbar-group">
            <button type="submit" class="btn btn-primary" id="btn-save-day">Save Entry</button>
          </div>
          ${day.exists || attachments.length ? `<button type="button" class="btn btn-danger btn-sm" id="btn-delete-day">Delete Day</button>` : ""}
        </div>
      </form>
    </section>

    <section class="card">
      <h2 style="margin:0 0 12px;font-size:1.05rem;">Attachments</h2>
      <div class="dropzone" id="dropzone" tabindex="0" role="button" aria-label="Choose files to attach">
        <strong>Click to choose files</strong> or drag &amp; drop photos, screenshots, or documents here (max 25 MB each)
        <input type="file" id="file-input" multiple style="display:none" />
      </div>
      <div id="attachments-container">${renderAttachmentsHtml()}</div>
    </section>
  `;

  document.getElementById("btn-back-cal").addEventListener("click", () => navigate("/"));
  document.getElementById("btn-prev-day").addEventListener("click", () => navigate(`/day/${prevIso}`));
  document.getElementById("btn-next-day").addEventListener("click", () => navigate(`/day/${nextIso}`));

  const captionEl = document.getElementById("rating-caption");
  document.querySelectorAll("#rating-picker .rating-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      selectedRating = Number(btn.getAttribute("data-score"));
      document
        .querySelectorAll("#rating-picker .rating-btn")
        .forEach((b) => b.classList.toggle("selected", b === btn));
      captionEl.innerHTML = `Selected: <strong>${selectedRating}/10</strong> — ${SCORE_LABELS[selectedRating]}`;
    });
  });

  async function saveDay() {
    const notes = document.getElementById("day-notes").value;
    const saveBtn = document.getElementById("btn-save-day");
    saveBtn.disabled = true;
    try {
      const saved = await api(`/api/days/${iso}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rating: selectedRating, notes }),
      });
      state.daysByDate[iso] = saved;
      if (iso === todayISO()) {
        btnLogToday.textContent = `Today: ${saved.rating}/10`;
      }
      showToast("Day saved!");
      if (!day.exists) {
        renderDayPage(iso);
      }
    } catch (err) {
      showToast(err.message, true);
    } finally {
      saveBtn.disabled = false;
    }
  }

  document.getElementById("day-form").addEventListener("submit", (e) => {
    e.preventDefault();
    saveDay();
  });

  const deleteDayBtn = document.getElementById("btn-delete-day");
  if (deleteDayBtn) {
    deleteDayBtn.addEventListener("click", async () => {
      if (!window.confirm(`Delete entry and attachments for ${iso}?`)) return;
      try {
        await api(`/api/days/${iso}`, { method: "DELETE" });
        delete state.daysByDate[iso];
        showToast("Day deleted.");
        navigate("/");
      } catch (err) {
        showToast(err.message, true);
      }
    });
  }

  function bindAttachmentDeletes() {
    document.querySelectorAll("[data-delete-att]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-delete-att");
        try {
          await api(`/api/attachments/${id}`, { method: "DELETE" });
          attachments = attachments.filter((a) => a.id !== id);
          document.getElementById("attachments-container").innerHTML = renderAttachmentsHtml();
          bindAttachmentDeletes();
          showToast("Attachment removed.");
        } catch (err) {
          showToast(err.message, true);
        }
      });
    });
  }
  bindAttachmentDeletes();

  async function uploadFiles(fileList) {
    if (!fileList || !fileList.length) return;
    for (const file of fileList) {
      const form = new FormData();
      form.append("file", file);
      try {
        const uploaded = await api(`/api/days/${iso}/attachments`, {
          method: "POST",
          body: form,
        });
        attachments.push(uploaded);
        document.getElementById("attachments-container").innerHTML = renderAttachmentsHtml();
        bindAttachmentDeletes();
        showToast(`Uploaded ${file.name}`);
      } catch (err) {
        showToast(`Failed to upload ${file.name}: ${err.message}`, true);
      }
    }
  }

  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener("change", () => {
    const files = Array.from(fileInput.files || []);
    fileInput.value = "";
    uploadFiles(files);
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    uploadFiles(Array.from(e.dataTransfer.files || []));
  });
}

/* Notification Settings Page */
async function renderSettingsPage() {
  const data = await api("/api/settings/notifications");
  let settings = data.settings;
  let nextScheduled = data.next_scheduled;
  let logs = data.logs || [];
  let activeChannel = settings.channel || "ntfy";

  function renderChannelFields(ch) {
    if (ch === "ntfy") {
      return `
        <p class="field-hint" style="margin-top:0;margin-bottom:14px;">
          Easiest option: install the free <strong>ntfy</strong> app on your phone (or subscribe in a browser), pick a private topic name, and enter it below.
        </p>
        <div class="form-row">
          <div class="field">
            <label for="ntfy-server">ntfy Server URL</label>
            <input type="url" id="ntfy-server" value="${escapeHtml(settings.ntfy.server_url)}" placeholder="https://ntfy.sh" />
          </div>
          <div class="field">
            <label for="ntfy-topic">Topic Name</label>
            <input type="text" id="ntfy-topic" value="${escapeHtml(settings.ntfy.topic)}" placeholder="my-friendly-memory-9821" />
          </div>
        </div>
        <div class="field">
          <label for="ntfy-token">Access Token (optional)</label>
          <input type="password" id="ntfy-token" value="${escapeHtml(settings.ntfy.token)}" placeholder="Only needed for private ntfy servers" />
        </div>
      `;
    }
    if (ch === "discord") {
      return `
        <p class="field-hint" style="margin-top:0;margin-bottom:14px;">
          In Discord: Server Settings &rarr; Integrations &rarr; Webhooks &rarr; New Webhook &rarr; Copy Webhook URL.
        </p>
        <div class="field">
          <label for="discord-webhook">Discord Webhook URL</label>
          <input type="url" id="discord-webhook" value="${escapeHtml(settings.discord.webhook_url)}" placeholder="https://discord.com/api/webhooks/..." />
        </div>
        <hr style="border:none;border-top:1px solid var(--border);margin:18px 0;" />
        <h3 style="margin:0 0 6px;font-size:0.95rem;">Discord Reply Sync (optional)</h3>
        <p class="field-hint" style="margin-top:0;margin-bottom:14px;">
          Reply directly in your Discord channel (e.g. <code>8/10 great day!</code> + photos) and pull replies into your calendar automatically.
          Create a free bot in the Discord Developer Portal, enable <strong>Message Content Intent</strong>, and invite it to your channel with <strong>Read Message History</strong>.
        </p>
        <div class="form-row">
          <div class="field">
            <label for="discord-bot-token">Bot Token</label>
            <input type="password" id="discord-bot-token" value="${escapeHtml(settings.discord.bot_token || "")}" placeholder="MTIzNDU2..." />
          </div>
          <div class="field">
            <label for="discord-channel-id">Channel ID</label>
            <input type="text" id="discord-channel-id" value="${escapeHtml(settings.discord.channel_id || "")}" placeholder="123456789012345678" />
          </div>
        </div>
        <div class="field">
          <label for="discord-allowed-user">Your Discord User ID (optional)</label>
          <input type="text" id="discord-allowed-user" value="${escapeHtml(settings.discord.allowed_user_id || "")}" placeholder="Only import messages from this user ID" />
        </div>
        <div class="field" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
          <label class="checkbox-row">
            <input type="checkbox" id="discord-auto-sync" ${settings.discord.auto_sync_on_startup !== false ? "checked" : ""} />
            <span>Auto-sync Discord replies when app starts</span>
          </label>
          <button type="button" class="btn btn-sm" id="btn-sync-discord-now">Sync Discord Now</button>
        </div>
      `;
    }
    if (ch === "telegram") {
      return `
        <p class="field-hint" style="margin-top:0;margin-bottom:14px;">
          Create a bot via <strong>@BotFather</strong> for the token, send it a message, and find your Chat ID via <code>getUpdates</code> or <strong>@userinfobot</strong>.
        </p>
        <div class="form-row">
          <div class="field">
            <label for="tg-token">Bot Token</label>
            <input type="password" id="tg-token" value="${escapeHtml(settings.telegram.bot_token)}" placeholder="123456:ABC-DEF..." />
          </div>
          <div class="field">
            <label for="tg-chat">Chat ID</label>
            <input type="text" id="tg-chat" value="${escapeHtml(settings.telegram.chat_id)}" placeholder="123456789" />
          </div>
        </div>
      `;
    }
    return `
      <p class="field-hint" style="margin-top:0;margin-bottom:14px;">
        Send a daily email via any SMTP provider (Gmail App Password, Fastmail, Resend, etc.).
      </p>
      <div class="form-row">
        <div class="field">
          <label for="email-host">SMTP Host</label>
          <input type="text" id="email-host" value="${escapeHtml(settings.email.smtp_host)}" placeholder="smtp.gmail.com" />
        </div>
        <div class="field">
          <label for="email-port">SMTP Port</label>
          <input type="number" id="email-port" value="${escapeHtml(settings.email.smtp_port)}" placeholder="587" />
        </div>
      </div>
      <div class="form-row">
        <div class="field">
          <label for="email-user">Username</label>
          <input type="text" id="email-user" value="${escapeHtml(settings.email.username)}" placeholder="you@gmail.com" />
        </div>
        <div class="field">
          <label for="email-pass">Password / App Password</label>
          <input type="password" id="email-pass" value="${escapeHtml(settings.email.password)}" />
        </div>
      </div>
      <div class="form-row">
        <div class="field">
          <label for="email-from">From Email</label>
          <input type="email" id="email-from" value="${escapeHtml(settings.email.from_email)}" placeholder="you@gmail.com" />
        </div>
        <div class="field">
          <label for="email-to">To Email</label>
          <input type="email" id="email-to" value="${escapeHtml(settings.email.to_email)}" placeholder="you@gmail.com" />
        </div>
      </div>
      <label class="checkbox-row">
        <input type="checkbox" id="email-tls" ${settings.email.use_tls ? "checked" : ""} />
        <span>Use STARTTLS</span>
      </label>
    `;
  }

  function renderLogsHtml() {
    if (!logs.length) {
      return `<p class="field-hint">No notifications sent yet.</p>`;
    }
    return `
      <table class="log-table">
        <thead>
          <tr>
            <th>Day</th>
            <th>Channel</th>
            <th>Status</th>
            <th>Detail</th>
            <th>Sent At (UTC)</th>
          </tr>
        </thead>
        <tbody>
          ${logs
            .map((log) => {
              const ok = log.status === "sent" || log.status === "test_sent";
              return `
                <tr>
                  <td>${escapeHtml(log.day_date)}</td>
                  <td>${escapeHtml(log.channel)}</td>
                  <td><span class="badge ${ok ? "badge-ok" : "badge-err"}">${escapeHtml(log.status)}</span></td>
                  <td>${escapeHtml(log.detail)}</td>
                  <td>${escapeHtml(log.sent_at)}</td>
                </tr>
              `;
            })
            .join("")}
        </tbody>
      </table>
    `;
  }

  function collectFormPayload() {
    const payload = {
      enabled: document.getElementById("notif-enabled").checked,
      time: document.getElementById("notif-time").value || "22:00",
      timezone: document.getElementById("notif-tz").value.trim() || "UTC",
      skip_if_logged: document.getElementById("notif-skip").checked,
      base_url: document.getElementById("notif-url").value.trim() || window.location.origin,
      channel: activeChannel,
      ntfy: { ...settings.ntfy },
      discord: { ...settings.discord },
      telegram: { ...settings.telegram },
      email: { ...settings.email },
    };
    if (activeChannel === "ntfy") {
      payload.ntfy = {
        server_url: document.getElementById("ntfy-server").value.trim() || "https://ntfy.sh",
        topic: document.getElementById("ntfy-topic").value.trim(),
        token: document.getElementById("ntfy-token").value.trim(),
      };
    } else if (activeChannel === "discord") {
      payload.discord = {
        webhook_url: document.getElementById("discord-webhook").value.trim(),
        bot_token: document.getElementById("discord-bot-token").value.trim(),
        channel_id: document.getElementById("discord-channel-id").value.trim(),
        allowed_user_id: document.getElementById("discord-allowed-user").value.trim(),
        auto_sync_on_startup: document.getElementById("discord-auto-sync").checked,
      };
    } else if (activeChannel === "telegram") {
      payload.telegram = {
        bot_token: document.getElementById("tg-token").value.trim(),
        chat_id: document.getElementById("tg-chat").value.trim(),
      };
    } else if (activeChannel === "email") {
      payload.email = {
        smtp_host: document.getElementById("email-host").value.trim(),
        smtp_port: Number(document.getElementById("email-port").value) || 587,
        username: document.getElementById("email-user").value.trim(),
        password: document.getElementById("email-pass").value,
        from_email: document.getElementById("email-from").value.trim(),
        to_email: document.getElementById("email-to").value.trim(),
        use_tls: document.getElementById("email-tls").checked,
      };
    }
    return payload;
  }

  function render() {
    const banner = settings.enabled && nextScheduled
      ? `<div class="status-banner">Daily reminder active &mdash; next scheduled ping: <strong>${escapeHtml(nextScheduled)}</strong></div>`
      : `<div class="status-banner off">Daily reminders are currently paused. Enable them below to receive a daily ping.</div>`;

    appEl.innerHTML = `
      <section class="card">
        <h1 class="day-title" style="margin-bottom:6px;">Daily Notification Settings</h1>
        <p class="day-subtitle" style="margin-top:0;margin-bottom:16px;">
          Get a daily ping at your chosen time (default 10:00 PM) with a direct link to rate your day.
        </p>

        ${banner}

        <form id="settings-form">
          <div class="field">
            <label class="checkbox-row">
              <input type="checkbox" id="notif-enabled" ${settings.enabled ? "checked" : ""} />
              <span>Enable daily reminder</span>
            </label>
          </div>

          <div class="form-row">
            <div class="field">
              <label for="notif-time">Reminder Time</label>
              <input type="time" id="notif-time" value="${escapeHtml(settings.time)}" />
              <div class="field-hint">Default is 22:00 (10:00 PM).</div>
            </div>
            <div class="field">
              <label for="notif-tz">Timezone</label>
              <div style="display:flex;gap:8px;">
                <input type="text" id="notif-tz" value="${escapeHtml(settings.timezone)}" placeholder="America/Los_Angeles" />
                <button type="button" class="btn btn-sm" id="btn-detect-tz" style="white-space:nowrap;">Detect</button>
              </div>
              <div class="field-hint">IANA timezone (e.g. America/Los_Angeles, Europe/London).</div>
            </div>
          </div>

          <div class="field">
            <label for="notif-url">App Link Base URL</label>
            <div style="display:flex;gap:8px;">
              <input type="url" id="notif-url" value="${escapeHtml(settings.base_url)}" placeholder="http://localhost:8000" />
              <button type="button" class="btn btn-sm" id="btn-detect-url" style="white-space:nowrap;">Use Current</button>
            </div>
            <div class="field-hint">Clicking the notification opens <code>{base_url}/day/YYYY-MM-DD</code>.</div>
          </div>

          <div class="field">
            <label class="checkbox-row">
              <input type="checkbox" id="notif-skip" ${settings.skip_if_logged ? "checked" : ""} />
              <span>Skip notification if today is already logged</span>
            </label>
          </div>

          <hr style="border:none;border-top:1px solid var(--border);margin:20px 0;" />

          <div class="field">
            <label>Delivery Channel</label>
            <div class="channel-tabs">
              ${["ntfy", "discord", "telegram", "email"]
                .map(
                  (ch) => `
                    <button type="button" class="channel-tab${activeChannel === ch ? " active" : ""}" data-channel="${ch}">
                      ${ch === "ntfy" ? "ntfy" : ch === "email" ? "Email (SMTP)" : ch[0].toUpperCase() + ch.slice(1)}
                    </button>
                  `
                )
                .join("")}
            </div>
          </div>

          <div id="channel-fields">${renderChannelFields(activeChannel)}</div>

          <div class="actions-row" style="margin-top:20px;">
            <div class="toolbar-group">
              <button type="submit" class="btn btn-primary" id="btn-save-settings">Save Settings</button>
              <button type="button" class="btn" id="btn-test-notif">Send Test Notification</button>
            </div>
          </div>
        </form>
      </section>

      <section class="card">
        <h2 style="margin:0 0 12px;font-size:1.05rem;">Recent Notification History</h2>
        <div id="notif-logs">${renderLogsHtml()}</div>
      </section>
    `;

    document.getElementById("btn-detect-tz").addEventListener("click", () => {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (tz) document.getElementById("notif-tz").value = tz;
    });

    document.getElementById("btn-detect-url").addEventListener("click", () => {
      document.getElementById("notif-url").value = window.location.origin;
    });

    appEl.querySelectorAll("[data-channel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        // Persist in-progress edits for current channel before switching
        const draft = collectFormPayload();
        settings = { ...settings, ...draft };
        activeChannel = btn.getAttribute("data-channel");
        settings.channel = activeChannel;
        render();
      });
    });

    async function saveSettings() {
      const payload = collectFormPayload();
      const updated = await api("/api/settings/notifications", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      settings = updated.settings;
      nextScheduled = updated.next_scheduled;
      logs = updated.logs || [];
      return updated;
    }

    document.getElementById("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await saveSettings();
        render();
        refreshDiscordSyncButton();
        showToast("Notification settings saved!");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    const syncNowBtn = document.getElementById("btn-sync-discord-now");
    if (syncNowBtn) {
      syncNowBtn.addEventListener("click", async () => {
        syncNowBtn.disabled = true;
        try {
          const discordPayload = {
            timezone: document.getElementById("notif-tz").value.trim() || settings.timezone,
            discord: {
              webhook_url: document.getElementById("discord-webhook").value.trim(),
              bot_token: document.getElementById("discord-bot-token").value.trim(),
              channel_id: document.getElementById("discord-channel-id").value.trim(),
              allowed_user_id: document.getElementById("discord-allowed-user").value.trim(),
              auto_sync_on_startup: document.getElementById("discord-auto-sync").checked,
            },
          };
          const updated = await api("/api/settings/notifications", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(discordPayload),
          });
          settings = updated.settings;
          refreshDiscordSyncButton();
          const res = await api("/api/discord/sync", { method: "POST" });
          const count = res.synced_messages || 0;
          const attCount = res.synced_attachments || 0;
          showToast(
            count > 0
              ? `Synced ${count} Discord message(s) and ${attCount} attachment(s)!`
              : "Discord is already up to date."
          );
        } catch (err) {
          showToast(err.message, true);
        } finally {
          syncNowBtn.disabled = false;
        }
      });
    }

    document.getElementById("btn-test-notif").addEventListener("click", async () => {
      const btn = document.getElementById("btn-test-notif");
      btn.disabled = true;
      try {
        await saveSettings();
        const res = await api("/api/settings/notifications/test", { method: "POST" });
        const refreshed = await api("/api/settings/notifications");
        logs = refreshed.logs || [];
        render();
        showToast(res.detail || "Test notification sent!");
      } catch (err) {
        const refreshed = await api("/api/settings/notifications").catch(() => null);
        if (refreshed) {
          logs = refreshed.logs || [];
          const logsEl = document.getElementById("notif-logs");
          if (logsEl) logsEl.innerHTML = renderLogsHtml();
        }
        showToast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    });
  }

  render();
}

/* Router */
async function renderRoute() {
  const pathname = window.location.pathname;
  updateNavActive(pathname);
  try {
    if (pathname === "/settings") {
      await renderSettingsPage();
    } else if (/^\/day\/\d{4}-\d{2}-\d{2}$/.test(pathname)) {
      const iso = pathname.slice("/day/".length);
      await renderDayPage(iso);
    } else {
      await renderCalendarPage();
    }
  } catch (err) {
    appEl.innerHTML = `<div class="card"><strong>Error:</strong> ${escapeHtml(err.message)}</div>`;
  }
}

document.querySelectorAll("[data-nav]").forEach((el) => {
  el.addEventListener("click", (e) => {
    e.preventDefault();
    navigate(el.getAttribute("data-nav"));
  });
});

btnLogToday.addEventListener("click", () => navigate(`/day/${todayISO()}`));
window.addEventListener("popstate", () => renderRoute());

async function refreshDiscordSyncButton() {
  if (!btnSyncDiscord) return;
  try {
    const status = await api("/api/discord/status");
    btnSyncDiscord.classList.toggle("hidden", !status.configured);
  } catch {
    btnSyncDiscord.classList.add("hidden");
  }
}

if (btnSyncDiscord) {
  btnSyncDiscord.addEventListener("click", async () => {
    btnSyncDiscord.disabled = true;
    try {
      const res = await api("/api/discord/sync", { method: "POST" });
      const count = res.synced_messages || 0;
      const attCount = res.synced_attachments || 0;
      showToast(
        count > 0
          ? `Synced ${count} Discord message(s) and ${attCount} attachment(s)!`
          : "Discord is already up to date."
      );
      if (count > 0 && window.location.pathname === "/") {
        await renderRoute();
      }
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btnSyncDiscord.disabled = false;
    }
  });
}

refreshDiscordSyncButton();

/* Tab presence tracking for --auto-stop mode */
const CLIENT_ID =
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;

let autoStopEnabled = false;
let heartbeatTimer = null;

function sendHeartbeat() {
  return fetch("/api/client/heartbeat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ client_id: CLIENT_ID }),
  })
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null);
}

function startPresenceTracking() {
  if (heartbeatTimer !== null) return;
  sendHeartbeat().then((data) => {
    if (!data || !data.auto_stop) return;
    autoStopEnabled = true;
    if (heartbeatTimer === null) {
      heartbeatTimer = setInterval(sendHeartbeat, 15000);
    }
  });
}

function stopPresenceTracking() {
  if (heartbeatTimer !== null) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
}

startPresenceTracking();

document.addEventListener("visibilitychange", () => {
  if (autoStopEnabled && document.visibilityState === "visible") {
    sendHeartbeat();
  }
});

window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    startPresenceTracking();
  }
});

window.addEventListener("pagehide", () => {
  stopPresenceTracking();
  if (!autoStopEnabled) return;
  const payload = JSON.stringify({ client_id: CLIENT_ID });
  if (navigator.sendBeacon) {
    navigator.sendBeacon(
      "/api/client/disconnect",
      new Blob([payload], { type: "application/json" })
    );
  } else {
    fetch("/api/client/disconnect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: payload,
      keepalive: true,
    }).catch(() => {});
  }
});

renderRoute();
