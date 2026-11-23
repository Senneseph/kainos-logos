/* Kainos Table — the PWA client.
 *
 * Pure API client: every number on screen came back from the table as JSON.
 * This file rolls NO dice, tracks NO state, and knows NO rules — it renders
 * what the module says and sends capability calls. The module is the DM.
 *
 * Routing is hash-based (#/, #/table/<cid>, #/rules) so the PWA works as a
 * single static shell with no server-side routes.
 */
"use strict";

const $app = document.getElementById("app");
const $net = document.getElementById("netbar");
let audio = null;

// ── tiny JSON client (token-aware: 401 -> ask once -> retry) ─────────────
const TOKEN_KEY = "kainos-table-token";
const getToken = () => { try { return localStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; } };
const setToken = (v) => { try { v ? localStorage.setItem(TOKEN_KEY, v) : localStorage.removeItem(TOKEN_KEY); } catch {} };

async function call(path, method = "GET", body, _noRetry) {
  const opt = { method, headers: {} };
  const tok = getToken();
  if (tok) opt.headers["authorization"] = "Bearer " + tok;
  if (body !== undefined) {
    opt.headers["content-type"] = "application/json";
    opt.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, opt);
  } catch {
    $net.classList.remove("hidden");
    throw new Error("network");
  }
  $net.classList.add("hidden");
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !_noRetry) {
    const next = prompt("This table is private. Token:");
    if (next && next.trim()) {
      setToken(next.trim());
      return call(path, method, body, true);
    }
    throw new Error("token required");
  }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
const bar = (hp, max) => {
  const pct = max ? Math.max(0, Math.min(100, (hp / max) * 100)) : 0;
  return `<div class="hpbar"><i style="width:${pct}%"></i></div>
          <span class="hpnum">${hp}/${max}</span>`;
};

