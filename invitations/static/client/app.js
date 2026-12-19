/* Минимальный клиент демо: всё общение с бэкендом — через REST API.
 * Никаких сборок и фреймворков, только fetch + DOM.
 */

const API = "/api";

const DEMO_USERS = [
  { username: "admin", password: "admin123", title: "админ (staff)" },
  { username: "manager", password: "manager123", title: "менеджер" },
  { username: "guest", password: "guest123", title: "гость" },
];

const state = {
  session: null,
  events: [],
  invitations: [],
  stats: null,
  states: [],
  selectedId: null,
  filter: { state: "", search: "", overdue: false },
};

/* ---------------------------- вспомогательное --------------------------- */

function csrfToken() {
  const match = document.cookie.split("; ").find((row) => row.startsWith("csrftoken="));
  return match ? decodeURIComponent(match.split("=")[1]) : "";
}

function describeError(payload) {
  if (!payload) return "Ошибка запроса";
  if (payload.reason) return payload.reason;
  if (typeof payload.detail === "string") return payload.detail;
  if (typeof payload.non_field_errors === "string") return payload.non_field_errors;
  if (Array.isArray(payload.non_field_errors)) return payload.non_field_errors.join("; ");
  if (payload.error) return `${payload.error}: ${payload.detail || ""}`;
  return JSON.stringify(payload);
}

async function api(path, options = {}) {
  const response = await fetch(API + path, {
    credentials: "same-origin",
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrfToken(),
      "X-Requested-With": "XMLHttpRequest",
      ...(options.headers || {}),
    },
  });

  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { detail: text.slice(0, 300) };
    }
  }

  if (!response.ok) {
    const error = new Error(describeError(payload));
    error.status = response.status;
    error.payload = payload;
    throw error;
  }
  return payload;
}

function toast(message, kind = "info") {
  const box = document.getElementById("toasts");
  const node = document.createElement("div");
  node.className = `toast toast--${kind}`;
  node.textContent = message;
  box.append(node);
  setTimeout(() => node.remove(), kind === "error" ? 6000 : 3200);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[char]));
}

function formatDate(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString("ru-RU", {
    day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  });
}

function badge(value, label) {
  return `<span class="badge badge--${escapeHtml(value)}">${escapeHtml(label || value)}</span>`;
}

/* ------------------------------- рендер --------------------------------- */

function renderSession() {
  const box = document.getElementById("session");
  const session = state.session;
  if (!session || !session.authenticated) {
    box.innerHTML =
      `<span class="who">не авторизован</span>` +
      DEMO_USERS.map(
        (user) =>
          `<button class="btn btn--sm btn--ghost" data-login="${escapeHtml(user.username)}"
            title="пароль: ${escapeHtml(user.password)}">войти как ${escapeHtml(user.title)}</button>`
      ).join("");
    box.querySelectorAll("[data-login]").forEach((button) => {
      button.addEventListener("click", () => loginAs(button.dataset.login));
    });
    return;
  }

  const perms = session.permissions || {};
  box.innerHTML =
    `<span class="who">${escapeHtml(session.username)}</span>` +
    `<span class="badge badge--sent">${session.is_staff ? "staff" : "user"}</span>` +
    (perms.can_cancel_invitation ? `<span class="badge badge--accepted">can_cancel_invitation</span>` : "") +
    `<button class="btn btn--sm btn--ghost" id="logout">выйти</button>`;
  document.getElementById("logout").addEventListener("click", logout);
}

function renderStats() {
  const box = document.getElementById("stats");
  if (!state.stats) {
    box.textContent = "—";
    return;
  }
  box.innerHTML = state.stats.by_state
    .map(
      (row) =>
        `<div class="stat">${badge(row.state, row.label)}<b>${row.count}</b></div>`
    )
    .join("");
}

function renderDiagram() {
  const box = document.getElementById("diagram");
  box.innerHTML = `<img src="${API}/chart.svg" alt="Диаграмма состояний приглашения">`;
}

