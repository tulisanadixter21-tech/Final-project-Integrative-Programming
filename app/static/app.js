/* DNSC e-Clearance Hub — Role-Strict Portal Client */

const state = {
  token: localStorage.getItem("hub_token") || "",
  user: null,
  studentData: null,
  rosterCache: [],
  publicCache: [],
  selectedIds: new Set(),
  activeFacet: "all",
  cameraStream: null,
  scanTimer: null,
};

const OFFICE_SHORT = {
  registrar: "REG",
  library: "LIB",
  accounting: "ACC",
  student_affairs: "OSA",
};

const OFFICE_NAMES = {
  registrar: "Registrar",
  library: "Main Library",
  accounting: "Accounting & Cashier",
  student_affairs: "Student Affairs (OSA)",
};

const STUDENT_VIEWS = new Set([
  "view-student-dashboard",
  "view-student-clearance",
  "view-student-documents",
  "view-student-announcements",
  "view-student-help",
]);

const STAFF_VIEWS = new Set([
  "view-analytics",
  "view-roster",
  "view-office-tool",
  "view-verify",
  "view-public",
  "view-admin",
]);

const SHARED_VIEWS = new Set(["view-account"]);

const MODULE_META = {
  registrar: {
    moduleTitle: "Office of the Registrar",
    pill: "Registrar",
    analyticsNav: "Registrar Overview",
    rosterNav: "Enrollment & LOA",
    toolNav: "Masterlist & Exports",
    mobileTool: "Exports",
    rosterHeading: "Registrar Enrollment & LOA Roster",
  },
  library: {
    moduleTitle: "Main Library",
    pill: "Main Library",
    analyticsNav: "Library Overview",
    rosterNav: "Borrower Queue",
    toolNav: "Borrower Import",
    mobileTool: "Import",
    rosterHeading: "Main Library Borrower Queue",
  },
  accounting: {
    moduleTitle: "Accounting & Cashier",
    pill: "Accounting & Cashier",
    analyticsNav: "Accounting Overview",
    rosterNav: "Balance Queue",
    toolNav: "Balance Import",
    mobileTool: "Import",
    rosterHeading: "Accounting & Cashier Balance Queue",
  },
  student_affairs: {
    moduleTitle: "Student Affairs (OSA)",
    pill: "Student Affairs",
    analyticsNav: "OSA Overview",
    rosterNav: "OSA Queue",
    toolNav: "Equipment & Org Form",
    mobileTool: "OSA Form",
    rosterHeading: "Student Affairs (OSA) Clearance Queue",
  },
};

const el = (id) => document.getElementById(id);

function showBanner(message, isError = false) {
  const box = el("global-status");
  el("global-status-text").textContent = message;
  box.classList.remove("hidden", "error");
  if (isError) box.classList.add("error");
}

function hideBanner() {
  el("global-status").classList.add("hidden");
}

function makeBadge(statusText) {
  const span = document.createElement("span");
  if (statusText === "CLEARED" || statusText === "ACCEPTED" || statusText === "VALID" || statusText === "ACTIVE") {
    span.className = "badge badge-cleared";
  } else if (statusText === "HOLD" || statusText === "REJECTED" || statusText === "REVOKED" || statusText === "LOCKED") {
    span.className = "badge badge-hold";
  } else {
    span.className = "badge badge-info";
  }
  span.textContent = statusText;
  return span;
}

function makeCell(text, label) {
  const td = document.createElement("td");
  td.textContent = text ?? "";
  if (label) td.setAttribute("data-label", label);
  return td;
}

function maskPhp(val) {
  const num = Number(val || 0);
  if (num <= 0) return "PHP 0.00";
  const formatted = num.toLocaleString("en-PH", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const firstDigitIdx = formatted.search(/\d/);
  let lastDigitIdx = -1;
  for (let i = formatted.length - 1; i >= 0; i--) {
    if (/\d/.test(formatted[i])) {
      lastDigitIdx = i;
      break;
    }
  }
  let masked = "";
  for (let i = 0; i < formatted.length; i++) {
    const ch = formatted[i];
    if (/\d/.test(ch) && i !== firstDigitIdx && i !== lastDigitIdx) {
      masked += "•";
    } else {
      masked += ch;
    }
  }
  return `PHP ${masked}`;
}

function formatPhp(val) {
  return "PHP " + Number(val || 0).toLocaleString("en-PH", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function getInitials(name, fallback = "U") {
  const raw = (name || "").trim();
  if (!raw) return fallback;
  if (raw.includes(",")) {
    const afterComma = raw.split(",")[1]?.trim();
    if (afterComma) return afterComma[0].toUpperCase();
  }
  const parts = raw.split(/[\s,]+/).filter(Boolean);
  return parts.length ? parts[0][0].toUpperCase() : fallback;
}

function getUserInitial(user) {
  if (!user) return "U";
  if (user.first_name && user.first_name.trim()) {
    return user.first_name.trim()[0].toUpperCase();
  }
  return getInitials(user.full_name || user.username, "U");
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.token) {
    headers.set("Authorization", `Bearer ${state.token}`);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(path, { ...options, headers });
  const contentType = resp.headers.get("Content-Type") || "";
  if (contentType.includes("application/json")) {
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
    return data;
  }
  const text = await resp.text();
  if (!resp.ok) throw new Error(text || `HTTP ${resp.status}`);
  return text;
}

/* -------------------------------------------------------------------------- */
/* Theme & Native Dialog Fallback                                             */
/* -------------------------------------------------------------------------- */
function getSystemScheme() {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function getRenderedScheme() {
  const current = document.querySelector('meta[name="color-scheme"]')?.content || "light dark";
  if (current === "dark" || current === "light") return current;
  return getSystemScheme();
}

function updateThemeButtonLabel() {
  const stored = localStorage.getItem("color-scheme");
  const rendered = getRenderedScheme();
  el("theme-toggle-btn").textContent = stored
    ? `Theme: ${stored === "dark" ? "Dark" : "Light"}`
    : `Theme: Auto (${rendered})`;

  const activeChoice = stored === "dark" || stored === "light" ? stored : "auto";
  for (const btn of document.querySelectorAll("[data-theme-choice]")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.themeChoice === activeChoice));
  }
}

function applyThemeChoice(choice) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (choice === "auto") {
    localStorage.removeItem("color-scheme");
    meta.content = "light dark";
  } else {
    localStorage.setItem("color-scheme", choice);
    meta.content = choice;
  }
  updateThemeButtonLabel();
}

function toggleTheme() {
  const target = getRenderedScheme() === "dark" ? "light" : "dark";
  applyThemeChoice(target === getSystemScheme() ? "auto" : target);
}

function initDialogs() {
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      dialog.addEventListener("click", (event) => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        const inside =
          rect.top <= event.clientY &&
          event.clientY <= rect.top + rect.height &&
          rect.left <= event.clientX &&
          event.clientX <= rect.left + rect.width;
        if (!inside) dialog.close();
      });
    }
  }
}

/* -------------------------------------------------------------------------- */
/* Charts (Staff & Admin Only)                                                */
/* -------------------------------------------------------------------------- */
function setDonutSegments(total, segments) {
  const radius = 45;
  const circ = 2 * Math.PI * radius;
  let offset = 0;
  for (const seg of segments) {
    const arc = el(seg.id);
    if (!arc) continue;
    const len = total > 0 ? (Math.max(0, seg.count) / total) * circ : 0;
    arc.setAttribute("stroke-dasharray", `${len.toFixed(2)} ${circ.toFixed(2)}`);
    arc.setAttribute("stroke-dashoffset", `${(-offset).toFixed(2)}`);
    offset += len;
  }
  const txt = el("dash-donut-pct");
  if (txt) txt.textContent = String(total || 0);
  const sub = el("dash-donut-sub");
  if (sub) sub.textContent = "STUDENTS";
}

function renderBarList(containerId, items) {
  const wrap = el(containerId);
  wrap.replaceChildren();
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "bar-row";

    const meta = document.createElement("div");
    meta.className = "bar-meta";
    const title = document.createElement("strong");
    title.textContent = item.label;
    const stats = document.createElement("span");
    stats.className = "field-hint";
    stats.textContent = `${item.cleared} cleared · ${item.hold} hold (${item.rate_pct}%)`;
    meta.append(title, stats);

    const track = document.createElement("div");
    track.className = "bar-track";
    const fill = document.createElement("div");
    fill.className = "bar-fill-ok";
    fill.style.width = `${Math.max(0, Math.min(100, item.rate_pct))}%`;
    track.appendChild(fill);

    row.append(meta, track);
    wrap.appendChild(row);
  }
}

/* -------------------------------------------------------------------------- */
/* Strict Role View Router                                                    */
/* -------------------------------------------------------------------------- */
async function switchView(viewId) {
  stopCameraScanner();
  const role = state.user?.role;
  const office = state.user?.office || "";

  if (!SHARED_VIEWS.has(viewId)) {
    if (role === "student") {
      if (!STUDENT_VIEWS.has(viewId)) viewId = "view-student-dashboard";
    } else {
      if (!STAFF_VIEWS.has(viewId)) viewId = "view-analytics";
      if (role !== "admin" && viewId === "view-admin") viewId = "view-analytics";
      if (role !== "staff" && viewId === "view-office-tool") viewId = "view-analytics";
      if (role === "staff" && office !== "registrar" && viewId === "view-public") {
        viewId = "view-analytics";
      }
    }
  }

  for (const id of [...STUDENT_VIEWS, ...STAFF_VIEWS, ...SHARED_VIEWS]) {
    el(id)?.classList.toggle("hidden", id !== viewId);
  }
  for (const btn of document.querySelectorAll("[data-view]")) {
    if (btn.dataset.view === viewId) {
      btn.setAttribute("aria-current", "page");
    } else {
      btn.removeAttribute("aria-current");
    }
  }

  if (viewId === "view-account") {
    renderAccountView();
    return;
  }

  if (role === "student") {
    if (!state.studentData) await loadStudentData();
    if (viewId === "view-student-documents") {
      await renderStudentDocuments();
    }
  } else {
    if (viewId === "view-analytics") await loadAnalyticsView();
    else if (viewId === "view-roster") await loadStaffRoster();
    else if (viewId === "view-office-tool") await loadOfficeToolView();
    else if (viewId === "view-public") await loadPublicBulletin();
    else if (viewId === "view-admin") await loadAdminCenter();
  }
}

