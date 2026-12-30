// The page for managers and tenants. It only shows what the API sends and calls it when a
// button is clicked. Every rule (who may approve, what may be approved) is
// checked by the API, never here.
"use strict";

const WAITING = ["awaiting_approval", "needs_review"];
const STATUS = {
  new: "New", needs_details: "Needs details", needs_review: "Needs review", awaiting_approval: "Waiting for approval",
  approved: "Approved", scheduled: "Visit booked", fixed: "Fixed", closed: "Closed",
};
const URGENCY = { "IMMEDIATE EMERGENCY": ["Immediate emergency", "red"], "EMERGENCY": ["Emergency", "red"], "NON EMERGENCY": ["Not an emergency", ""] };
const KIND = { overdue: ["Overdue", "red"], due_today: ["Due today", "red"], due_soon: ["Due soon", "amber"] };

const page = (id) => document.getElementById(id);
let cases = [];
let selectedId = null;
let onlyWaiting = true;
let chatId = null;

// ---------- helpers ----------

// Makes one element. Text is always added as text, never as HTML, so a
// tenant's message can't run code on this page.
function make(tag, settings = {}, ...children) {
  const element = Object.assign(document.createElement(tag), settings);
  element.append(...children.filter((child) => child !== null));
  return element;
}

const badge = ([text, color]) => make("span", { className: `badge ${color}` }, text);
const statusBadge = (status) => badge([STATUS[status] ?? status, WAITING.includes(status) ? "amber" : status === "approved" ? "green" : ""]);
const place = (apartment) => (apartment ? `Apartment ${apartment}` : "No apartment listed");

// The API already sends New York time, so it must not be moved again.
function when(text) {
  const [day, time] = text.split(" ");
  const settings = { timeZone: "UTC", month: "short", day: "numeric", year: "numeric" };
  if (time) Object.assign(settings, { hour: "numeric", minute: "2-digit" });
  return new Date(`${day}T${time ?? "00:00"}:00Z`).toLocaleString("en-US", settings);
}

function say(text, kind = "error") {
  page("message").textContent = text;
  page("message").className = kind;
  if (text) page("message").scrollIntoView({ block: "nearest" });
}

// Calls the API, and turns any problem into an Error with a readable message.
async function send(path, body) {
  let response;
  try {
    response = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The server can't be reached. Please try again.");
  }
  if (response.ok) return response;
  const answer = await response.json().catch(() => ({}));
  const text = typeof answer.detail === "string" ? answer.detail : "Something went wrong. Please try again.";
  throw Object.assign(new Error(text), { code: response.status });
}

async function api(path, body) {
  const response = await send(path, body);
  return response.json().catch(() => ({}));
}

// Sends a chat message and passes on each update as it arrives. The API
// sends one update on each line, and a line can arrive in several pieces.
async function stream(path, body, show) {
  const response = await send(path, body);
  let rest = "";
  let done = false;
  try {
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let part = await reader.read(); !part.done; part = await reader.read()) {
      const lines = (rest + part.value).split("\n");
      rest = lines.pop();
      for (const update of lines.map((line) => JSON.parse(line))) {
        show(update);
        if (update.type === "done") done = true;
      }
    }
  } catch {
    // Handled below: the reply was cut off.
  }
  // The message did arrive, so sending it again could report it twice.
  if (!done) throw Object.assign(new Error("The connection was lost, but your message arrived. Ask about your repairs to see what happened. If anyone is in danger, call 911 now."), { arrived: true });
}

// Runs something, and shows what went wrong if it fails.
async function attempt(action) {
  try {
    await action();
  } catch (error) {
    if (error.code === 401) showLogin("Please log in again.");
    else say(error.message);
  }
}

// ---------- logging in ----------

function showLogin(error = "") {
  cases = [];
  selectedId = null;
  chatId = null;
  page("chat-text").value = "";
  for (const id of ["cases", "detail", "chat-log"]) page(id).replaceChildren();
  page("reminders").querySelector("ul").replaceChildren();
  page("desk").hidden = true;
  page("login").hidden = false;
  page("login-error").textContent = error;
}

async function enter(user) {
  const isManager = user.role === "manager";
  page("login").hidden = true;
  page("desk").hidden = false;
  page("manager").hidden = !isManager;
  page("chat").hidden = isManager;
  page("who").textContent = user.email;
  say("");
  if (isManager) await attempt(refresh);
  else startChat();
}

