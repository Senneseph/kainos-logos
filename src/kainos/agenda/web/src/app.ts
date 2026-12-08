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

interface DayBlock {
  start: number;
  end: number;
  kind: string;
  ref: string;
  label: string;
}

interface DayPlan {
  fingerprint: string;
  fits: boolean;
  blocks: DayBlock[];
  carryover: string[];
}

const REFRESH_MS = 30_000;

const state: { alerts: Alert[]; projects: Project[]; tasks: Task[]; online: boolean } = {
  alerts: [],
  projects: [],
  tasks: [],
  dayplan: null as DayPlan | null,
  dayproject: "",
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
  projSel.addEventListener("change", async () => {
    for (const t of document.querySelectorAll(".task")) {
      t.style.display = t.dataset.project === (projSel.value || "") ? "" : "none";
    }
    state.dayproject = projSel.value === "" ? state.projects[1]?.id ?? "" : projSel.value;
    if (state.dayproject) {
      state.dayplan = await jget<DayPlan>(`/api/dayplan?project=${encodeURIComponent(state.dayproject)}`);
    } else {
      state.dayplan = null;
    }
    render();
  });

  app.appendChild(renderDayPlan());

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
    if (state.dayproject) {
      state.dayplan = await jget<DayPlan>(`/api/dayplan?project=${encodeURIComponent(state.dayproject)}`);
    }
  } catch {
    state.online = false;
  }
  render();
}

function renderDayPlan(): HTMLElement {
  const box = el("div", "dayplan");
  box.appendChild(el("h2", "dayplan-title", "today's plan"));
  if (!state.dayplan) {
    box.appendChild(el("p", "quiet", "pick a project to plan its day (deadline facts first, then open tasks)"));
    return box;
  }
  const p = state.dayplan;
  box.appendChild(el("p", "quiet", p.fits ? "everything fits" : `carryover: ${p.carryover.join(", ")}`));
  for (const b of p.blocks) {
    const n = el("div", `planblock ${b.kind}`);
    const mins = Math.round((b.end - b.start) / 60);
    n.appendChild(el("span", "plan-when", `+${Math.round((b.start - Date.now() / 1000) / 60)}m · ${mins}m`));
    n.appendChild(el("span", "plan-what", b.kind === "work" ? `${b.ref} — ${b.label}` : b.kind));
    box.appendChild(n);
  }
  return box;
}

// ---------------------------------------------------------------- chat
// The stand-alone conversational surface: POST /api/chat answers from
// the instance's own context (the codex render), through the LLM the
// compose file points at. Kept OUT of render() so the 30s refresh never
// touches a message mid-typing.

interface ChatMsg {
  role: "user" | "assistant";
  content: string;
}

function initChat(): void {
  const root = document.getElementById("chat");
  if (!root) return;
  const msgs: ChatMsg[] = [];

  root.appendChild(el("div", "chat-title", "chat — answers from this instance's codex"));
  const feed = el("div", "chat-feed");
  root.appendChild(feed);

  const bar = el("div", "chat-bar");
  const input = document.createElement("textarea");
  input.placeholder = "ask the instance…";
  const send = el("button", "", "send");
  bar.appendChild(input);
  bar.appendChild(send);
  document.body.appendChild(bar);

  function bubble(role: string, text: string): HTMLElement {
    return el("div", `msg ${role}`, text);
  }

  async function ask(): Promise<void> {
    const text = input.value.trim();
    if (!text || send.disabled) return;
    input.value = "";
    send.disabled = true;
    msgs.push({ role: "user", content: text });
    feed.appendChild(bubble("user", text));
    const pending = bubble("assistant", "…");
    feed.appendChild(pending);
    pending.style.opacity = ".6";
    try {
      const r = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, history: msgs.slice(0, -1).slice(-20) }),
      });
      const body = (await r.json()) as { reply?: string; error?: string };
      pending.remove();
      if (!r.ok || body.error) {
        msgs.pop();
        feed.appendChild(bubble("err", body.error ?? `http ${r.status}`));
      } else {
        const reply = body.reply ?? "";
        msgs.push({ role: "assistant", content: reply });
        feed.appendChild(bubble("assistant", reply));
      }
    } catch (e) {
      pending.remove();
      msgs.pop();
      feed.appendChild(bubble("err", String(e)));
    } finally {
      send.disabled = false;
      feed.lastElementChild?.scrollIntoView({ block: "end" });
      input.focus();
    }
  }

  send.addEventListener("click", () => void ask());
  input.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      void ask();
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  void refresh();
  setInterval(() => void refresh(), REFRESH_MS);
  initChat();
  if ("serviceWorker" in navigator) {
    void navigator.serviceWorker.register("/sw.js");
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void refresh(); // waking the phone: refresh now
  });
});