function renderFilters() {
  const select = document.getElementById("filter-state");
  if (select.options.length > 1) return;
  state.states.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.value;
    option.textContent = item.label;
    select.append(option);
  });
}

function renderEvents() {
  const select = document.getElementById("event-select");
  select.innerHTML = state.events
    .map(
      (event) =>
        `<option value="${event.id}">${escapeHtml(event.title)} — мест: ${event.seats_left}/${event.capacity}${
          event.is_started ? " (началось)" : ""
        }</option>`
    )
    .join("");
}

function renderInvitations() {
  const tbody = document.querySelector("#invitations tbody");
  if (!state.invitations.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">Нет приглашений под текущий фильтр.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.invitations
    .map((invitation) => {
      const transitions = (invitation.transitions || [])
        .map((item) => {
          const label = item.targets && item.targets.length ? `${item.label} → ${item.targets.join("/")}` : item.label;
          if (item.allowed) {
            return `<button class="btn btn--sm" data-transition="${escapeHtml(item.name)}"
              data-id="${invitation.id}">${escapeHtml(label)}</button>`;
          }
          return `<button class="btn btn--sm" disabled title="${escapeHtml(item.reason)}">${escapeHtml(item.label)}</button>`;
        })
        .join("");

      const hints = (invitation.transitions || [])
        .filter((item) => !item.allowed && item.reason)
        .map((item) => `<div class="transition-hint">⚠ ${escapeHtml(item.label)}: ${escapeHtml(item.reason)}</div>`)
        .join("");

      return `<tr data-id="${invitation.id}" class="${state.selectedId === invitation.id ? "is-selected" : ""}">
        <td>${invitation.id}</td>
        <td>${escapeHtml(invitation.guest_name)}<br><span class="muted">${escapeHtml(invitation.guest_email)}</span></td>
        <td>${escapeHtml(invitation.event_title)}<br><span class="muted">мест: ${invitation.seats_left}</span></td>
        <td>${badge(invitation.state, invitation.state_display)}
          ${invitation.reminders_sent ? `<br><span class="muted">напоминаний: ${invitation.reminders_sent}</span>` : ""}
          ${invitation.decline_reason ? `<br><span class="muted">причина: ${escapeHtml(invitation.decline_reason)}</span>` : ""}
          ${invitation.delivery_error ? `<br><span class="muted">доставка: ${escapeHtml(invitation.delivery_error)}</span>` : ""}
        </td>
        <td>${formatDate(invitation.expires_at)}</td>
        <td><div class="transitions">${transitions || '<span class="muted">нет</span>'}</div>${hints}</td>
      </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-transition]").forEach((button) => {
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      runTransition(Number(button.dataset.id), button.dataset.transition);
    });
  });

  tbody.querySelectorAll("tr[data-id]").forEach((row) => {
    row.addEventListener("click", () => selectInvitation(Number(row.dataset.id)));
  });
}

async function renderLogs(invitationId) {
  const box = document.getElementById("logs");
  const label = document.getElementById("log-target");
  label.textContent = `#${invitationId}`;
  box.textContent = "загрузка…";
  try {
    const logs = await api(`/invitations/${invitationId}/logs/`);
    if (!logs.length) {
      box.innerHTML = `<span class="muted">Переходов ещё не было.</span>`;
      return;
    }
    box.innerHTML = logs
      .map(
        (log) => `<div class="log ${log.is_error ? "log--error" : ""}">
          <b>${escapeHtml(log.label)}</b>
          <span class="muted">(${escapeHtml(log.transition)}())</span><br>
          ${badge(log.source)} → ${badge(log.target || "—")}
          <span class="when">${formatDate(log.created_at)} · ${escapeHtml(log.actor || "система")}</span>
          ${log.error ? `<div class="muted">${escapeHtml(log.error)}</div>` : ""}
        </div>`
      )
      .join("");
  } catch (error) {
    box.textContent = error.message;
  }
}

/* ------------------------------- действия ------------------------------- */

async function refresh() {
  const params = new URLSearchParams({ limit: "100" });
  if (state.filter.state) params.set("state", state.filter.state);
  if (state.filter.search) params.set("search", state.filter.search);
  if (state.filter.overdue) params.set("overdue", "1");

  const [session, list, stats, events] = await Promise.all([
    api("/auth/session/"),
    api(`/invitations/?${params.toString()}`),
    api("/invitations/stats/"),
    api("/events/"),
  ]);

  state.session = session;
  state.states = session.states;
  state.invitations = list.results || [];
  state.stats = stats;
  state.events = events.results || events;

  renderSession();
  renderStats();
  renderFilters();
  renderEvents();
  renderInvitations();
}

async function loginAs(username) {
  const user = DEMO_USERS.find((item) => item.username === username);
  try {
    state.session = await api("/auth/login/", {
      method: "POST",
      body: JSON.stringify({ username: user.username, password: user.password }),
    });
    toast(`Вход выполнен: ${user.username} (${user.title})`, "ok");
    await refresh();
    if (state.selectedId) await renderLogs(state.selectedId);
  } catch (error) {
    toast(`Не удалось войти: ${error.message}`, "error");
  }
}

async function logout() {
  await api("/auth/logout/", { method: "POST", body: "{}" });
  toast("Выход выполнен", "info");
  await refresh();
}

function selectInvitation(invitationId) {
  state.selectedId = invitationId;
  renderInvitations();
  renderLogs(invitationId);
}

async function runTransition(invitationId, name) {
  const invitation = state.invitations.find((item) => item.id === invitationId);
  const transition = (invitation?.transitions || []).find((item) => item.name === name);
  const body = {};

  if (transition?.payload_fields?.includes("reason")) {
    const reason = window.prompt(`Причина для перехода «${transition.label}» (можно пусто):`, "");
    if (reason === null) return;
    body.reason = reason;
  }

  try {
    const updated = await api(`/invitations/${invitationId}/transitions/${name}/`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    toast(
      `Переход «${transition?.label || name}» выполнен → ${updated.state_display}`,
      updated.state === "failed" ? "error" : "ok"
    );
  } catch (error) {
    toast(
      error.status === 409
        ? `Автомат отклонил переход: ${error.message}`
        : `Ошибка ${error.status}: ${error.message}`,
      "error"
    );
  }

  await refresh();
  state.selectedId = invitationId;
  renderInvitations();
  await renderLogs(invitationId);
}

async function createInvitation(event) {
  event.preventDefault();
  const form = event.target;
  const data = Object.fromEntries(new FormData(form).entries());
  const days = Number(data.days || 0);
  const expiresAt = new Date(Date.now() + days * 86400000).toISOString();

  const payload = {
    event: Number(data.event),
    guest_name: data.guest_name,
    guest_email: data.guest_email,
    message: data.message || "",
    expires_at: days > 0 ? expiresAt : null,
    simulate_delivery_failure: form.simulate_delivery_failure.checked,
  };

  try {
    const created = await api("/invitations/", { method: "POST", body: JSON.stringify(payload) });
    toast(`Создано приглашение #${created.id} в статусе «${created.state_display}»`, "ok");
    form.reset();
    await refresh();
    selectInvitation(created.id);
  } catch (error) {
    toast(`Не удалось создать: ${error.message}`, "error");
  }
}

/* -------------------------------- старт --------------------------------- */

document.getElementById("refresh").addEventListener("click", () => refresh());
document.getElementById("filter-state").addEventListener("change", (event) => {
  state.filter.state = event.target.value;
  refresh();
});
document.getElementById("filter-overdue").addEventListener("change", (event) => {
  state.filter.overdue = event.target.checked;
  refresh();
});

let searchTimer;
document.getElementById("filter-search").addEventListener("input", (event) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.filter.search = event.target.value.trim();
    refresh();
  }, 350);
});

document.getElementById("create-form").addEventListener("submit", createInvitation);

renderDiagram();
refresh().catch((error) => toast(`Не удалось загрузить данные: ${error.message}`, "error"));