/* -------------------------------------------------------------------------- */
/* 1. Student Portal Views (Zero Analytics)                                   */
/* -------------------------------------------------------------------------- */
async function loadStudentData() {
  const data = await apiFetch("/api/clearance/me");
  state.studentData = data;
  renderStudentDashboard(data);
  renderStudentClearance(data);
  renderStudentAnnouncements(data);
  await renderStudentDocuments();
}

const STUDENT_OFFICE_ORDER = ["library", "accounting", "student_affairs", "registrar"];

function orderedStudentOffices(offices) {
  return [...(offices || [])].sort((a, b) => {
    const ia = STUDENT_OFFICE_ORDER.indexOf(a.office);
    const ib = STUDENT_OFFICE_ORDER.indexOf(b.office);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
}

function renderStudentDashboard(data) {
  el("st-dash-subtitle").textContent = "Your clearance status and office sign-off progress.";
  el("st-card-name").textContent = data.full_name;
  el("st-card-id").textContent = data.student_id;
  el("st-card-meta").textContent = `${data.program_name} · Year ${data.year_level}`;

  const offices = orderedStudentOffices(data.offices);
  const prereqsCleared = offices
    .filter((o) => o.office !== "registrar")
    .every((o) => o.status === "CLEARED");
  const clearedCount = offices.filter(
    (o) => o.status === "CLEARED" && (o.office !== "registrar" || prereqsCleared)
  ).length;
  el("st-progress-pill").textContent = `${clearedCount} of ${offices.length} Offices Cleared`;
  const ov = el("st-overall-badge");
  ov.textContent = data.overall_status;
  ov.className = data.overall_status === "CLEARED" ? "badge badge-cleared" : "badge badge-hold";

  const stepper = el("st-stepper");
  stepper.replaceChildren();
  const remainingPrereqs = offices.filter((o) => o.office !== "registrar" && o.status !== "CLEARED").length;
  offices.forEach((off, idx) => {
    const waitingPrereqs = off.office === "registrar" && !prereqsCleared;
    const done = off.status === "CLEARED" && !waitingPrereqs;
    const node = document.createElement("div");
    node.className = `step-node ${done ? "done" : "blocked"}`;
    const circle = document.createElement("div");
    circle.className = "step-circle";
    circle.textContent = done ? "✓" : String(idx + 1);
    const txt = document.createElement("div");
    const nm = document.createElement("div");
    nm.style.fontWeight = "700";
    nm.style.fontSize = "0.85rem";
    nm.textContent = off.office === "registrar" ? "Registrar (Final)" : OFFICE_NAMES[off.office] || off.office;
    const st = document.createElement("div");
    st.className = "field-hint";
    const readyForSignoff = off.office === "registrar" && prereqsCleared && off.status !== "CLEARED" && (off.reason || "").includes("Ready for Final");
    st.textContent = done
      ? "Cleared"
      : waitingPrereqs
        ? `Awaiting ${remainingPrereqs} office${remainingPrereqs === 1 ? "" : "s"}`
        : readyForSignoff
          ? "Ready for sign-off"
          : "On Hold";
    txt.append(nm, st);
    node.append(circle, txt);
    stepper.appendChild(node);
  });

  const blockerBox = el("st-blocker-box");
  blockerBox.replaceChildren();
  const held = offices.filter((o) => o.status !== "CLEARED");
  if (held.length === 0) {
    blockerBox.className = "blocker-banner all-clear";
    const h = document.createElement("strong");
    h.textContent = "All four offices are cleared — your QR clearance slip is active under Documents.";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "small";
    btn.style.marginTop = "0.65rem";
    btn.textContent = "Open Clearance Slip";
    btn.addEventListener("click", () => switchView("view-student-documents"));
    blockerBox.append(h, document.createElement("br"), btn);
  } else {
    blockerBox.className = "blocker-banner";
    const h = document.createElement("strong");
    h.textContent = `Hold Reasons (${held.length} office${held.length > 1 ? "s" : ""} remaining):`;
    const ul = document.createElement("ul");
    ul.className = "blocker-list";
    for (const ho of held) {
      const li = document.createElement("li");
      li.textContent = `${OFFICE_NAMES[ho.office] || ho.office}: ${ho.reason}`;
      ul.appendChild(li);
    }
    blockerBox.append(h, ul);
  }

  const dl = data.deadline;
  el("st-deadline-date-pill").textContent = dl.deadline_date;
  el("st-dash-deadline-text").textContent =
    `The clearance deadline is ${dl.deadline_date} (${dl.working_days} working days from ${dl.start_date}, excluding weekends and Philippine public holidays).`;
}

function renderStudentClearance(data) {
  const badge = el("st-clr-badge");
  badge.textContent = data.overall_status;
  badge.className = data.overall_status === "CLEARED" ? "badge badge-cleared" : "badge badge-hold";

  const cardsWrap = el("st-offices-cards");
  cardsWrap.replaceChildren();
  for (const off of orderedStudentOffices(data.offices)) {
    const card = document.createElement("article");
    card.className = `office-card ${off.status === "CLEARED" ? "is-cleared" : "is-hold"}`;
    const top = document.createElement("div");
    top.style.display = "flex";
    top.style.justifyContent = "space-between";
    top.style.alignItems = "center";
    const name = document.createElement("strong");
    name.textContent = OFFICE_NAMES[off.office] || off.office;
    top.append(name, makeBadge(off.status));
    const reason = document.createElement("p");
    reason.className = "field-hint";
    reason.style.margin = "0";
    reason.textContent = off.reason || "No remarks";
    const meta = document.createElement("span");
    meta.className = "field-hint";
    meta.style.fontSize = "0.74rem";
    meta.textContent = `Updated ${(off.updated_at || "").slice(0, 10)}`;
    card.append(top, reason, meta);
    cardsWrap.appendChild(card);
  }
}

async function renderStudentDocuments() {
  const data = state.studentData;
  if (!data) return;

  el("slip-student-name").textContent = `${data.full_name} (${data.student_id})`;
  el("slip-avatar").textContent = getInitials(data.full_name, "S");
  const sb = el("slip-status-badge");

  if (data.overall_status !== "CLEARED") {
    const heldCount = data.offices.filter((o) => o.status !== "CLEARED").length;
    sb.textContent = "LOCKED";
    sb.className = "badge badge-hold";
    el("slip-locked-state").classList.remove("hidden");
    el("slip-active-state").classList.add("hidden");
    el("slip-locked-reason").textContent =
      `Your clearance QR code unlocks once all four offices are cleared (${heldCount} hold remaining).`;
  } else {
    await refreshStudentSlip();
  }
}

async function refreshStudentSlip() {
  const slip = await apiFetch("/api/clearance/slip");
  const sb = el("slip-status-badge");
  sb.textContent = "ACTIVE";
  sb.className = "badge badge-cleared";
  el("slip-locked-state").classList.add("hidden");
  el("slip-active-state").classList.remove("hidden");
  el("slip-qr-img").src = slip.qr_image_data_url;
  el("slip-short-code").textContent = slip.short_code;
  el("slip-pass-meta").textContent = `${slip.program_code} · Valid through ${slip.deadline_date}`;
  el("slip-token-preview").textContent = slip.token;
}

function renderStudentAnnouncements(data) {
  const list = el("st-announcements-list");
  list.replaceChildren();
  const dl = data.deadline;
  const custom = data.announcements || [];
  if (custom.length > 0) {
    el("bell-dot")?.classList.remove("hidden");
  }

  for (const ann of custom) {
    const card = document.createElement("article");
    card.className = "notice-card";
    const h = document.createElement("div");
    h.className = "notice-card-head";
    const t = document.createElement("span");
    t.className = "notice-card-title";
    t.textContent = ann.title;
    const d = document.createElement("span");
    d.className = "field-hint";
    d.textContent = (ann.created_at || "").slice(0, 10);
    h.append(t, d);
    const b = document.createElement("p");
    b.className = "field-hint";
    b.style.margin = "0.25rem 0 0";
    b.textContent = ann.message;
    card.append(h, b);
    list.appendChild(card);
  }

  const mainCard = document.createElement("article");
  mainCard.className = "notice-card";
  const head = document.createElement("div");
  head.className = "notice-card-head";
  const title = document.createElement("span");
  title.className = "notice-card-title";
  title.textContent = "Clearance period";
  const dt = document.createElement("span");
  dt.className = "field-hint";
  dt.textContent = dl.deadline_date;
  head.append(title, dt);

  const body = document.createElement("p");
  body.className = "field-hint";
  body.style.margin = "0";
  body.textContent =
    `The clearance deadline is ${dl.deadline_date}. Complete every office requirement before that date.`;
  mainCard.append(head, body);
  list.appendChild(mainCard);

  if (dl.holidays_in_window?.length) {
    for (const h of dl.holidays_in_window) {
      const holCard = document.createElement("article");
      holCard.className = "notice-card";
      const hh = document.createElement("div");
      hh.className = "notice-card-head";
      const ht = document.createElement("span");
      ht.className = "notice-card-title";
      ht.textContent = `Holiday Closure: ${h.name}`;
      const hd = document.createElement("span");
      hd.className = "field-hint";
      hd.textContent = h.date;
      hh.append(ht, hd);
      const hp = document.createElement("p");
      hp.className = "field-hint";
      hp.style.margin = "0";
      hp.textContent =
        "Campus offices are closed on this Philippine public holiday; it is automatically excluded from your clearance deadline count.";
      holCard.append(hh, hp);
      list.appendChild(holCard);
    }
  }
}

/* -------------------------------------------------------------------------- */
/* 2. Office-Scoped Module Overview & Admin Analytics                         */
/* -------------------------------------------------------------------------- */
async function loadAnalyticsView() {
  const data = await apiFetch("/api/analytics/overview");
  const isAdmin = state.user?.role === "admin";
  const scopeOffice = data.scope_office || (isAdmin ? "all" : state.user?.office || "registrar");
  const ob = data.obligation_metrics || {};

  if (isAdmin) {
    el("analytics-heading").textContent = "Campus Clearance Analytics";
    el("analytics-subtitle").textContent = "Cross-office completion rates, bottlenecks, and audit integrity.";
    el("kpi-rate-label").textContent = "Campus Completion Rate";
    el("kpi-hold-label").textContent = "Students on Hold";
    el("donut-card-title").textContent = "Overall Status Split";
    el("donut-card-sub").textContent = "All four offices cleared vs. pending";
    el("office-bars-title").textContent = "Clearance Rate by Office";
    el("office-bars-sub").textContent = "Completion across all four DNSC offices";
    el("activity-card-title").textContent = "Recent Campus Clearance Activity";
  } else if (scopeOffice === "registrar") {
    el("analytics-heading").textContent = "Registrar — Campus Overview";
    el("analytics-subtitle").textContent =
      "Campus-wide student clearance progress across all four DNSC offices.";
    el("kpi-rate-label").textContent = "Campus Readiness";
    el("kpi-hold-label").textContent = "Students with Holds";
    el("donut-card-title").textContent = "Campus Clearance Split";
    el("donut-card-sub").textContent = "All four offices cleared vs. pending";
    el("office-bars-title").textContent = "Readiness by Office";
    el("office-bars-sub").textContent = "Cleared vs. hold counts across all four DNSC offices";
  } else {
    const modName = OFFICE_NAMES[scopeOffice] || scopeOffice;
    el("analytics-heading").textContent = `${modName} — Overview`;
    el("analytics-subtitle").textContent =
      `${modName} student clearance status and hold metrics.`;
    el("kpi-rate-label").textContent = `${modName} Clearance Rate`;
    el("kpi-hold-label").textContent = `${modName} Holds`;
    el("donut-card-title").textContent = `${modName} Split`;
    el("donut-card-sub").textContent = `Students cleared vs. on hold in ${modName}`;
    el("office-bars-title").textContent = "Progress by Academic Program";
    el("office-bars-sub").textContent = "Completion rates across BSIT, BSIS, BSCRIM, BSA, and BSED-Math";
  }

  el("kpi-rate").textContent = `${data.clearance_rate_pct}%`;
  el("kpi-rate-foot").textContent = `${data.overall_cleared} of ${data.total_students} students cleared`;
  el("kpi-hold").textContent = String(data.overall_hold);
  el("kpi-hold-foot").textContent =
    isAdmin || scopeOffice === "registrar"
      ? `${data.loa_count} LOA · ${data.slips_issued} active slip(s)`
      : `${data.total_students - data.overall_cleared} student(s) awaiting ${OFFICE_NAMES[scopeOffice] || "office"} clearance`;

  if (isAdmin) {
    el("kpi-third-label").textContent = "Outstanding Tuition";
    el("kpi-third-val").textContent = maskPhp(ob.unpaid_tuition_php);
    el("kpi-third-foot").textContent =
      `Library: ${ob.unreturned_books_count || 0} book(s) · Fines ${maskPhp(ob.unpaid_library_fines_php)}`;
  } else if (scopeOffice === "library") {
    el("kpi-third-label").textContent = "Unreturned Books & Fines";
    el("kpi-third-val").textContent = `${ob.unreturned_books_count || 0} Book(s)`;
    el("kpi-third-foot").textContent = `Fines: ${maskPhp(ob.unpaid_library_fines_php)}`;
  } else if (scopeOffice === "accounting") {
    el("kpi-third-label").textContent = "Outstanding Balances";
    el("kpi-third-val").textContent = maskPhp(ob.unpaid_tuition_php);
    el("kpi-third-foot").textContent = `${data.overall_hold} student account(s) on hold`;
  } else if (scopeOffice === "student_affairs") {
    el("kpi-third-label").textContent = "Unreturned Equipment";
    el("kpi-third-val").textContent = `${ob.unreturned_osa_equipment_count || 0} Item(s)`;
    el("kpi-third-foot").textContent = "Pending return to Student Affairs";
  } else {
    el("kpi-third-label").textContent = "LOA / Enrollment Holds";
    el("kpi-third-val").textContent = `${ob.loa_students_count ?? data.loa_count ?? 0} LOA`;
    el("kpi-third-foot").textContent = `${data.slips_issued} active QR slip(s) campus-wide`;
  }

  if (isAdmin) {
    el("kpi-audit-label").textContent = "Audit Chain";
    el("kpi-audit-val").textContent = data.audit_chain_valid ? "VALID" : "ALERT";
    el("kpi-audit-val").style.color = data.audit_chain_valid ? "var(--ok)" : "var(--hold)";
    el("kpi-audit-foot").textContent = `${data.audit_entries_count} hash-chained ledger blocks`;
  } else {
    el("kpi-audit-label").textContent = "Clearance Deadline";
    el("kpi-audit-val").textContent = data.deadline.deadline_date;
    el("kpi-audit-val").style.color = "var(--brand)";
    el("kpi-audit-foot").textContent = `${data.deadline.working_days} working days remaining`;
  }

  el("activity-card").classList.toggle("hidden", !isAdmin);

  const total = Number(data.total_students) || 0;
  const clearedCount = Number(data.overall_cleared) || 0;
  const showLoaSlice = (isAdmin || scopeOffice === "registrar") && (Number(data.loa_count) || 0) > 0;
  const loaCount = showLoaSlice ? Math.min(Number(data.loa_count) || 0, Math.max(0, total - clearedCount)) : 0;
  const holdCount = Math.max(0, total - clearedCount - loaCount);
  const pctOf = (n) => (total > 0 ? ((n / total) * 100).toFixed(1) : "0.0");

  setDonutSegments(total, [
    { id: "dash-donut-arc", count: clearedCount },
    { id: "dash-donut-hold-arc", count: holdCount },
    { id: "dash-donut-loa-arc", count: loaCount },
  ]);

  const legend = el("dash-donut-legend");
  legend.replaceChildren();
  const legendItems = [
    { color: "var(--ok)", text: `Cleared: ${clearedCount} (${pctOf(clearedCount)}%)` },
    { color: "var(--hold)", text: `On Hold: ${holdCount} (${pctOf(holdCount)}%)` },
  ];
  if (showLoaSlice) {
    legendItems.push({ color: "var(--info)", text: `LOA: ${loaCount} (${pctOf(loaCount)}%)` });
  }
  legendItems.forEach((it) => {
    const row = document.createElement("div");
    row.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = "legend-swatch";
    sw.style.backgroundColor = it.color;
    const lbl = document.createElement("span");
    lbl.textContent = it.text;
    row.append(sw, lbl);
    legend.appendChild(row);
  });

  el("secondary-charts-grid").classList.toggle("hidden", !isAdmin);

  const primaryBars =
    isAdmin || scopeOffice === "registrar"
      ? data.office_summary
      : data.by_program.map((p) => ({
          label: `${p.program_code} — ${p.program_name}`,
          cleared: p.cleared,
          hold: p.hold,
          rate_pct: p.rate_pct,
        }));
  renderBarList("dash-office-bars", primaryBars);

  if (isAdmin) {
    renderBarList(
      "dash-program-bars",
      data.by_program.map((p) => ({
        label: `${p.program_code} — ${p.program_name}`,
        cleared: p.cleared,
        hold: p.hold,
        rate_pct: p.rate_pct,
      }))
    );
    renderBarList("dash-year-bars", data.by_year_level);
  }

  const pipe = el("dash-pipeline-summary");
  pipe.replaceChildren();
  const dp = data.data_pipeline;
  if (isAdmin || scopeOffice === "library" || scopeOffice === "accounting") {
    const b1 = makeBadge("CLEARED");
    b1.textContent = `Verified Imports: ${dp.manifests_accepted}`;
    const b2 = document.createElement("span");
    b2.className = "badge badge-warn";
    b2.textContent = `Blocked Invalid Rows: ${dp.rejected_rows_total}`;
    pipe.append(b1, b2);
  }

  const actList = el("dash-activity-list");
  actList.replaceChildren();
  if (!data.recent_activity.length) {
    const empty = document.createElement("li");
    empty.className = "field-hint";
    empty.textContent = "No recent activity recorded for this office module yet.";
    actList.appendChild(empty);
  } else {
    for (const act of data.recent_activity) {
      const li = document.createElement("li");
      li.className = "activity-item";
      const left = document.createElement("div");
      const strong = document.createElement("strong");
      strong.textContent = act.action;
      const detail = document.createElement("span");
      detail.textContent = ` · ${act.actor_username}${act.target_student_id ? ` → ${act.target_student_id}` : ""} — ${act.details}`;
      left.append(strong, detail);
      const ts = document.createElement("span");
      ts.className = "field-hint";
      ts.textContent = (act.created_at || "").replace("T", " ").slice(0, 19);
      li.append(left, ts);
      actList.appendChild(li);
    }
  }
}

/* -------------------------------------------------------------------------- */
/* 3. Staff Roster, Role-Scoped Drawer & Bulk Actions                         */
/* -------------------------------------------------------------------------- */
function updateBulkToolbar() {
  const count = state.selectedIds.size;
  el("bulk-toolbar").classList.toggle("hidden", count === 0);
  el("bulk-count-label").textContent = `${count} student(s) selected`;
}

function getFilteredRoster() {
  const q = el("roster-search").value.trim().toLowerCase();
  const isAdmin = state.user?.role === "admin";
  const officeFilter = isAdmin ? el("filter-office").value : "";
  const progFilter = el("filter-program").value;

  return state.rosterCache.filter((st) => {
    if (progFilter && st.program_code !== progFilter) return false;
    if (state.activeFacet === "HOLD") {
      if (officeFilter) {
        const match = st.offices.find((o) => o.office === officeFilter);
        if (!match || match.status !== "HOLD") return false;
      } else if (st.overall_status !== "HOLD") {
        return false;
      }
    } else if (state.activeFacet === "CLEARED") {
      if (officeFilter) {
        const match = st.offices.find((o) => o.office === officeFilter);
        if (!match || match.status !== "CLEARED") return false;
      } else if (st.overall_status !== "CLEARED") {
        return false;
      }
    } else if (state.activeFacet === "LOA") {
      if (st.registrar_status === "ENROLLED") return false;
    }

    if (!q) return true;
    return (
      st.student_id.toLowerCase().includes(q) ||
      st.full_name.toLowerCase().includes(q) ||
      st.program_code.toLowerCase().includes(q)
    );
  });
}

function renderRosterRows() {
  const filtered = getFilteredRoster();
  el("roster-count-label").textContent = `Showing ${filtered.length} of ${state.rosterCache.length} students`;

  const tbody = el("staff-students-body");
  tbody.replaceChildren();
  const isAdmin = state.user?.role === "admin";
  const staffOffice = state.user?.office || "";
  const isOsa = isAdmin || (state.user?.role === "staff" && staffOffice === "student_affairs");

  el("roster-status-th").textContent = isAdmin
    ? "Overall"
    : `${OFFICE_NAMES[staffOffice] || "Office"} Status`;
  el("roster-detail-th").textContent = isAdmin ? "Offices" : "Remarks";

  const rows = [...filtered];
  if (!isAdmin && staffOffice === "registrar") {
    rows.sort((a, b) => {
      const aReady = (a.offices?.[0]?.reason || "").includes("Ready for Final Registrar Sign-Off") ? 0 : 1;
      const bReady = (b.offices?.[0]?.reason || "").includes("Ready for Final Registrar Sign-Off") ? 0 : 1;
      return aReady - bReady;
    });
  }

  for (const st of rows) {
    const tr = document.createElement("tr");
    tr.className = "clickable-row";

    const chkTd = document.createElement("td");
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = state.selectedIds.has(st.student_id);
    chk.setAttribute("aria-label", `Select ${st.student_id}`);
    chk.addEventListener("click", (e) => e.stopPropagation());
    chk.addEventListener("change", () => {
      if (chk.checked) state.selectedIds.add(st.student_id);
      else state.selectedIds.delete(st.student_id);
      updateBulkToolbar();
    });
    chkTd.appendChild(chk);
    tr.appendChild(chkTd);

    const nameTd = document.createElement("td");
    nameTd.setAttribute("data-label", "Student");
    const nm = document.createElement("div");
    nm.style.fontWeight = "700";
    nm.textContent = st.full_name;
    const idLine = document.createElement("div");
    idLine.className = "field-hint";
    idLine.textContent = `${st.student_id}${st.registrar_status !== "ENROLLED" ? ` · ${st.registrar_status}` : ""}`;
    nameTd.append(nm, idLine);
    tr.appendChild(nameTd);

    tr.appendChild(makeCell(`${st.program_code} · Y${st.year_level}`, "Program"));

    const ovTd = document.createElement("td");
    ovTd.setAttribute("data-label", isAdmin ? "Overall" : "Status");
    ovTd.appendChild(makeBadge(st.overall_status));
    tr.appendChild(ovTd);

    const detailTd = document.createElement("td");
    if (isAdmin) {
      detailTd.setAttribute("data-label", "Offices");
      const pillRow = document.createElement("div");
      pillRow.className = "mini-pills";
      for (const o of st.offices) {
        const mp = document.createElement("span");
        mp.className = `mini-pill ${o.status === "CLEARED" ? "ok" : "hold"}`;
        mp.title = `${OFFICE_NAMES[o.office]}: ${o.status} — ${o.reason}`;
        mp.textContent = `${OFFICE_SHORT[o.office]} ${o.status === "CLEARED" ? "✓" : "!"}`;
        pillRow.appendChild(mp);
      }
      detailTd.appendChild(pillRow);
    } else {
      detailTd.setAttribute("data-label", "Remarks");
      const ownOff = st.offices[0];
      const rsn = document.createElement("span");
      rsn.className = "field-hint";
      rsn.textContent = ownOff?.reason || "—";
      detailTd.appendChild(rsn);
    }
    tr.appendChild(detailTd);

    const actTd = document.createElement("td");
    actTd.setAttribute("data-label", "Action");
    const wrap = document.createElement("div");
    wrap.className = "inline-actions";
    const inspectBtn = document.createElement("button");
    inspectBtn.type = "button";
    inspectBtn.className = "secondary small";
    inspectBtn.textContent = isAdmin ? "Inspect" : "Manage";
    inspectBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openStudentDrawer(st);
    });
    wrap.appendChild(inspectBtn);

    if (isOsa) {
      const osaBtn = document.createElement("button");
      osaBtn.type = "button";
      osaBtn.className = "ghost small";
      osaBtn.textContent = "OSA";
      osaBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openOsaDialog(st);
      });
      wrap.appendChild(osaBtn);
    }

    actTd.appendChild(wrap);
    tr.appendChild(actTd);

    tr.addEventListener("click", () => openStudentDrawer(st));
    tbody.appendChild(tr);
  }
}

