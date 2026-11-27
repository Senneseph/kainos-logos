// The agenda PWA — the human side of the HITL loop (S1c).
//
// Design notes:
// - long 30s refresh (no websockets): the Pixi's idle battery matters
//   more than latency; a card that needs action in 25 minutes is found
//   within 30 seconds, which is the Pomodoro window anyway.
// - no card = nothing to do. The header says so, plainly.
// - decide posts to the service; the service is the only writer.

interface Alert {
  id: number;
  what: string;
  options: string[];
  context: string;
  card_class: string;
  project_id: string;
  key: string;
}

interface Project {
  id: string;
  name: string;
  kind: string;
  parent_id?: string;
}

interface Task {
  id: number;
  project_id: string;
  title: string;
  status: string;
  reference: string | null;
}

const REFRESH_MS = 30_000;

const state: { alerts: Alert[]; projects: Project[]; tasks: Task[]; online: boolean } = {
  alerts: [],
  projects: [],
  tasks: [],
  online: true,
};

async function jget<T>(path: string): Promise<T> {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${path} -> ${r.status}`);
  return (await r.json()) as T;
}

async function jpost(path: string, body: unknown): Promise<unknown> {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return (await r.json()) as unknown;
}

function el(tag: string, cls: string, text = ""): HTMLElement {
  const n = document.createElement(tag);
  n.className = cls;
  n.textContent = text;
  return n;
}

function renderCard(a: Alert): HTMLElement {
  const card = el("div", "card");
  card.appendChild(el("div", "card-class", a.card_class));
  card.appendChild(el("div", "card-what", a.what));
  card.appendChild(el("div", "card-project", a.project_id));
  card.appendChild(el("div", "card-context", a.context));
  const row = el("div", "card-options");
  for (const opt of a.options) {
    const b = el("button", "opt", opt);
    b.addEventListener("click", async () => {
      b.disabled = true;
      await jpost(`/api/alerts/${a.id}/decide`, { option: opt, by: "Ziv" });
      await refresh();
    });
    row.appendChild(b);
  }
  card.appendChild(row);
  return card;
}

function render(): void {
  const app = document.getElementById("app");
  if (!app) return;
  app.innerHTML = "";
  app.appendChild(
    el("h1", "title", state.online ? `Kainos Agenda ${state.alerts.length ? "—" + state.alerts.length + " need you" : "— all quiet"}` : "offline (last state)"),
  );
  const alertBox = el("div", "alerts");
  if (!state.alerts.length) {
    alertBox.appendChild(el("p", "quiet", "No cards. No card means nothing needs you."));
  }
  for (const a of state.alerts) alertBox.appendChild(renderCard(a));
  app.appendChild(alertBox);

  const projSel = el("select", "proj");
  projSel.appendChild(el("option", "", "all projects"));
  for (const p of state.projects) {
    const o = el("option", "", `${p.name} (${p.kind})`);
    o.value = p.id;
    projSel.appendChild(o);
  }
  app.appendChild(projSel);
  projSel.addEventListener("change", () => {
    for (const t of document.querySelectorAll(".task")) {
      t.style.display = t.dataset.project === (projSel.value || "") ? "" : "none";
    }
  });

  const taskBox = el("div", "tasks");
  for (const t of state.tasks.slice(-80).reverse()) {
    const n = el("div", `task ${t.status}`);
    n.dataset.project = t.project_id;
    n.appendChild(el("span", "task-title", t.title));
    n.appendChild(el("span", "task-meta", `${t.project_id} · ${t.status}${t.reference ? " · " + t.reference : ""}`));
    taskBox.appendChild(n);
  }
  app.appendChild(taskBox);
}

async function refresh(): Promise<void> {
  try {
    const [alerts, projects, tasks] = await Promise.all([
      jget<Alert[]>("/api/alerts"),
      jget<Project[]>("/api/projects"),
      jget<Task[]>("/api/tasks"),
    ]);
    state.alerts = alerts;
    state.projects = projects;
    state.tasks = tasks;
    state.online = true;
  } catch {
    state.online = false;
  }
  render();
}

document.addEventListener("DOMContentLoaded", () => {
  void refresh();
  setInterval(() => void refresh(), REFRESH_MS);
  if ("serviceWorker" in navigator) {
    void navigator.serviceWorker.register("/sw.js");
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void refresh(); // waking the phone: refresh now
  });
});