// ── views ────────────────────────────────────────────────────────────────
async function viewTable() {
  const openForm = { name: "", edition: "dnd-5e", seed: Math.floor(Math.random() * 999) + 1 };
  $app.innerHTML = `
    <header class="hd">
      <div class="logo">⚄ <b>KAINOS TABLE</b></div>
      <div class="tag">the module is the DM · SRD-locked · local</div>
    </header>
    <section class="card" id="open-card">
      <h2>Open a table</h2>
      <label>Name <input id="f-name" value="${esc(openForm.name)}" placeholder="The Copper Run"></label>
      <div class="row">
        <label>Edition
          <select id="f-ed"></select>
        </label>
        <label class="grow">Seed <input id="f-seed" type="number" value="${openForm.seed}"></label>
      </div>
      <h3 class="h3">Players</h3>
      <div id="pc-list"></div>
      <button class="ghost" id="add-pc">+ add a player</button>
      <div class="divider"></div>
      <button class="primary" id="open-btn">⚄ Open the table</button>
      <div id="open-err" class="err"></div>
    </section>
    <section class="card">
      <h2>Join a table</h2>
      <div class="row">
        <input id="f-join" class="grow" placeholder="table code" maxlength="6"
               style="text-transform:uppercase">
        <button class="primary" id="join-btn">sit down</button>
      </div>
      <div id="join-out"></div>
    </section>
    <section class="card">
      <h2>Live tables</h2>
      <div id="camps">loading…</div>
    </section>
    <footer class="ft">
      <a href="#/rules">📖 Rulebook (SRD 5.2.1, cited)</a>
    </footer>`;

  const ed = document.getElementById("f-ed");
  await fillEditions(ed);
  const pcList = document.getElementById("pc-list");
  const addPcRow = () => {
    const el = document.createElement("div");
    el.className = "row pc-row";
    el.innerHTML = `
      <input class="grow" placeholder="name" data-k="name">
      <select data-k="class">
        <option value="">class…</option>
        ${CLASS_OPTIONS}
      </select>
      <input type="number" placeholder="lvl" data-k="level" value="3">`;
    pcList.appendChild(el);
  };
  document.getElementById("add-pc").onclick = addPcRow;
  addPcRow(); addPcRow();

  document.getElementById("open-btn").onclick = async () => {
    const pcs = [...pcList.querySelectorAll(".pc-row")]
      .map((r) => ({
        name: r.querySelector('[data-k=name]').value.trim(),
        class: r.querySelector('[data-k=class]').value || null,
        level: parseInt(r.querySelector('[data-k=level]').value || "3", 10),
      }))
      .filter((p) => p.name);
    const err = document.getElementById("open-err");
    try {
      const r = await call("/campaigns", "POST", {
        name: document.getElementById("f-name").value.trim() || "Untitled",
        edition: document.getElementById("f-ed").value,
        seed: parseInt(document.getElementById("f-seed").value || "1", 10),
        pcs,
      });
      location.hash = `#/table/${r.cid}`;
    } catch (e) { err.textContent = msg(e); }
  };

  await refreshCamps();
  async function refreshCamps() {
    try {
      const { campaigns } = await call("/campaigns");
      const box = document.getElementById("camps");
      if (!campaigns.length) { box.innerHTML = `<div class="muted">no live tables — open one above.</div>`; return; }
      box.innerHTML = campaigns.map((c) => `
        <a class="camp" href="#/table/${esc(c.cid)}">
          <span class="camp-name">${esc(c.name)}</span>
          <span class="camp-meta">${esc(c.edition)} · #${esc(c.seed)} · ${c.state}
            ${c.status ? " · " + esc(c.status) : ""}</span>
        </a>`).join("");
    } catch (e) {
      document.getElementById("camps").innerHTML = `<div class="muted">unreachable</div>`;
    }
  }
  window._refreshCamps = refreshCamps;

  document.getElementById("join-btn").onclick = async () => {
    const code = document.getElementById("f-join").value.trim();
    const out = document.getElementById("join-out");
    if (!code) { out.innerHTML = `<div class="muted">a code is the last six
      characters of a table id (shown on the DM screen).</div>`; return; }
    out.innerHTML = `<div class="muted">looking…</div>`;
    try {
      const { campaigns } = await call(`/campaigns?join=${encodeURIComponent(code)}`);
      if (!campaigns.length) {
        out.innerHTML = `<div class="muted">no open table with that code.</div>`;
        return;
      }
      out.innerHTML = campaigns.map((c) => `
        <div class="join-row">
          <div><b>${esc(c.name)}</b> <span class="muted">${esc(c.edition)} ·
            code ${esc(c.code)}</span>
          </div>
          <div class="join-pcs">${c.pcs.map((pc) =>
            `<a class="chip" href="#/seat/${esc(c.cid)}/${encodeURIComponent(pc)}">${esc(pc)}</a>`
          ).join("")}</div>
        </div>`).join("");
    } catch (e) { out.innerHTML = `<div class="err">${msg(e)}</div>`; }
  };
}

const CLASS_OPTIONS = ["Barbarian","Bard","Cleric","Druid","Fighter","Monk",
  "Paladin","Ranger","Rogue","Sorcerer","Warlock","Wizard"]
  .map((c) => `<option value="${c}">${c}</option>`).join("");

async function fillEditions(sel) {
  try {
    const { editions } = await call("/editions");
    sel.innerHTML = Object.keys(editions)
      .map((k) => {
        const e = editions[k];
        const d = e.pack_data ? " ▣data" : "";
        return `<option value="${esc(k)}">${esc(e.title)}${d}</option>`;
      }).join("");
  } catch {
    sel.innerHTML = `<option value="dnd-5e">D&D 5e</option>`;
  }
}