async function loadStaffRoster() {
  const isStaff = state.user?.role === "staff";
  const staffOffice = state.user?.office || "";
  if (isStaff && staffOffice) {
    const meta = MODULE_META[staffOffice];
    el("roster-heading").textContent = meta?.rosterHeading || "Office Clearance Queue";
    el("roster-scope-note").textContent =
      `${OFFICE_NAMES[staffOffice] || staffOffice} clearance queue.`;
  } else {
    el("roster-heading").textContent = "Campus Student Clearance Roster";
    el("roster-scope-note").textContent =
      "Administrator view — click any student row to inspect or update clearance across offices.";
  }

  const data = await apiFetch("/api/staff/students");
  state.rosterCache = data.students;
  state.selectedIds.clear();
  el("select-all-chk").checked = false;
  updateBulkToolbar();
  renderRosterRows();
}

/* -------------------------------------------------------------------------- */
/* 3B. Dedicated Per-Office Module Workspace                                  */
/* -------------------------------------------------------------------------- */
async function loadStaffRejectLog() {
  const rejects = await apiFetch("/api/admin/reject-log");
  const manifestBody = el("staff-manifest-body");
  manifestBody.replaceChildren();
  if (!rejects.manifests.length) {
    const tr = document.createElement("tr");
    tr.appendChild(makeCell("No export manifests recorded yet.", "Info"));
    tr.firstChild.colSpan = 3;
    manifestBody.appendChild(tr);
  } else {
    for (const mf of rejects.manifests) {
      const tr = document.createElement("tr");
      tr.appendChild(makeCell(mf.file_name, "File"));
      const stTd = document.createElement("td");
      stTd.setAttribute("data-label", "Status");
      stTd.appendChild(makeBadge(mf.status));
      tr.appendChild(stTd);
      tr.appendChild(makeCell(mf.reason, "Outcome"));
      manifestBody.appendChild(tr);
    }
  }

  const rejectBody = el("staff-reject-body");
  rejectBody.replaceChildren();
  if (!rejects.rejects.length) {
    const tr = document.createElement("tr");
    tr.appendChild(makeCell("No rejected rows for this office.", "Info"));
    tr.firstChild.colSpan = 2;
    rejectBody.appendChild(tr);
  } else {
    for (const rj of rejects.rejects) {
      const tr = document.createElement("tr");
      tr.appendChild(makeCell(`${rj.file_name} (${rj.row_ref})`, "File & Row"));
      tr.appendChild(makeCell(rj.reason, "Reason"));
      rejectBody.appendChild(tr);
    }
  }
}