page("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = page("login").querySelector("button");
  button.disabled = true;
  page("login-error").textContent = "";
  try {
    const answer = await api("/login", { email: page("email").value, password: page("password").value });
    await enter(answer.user);
  } catch (error) {
    page("login-error").textContent = error.message;
  }
  page("password").value = "";
  button.disabled = false;
});

page("logout").addEventListener("click", () => attempt(async () => {
  await api("/logout", {});
  showLogin();
}));

// ---------- the list and the reminders ----------

async function refresh() {
  const [list, due] = await Promise.all([api("/cases"), api("/reminders")]);
  cases = list.cases;
  drawList();
  page("reminders").hidden = due.count === 0;
  page("reminders").querySelector("ul").replaceChildren(...due.reminders.map((r) => make("li", {},
    badge(KIND[r.kind] ?? [r.kind, "amber"]),
    `Case ${r.case_id}, ${place(r.apartment)}: ${r.status === "fixed" ? "certify the repair" : "repair"} by ${when(r.deadline)}`)));
}

function drawList() {
  const shown = onlyWaiting ? cases.filter((c) => WAITING.includes(c.status)) : cases;
  page("show-waiting").textContent = `Waiting for you (${cases.filter((c) => WAITING.includes(c.status)).length})`;
  page("show-waiting").setAttribute("aria-pressed", onlyWaiting);
  page("show-all").setAttribute("aria-pressed", !onlyWaiting);
  page("cases").replaceChildren(...shown.map((c) => {
    const button = make("button", { onclick: () => { say(""); attempt(() => open(c.case_id, true)); } },
      make("span", {}, c.urgency in URGENCY && c.urgency !== "NON EMERGENCY" ? badge(URGENCY[c.urgency]) : null, `Case ${c.case_id} · ${place(c.apartment)}`),
      make("span", { className: "short" }, c.description),
      make("span", { className: "quiet" }, STATUS[c.status] ?? c.status));
    button.setAttribute("aria-current", c.case_id === selectedId);
    return make("li", {}, button);
  }));
  if (!shown.length) page("cases").append(make("li", {}, make("p", { className: "quiet" }, onlyWaiting ? "Nothing is waiting for you." : "There are no cases yet.")));
  if (selectedId === null) page("detail").replaceChildren(make("p", { className: "quiet" }, "Choose a case to read it."));
}

for (const [id, waiting] of [["show-waiting", true], ["show-all", false]]) {
  page(id).addEventListener("click", () => { onlyWaiting = waiting; drawList(); });
}

// Coming back to this tab brings the list up to date. The open case is left
// alone, so a reason that is half typed isn't lost.
window.addEventListener("focus", () => { if (!page("desk").hidden && !page("manager").hidden) attempt(refresh); });

// ---------- one case ----------

async function open(caseId, clicked = false) {
  selectedId = caseId;
  drawList();
  page("detail").replaceChildren(make("p", { className: "quiet" }, "Loading…"));
  const answer = await api(`/cases/${caseId}`);
  if (selectedId === caseId) drawDetail(answer); // another case may have been clicked meanwhile
  // On a phone the case is below the list, so move down to it.
  if (clicked && matchMedia("(max-width: 700px)").matches) page("detail").scrollIntoView();
}

function drawDetail({ case: c, history, notes }) {
  const dates = [`Reported ${when(c.created_at)}`];
  if (c.correct_by) dates.push(`Repair by ${when(c.correct_by)}`);
  if (c.certify_by) dates.push(`Certify by ${when(c.certify_by)}`);
  page("detail").replaceChildren(make("div", {},
    make("h2", {}, `Case ${c.case_id} · ${place(c.apartment)}`),
    badge(URGENCY[c.urgency] ?? ["Urgency not known", "amber"]), statusBadge(c.status),
    make("p", { className: "description" }, c.description),
    make("p", { className: "quiet" }, `${c.source === "city" ? "City violation" : "From the tenant"} · ${dates.join(" · ")}`),
    WAITING.includes(c.status) ? drawButtons(c.case_id, c.source === "city") : null,
    make("h3", {}, "Notes"),
    notes.length ? make("ul", {}, ...notes.map((n) => make("li", {}, n.text, make("p", { className: "quiet" }, `${n.written_by}, ${when(n.created_at)}`))))
      : make("p", { className: "quiet" }, "No notes yet."),
    make("h3", {}, "History"),
    make("ul", {}, ...history.map((h) => make("li", {}, statusBadge(h.new_status), h.reason, make("p", { className: "quiet" }, when(h.changed_at)))))));
}