async function viewCampaign(cid) {
  const brief = await call(`/campaigns/${cid}`);
  const info = brief.campaign_info;
  const tcode = cid.slice(-6).toUpperCase();
  const enc = brief.encounter;
  const inCombat = !!enc && enc.status !== "none";

  $app.innerHTML = `
    <header class="hd">
      <div class="row spread">
        <div>
          <div class="logo"><a href="#/" class="back">‹</a> <b>${esc(info.name)}</b></div>
          <div class="tag">${esc(info.edition)} · seed ${esc(info.seed)} · ${esc(info.state)}
            ${info.outcome ? " · " + esc(info.outcome) : ""}</div>
          <div class="tag share">party joins with code
            <span class="chip code">${esc(tcode)}</span>
          </div>
        </div>
        <button class="ghost sm" id="close-btn">⏻ close</button>
      </div>
    </header>

    ${brief.advice.length ? `<section class="card adv">${brief.advice.map((a) => `
      <div class="adv-item">✦ ${esc(typeof a === "string" ? a : a.line || a.text || JSON.stringify(a))}</div>`).join("")}
    </section>` : ""}

    <section class="card">
      <h2>Party</h2>
      ${brief.party.length ? brief.party.map((p) => `
        <div class="actor ${p.alive ? "" : "dead"}">
          <div class="row spread"><span>${esc(p.label || p.name)}
             <span class="muted">${esc(p.class || "")}${p.level ? " " + p.level : ""}</span></span>
            <span class="muted">AC ${esc(p.ac)} · ${p.alive ? "" : "☠"}</span></div>
          ${bar(p.hp, p.max_hp)}
        </div>`).join("") : `<div class="muted">no players yet.</div>`}
    </section>

    ${enc ? `<section class="card combat">
      <h2>Encounter ${enc.status ? `— ${esc(enc.status)}` : ""} ${enc.round ? `· round ${enc.round}` : ""}</h2>
      ${(enc.participants || []).map((p) => `
        <div class="actor ${(p.label === enc.current ? "turn " : "")}${p.alive ? "" : "dead"}" data-actor="${esc(p.label)}">
          <div class="row spread"><span>${p.kind === "pc" ? "🧝" : "👹"} ${esc(p.label)}
             ${p.label === enc.current ? `<span class="cur">· your turn</span>` : ""}</span>
            <span class="muted">AC ${esc(p.ac)}</span></div>
          ${bar(p.hp, p.max_hp)}
        </div>`).join("")}
      <div class="row wrap" id="combat-actions">
        ${enc.status ? "" : `
          <button class="primary" id="attack-btn">⚔ attack</button>
          <button id="endturn-btn">⏭ end turn</button>`}
      </div>
      <div id="combat-log" class="muted">${ (enc.log||[]).slice(-3).map(escLine).join("\n") }</div>
    </section>` : `<section class="card combat">
      <h2>Encounter</h2>
      <div class="muted">nobody is fighting. summon foes and declare an encounter.</div>
      <div class="row" id="npccard"></div>
      <div class="row wrap">
        <button id="declare-btn">⚔ declare encounter</button>
      </div>
      <div id="enc-err" class="err"></div>
    </section>`}

    <section class="card">
      <h2>Summon</h2>
      <div class="row">
        <label>CR
          <select id="sp-cr">
            <option value="">any</option>
            ${["1/4","1/2","1","2","3","5","7","10"].map((c) => `<option value="${c}">${c}</option>`).join("")}
          </select>
        </label>
        <label class="grow">Name <input id="sp-name" placeholder="optional"></label>
        <button class="ghost" id="sp-btn">👹 spawn</button>
        ${audio ? "" : ""}
      </div>
      <div id="npclabels" class="muted">${ (brief.npcs||[]).map((n) => `<a class="chip" href="#/table/${esc(cid)}/npc/${encodeURIComponent(n)}">👹 ${esc(n)}</a>`).join(" ") }</div>
      <div id="sp-err" class="err"></div>
    </section>

    <section class="card">
      <h2>Flavor</h2>
      <div class="row">
        <input class="grow" id="sc-loc" placeholder="location (the ruined mill)">
        <select id="sc-time"><option>dusk</option><option>dawn</option><option>day</option><option>night</option></select>
        <select id="sc-weath"><option>clear</option><option>drizzle</option><option>storm</option><option>fog</option><option>snow</option></select>
        <select id="sc-mood">${MOODS.map((m) => `<option>${m}</option>`).join("")}</select>
      </div>
      <div class="row wrap">
        <button id="scene-btn">🏞 scene</button>
        <button id="music-btn">🎵 music</button>
        <button class="ghost" id="rules-btn">📖 rulebook</button>
      </div>
      <div id="flavor-out"></div>
      <div id="flavor-err" class="err"></div>
    </section>

    <section class="card">
      <h2>Dice</h2>
      <div class="row">
        <input class="grow" id="die-expr" placeholder="1d20" value="1d20">
        <select id="die-adv">
          <option value="normal">normal</option>
          <option value="advantage">advantage</option>
          <option value="disadvantage">disadvantage</option>
        </select>
        <button id="roll-btn">🎲 roll</button>
      </div>
      <div id="roll-out" class="muted"></div>
    </section>`;

  const mood = document.getElementById("sc-mood").value;

  // close
  document.getElementById("close-btn").onclick = async () => {
    if (!confirm("Close this table? The record is filed and the world is cleared.")) return;
    try { await call(`/campaigns/${cid}/close`, "POST", {}); location.hash = "#/"; }
    catch (e) { alert(msg(e)); }
  };

  // summon
  document.getElementById("sp-btn").onclick = async () => {
    try {
      const body = { count: 1 };
      const cr = document.getElementById("sp-cr").value; if (cr) body.cr = cr;
      const nm = document.getElementById("sp-name").value.trim(); if (nm) body.name = nm;
      const r = await call(`/campaigns/${cid}/npcs`, "POST", body);
      route(); // re-render the table
    } catch (e) { document.getElementById("sp-err").textContent = msg(e); }
  };

  // declare
  const d = document.getElementById("declare-btn");
  if (d) d.onclick = async () => {
    const npcs = (brief.npcs || []);
    if (!npcs.length) { document.getElementById("enc-err").textContent = "spawn at least one foe first."; return; }
    try {
      await call(`/campaigns/${cid}/encounter`, "POST", {
        npcs,
        location: val("sc-loc") || "the field",
        time: val("sc-time"), weather: val("sc-weath"), mood: val("sc-mood"),
      });
      route();
    } catch (e) { document.getElementById("enc-err").textContent = msg(e); }
  };

  const attack = document.getElementById("attack-btn");
  if (attack) attack.onclick = () => attackDialog(cid, brief);
  const et = document.getElementById("endturn-btn");
  if (et) et.onclick = async () => {
    try { await call(`/campaigns/${cid}/end-turn`, "POST", { actor: enc.current }); route(); }
    catch (e) { alert(msg(e)); }
  };

  // scene / music
  const flavor = async (what) => {
    const out = document.getElementById("flavor-out");
    const err = document.getElementById("flavor-err");
    err.textContent = "";
    try {
      if (what === "scene") {
        const s = await call(`/campaigns/${cid}/scene`, "POST", {
          location: val("sc-loc") || "an unknown road", time: val("sc-time"),
          weather: val("sc-weath"), mood: val("sc-mood"),
        });
        if (audio) audio.pause();
        out.innerHTML = `<div class="flavor"><h3>🏞 ${esc(s.location)} · ${esc(s.time)} · ${esc(s.weather)} · <i>${esc(s.mood)}</i></h3>
          <p>${esc(s.prose)}</p><div class="muted">by ${esc(s.prose_source)}</div></div>`;
      } else {
        const m = await call(`/campaigns/${cid}/music`, "POST", {
          mood: val("sc-mood"), bars: 2, bpm: 92, wav: true,
        });
        out.innerHTML = `<div class="flavor"><h3>🎵 ${esc(m.mood)} → ${esc(m.mode)} on ${esc(m.root)} · ${esc(m.bpm)}bpm</h3>
          <p>${esc(m.direction)}</p>${m.wav_b64 ? `<audio controls src="data:audio/wav;base64,${m.wav_b64}"></audio>` : ""}
          <div class="muted">by ${esc(m.prose_source)}</div></div>`;
        audio = out.querySelector("audio"); if (audio) audio.play().catch(() => {});
      }
    } catch (e) { err.textContent = msg(e); }
  };
  document.getElementById("scene-btn").onclick = () => flavor("scene");
  document.getElementById("music-btn").onclick = () => flavor("music");
  document.getElementById("rules-btn").onclick = () => (location.hash = "#/rules");

  // dice
  document.getElementById("roll-btn").onclick = async () => {
    const out = document.getElementById("roll-out");
    try {
      const r = await call(`/campaigns/${cid}/dice`, "POST", {
        expr: val("die-expr") || "1d20",
        adv: val("die-adv") === "normal" ? null : val("die-adv"),
      });
      out.innerHTML = `<div class="roll">🎲 ${esc(r.expr)} = <b>${esc(r.total)}</b>
        ${r.nat !== undefined ? `(d20 came up ${esc(r.nat)})` : ""}</div>`;
    } catch (e) { out.innerHTML = `<div class="err">${msg(e)}</div>`; }
  };

  // npc sheet links
  $app.querySelectorAll("a.chip").forEach((a) => {
    a.onclick = async (ev) => {
      ev.preventDefault();
      const label = a.getAttribute("href").split("/npc/")[1];
      try {
        const s = await call(`/campaigns/${cid}/npcs/${decodeURIComponent(label)}`);
        renderNpcSheet(s);
      } catch (e) { alert(msg(e)); }
    };
  });
}