async function loadOsaWorkspaceTable() {
  const data = await apiFetch("/api/staff/students");
  state.rosterCache = data.students;
  const tbody = el("osa-records-body");
  tbody.replaceChildren();
  for (const st of data.students) {
    const tr = document.createElement("tr");
    tr.appendChild(makeCell(`${st.full_name} (${st.student_id})`, "Student"));
    const stTd = document.createElement("td");
    stTd.setAttribute("data-label", "OSA Status");
    stTd.appendChild(makeBadge(st.overall_status));
    tr.appendChild(stTd);

    const det = st.student_affairs_detail;
    tr.appendChild(makeCell(det?.org_memberships || "—", "Organizations"));
    tr.appendChild(makeCell(String(det?.unreturned_equipment ?? 0), "Unreturned Items"));

    const actTd = document.createElement("td");
    actTd.setAttribute("data-label", "Action");
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "secondary small";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => {
      el("osa-inline-student").value = st.student_id;
      el("osa-inline-orgs").value = det?.org_memberships || "";
      el("osa-inline-equip").value = det?.unreturned_equipment ?? 0;
      el("osa-inline-notes").value = det?.notes || "";
      el("osa-inline-student").focus();
    });
    actTd.appendChild(editBtn);
    tr.appendChild(actTd);
    tbody.appendChild(tr);
  }
}