function drawButtons(caseId, fromCity) {
  const approve = make("button", { className: "approve" }, "Approve");
  const decline = make("button", {}, "Decline…");
  const cancel = make("button", { type: "button" }, "Cancel");
  const send = make("button", { className: "decline" }, "Decline and close the case");
  const reason = make("textarea", { rows: 3, maxLength: 500, required: true });
  // The API refuses to decline a city case too. This only saves the manager a try.
  const choices = make("div", { className: "buttons" }, approve,
    fromCity ? make("p", { className: "quiet" }, "The city requires this repair, so it can't be declined.") : decline);
  const form = make("form", { hidden: true },
    make("label", {}, "Why are you declining it? The tenant will see this.", reason),
    make("div", { className: "buttons" }, send, cancel));

  // Turning every button off means a double click can't send it twice.
  async function decide(action, body, done) {
    const buttons = [approve, decline, cancel, send];
    buttons.forEach((b) => { b.disabled = true; });
    say("");
    await attempt(async () => {
      try {
        await api(`/cases/${caseId}/${action}`, body);
        say(`Case ${caseId} is ${done}.`, "good");
      } catch (error) {
        if (error.code !== 409) throw error;
        say(error.message); // someone else got there first, so show the case as it is now
      }
      await refresh();
      if (selectedId === caseId) await open(caseId);
    });
    buttons.forEach((b) => { b.disabled = false; });
  }

  approve.onclick = () => decide("approve", {}, "approved");
  decline.onclick = () => { choices.hidden = true; form.hidden = false; reason.focus(); };
  cancel.onclick = () => { choices.hidden = false; form.hidden = true; };
  form.onsubmit = (event) => { event.preventDefault(); decide("decline", { reason: reason.value }, "declined"); };
  return make("div", {}, choices, form);
}

// ---------- the tenant's chat ----------

// Every visit is a new chat. The cases themselves are kept by the API.
function startChat() {
  chatId = crypto.randomUUID();
  page("chat-log").replaceChildren();
  addMessage("Hi! Tell me about a repair, or ask about one you already reported.");
  page("chat-text").focus();
}

function addMessage(text, className = "") {
  const line = make("li", { className }, text);
  page("chat-log").append(line);
  line.scrollIntoView({ block: "nearest" });
  return line;
}

// Shows what the agent is doing, then its reply as it is written.
function showUpdate(line, update) {
  const log = page("chat-log");
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  if (update.type === "text") {
    if (line.className) line.textContent = "";
    line.className = "";
    line.append(update.text);
  } else {
    line.className = update.type === "status" ? "quiet working" : "";
    line.textContent = update.type === "status" ? update.text : update.reply;
  }
  // Someone who scrolled up to read is left where they are.
  if (atBottom) log.scrollTop = log.scrollHeight;
}

page("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = page("chat-form").querySelector("button");
  const text = page("chat-text").value.trim();
  if (!text || button.disabled) return;
  const chat = chatId;
  button.disabled = true;
  say("");
  const mine = addMessage(text, "mine");
  const answer = addMessage("Writing…", "quiet working");
  page("chat-text").value = "";
  // Screen readers wait for the whole reply instead of reading each piece.
  page("chat-log").ariaBusy = "true";
  await attempt(async () => {
    try {
      await stream("/chat", { chat_id: chat, message: text }, (update) => showUpdate(answer, update));
    } catch (error) {
      answer.remove();
      if (!error.arrived) {
        // Give the message back, so nothing has to be typed twice.
        mine.remove();
        if (chat === chatId && !page("chat-text").value) page("chat-text").value = text;
      }
      throw error;
    }
  });
  page("chat-log").ariaBusy = "false";
  button.disabled = false;
});

// Enter sends the message, Shift and Enter starts a new line.
page("chat-text").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  page("chat-form").requestSubmit();
});

// ---------- start ----------

api("/me").then((answer) => enter(answer.user)).catch((error) => showLogin(error.code === 401 ? "" : error.message));