function renderNpcSheet(s) {
  if (audio) audio.pause();
  const el = document.getElementById("flavor-out");
  if (!el) return;
  el.innerHTML = `<div class="flavor"><h3>👹 ${esc(s.name || s.label)} <span class="muted">· ${esc(s.monster || "")} · CR ${esc(s.cr)}</span></h3>
    <div class="row muted">AC ${esc(s.armor_class ?? s.ac)} · HP ${esc(s.hit_points ?? s.hit_points)} · ${esc(s.source || "")}</div>
    ${s.traits?.length ? `<p><i>${s.traits.map(esc).join("</i> · <i>")}</i></p>` : ""}
    ${(s.actions||[]).map((a) => `<p class="act"><b>${esc(a.name)}.</b> ${esc(a.desc)}</p>`).join("")}
  </div>`;
}

function attackDialog(cid, brief) {
  const enc = brief.encounter;
  const label = enc.current;
  const foes = (enc.participants || []).filter((p) => p.label !== label && p.alive);
  if (!foes.length) { alert("no living targets."); return; }
  const target = prompt(
    `ATTACK as ✦ ${label}\n\nPick a target by number:\n` +
    foes.map((f, i) => ` ${i + 1}. ${f.label} (AC ${f.ac}, ${f.hp}hp)`).join("\n"),
    "1"
  );
  if (target === null) return;
  const i = parseInt(target, 10) - 1;
  if (!(i >= 0 && i < foes.length)) { alert("not a valid target."); return; }
  const adv = prompt("Roll modifier?  [normal / advantage / disadvantage]", "normal");
  call(`/campaigns/${cid}/attack`, "POST", {
    actor: label,
    target: foes[i].label,
    adv: adv === "normal" ? null : adv,
  }).then(() => route()).catch((e) => alert(msg(e)));
}