async function loadOfficeToolView() {
  const staffOffice = state.user?.office || "";
  const isLib = staffOffice === "library";
  const isAcct = staffOffice === "accounting";
  const isOsa = staffOffice === "student_affairs";
  const isReg = staffOffice === "registrar";

  el("tool-panel-import").classList.toggle("hidden", !(isLib || isAcct));
  el("tool-panel-osa").classList.toggle("hidden", !isOsa);
  el("tool-panel-registrar").classList.toggle("hidden", !isReg);
  el("tool-panel-office-export").classList.toggle("hidden", !(isLib || isAcct || isOsa));

  if (isLib) {
    el("office-tool-heading").textContent = "Main Library — XML Import";
    el("office-tool-subtitle").textContent =
      "Import Library borrower and fine records (.xml + .manifest.json).";
    el("staff-upload-title").textContent = "Upload Library Borrower XML";
    el("staff-upload-file-label").textContent = "Library Export File (.xml) *";
    el("staff-upload-data-file").accept = ".xml";
    await loadStaffRejectLog();
  } else if (isAcct) {
    el("office-tool-heading").textContent = "Accounting & Cashier — CSV Import";
    el("office-tool-subtitle").textContent =
      "Import Accounting tuition and fee balance records (.csv + .manifest.json).";
    el("staff-upload-title").textContent = "Upload Accounting Balance CSV";
    el("staff-upload-file-label").textContent = "Accounting Export File (.csv) *";
    el("staff-upload-data-file").accept = ".csv";
    await loadStaffRejectLog();
  } else if (isOsa) {
    el("office-tool-heading").textContent = "Student Affairs (OSA) — Equipment & Organizations";
    el("office-tool-subtitle").textContent =
      "Record student organization memberships and borrowed campus equipment.";
    await loadOsaWorkspaceTable();
  } else if (isReg) {
    el("office-tool-heading").textContent = "Registrar — Masterlist Sync & Official Exports";
    el("office-tool-subtitle").textContent =
      "Synchronize the official student masterlist and export institutional clearance reports (CSV, JSON, XML).";
    await loadRegistrarAnnouncements();
  }
}

async function loadRegistrarAnnouncements() {
  const wrap = el("reg-ann-list");
  if (!wrap) return;
  const data = await apiFetch("/api/staff/announcements");
  wrap.replaceChildren();
  const items = data.announcements || [];
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "field-hint";
    empty.textContent = "No custom announcements posted yet.";
    wrap.appendChild(empty);
    return;
  }
  for (const ann of items) {
    const card = document.createElement("article");
    card.className = "notice-card";
    const head = document.createElement("div");
    head.className = "notice-card-head";
    const title = document.createElement("span");
    title.className = "notice-card-title";
    title.textContent = ann.title;
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "danger small";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/staff/announcements/${ann.id}`, { method: "DELETE" });
        showBanner("Announcement deleted.");
        await loadRegistrarAnnouncements();
      } catch (err) {
        showBanner(err.message, true);
      }
    });
    head.append(title, delBtn);
    const msg = document.createElement("p");
    msg.className = "field-hint";
    msg.style.margin = "0.25rem 0 0";
    msg.textContent = `${ann.message} · ${(ann.created_at || "").slice(0, 10)}`;
    card.append(head, msg);
    wrap.appendChild(card);
  }
}

function openStudentDrawer(st) {
  el("drawer-student-id").value = st.student_id;
  el("drawer-student-name").textContent = st.full_name;
  el("drawer-student-meta").textContent =
    `${st.student_id} · ${st.program_name} · Year ${st.year_level} · ${st.registrar_status}`;

  const list = el("drawer-office-list");
  list.replaceChildren();
  for (const off of st.offices) {
    const card = document.createElement("div");
    card.className = `office-card ${off.status === "CLEARED" ? "is-cleared" : "is-hold"}`;
    const top = document.createElement("div");
    top.style.display = "flex";
    top.style.justifyContent = "space-between";
    top.style.alignItems = "center";
    const title = document.createElement("strong");
    title.textContent = OFFICE_NAMES[off.office] || off.office;
    top.append(title, makeBadge(off.status));
    const rsn = document.createElement("div");
    rsn.className = "field-hint";
    rsn.textContent = off.reason;
    card.append(top, rsn);
    list.appendChild(card);
  }

  const isAdmin = state.user?.role === "admin";
  const staffOffice = state.user?.office || "registrar";
  const offSel = el("drawer-office");
  if (!isAdmin) {
    offSel.value = staffOffice;
    offSel.disabled = true;
  } else {
    offSel.disabled = false;
    offSel.value = el("filter-office").value || "registrar";
  }

  const cur = st.offices.find((o) => o.office === offSel.value);
  el("drawer-status").value = cur?.status === "HOLD" ? "CLEARED" : "HOLD";
  el("drawer-reason").value = "";
  el("student-drawer").showModal();
}

function openOsaDialog(st = null) {
  el("osa-student-id").value = st ? st.student_id : "";
  el("osa-orgs").value = st?.student_affairs_detail?.org_memberships || "";
  el("osa-equipment").value = st?.student_affairs_detail?.unreturned_equipment ?? 0;
  el("osa-notes").value = st?.student_affairs_detail?.notes || "";
  el("osa-dialog").showModal();
}

/* -------------------------------------------------------------------------- */
/* 4. Verifier & Camera Scanner                                               */
/* -------------------------------------------------------------------------- */
function renderVerifiedSlipCard(res) {
  const card = el("verify-result-card");
  card.classList.remove("hidden");
  card.replaceChildren();

  const header = document.createElement("div");
  header.className = "card-header";
  const left = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.className = "card-title";
  h3.textContent = `${res.student.full_name} (${res.student.student_id})`;
  const sub = document.createElement("p");
  sub.className = "card-subtitle";
  sub.textContent = res.revoked
    ? `REVOKED BY LATER HOLD: ${res.revoke_reason}`
    : `${res.student.program_code} · Year ${res.student.year_level} · Valid through ${res.deadline_date}`;
  if (res.revoked) sub.style.color = "var(--hold)";
  left.append(h3, sub);
  header.append(left, makeBadge(res.revoked ? "REVOKED" : "VALID"));
  card.appendChild(header);

  const grid = document.createElement("div");
  grid.className = "office-cards-grid";
  for (const off of res.student.offices) {
    const oc = document.createElement("div");
    oc.className = `office-card ${off.status === "CLEARED" ? "is-cleared" : "is-hold"}`;
    const top = document.createElement("div");
    top.style.display = "flex";
    top.style.justifyContent = "space-between";
    const nm = document.createElement("strong");
    nm.textContent = OFFICE_NAMES[off.office] || off.office;
    top.append(nm, makeBadge(off.status));
    const rs = document.createElement("p");
    rs.className = "field-hint";
    rs.style.margin = "0";
    rs.textContent = off.reason;
    oc.append(top, rs);
    grid.appendChild(oc);
  }
  card.appendChild(grid);
}

async function startCameraScanner() {
  if (!navigator.mediaDevices?.getUserMedia) {
    showBanner("Camera access is unavailable in this browser. You can still scan an uploaded QR image.", true);
    return;
  }
  if (!("BarcodeDetector" in window) && typeof window.jsQR !== "function") {
    showBanner("QR decoding is unavailable. Upload a QR image or enter the DNSC-XXXX-XXXX short code.", true);
    return;
  }
  try {
    const detector = "BarcodeDetector" in window
      ? new window.BarcodeDetector({ formats: ["qr_code"] })
      : null;
    const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    state.cameraStream = stream;
    const video = el("qr-video");
    video.srcObject = stream;
    el("camera-scanner-box").classList.remove("hidden");
    video.play().catch(() => {});

    state.scanTimer = window.setInterval(async () => {
      try {
        let rawValue = "";
        if (detector) {
          const codes = await detector.detect(video);
          rawValue = codes[0]?.rawValue || "";
        } else {
          const canvas = el("qr-scan-canvas");
          const width = video.videoWidth;
          const height = video.videoHeight;
          if (!width || !height) return;
          canvas.width = width;
          canvas.height = height;
          const context = canvas.getContext("2d", { willReadFrequently: true });
          context.drawImage(video, 0, 0, width, height);
          const image = context.getImageData(0, 0, width, height);
          rawValue = window.jsQR(image.data, width, height, {
            inversionAttempts: "attemptBoth",
          })?.data || "";
        }
        if (rawValue) {
          el("verify-token-input").value = rawValue;
          stopCameraScanner();
          el("verify-slip-form").requestSubmit();
        }
      } catch {}
    }, 450);
  } catch (err) {
    const message = err.name === "NotAllowedError"
      ? "Camera permission was denied. Allow camera access or scan a QR image."
      : err.name === "NotFoundError"
        ? "No camera was found. You can scan a QR image instead."
        : `Camera could not start: ${err.message}`;
    showBanner(message, true);
  }
}

async function scanQrImage(file) {
  if (!file || typeof window.jsQR !== "function") {
    showBanner("The uploaded QR image decoder is unavailable.", true);
    return;
  }
  try {
    const bitmap = await createImageBitmap(file);
    const canvas = el("qr-scan-canvas");
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    context.drawImage(bitmap, 0, 0);
    const image = context.getImageData(0, 0, bitmap.width, bitmap.height);
    const result = window.jsQR(image.data, bitmap.width, bitmap.height, {
      inversionAttempts: "attemptBoth",
    });
    bitmap.close();
    if (!result?.data) {
      showBanner("No QR code was found in that image. Try a clearer photo.", true);
      return;
    }
    stopCameraScanner();
    el("verify-token-input").value = result.data;
    el("verify-slip-form").requestSubmit();
  } catch (err) {
    showBanner(`QR image could not be read: ${err.message}`, true);
  }
}

function stopCameraScanner() {
  if (state.scanTimer) {
    clearInterval(state.scanTimer);
    state.scanTimer = null;
  }
  if (state.cameraStream) {
    for (const track of state.cameraStream.getTracks()) track.stop();
    state.cameraStream = null;
  }
  el("camera-scanner-box")?.classList.add("hidden");
}

/* -------------------------------------------------------------------------- */
/* 5. Posted Bulletin                                                         */
/* -------------------------------------------------------------------------- */
function renderPublicBulletin() {
  const q = el("public-search").value.trim().toLowerCase();
  const prog = el("public-program-filter").value;
  const rows = state.publicCache.filter((r) => {
    if (prog && r.program_code !== prog) return false;
    if (!q) return true;
    return r.student_id.toLowerCase().includes(q) || r.name.toLowerCase().includes(q);
  });

  const tbody = el("public-summary-body");
  tbody.replaceChildren();
  for (const r of rows) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.className = "mono";
    th.textContent = r.student_id;
    tr.appendChild(th);
    tr.appendChild(makeCell(r.name, "Student Name"));
    tr.appendChild(makeCell(`${r.program_code} · Y${r.year_level}`, "Program"));
    tr.appendChild(makeCell(r.registrar, "Registrar"));
    tr.appendChild(makeCell(r.library, "Library"));
    tr.appendChild(makeCell(r.accounting, "Accounting"));
    tr.appendChild(makeCell(r.student_affairs, "Student Affairs"));
    const ov = document.createElement("td");
    ov.setAttribute("data-label", "Overall");
    ov.appendChild(makeBadge(r.overall_status));
    tr.appendChild(ov);
    tbody.appendChild(tr);
  }
}

async function loadPublicBulletin() {
  const data = await apiFetch("/api/reports/public");
  state.publicCache = data.records;
  el("public-summary-stats").textContent =
    `${data.total_students} students · ${data.cleared_count} cleared · ${data.hold_count} on hold (IDs masked)`;
  renderPublicBulletin();
}

/* -------------------------------------------------------------------------- */
/* 6. Admin System Integration & Audit Center                                 */
/* -------------------------------------------------------------------------- */
async function loadHoldSummaryPreview() {
  const data = await apiFetch("/api/admin/hold-summary");
  const box = el("hold-summary-box");
  box.replaceChildren();
  for (const office of ["registrar", "library", "accounting", "student_affairs"]) {
    const count = data.counts[office] || 0;
    const row = document.createElement("div");
    row.style.display = "flex";
    row.style.justifyContent = "space-between";
    row.style.alignItems = "center";
    row.style.padding = "0.45rem 0.65rem";
    row.style.borderRadius = "8px";
    row.style.backgroundColor = "var(--surface-elev)";
    const lbl = document.createElement("strong");
    lbl.textContent = OFFICE_NAMES[office];
    const badge = makeBadge(count === 0 ? "CLEARED" : "HOLD");
    badge.textContent = `${count} on HOLD`;
    row.append(lbl, badge);
    box.appendChild(row);
  }
}

async function loadAdminCenter() {
  const [audit, rejects] = await Promise.all([
    apiFetch("/api/admin/audit-log?limit=100"),
    apiFetch("/api/admin/reject-log"),
  ]);

  const chain = audit.chain_integrity;
  const banner = el("audit-chain-banner");
  banner.classList.toggle("error", !chain.valid);
  banner.replaceChildren();
  const strong = document.createElement("strong");
  strong.textContent = chain.valid
    ? `Audit Ledger Integrity Verified (${chain.checked} blocks intact)`
    : `ALERT — Audit Chain Integrity Issue: ${chain.error}`;
  banner.appendChild(strong);

  const auditBody = el("audit-log-body");
  auditBody.replaceChildren();
  for (const entry of audit.entries) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.textContent = `#${entry.seq_no}`;
    tr.appendChild(th);
    tr.appendChild(makeCell((entry.created_at || "").replace("T", " ").slice(0, 19), "Timestamp"));
    tr.appendChild(makeCell(entry.actor_username, "Actor"));
    tr.appendChild(makeCell(entry.action, "Action"));
    tr.appendChild(makeCell(entry.target_student_id || "—", "Student"));
    tr.appendChild(makeCell(entry.details, "Details"));
    const hashTd = makeCell(`${entry.entry_hash.slice(0, 14)}…`, "Entry Hash");
    hashTd.className = "mono";
    tr.appendChild(hashTd);
    auditBody.appendChild(tr);
  }

  const rejectBody = el("reject-log-body");
  rejectBody.replaceChildren();
  for (const rj of rejects.rejects) {
    const tr = document.createElement("tr");
    tr.appendChild(makeCell(rj.source.toUpperCase(), "Source"));
    tr.appendChild(makeCell(`${rj.file_name} (${rj.row_ref})`, "Row Ref"));
    tr.appendChild(makeCell(rj.reason, "Reason"));
    rejectBody.appendChild(tr);
  }

  const manifestBody = el("manifest-log-body");
  manifestBody.replaceChildren();
  for (const mf of rejects.manifests) {
    const tr = document.createElement("tr");
    tr.appendChild(makeCell(mf.file_name, "File"));
    const stTd = document.createElement("td");
    stTd.setAttribute("data-label", "Status");
    stTd.appendChild(makeBadge(mf.status));
    tr.appendChild(stTd);
    tr.appendChild(makeCell(mf.reason, "Outcome"));
    manifestBody.appendChild(tr);
  }
}

