"use strict";
/* GATHER front-end. Each page is a render...() function that asks the server
   for data (api) and writes HTML into #view. Buttons use data-act="..." and are
   handled in ONE place: the click listener near the bottom. */

const state = { view: "dashboard", eventId: localStorage.getItem("gatherEvent") || "", events: [], search: "", filter: "all" };
const TITLES = { dashboard: "Dashboard", events: "Events", participants: "Participants",
  attendance: "Attendance", waitlist: "Waitlist", reports: "Reports" };
const NEEDS_EVENT = ["participants", "attendance", "waitlist"];   // pages about ONE event

const $ = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (text) => text ? new Date(text.replace(" ", "T")).toLocaleString([],
  { dateStyle: "medium", timeStyle: "short" }) : "";
const eventQuery = () => state.eventId ? `?event_id=${state.eventId}` : "";

async function api(path, method = "GET", body) {
  const response = await fetch("/api" + path, {
    method, headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== "/login" && path !== "/me") {
    lock();                                   // session ended: back to the login page
    throw new Error("Please log in again.");
  }
  if (!response.ok) throw new Error(data.error || "Something went wrong.");
  return data;
}

/* ---------- login / logout ---------- */
function lock() { document.body.classList.add("locked"); $("#loginError").textContent = ""; }
function unlock() { document.body.classList.remove("locked"); }

let signupMode = false;                         // false = Log in form, true = Create account form
function setSignupMode(on) {
  signupMode = on;
  $("#confirmRow").hidden = !on;
  $("#loginSubmit").textContent = on ? "Create account" : "Log in";
  $("#modeToggle").textContent = on ? "Already have an account? Log in" : "New here? Create an account";
  $("#loginForm").password.autocomplete = on ? "new-password" : "current-password";
  $("#loginError").textContent = "";
}

async function start() {
  try { await api("/me"); unlock(); showView("dashboard"); }
  catch { lock(); }
}

let toastTimer;
function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "show" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.className = ""), 4000);
}

/* Run an action; show success or error message; then refresh the page. */
async function run(action, successMessage) {
  try {
    const result = await action();
    let message = typeof successMessage === "function" ? successMessage(result) : successMessage;
    if (result && result.promoted && result.promoted.length) {
      message += ` ${result.promoted.join(", ")} moved from the waitlist to a confirmed seat.`;
    }
    if (message) toast(message);
    await refresh();
    return true;
  } catch (error) {
    toast(error.message, true);
    return false;
  }
}

/* ---------- shared pieces ---------- */
const sampleBadge = (e) => e.is_sample ? '<span class="badge sample">SAMPLE DATA</span>' : "";
const card = (label, value, note) => `<div class="card"><div class="label">${label}</div>
  <div class="value">${value}</div><div class="note">${note}</div></div>`;
const percent = (v) => v === null ? "—" : v + "%";
const currentEvent = () => state.events.find((e) => String(e.id) === String(state.eventId));

function seatsCell(e) {
  const pct = Math.min(100, Math.round(100 * e.confirmed / e.capacity));
  return `<span class="bar"><span style="width:${pct}%"></span></span>${e.confirmed} / ${e.capacity}`;
}

function eventsTable(list, withActions) {
  if (!list.length) return '<div class="empty">No events yet. Create one on the Events page.</div>';
  return `<div class="table-wrap"><table><thead><tr><th>Event</th><th>Date</th><th>Venue</th>
    <th>Seats filled</th><th>Waitlist</th><th>Checked in</th>${withActions ? "<th></th>" : ""}</tr></thead><tbody>
    ${list.map((e) => `<tr><td><strong>${esc(e.name)}</strong>${sampleBadge(e)}</td><td>${fmt(e.date)}</td>
      <td>${esc(e.venue)}</td><td>${seatsCell(e)}</td><td>${e.waitlisted}</td><td>${e.checked_in}</td>
      ${withActions ? `<td class="actions"><button class="btn small ghost" data-act="edit-event" data-id="${e.id}">Edit</button>
      <button class="btn small danger" data-act="delete-event" data-id="${e.id}">Delete</button></td>` : ""}</tr>`).join("")}
    </tbody></table></div>`;
}

/* ---------- pages ---------- */
async function renderDashboard() {
  const { totals, events } = await api("/summary" + eventQuery());
  $("#view").innerHTML = `<div class="cards">
    ${card("Registered participants", totals.registered, "confirmed seats")}
    ${card("Attendees", totals.attended, "checked in")}
    ${card("Waitlisted", totals.waitlisted, "waiting for a seat")}
    ${card("No-show rate", percent(totals.no_show_rate),
      totals.no_show_rate === null ? "No event has started yet" : "confirmed but not checked in, for events that have started")}
    </div><section class="panel"><h2>Events</h2>${eventsTable(events, false)}</section>`;
}

