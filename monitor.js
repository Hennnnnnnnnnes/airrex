"use strict";

const refreshMillis = 5000;
const activeRefreshMillis = 1500;
const staleSeconds = 120;
const dash = "—";
const ids = ["room", "target", "tank", "error", "connection", "connection-title",
  "connection-note", "received-at", "received-age", "resume-button", "resume-explanation",
  "pause-button", "pause-status", "raise-button", "lower-button", "thermostat-card", "measurements",
  "login-card", "login-form", "login-email", "login-password", "login-button", "login-status", "logout-button"];
const display = Object.fromEntries(ids.map((id) => [id, document.getElementById(id)]));
const controls = [
  {id: "resume-button", route: "/api/heizen", flag: "canResume", message: "Heizen wird angefordert."},
  {id: "pause-button", route: "/api/heizpause", flag: "canStart", message: "Heizpause wird angefordert."},
  {id: "raise-button", route: "/api/temperatur/hoch", flag: "canRaise", message: "Sollwert wird erhöht."},
  {id: "lower-button", route: "/api/temperatur/runter", flag: "canLower", message: "Sollwert wird gesenkt."},
];
const numberFormat = new Intl.NumberFormat("de-DE");
const dateFormat = new Intl.DateTimeFormat("de-DE", {dateStyle: "medium", timeStyle: "medium"});

let reading = {connection: "loading", status: null};
let signedIn = false;
let accountRequestPending = false;
let submitting = null;
let actionError = "";
let pollTimer;
let pollRequest;

function statusLabel(connection, status, age, detail) {
  switch (connection) {
    case "loading":
      return ["waiting", "Status wird geladen", ""];
    case "signed-out":
      return ["waiting", "Anmeldung erforderlich", "Melde dich mit deinem Rex-Nordic-Konto an."];
    case "waiting":
      return ["waiting", "Warte auf Gerätestatus", detail || "Die Verbindung wird aufgebaut."];
    case "subscribed":
      if (!status) {
        return ["waiting", "Statuskanal abonniert", detail || "Keine Statusmeldung empfangen."];
      }
      if (age === null) {
        return ["waiting", "Gerätestatus ohne Empfangszeit", "Das Alter der Meldung ist unbekannt."];
      }
      if (age >= staleSeconds) {
        return ["waiting", "Veralteter Gerätestatus", "Seit mindestens zwei Minuten kam keine neue Statusmeldung an."];
      }
      return ["fresh", "Gerätestatus empfangen", ""];
    case "disconnected":
      return ["error", "Brokerverbindung getrennt", detail || (status
        ? "Die Anzeige zeigt die zuletzt empfangenen Werte."
        : "Keine Statusmeldung verfügbar.")];
    case "denied":
      return ["error", "Zugriff nicht bestätigt", detail || "Melde dich erneut an."];
    case "example":
      return ["waiting", "Beispielwerte", "Diese Werte stammen aus einem lokalen Beispiel."];
    default:
      return ["waiting", "Der Onlinedienst antwortet noch nicht", "Nach einer Pause kann der Start etwa eine Minute dauern. Die Abfrage wird wiederholt."];
  }
}

function updateText(id, text) {
  if (display[id].textContent !== text) {
    display[id].textContent = text;
  }
}

function renderPause() {
  const {connection, pause} = reading;
  const phase = pause?.phase;
  const running = phase === "running";
  const unavailable = !signedIn || accountRequestPending || submitting !== null || running || connection !== "subscribed";
  for (const {id, flag} of controls) {
    display[id].disabled = unavailable || pause?.[flag] !== true;
  }
  const restoreTarget = pause?.restoreTarget;
  updateText("resume-explanation", Number.isFinite(restoreTarget)
    ? `Gespeicherter Sollwert ${numberFormat.format(restoreTarget)} °C.`
    : "Der bisherige Sollwert wird bei einer Heizpause gemerkt.");

  let message = typeof pause?.message === "string" ? pause.message : "";
  let tone = phase === "stopped" ? "error" : phase;
  if (submitting && !running && !actionError) {
    message = submitting.message;
    tone = "running";
  } else if (actionError && !running) {
    message = actionError;
    tone = "error";
  }
  display["pause-status"].dataset.tone = tone ?? "idle";
  updateText("pause-status", message);
}