async function downloadAuthenticatedFile(url, filename) {
  const resp = await fetch(url, { headers: { Authorization: `Bearer ${state.token}` } });
  if (!resp.ok) {
    showBanner(`Download failed (${resp.status})`, true);
    return;
  }
  const blob = await resp.blob();
  const objUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(objUrl);
}

/* -------------------------------------------------------------------------- */
/* Shared Account & Security View                                             */
/* -------------------------------------------------------------------------- */
function appendDetailRow(dl, label, value) {
  const row = document.createElement("div");
  row.className = "account-dl-row";
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  dd.textContent = value || "—";
  row.append(dt, dd);
  dl.appendChild(row);
}

function renderAccountView() {
  const u = state.user;
  if (!u) return;

  const isStudent = u.role === "student";
  const isStaff = u.role === "staff";
  const staffOffice = u.office || "";
  const displayName = u.full_name || u.username;

  el("acc-avatar").textContent = getUserInitial(u);
  el("acc-full-name").textContent = displayName;

  if (isStudent) {
    el("acc-role-badge").textContent = "Student Portal";
    el("acc-subline").textContent = `${u.student_id || u.username} · ${u.program_name || "DNSC Student"}`;
  } else if (isStaff) {
    const meta = MODULE_META[staffOffice] || MODULE_META.registrar;
    el("acc-role-badge").textContent = meta.pill;
    el("acc-subline").textContent = `${u.username} · ${OFFICE_NAMES[staffOffice] || staffOffice}`;
  } else {
    el("acc-role-badge").textContent = "Admin Console";
    el("acc-subline").textContent = `${u.username} · Campus-wide integration & security administrator`;
  }

  const dl = el("acc-details-list");
  dl.replaceChildren();
  appendDetailRow(dl, isStudent ? "Student ID" : "Username", u.student_id || u.username);
  appendDetailRow(dl, "Full Name", displayName);

  if (isStudent) {
    appendDetailRow(dl, "Academic Program", u.program_name ? `${u.program_code} — ${u.program_name}` : "—");
    appendDetailRow(dl, "Year Level", u.year_level ? `Year ${u.year_level}` : "—");
    appendDetailRow(dl, "Institutional Email", u.email || "—");
    appendDetailRow(dl, "Enrollment Status", u.registrar_status || "ENROLLED");
  } else if (isStaff) {
    appendDetailRow(dl, "Account Role", "Office Staff");
    appendDetailRow(dl, "Assigned Office", OFFICE_NAMES[staffOffice] || staffOffice);
    appendDetailRow(dl, "Access Isolation", `Restricted to ${OFFICE_NAMES[staffOffice] || staffOffice} records`);
  } else {
    appendDetailRow(dl, "Account Role", "Hub Administrator");
    appendDetailRow(dl, "Assigned Scope", "All 4 DNSC Offices (Administration)");
  }

  el("current-pw-input").value = "";
  el("new-pw-input").value = "";
  el("confirm-pw-input").value = "";
  el("account-pw-msg").classList.add("hidden");
  updateThemeButtonLabel();
}

let deferredInstallPrompt = null;

function updateInstallButtonVisibility() {
  const canInstall = Boolean(deferredInstallPrompt);
  const topBtn = el("install-app-btn");
  const authBtn = el("auth-install-btn");
  if (topBtn) topBtn.classList.toggle("hidden", !canInstall);
  if (authBtn) authBtn.classList.toggle("hidden", !canInstall);
}