async function viewRules() {
  $app.innerHTML = `
    <header class="hd">
      <div class="row spread">
        <div><a class="back" href="#/">‹</a> <b class="logo">📖 RULEBOOK</b>
          <div class="tag">SRD 5.2.1 (CC-BY-4.0) · verbatim · span-cited</div></div>
      </div>
    </header>
    <section class="card">
      <div class="row">
        <input class="grow" id="rq" placeholder="search the rules (e.g. critical, initiative, hiding)">
        <button class="primary" id="rbtn">search</button>
      </div>
      <div class="row wrap quick" id="quick">
        ${["initiative","critical","advantage","hit points","hiding","damage","death saving"].map((q) => `<a class="chip" href="#/rules?q=${encodeURIComponent(q)}">${q}</a>`).join("")}
      </div>
      <div id="rout"></div>
    </section>
    <footer class="ft">
      <span class="muted">Every excerpt is a byte-verified slice of the pinned file, with its span + sha256.</span>
    </footer>`;
  const doSearch = async (q) => {
    const out = document.getElementById("rout");
    if (!q) return;
    out.innerHTML = `<div class="muted">searching…</div>`;
    try {
      const d = await call(`/rules?q=${encodeURIComponent(q)}&limit=6`);
      out.innerHTML = (d.hits || []).length ? d.hits.map((h) => `
        <div class="rulehit">
          <h3>${esc(h.section)}</h3>
          <pre>${esc(h.excerpt)}</pre>
          <div class="cite">“${esc(h.citation)}”</div>
          <a class="chip" href="#/rules/section/${encodeURIComponent(h.section)}">full section →</a>
        </div>`).join("") : `<div class="muted">nothing matched “${esc(q)}”.</div>`;
    } catch (e) { out.innerHTML = `<div class="err">${msg(e)}</div>`; }
  };
  document.getElementById("rbtn").onclick = () => doSearch(document.getElementById("rq").value.trim());
  document.getElementById("rq").addEventListener("keydown", (e) => {
    if (e.key === "Enter") doSearch(document.getElementById("rq").value.trim());
  });
  // deep-link ?q=
  const m = location.hash.match(/q=([^&]+)/);
  if (m) { document.getElementById("rq").value = decodeURIComponent(m[1]); doSearch(decodeURIComponent(m[1])); }
}