function render() {
  const {connection, status, connectionNote} = reading;
  const timestamp = Date.parse(status?.receivedAt);
  const age = Number.isFinite(timestamp) ? Math.max(0, Math.floor((Date.now() - timestamp) / 1000)) : null;
  const [tone, title, note] = statusLabel(connection, status, age, connectionNote);
  display.connection.dataset.tone = tone;
  updateText("connection-title", title);
  updateText("connection-note", note);
  display["login-card"].hidden = connection !== "signed-out";
  display["login-button"].disabled = accountRequestPending;
  display["thermostat-card"].hidden = !signedIn;
  display.measurements.hidden = !signedIn;
  display["logout-button"].hidden = !signedIn;
  display["logout-button"].disabled = accountRequestPending || submitting !== null || reading.pause?.phase === "running";
  renderPause();

  for (const field of ["room", "target", "tank", "error"]) {
    const value = status?.[field];
    updateText(field, Number.isFinite(value) ? numberFormat.format(value) : dash);
  }

  if (age === null) {
    display["received-at"].removeAttribute("datetime");
    updateText("received-at", dash);
    updateText("received-age", "");
    return;
  }

  display["received-at"].dateTime = status.receivedAt;
  updateText("received-at", dateFormat.format(timestamp));
  const minutes = Math.floor(age / 60);
  const elapsed = minutes > 0 ? `${minutes} Min.` : `${age} Sek.`;
  const stale = age >= staleSeconds && connection !== "example" ? " · Veraltet" : "";
  updateText("received-age", `vor ${elapsed}${stale}`);
}

async function refreshStatus() {
  try {
    const response = await fetch("/api/status", {
      method: "GET",
      cache: "no-store",
      credentials: "same-origin",
      redirect: "error",
      signal: AbortSignal.timeout(refreshMillis),
    });
    if (response.status === 401) {
      showSignIn();
      return;
    }
    if (!response.ok) throw new Error("Status response failed");
    const next = await response.json();
    if (!["waiting", "subscribed", "disconnected", "denied", "example"].includes(next?.connection)) {
      throw new Error("Unknown status response");
    }
    if (next.pause?.phase === "running" || (next.pause?.message && next.pause.message !== reading.pause?.message)) {
      actionError = "";
    }
    reading = next;
    signedIn = true;
  } catch {
    reading = {...reading, connection: "unreachable"};
  }
  render();
}

function poll() {
  clearTimeout(pollTimer);
  if (!pollRequest) {
    pollRequest = refreshStatus().finally(() => {
      pollRequest = null;
      const delay = submitting || reading.pause?.phase === "running" ? activeRefreshMillis : refreshMillis;
      if (reading.connection !== "signed-out" && !document.hidden) {
        pollTimer = setTimeout(poll, delay);
      }
    });
  }
  return pollRequest;
}

function showSignIn() {
  signedIn = false;
  reading = {connection: "signed-out", status: null};
  actionError = "";
  render();
}

function postJson(route, body, timeout = refreshMillis) {
  return fetch(route, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body,
    cache: "no-store",
    credentials: "same-origin",
    redirect: "error",
    signal: AbortSignal.timeout(timeout),
  });
}

function showLoginMessage(message, isError = false) {
  display["login-status"].dataset.tone = isError ? "error" : "waiting";
  updateText("login-status", message);
}

async function signIn(event) {
  event.preventDefault();
  if (accountRequestPending || reading.connection !== "signed-out") return;
  accountRequestPending = true;
  showLoginMessage("Anmeldung läuft.");
  render();
  let response;
  try {
    const body = JSON.stringify({
      email: display["login-email"].value.trim(),
      password: display["login-password"].value,
    });
    display["login-password"].value = "";
    response = await postJson("/api/anmelden", body, 35000);
    if (response.ok) {
      showLoginMessage("");
      await pollRequest;
      reading = {connection: "loading", status: null};
      render();
      await poll();
      return;
    }
    const problem = await response.json().catch(() => null);
    showLoginMessage(problem?.message || "Anmeldung fehlgeschlagen. Prüfe deine Angaben und versuche es erneut.", true);
  } catch {
    showLoginMessage("Der Onlinedienst antwortet nicht. Versuche es gleich erneut.", true);
  } finally {
    accountRequestPending = false;
    render();
  }
}

async function signOut() {
  if (display["logout-button"].disabled) return;
  accountRequestPending = true;
  render();
  try {
    const response = await postJson("/api/abmelden", "{}");
    if (!response.ok && response.status !== 401) throw new Error("Sign-out failed");
    await pollRequest;
    clearTimeout(pollTimer);
    showLoginMessage("");
    showSignIn();
  } catch {
    actionError = "Abmeldung konnte nicht bestätigt werden. Versuche es erneut.";
  } finally {
    accountRequestPending = false;
    render();
  }
}

async function requestAction(control) {
  if (display[control.id].disabled) return;
  submitting = control;
  actionError = "";
  render();

  try {
    const response = await postJson(control.route, "{}");
    if (!response.ok) {
      const problem = await response.json().catch(() => null);
      actionError = typeof problem?.message === "string" && problem.message
        ? problem.message : "Anfrage konnte nicht gestartet werden.";
    }
  } catch {
    actionError = "Antwort auf den Klick fehlt. Prüfe den gemeldeten Sollwert.";
  }

  await pollRequest;
  await poll();
  submitting = null;
  render();
}

for (const control of controls) {
  display[control.id].addEventListener("click", () => requestAction(control));
}
display["login-form"].addEventListener("submit", signIn);
display["logout-button"].addEventListener("click", signOut);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) clearTimeout(pollTimer);
  else if (reading.connection !== "signed-out") poll();
});
render();
poll();
setInterval(render, 1000);