async function renderEvents() {
  const hasSample = state.events.some((e) => e.is_sample);
  $("#view").innerHTML = `<div class="toolbar"><button class="btn" data-act="new-event">New event</button>
    <span class="grow"></span>
    ${hasSample ? '<button class="btn ghost" data-act="remove-sample">Remove sample data</button>'
                : '<button class="btn ghost" data-act="load-sample">Load sample data</button>'}</div>
    ${hasSample ? '<div class="banner">Events marked SAMPLE DATA are demo examples, not real records. Remove them any time.</div>' : ""}
    <section class="panel">${eventsTable(state.events, true)}</section>`;
}

function needEventMessage() {
  if (!state.events.length) return '<div class="panel empty">Create an event first on the Events page.</div>';
  return '<div class="panel empty">Choose an event from the selector at the top right.</div>';
}

async function renderParticipants() {
  if (!state.eventId) return ($("#view").innerHTML = needEventMessage());
  const { event, participants } = await api(`/events/${state.eventId}/participants`);
  const full = event.confirmed >= event.capacity;
  $("#view").innerHTML = `<section class="panel"><h2>Register a participant for ${esc(event.name)}</h2>
    <form id="registerForm" class="row">
      <label>Full name <input name="name" required maxlength="120"></label>
      <label>Email address <input name="email" type="email" required></label>
      <label>Contact number <input name="phone" type="tel" required placeholder="e.g. 0917 123 4567"></label>
      <button class="btn" type="submit">Register</button>
    </form>
    <p class="hint">${event.confirmed} of ${event.capacity} seats confirmed.
      ${full ? "The event is full: new registrations join the waitlist." : "New registrations get a confirmed seat."}</p></section>
    <section class="panel"><h2>Registrations (${participants.length})</h2>
    ${participants.length ? `<div class="toolbar">
      <input id="search" type="search" placeholder="Search by name, email or contact" style="min-width:260px" value="${esc(state.search)}">
      <select id="statusFilter">
        <option value="all">All statuses</option>
        <option value="confirmed">Confirmed</option>
        <option value="waitlisted">Waitlisted</option>
      </select></div>
      <div class="table-wrap"><table><thead><tr><th>Name</th><th>Email</th><th>Contact</th>
      <th>Status</th><th>Registered</th><th></th></tr></thead><tbody>
      ${participants.map((p) => `<tr data-search="${esc((p.name + " " + p.email + " " + p.phone).toLowerCase())}" data-status="${p.status}"><td>${esc(p.name)}</td><td>${esc(p.email)}</td><td>${esc(p.phone)}</td>
        <td>${p.status === "confirmed" ? '<span class="badge">Confirmed</span>'
          : `<span class="badge wait">Waitlist #${p.waitlist_position}</span>`}</td>
        <td>${fmt(p.registered_at)}</td>
        <td class="actions"><button class="btn small danger" data-act="remove-participant" data-id="${p.id}"
          data-name="${esc(p.name)}">Remove</button></td></tr>`).join("")}</tbody></table></div>`
      : '<div class="empty">No one has registered yet.</div>'}</section>`;
  applyFilters();
}

async function renderAttendance() {
  if (!state.eventId) return ($("#view").innerHTML = needEventMessage());
  const { event, participants } = await api(`/events/${state.eventId}/participants`);
  const confirmed = participants.filter((p) => p.status === "confirmed");
  $("#view").innerHTML = `<section class="panel"><h2>${esc(event.name)}</h2>
    <p class="hint" style="margin:0 0 14px">${event.checked_in} of ${event.confirmed} confirmed participants checked in.</p>
    <div class="toolbar"><input id="search" type="search" placeholder="Search by name or email" style="min-width:260px" value="${esc(state.search)}">
      <select id="statusFilter">
        <option value="all">All attendance</option>
        <option value="checked_in">Checked in</option>
        <option value="not_checked_in">Not checked in</option>
      </select></div>
    ${confirmed.length ? `<div class="table-wrap"><table><thead><tr><th>Name</th><th>Email</th><th>Attendance</th><th></th></tr></thead><tbody>
      ${confirmed.map((p) => `<tr data-search="${esc((p.name + " " + p.email).toLowerCase())}" data-status="${p.checked_in_at ? "checked_in" : "not_checked_in"}"><td>${esc(p.name)}</td><td>${esc(p.email)}</td>
        <td>${p.checked_in_at ? `<span class="badge">Checked in ${fmt(p.checked_in_at)}</span>` : '<span class="badge muted">Not checked in</span>'}</td>
        <td class="actions">${p.checked_in_at
          ? `<button class="btn small ghost" data-act="undo-check-in" data-id="${p.id}">Undo check-in</button>`
          : `<button class="btn small" data-act="check-in" data-id="${p.id}">Check in</button>`}</td></tr>`).join("")}</tbody></table></div>`
      : '<div class="empty">No confirmed participants yet.</div>'}</section>`;
  applyFilters();
}

async function renderWaitlist() {
  if (!state.eventId) return ($("#view").innerHTML = needEventMessage());
  const { event, participants } = await api(`/events/${state.eventId}/participants`);
  const waiting = participants.filter((p) => p.status === "waitlisted");
  $("#view").innerHTML = `<section class="panel"><h2>Waitlist for ${esc(event.name)}</h2>
    <p class="hint" style="margin:0 0 14px">${event.confirmed} of ${event.capacity} seats confirmed. When a confirmed
      registration is removed, or capacity is increased, the first person below gets the seat automatically.</p>
    ${waiting.length ? `<div class="table-wrap"><table><thead><tr><th>Position</th><th>Name</th><th>Email</th><th>Contact</th><th>Joined</th><th></th></tr></thead><tbody>
      ${waiting.map((p) => `<tr><td><span class="badge wait">#${p.waitlist_position}</span></td><td>${esc(p.name)}</td>
        <td>${esc(p.email)}</td><td>${esc(p.phone)}</td><td>${fmt(p.registered_at)}</td>
        <td class="actions"><button class="btn small danger" data-act="remove-participant" data-id="${p.id}"
          data-name="${esc(p.name)}">Remove</button></td></tr>`).join("")}</tbody></table></div>`
      : '<div class="empty">The waitlist is empty.</div>'}</section>`;
}

async function renderReports() {
  const { totals, events } = await api("/summary" + eventQuery());
  const registered = events.reduce((n, e) => n + e.confirmed + e.waitlisted, 0);
  $("#view").innerHTML = `<div class="toolbar"><span class="grow"></span>
    <a class="btn" href="/api/export.csv${eventQuery()}">Export participants to CSV</a></div>
    <div class="cards">
      ${card("Registration summary", registered, `${totals.registered} confirmed, ${totals.waitlisted} waitlisted`)}
      ${card("Attendance summary", totals.attended, "participants checked in")}
      ${card("Attendance rate", percent(totals.attendance_rate), "of confirmed, events that have started")}
      ${card("No-shows", totals.no_shows === null ? "—" : totals.no_shows, `no-show rate ${percent(totals.no_show_rate)}`)}
    </div><section class="panel"><h2>Per-event statistics</h2>
    ${events.length ? `<div class="table-wrap"><table><thead><tr><th>Event</th><th>Date</th><th>Capacity</th><th>Confirmed</th>
      <th>Waitlisted</th><th>Checked in</th><th>No-shows</th><th>No-show rate</th></tr></thead><tbody>
      ${events.map((e) => `<tr><td><strong>${esc(e.name)}</strong>${sampleBadge(e)}</td><td>${fmt(e.date)}</td><td>${e.capacity}</td>
        <td>${e.confirmed}</td><td>${e.waitlisted}</td><td>${e.checked_in}</td>
        <td>${e.no_shows === null ? '<span class="badge muted">Not started</span>' : e.no_shows}</td>
        <td>${e.started && e.confirmed ? percent(Math.round(1000 * e.no_shows / e.confirmed) / 10) : "—"}</td></tr>`).join("")}
      </tbody></table></div>` : '<div class="empty">No events yet.</div>'}
    <p class="hint">No-shows are confirmed participants who never checked in, counted only after an event's start time has passed.</p></section>`;
}

const RENDERERS = { dashboard: renderDashboard, events: renderEvents, participants: renderParticipants,
  attendance: renderAttendance, waitlist: renderWaitlist, reports: renderReports };

/* ---------- navigation and refresh ---------- */
function fillEventSelect() {
  if (state.eventId && !currentEvent()) state.eventId = "";
  $("#eventSelect").innerHTML = '<option value="">All events</option>' +
    state.events.map((e) => `<option value="${e.id}">${esc(e.name)}</option>`).join("");
  $("#eventSelect").value = state.eventId;
  $("#eventPicker").classList.toggle("hidden", state.view === "events");
}

async function refresh() {
  try {
    state.events = await api("/events");
    fillEventSelect();
    await RENDERERS[state.view]();
  } catch (error) {
    $("#view").innerHTML = `<div class="panel empty">Could not load data: ${esc(error.message)}</div>`;
  }
}

function showView(view) {
  if (state.view !== view) { state.search = ""; state.filter = "all"; }
  state.view = view;
  $("#title").textContent = TITLES[view];
  document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  refresh();
}

/* ---------- event dialog ---------- */
function openEventDialog(event) {
  $("#eventDialogTitle").textContent = event ? "Edit event" : "New event";
  $("#eventId").value = event ? event.id : "";
  $("#eventName").value = event ? event.name : "";
  $("#eventDate").value = event ? event.date : "";
  $("#eventVenue").value = event ? event.venue : "";
  $("#eventCapacity").value = event ? event.capacity : "";
  $("#eventDialog").showModal();
}

/* ---------- one place for every button ---------- */
document.addEventListener("click", async (e) => {
  const nav = e.target.closest("#nav button[data-view]");
  if (nav) return showView(nav.dataset.view);
  const button = e.target.closest("[data-act]");
  if (!button) return;
  const id = button.dataset.id;
  switch (button.dataset.act) {
    case "toggle-signup": return setSignupMode(!signupMode);
    case "logout":
      await api("/logout", "POST").catch(() => {});
      state.search = ""; state.filter = "all"; $("#view").innerHTML = "";
      return lock();
    case "new-event": return openEventDialog(null);
    case "edit-event": return openEventDialog(state.events.find((ev) => String(ev.id) === id));
    case "close-dialog": return $("#eventDialog").close();
    case "delete-event": {
      const ev = state.events.find((x) => String(x.id) === id);
      if (confirm(`Delete "${ev.name}" and all of its registrations? This cannot be undone.`)) {
        run(() => api(`/events/${id}`, "DELETE"), "Event deleted.");
      }
      return;
    }
    case "remove-participant":
      if (confirm(`Remove ${button.dataset.name}'s registration?`)) {
        run(() => api(`/participants/${id}`, "DELETE"), "Registration removed.");
      }
      return;
    case "check-in": return run(() => api(`/participants/${id}/check-in`, "POST"), "Checked in.");
    case "undo-check-in": return run(() => api(`/participants/${id}/undo-check-in`, "POST"), "Check-in undone.");
    case "load-sample": return run(() => api("/sample-data", "POST"), "Sample data loaded.");
    case "remove-sample":
      if (confirm("Remove all sample events and their registrations?")) {
        run(() => api("/sample-data", "DELETE"), "Sample data removed.");
      }
      return;
  }
});

document.addEventListener("submit", async (e) => {
  if (e.target.id === "loginForm") {
    e.preventDefault();
    const form = e.target;
    try {
      if (signupMode && form.password.value !== form.confirm.value) throw new Error("The two passwords do not match.");
      await api(signupMode ? "/signup" : "/login", "POST", { username: form.username.value, password: form.password.value });
      form.reset();
      setSignupMode(false);
      unlock();
      showView("dashboard");
    } catch (error) {
      $("#loginError").textContent = error.message;
    }
    return;
  }
  if (e.target.id === "eventForm") {
    e.preventDefault();
    const id = $("#eventId").value;
    const body = { name: $("#eventName").value, date: $("#eventDate").value,
      venue: $("#eventVenue").value, capacity: $("#eventCapacity").value };
    const ok = await run(() => id ? api(`/events/${id}`, "PUT", body) : api("/events", "POST", body),
      id ? "Event updated." : "Event created.");
    if (ok) $("#eventDialog").close();
  }
  if (e.target.id === "registerForm") {
    e.preventDefault();
    const form = e.target;
    await run(() => api(`/events/${state.eventId}/participants`, "POST",
      Object.fromEntries(new FormData(form))),
      (r) => r.status === "confirmed" ? "Registered with a confirmed seat." : "Event is full. Added to the waitlist.");
  }
});

/* Search + status filter (Participants and Attendance pages).
   The choices are kept in `state`, so they survive a refresh after Check in / Remove. */
function applyFilters() {
  const box = $("#search"), select = $("#statusFilter");
  if (box) box.value = state.search;
  if (select) select.value = state.filter;
  const term = state.search.trim().toLowerCase();
  document.querySelectorAll("tr[data-search]").forEach((row) => {
    const matchesText = row.dataset.search.includes(term);
    const matchesStatus = state.filter === "all" || row.dataset.status === state.filter;
    row.hidden = !(matchesText && matchesStatus);
  });
}

document.addEventListener("input", (e) => {
  if (e.target.id !== "search") return;
  state.search = e.target.value;
  applyFilters();
});

document.addEventListener("change", (e) => {
  if (e.target.id !== "statusFilter") return;
  state.filter = e.target.value;
  applyFilters();
});

$("#eventSelect").addEventListener("change", (e) => {
  state.eventId = e.target.value;
  localStorage.setItem("gatherEvent", state.eventId);
  refresh();
});

start();