// full-section view
async function viewRuleSection(title) {
  $app.innerHTML = `<header class="hd">
      <a class="back" href="#/rules">‹</a> <b class="logo">${esc(title)}</b>
    </header><section class="card"><div id="secout" class="muted">loading…</div></section>`;
  try {
    const d = await call(`/rules?section=${encodeURIComponent(title)}`);
    const h = (d.hits || [])[0];
    if (!h) { document.getElementById("secout").textContent = "not found."; return; }
    document.getElementById("secout").innerHTML =
      `<pre class="section">${esc(h.text)}</pre><div class="cite">“${esc(h.citation)}”</div>`;
  } catch (e) { document.getElementById("secout").innerHTML = `<div class="err">${msg(e)}</div>`; }
}

// ── shared bits ──────────────────────────────────────────────────────────
function val(id) { return document.getElementById(id)?.value ?? ""; }
function msg(e) { return e && e.message ? e.message : String(e); }
function escLine(s) {
  if (typeof s === "string") return `· ${esc(s)}`;
  if (s && s.op) return `· ${esc(s.op)} ${s.npc || s.ability || ""} ${s.detail || ""}`.trim();
  return "· " + esc(JSON.stringify(s));
}
const MOODS = ["calm","wonder","tension","danger","melancholy","eerie","triumph"];