/* -------------------------------------------------------------------------- */
/* Auth Lifecycle                                                             */
/* -------------------------------------------------------------------------- */
async function enterWorkspace() {
  const user = await apiFetch("/api/auth/me");
  state.user = user;
  state.studentData = null;

  const isStudent = user.role === "student";
  const isStaff = user.role === "staff";
  const isAdmin = user.role === "admin";
  const isStaffOrAdmin = isStaff || isAdmin;
  const staffOffice = user.office || "";
  const isOsa = isAdmin || (isStaff && staffOffice === "student_affairs");
  const canExportOrBulletin = isAdmin || (isStaff && staffOffice === "registrar");

  el("auth-view").classList.add("hidden");
  el("portal-view").classList.remove("hidden");

  const displayName = user.full_name || user.username;
  const initial = getUserInitial(user);
  el("sidebar-avatar").textContent = initial;
  el("topbar-avatar-btn").textContent = initial;
  el("sidebar-user-name").textContent = displayName;
  el("sidebar-user-role").textContent =
    isStudent ? "Student" : (staffOffice && isStaff ? `${OFFICE_NAMES[staffOffice] || staffOffice} Staff` : "Administrator");

  if (isStudent) {
    el("sidebar-brand-sub").textContent = "e-Clearance Hub";
    el("sidebar-module-pill").textContent = "Student Portal";
    el("topbar-app-name").textContent = "DNSC e-Clearance Hub";
  } else if (isStaff) {
    const meta = MODULE_META[staffOffice] || MODULE_META.registrar;
    el("sidebar-brand-sub").textContent = OFFICE_NAMES[staffOffice] || "DNSC Office";
    el("sidebar-module-pill").textContent = meta.pill;
    el("topbar-app-name").textContent = `DNSC e-Clearance Hub · ${meta.moduleTitle}`;
    el("nav-analytics-label").textContent = meta.analyticsNav;
    el("nav-roster-label").textContent = meta.rosterNav;
    el("nav-office-tool-label").textContent = meta.toolNav;
    el("mobile-office-tool-label").textContent = meta.mobileTool;
  } else {
    el("sidebar-brand-sub").textContent = "Administration";
    el("sidebar-module-pill").textContent = "Admin Console";
    el("topbar-app-name").textContent = "DNSC e-Clearance Hub · Administration";
    el("nav-analytics-label").textContent = "Campus Analytics";
    el("nav-roster-label").textContent = "Student Roster";
  }

  el("student-menu").classList.toggle("hidden", !isStudent);
  el("staff-menu").classList.toggle("hidden", !isStaffOrAdmin);
  el("mobile-student-nav").classList.toggle("hidden", !isStudent);
  el("mobile-staff-nav").classList.toggle("hidden", !isStaffOrAdmin);
  el("bell-notice-btn").classList.toggle("hidden", !isStudent);

  // Strict module navigation & control visibility
  el("nav-office-tool").classList.toggle("hidden", !isStaff);
  el("mobile-nav-office-tool").classList.toggle("hidden", !isStaff);
  el("nav-verify").classList.toggle("hidden", !canExportOrBulletin);
  el("mobile-nav-verify").classList.toggle("hidden", !canExportOrBulletin);
  el("nav-public").classList.toggle("hidden", !canExportOrBulletin);
  el("mobile-nav-public").classList.toggle("hidden", !canExportOrBulletin);
  el("nav-admin").classList.toggle("hidden", !isAdmin);
  el("admin-hold-dl-group").classList.toggle("hidden", !isAdmin);
  el("office-filter-group").classList.toggle("hidden", !isAdmin);
  el("registrar-export-group").classList.toggle("hidden", !canExportOrBulletin);
  el("open-osa-modal-btn").classList.toggle("hidden", !isOsa);
  updateInstallButtonVisibility();

  if (isStudent) {
    await switchView("view-student-dashboard");
  } else {
    await switchView("view-analytics");
  }
}

function signOut() {
  stopCameraScanner();
  state.token = "";
  state.user = null;
  state.studentData = null;
  localStorage.removeItem("hub_token");
  el("portal-view").classList.add("hidden");
  el("mobile-student-nav").classList.add("hidden");
  el("mobile-staff-nav").classList.add("hidden");
  el("auth-view").classList.remove("hidden");
  hideBanner();
}