// ── the player's seat (declared sight: own sheet, public table, turn) ──
async function viewSeat(cid, seat) {
  const v = await call(`/campaigns/${cid}/seat?name=${encodeURIComponent(seat)}`);
  const t = v.table;
  const you = v.you;
  const ab = you.abilities || {};
  const AB_ORDER = ["strength","dexterity","constitution","intelligence","wisdom","charisma"];
  const mod = (n) => { const m = Math.floor((n - 10) / 2); return (m >= 0 ? "+" : "") + m; };
  $app.innerHTML = `
    <header class="hd">
      <a class="back" href="#/">‹</a>
      <div>
        <b class="logo">seat: ${esc(v.seat)}</b>
        <div class="tag">code <span class="chip">${esc(cid.slice(-6).toUpperCase())}</span></div>
      </div>
    </header>
    ${v.your_turn ? `<div class="turn">⚄ — it's your turn —</div>` : ""}
    <section class="card you-card">
      <h2>${esc(you.label)}
        <span class="muted">${esc(you.class || "")} ${you.level || ""}
          ${esc(you.race || "")}</span></h2>
      ${bar(you.hp, you.max_hp)}
      <div class="muted">AC ${you.ac}</div>
      <div class="ability-row">
        ${AB_ORDER.map((a) => `<div class="ability"><b>${ab[a] ?? "—"}</b>
          <span>${a.slice(0, 4)}</span></div>`).join("")}
      </div>
    </section>
    ${t ? `
    <section class="card">
      <h2>${esc(t.location)} <span class="muted">· ${esc(t.time)}</span></h2>
      ${t.status
        ? `<div class="turn over">${esc(t.status) === "victory" ? "victory" : esc(t.status)}</div>`
        : `<div class="muted">round ${t.round} — acting: ${esc(t.current)}</div>`}
      ${t.combatants.map((a) => `
        <div class="combatant ${a.label === you.label ? "you" : ""}
          ${a.label === t.current ? "acting" : ""}">
          <span class="cc-name">${a.kind === "pc" ? "◆" : "✦"} ${esc(a.label)}
            ${!a.alive ? " <span class='muted'>(down)</span>" : ""}</span>
          ${a.alive ? bar(a.hp, a.max_hp) : ""}
        </div>`).join("")}
    </section>
    <section class="card">
      <h2>Dice</h2>
      <div class="dice-row">
        ${["d4","d6","d8","d10","d12","d20","d100"].map((d) =>
          `<button class="dice-btn" data-d="${d}">${esc(d)}</button>`).join("")}
      </div>
      <div id="dice-out" class="muted">rolls come back from the table, not the phone</div>
    </section>`
    : `<section class="card"><div class="muted">no encounter live —
      the DM will call one.</div></section>`}
    <section class="card">
      <h2>The party</h2>
      ${v.party.map((p) => `
        <div class="prow">${p.you ? "<b>" : ""}${esc(p.label)}
        ${p.you ? "</b>" : ""}
        <span class="dot ${p.alive ? "alive" : "down"}"></span>
        ${p.alive ? "" : " <span class='muted'>(down)</span>"}</div>`).join("")}
    </section>`;
  if (t) {
    document.querySelectorAll(".dice-btn").forEach((b) => {
      b.onclick = async () => {
        const out = document.getElementById("dice-out");
        try {
          const d = await call(`/campaigns/${cid}/dice`, "POST", { expr: b.dataset.d });
          out.innerHTML = `<b>${esc(b.dataset.d)}: ${esc(d.rolls.join(" + "))}
            = ${d.total ?? ""}</b>`;
        } catch (e) { out.innerHTML = `<div class="err">${msg(e)}</div>`; }
      };
    });
  }
}

// ── router ───────────────────────────────────────────────────────────────
function route() {
  const h = location.hash || "#/";
  const table = h.match(/^#\/table\/([^/]+)\/npc\/(.+)$/);
  const t = h.match(/^#\/table\/([^/]+)$/);
  const sec = h.match(/^#\/rules\/section\/(.+)$/);
  const seat = h.match(/^#\/seat\/([^/]+)\/([^/]+)$/);
  if (sec) return viewRuleSection(decodeURIComponent(sec[1]));
  if (h.startsWith("#/rules")) return viewRules();
  if (seat) return viewSeat(decodeURIComponent(seat[1]),
                            decodeURIComponent(seat[2])).catch((e) => {
    $app.innerHTML = `<header class="hd"><a class="back" href="#/">‹</a> <b class="logo">seat</b></header>
      <section class="card"><div class="err">${msg(e)}</div></section>`;
  });
  if (t) return viewCampaign(decodeURIComponent(t[1])).catch((e) => {
    $app.innerHTML = `<header class="hd"><a class="back" href="#/">‹</a> <b class="logo">table</b></header>
      <section class="card"><div class="err">${msg(e)}</div></section>`;
  });
  return viewTable();
}
window.addEventListener("hashchange", route);
window.addEventListener("DOMContentLoaded", route);

// service worker — same origin only (http loopback / https / localhost)
if ("serviceWorker" in navigator && location.protocol !== "file:") {
  window.addEventListener("load", () =>
    navigator.serviceWorker.register("/sw.js").catch(() => {})
  );
}