/* -------------------------------------------------------------------------- */
/* Event Wiring                                                               */
/* -------------------------------------------------------------------------- */
document.addEventListener("DOMContentLoaded", async () => {
  initDialogs();
  updateThemeButtonLabel();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    updateInstallButtonVisibility();
  });
  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt = null;
    updateInstallButtonVisibility();
  });
  const handleInstallClick = async () => {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    await deferredInstallPrompt.userChoice.catch(() => {});
    deferredInstallPrompt = null;
    updateInstallButtonVisibility();
  };
  el("install-app-btn")?.addEventListener("click", handleInstallClick);
  el("auth-install-btn")?.addEventListener("click", handleInstallClick);

  window.addEventListener("storage", (e) => {
    if (e.key === "color-scheme") {
      document.querySelector('meta[name="color-scheme"]').content = e.newValue ?? "light dark";
      updateThemeButtonLabel();
    }
  });

  el("theme-toggle-btn").addEventListener("click", toggleTheme);
  el("dismiss-status-btn").addEventListener("click", hideBanner);

  function bindPasswordToggle(inputId, btnId) {
    el(btnId).addEventListener("click", () => {
      const pw = el(inputId);
      const btn = el(btnId);
      const showing = pw.type === "text";
      pw.type = showing ? "password" : "text";
      btn.setAttribute("aria-pressed", String(!showing));
      btn.textContent = showing ? "Show" : "Hide";
    });
  }

  bindPasswordToggle("login-password", "toggle-password-btn");
  bindPasswordToggle("current-pw-input", "toggle-curr-pw-btn");
  bindPasswordToggle("new-pw-input", "toggle-new-pw-btn");

  async function completeAuthSession(data) {
    state.token = data.access_token;
    localStorage.setItem("hub_token", state.token);
    el("login-password").value = "";
    el("login-error-msg").classList.add("hidden");
    await enterWorkspace();
  }

  function setLoginControlsDisabled(disabled) {
    el("login-submit-btn").disabled = disabled;
    for (const btn of document.querySelectorAll("[data-quick-preset]")) {
      btn.disabled = disabled;
    }
  }

  el("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errBox = el("login-error-msg");
    errBox.classList.add("hidden");
    setLoginControlsDisabled(true);
    try {
      const data = await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: el("login-username").value.trim(),
          password: el("login-password").value,
        }),
      });
      await completeAuthSession(data);
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
    } finally {
      setLoginControlsDisabled(false);
    }
  });

  for (const quickBtn of document.querySelectorAll("[data-quick-preset]")) {
    quickBtn.addEventListener("click", async () => {
      const errBox = el("login-error-msg");
      errBox.classList.add("hidden");
      setLoginControlsDisabled(true);
      try {
        const payload = { preset: quickBtn.dataset.quickPreset };
        if (payload.preset === "student_hold") {
          const prog = el("quick-hold-course")?.value || "";
          if (prog) payload.program_code = prog;
        }
        const data = await apiFetch("/api/auth/quick-login", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        await completeAuthSession(data);
      } catch (err) {
        errBox.textContent = err.message;
        errBox.classList.remove("hidden");
      } finally {
        setLoginControlsDisabled(false);
      }
    });
  }

  el("logout-btn").addEventListener("click", signOut);
  el("bell-notice-btn").addEventListener("click", () => {
    el("bell-dot").classList.add("hidden");
    switchView("view-student-announcements");
  });

  for (const btn of document.querySelectorAll("[data-view]")) {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  }

  el("refresh-analytics-btn").addEventListener("click", loadAnalyticsView);

  // Student slip actions
  el("copy-code-btn").addEventListener("click", async () => {
    const code = el("slip-short-code").textContent;
    if (code && navigator.clipboard) {
      await navigator.clipboard.writeText(code);
      showBanner(`Verification code ${code} copied.`);
    }
  });

  el("copy-slip-btn").addEventListener("click", async () => {
    const tok = el("slip-token-preview").textContent;
    if (tok && navigator.clipboard) {
      await navigator.clipboard.writeText(tok);
      showBanner("Verification code copied.");
    }
  });

  el("refresh-slip-btn").addEventListener("click", () => refreshStudentSlip());
  el("download-qr-btn").addEventListener("click", () => {
    const src = el("slip-qr-img").src;
    if (!src) return;
    const code = (el("slip-short-code").textContent || "dnsc-clearance").trim();
    const a = document.createElement("a");
    a.href = src;
    a.download = `${code}_qr.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    showBanner(`QR code downloaded (${code}_qr.png).`);
  });

  // Roster facets & filters
  for (const fp of document.querySelectorAll(".facet-pill")) {
    fp.addEventListener("click", () => {
      state.activeFacet = fp.dataset.facet;
      for (const other of document.querySelectorAll(".facet-pill")) {
        other.setAttribute("aria-pressed", String(other === fp));
      }
      renderRosterRows();
    });
  }

  el("roster-search").addEventListener("input", renderRosterRows);
  el("filter-office").addEventListener("change", renderRosterRows);
  el("filter-program").addEventListener("change", renderRosterRows);

  el("select-all-chk").addEventListener("change", (e) => {
    const visible = getFilteredRoster();
    if (e.target.checked) {
      for (const s of visible) state.selectedIds.add(s.student_id);
    } else {
      state.selectedIds.clear();
    }
    updateBulkToolbar();
    renderRosterRows();
  });

  el("bulk-deselect-btn").addEventListener("click", () => {
    state.selectedIds.clear();
    el("select-all-chk").checked = false;
    updateBulkToolbar();
    renderRosterRows();
  });

  async function runBulk(targetStatus) {
    const office = state.user?.role === "admin"
      ? (el("filter-office").value || "registrar")
      : state.user?.office;
    if (!office || office === "all") {
      showBanner("Select a specific office filter before running bulk actions.", true);
      return;
    }
    const reason = targetStatus === "HOLD"
      ? (window.prompt(`Enter HOLD reason for ${state.selectedIds.size} student(s) (${office}):`, "Pending verification") || "")
      : `Cleared by ${state.user.username}`;
    if (targetStatus === "HOLD" && !reason.trim()) return;

    try {
      const res = await apiFetch("/api/staff/bulk-clearances", {
        method: "POST",
        body: JSON.stringify({
          student_ids: Array.from(state.selectedIds),
          office,
          status: targetStatus,
          reason,
        }),
      });
      showBanner(`Updated ${res.updated_count} student(s) in ${office} → ${res.status}.`);
      await loadStaffRoster();
    } catch (err) {
      showBanner(err.message, true);
    }
  }

  el("bulk-clear-btn").addEventListener("click", () => runBulk("CLEARED"));
  el("bulk-hold-btn").addEventListener("click", () => runBulk("HOLD"));

  el("close-drawer-btn").addEventListener("click", () => el("student-drawer").close());
  el("drawer-action-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const sid = el("drawer-student-id").value;
    const office = el("drawer-office").value;
    const statusVal = el("drawer-status").value;
    const reason = el("drawer-reason").value.trim();
    if (statusVal === "HOLD" && !reason) {
      showBanner("Please provide a reason when placing a HOLD.", true);
      return;
    }
    try {
      await apiFetch(`/api/staff/clearances/${encodeURIComponent(sid)}`, {
        method: "POST",
        body: JSON.stringify({ office, status: statusVal, reason }),
      });
      el("student-drawer").close();
      showBanner(`Saved ${sid} (${office}) → ${statusVal}.`);
      await loadStaffRoster();
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("open-osa-modal-btn").addEventListener("click", () => openOsaDialog());
  el("close-osa-dialog").addEventListener("click", () => el("osa-dialog").close());
  el("cancel-osa-dialog").addEventListener("click", () => el("osa-dialog").close());

  el("osa-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const sid = el("osa-student-id").value.trim();
    try {
      await apiFetch(`/api/staff/student-affairs/${encodeURIComponent(sid)}`, {
        method: "POST",
        body: JSON.stringify({
          org_memberships: el("osa-orgs").value.trim(),
          unreturned_equipment: Number(el("osa-equipment").value),
          notes: el("osa-notes").value.trim(),
        }),
      });
      el("osa-dialog").close();
      showBanner(`Saved Student Affairs record for ${sid}.`);
      await loadStaffRoster();
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("export-csv-btn").addEventListener("click", () => {
    const masked = el("export-masked-chk").checked;
    downloadAuthenticatedFile(`/api/reports/export?format=csv&masked=${masked}`, "dnsc_clearance_report.csv");
  });
  el("export-json-btn").addEventListener("click", () => {
    const masked = el("export-masked-chk").checked;
    downloadAuthenticatedFile(`/api/reports/export?format=json&masked=${masked}`, "dnsc_clearance_report.json");
  });
  el("export-xml-btn").addEventListener("click", () => {
    const masked = el("export-masked-chk").checked;
    downloadAuthenticatedFile(`/api/reports/export?format=xml&masked=${masked}`, "dnsc_clearance_report.xml");
  });

  el("start-camera-btn").addEventListener("click", startCameraScanner);
  el("stop-camera-btn").addEventListener("click", stopCameraScanner);
  el("qr-image-input").addEventListener("change", (event) => {
    scanQrImage(event.target.files?.[0]);
  });
  el("verify-slip-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    hideBanner();
    try {
      const res = await apiFetch("/api/clearance/verify", {
        method: "POST",
        body: JSON.stringify({ token: el("verify-token-input").value.trim() }),
      });
      renderVerifiedSlipCard(res);
      showBanner(
        res.revoked
          ? `Slip REVOKED for ${res.student.full_name}: ${res.revoke_reason}`
          : `Verified active clearance slip for ${res.student.full_name}.`,
        Boolean(res.revoked)
      );
    } catch (err) {
      el("verify-result-card").classList.add("hidden");
      showBanner(err.message, true);
    }
  });

  el("public-search").addEventListener("input", renderPublicBulletin);
  el("public-program-filter").addEventListener("change", renderPublicBulletin);

  el("sync-registrar-btn").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/sync-registrar", { method: "POST" });
      showBanner(`Registrar synced (${res.source}): ${res.sync.synced} students.`);
      await loadAdminCenter();
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("run-imports-btn").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/run-imports", { method: "POST" });
      showBanner(`Processed ${res.processed.length} file(s), rejected ${res.rejected_files.length}.`);
      await loadAdminCenter();
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("reset-demo-btn")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/reset-demo", { method: "POST" });
      showBanner(`Demo data reset (${res.students_synced} students restored).`);
      await loadAdminCenter();
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("upload-import-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const formData = new FormData();
    formData.append("data_file", el("upload-data-file").files[0]);
    formData.append("manifest_file", el("upload-manifest-file").files[0]);
    const info = el("upload-import-result");
    try {
      const res = await apiFetch("/api/admin/upload-import", { method: "POST", body: formData });
      if (res.processed.length > 0) {
        const p = res.processed[0];
        info.textContent = `Imported ${p.file}: ${p.accepted} accepted, ${p.rejected} rejected.`;
        showBanner(`Imported ${p.file}.`);
      } else if (res.rejected_files.length > 0) {
        const r = res.rejected_files[0];
        info.textContent = `Rejected ${r.file}: ${r.reason}`;
        showBanner(`Rejected ${r.file}: ${r.reason}`, true);
      }
      await loadAdminCenter();
    } catch (err) {
      info.textContent = err.message;
      showBanner(err.message, true);
    }
  });

  el("load-hold-summary-btn").addEventListener("click", loadHoldSummaryPreview);
  el("dl-hold-txt-btn").addEventListener("click", () =>
    downloadAuthenticatedFile("/api/admin/hold-summary?download=txt", "daily_hold_summary.txt")
  );
  el("dl-hold-json-btn").addEventListener("click", () =>
    downloadAuthenticatedFile("/api/admin/hold-summary?download=json", "daily_hold_summary.json")
  );
  el("refresh-audit-btn").addEventListener("click", loadAdminCenter);

  // Dedicated per-office module workspace wiring
  el("staff-upload-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const formData = new FormData();
    formData.append("data_file", el("staff-upload-data-file").files[0]);
    formData.append("manifest_file", el("staff-upload-manifest-file").files[0]);
    const info = el("staff-upload-result");
    try {
      const res = await apiFetch("/api/admin/upload-import", { method: "POST", body: formData });
      if (res.processed.length > 0) {
        const p = res.processed[0];
        info.textContent = `Imported ${p.file}: ${p.accepted} accepted, ${p.rejected} rejected.`;
        showBanner(`Imported ${p.file} into ${OFFICE_NAMES[state.user?.office] || "module"}.`);
      } else if (res.rejected_files.length > 0) {
        const r = res.rejected_files[0];
        info.textContent = `Rejected ${r.file}: ${r.reason}`;
        showBanner(`Rejected ${r.file}: ${r.reason}`, true);
      }
      await loadStaffRejectLog();
    } catch (err) {
      info.textContent = err.message;
      showBanner(err.message, true);
    }
  });

  el("refresh-staff-rejects-btn").addEventListener("click", loadStaffRejectLog);

  el("osa-inline-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const sid = el("osa-inline-student").value.trim();
    try {
      await apiFetch(`/api/staff/student-affairs/${encodeURIComponent(sid)}`, {
        method: "POST",
        body: JSON.stringify({
          org_memberships: el("osa-inline-orgs").value.trim(),
          unreturned_equipment: Number(el("osa-inline-equip").value),
          notes: el("osa-inline-notes").value.trim(),
        }),
      });
      showBanner(`Saved Student Affairs record for ${sid}.`);
      await loadOsaWorkspaceTable();
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("reg-tool-sync-btn").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/sync-registrar", { method: "POST" });
      showBanner(`Registrar masterlist synced (${res.source}): ${res.sync.synced} students.`);
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("reg-exp-csv").addEventListener("click", () => {
    const masked = el("reg-exp-masked").checked;
    downloadAuthenticatedFile(`/api/reports/export?format=csv&masked=${masked}`, "dnsc_registrar_clearance.csv");
  });
  el("reg-exp-json").addEventListener("click", () => {
    const masked = el("reg-exp-masked").checked;
    downloadAuthenticatedFile(`/api/reports/export?format=json&masked=${masked}`, "dnsc_registrar_clearance.json");
  });
  el("reg-exp-xml").addEventListener("click", () => {
    const masked = el("reg-exp-masked").checked;
    downloadAuthenticatedFile(`/api/reports/export?format=xml&masked=${masked}`, "dnsc_registrar_clearance.xml");
  });
  el("staff-exp-csv")?.addEventListener("click", () => {
    const off = state.user?.office || "office";
    downloadAuthenticatedFile("/api/reports/office-export?format=csv", `dnsc_${off}_clearance.masked.csv`);
  });
  el("staff-exp-json")?.addEventListener("click", () => {
    const off = state.user?.office || "office";
    downloadAuthenticatedFile("/api/reports/office-export?format=json", `dnsc_${off}_clearance.masked.json`);
  });

  el("reg-announcement-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/staff/announcements", {
        method: "POST",
        body: JSON.stringify({
          title: el("reg-ann-title").value.trim(),
          message: el("reg-ann-message").value.trim(),
        }),
      });
      el("reg-announcement-form").reset();
      showBanner("Announcement posted to Student Portal.");
      await loadRegistrarAnnouncements();
    } catch (err) {
      showBanner(err.message, true);
    }
  });

  el("sidebar-account-btn").addEventListener("click", () => switchView("view-account"));
  el("topbar-avatar-btn").addEventListener("click", () => switchView("view-account"));
  el("acc-signout-btn").addEventListener("click", signOut);

  for (const tBtn of document.querySelectorAll("[data-theme-choice]")) {
    tBtn.addEventListener("click", () => applyThemeChoice(tBtn.dataset.themeChoice));
  }

  el("password-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const msgBox = el("account-pw-msg");
    const newPw = el("new-pw-input").value;
    const confPw = el("confirm-pw-input").value;

    if (newPw !== confPw) {
      msgBox.textContent = "New password and confirmation do not match.";
      msgBox.style.color = "var(--hold)";
      msgBox.classList.remove("hidden");
      return;
    }

    try {
      await apiFetch("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: el("current-pw-input").value,
          new_password: newPw,
        }),
      });
      el("current-pw-input").value = "";
      el("new-pw-input").value = "";
      el("confirm-pw-input").value = "";
      msgBox.textContent = "Password updated successfully.";
      msgBox.style.color = "var(--ok)";
      msgBox.classList.remove("hidden");
      showBanner("Password updated.");
    } catch (err) {
      msgBox.textContent = err.message;
      msgBox.style.color = "var(--hold)";
      msgBox.classList.remove("hidden");
    }
  });

  if (state.token) {
    try {
      await enterWorkspace();
    } catch {
      signOut();
    }
  }
});
