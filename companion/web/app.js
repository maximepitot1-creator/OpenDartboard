"use strict";
const $ = (id) => document.getElementById(id);
const store = { get token() { return localStorage.getItem("odb_token"); }, set token(v) { v ? localStorage.setItem("odb_token", v) : localStorage.removeItem("odb_token"); } };
let sock, state = null, owner = false, pin = null, retry = 500;
let pick = { kind: "x01", start: 501 }, players = JSON.parse(localStorage.getItem("odb_players") || "[]");
let kpMult = "S", kpTarget = null; // null = new manual dart, number = edit index

// ---------------------------------------------------------------- connection
function connect() {
  sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  sock.onopen = () => { retry = 500; $("dotServer").classList.add("ok"); send({ type: "hello" }); };
  sock.onclose = () => { $("dotServer").classList.remove("ok"); setTimeout(connect, retry); retry = Math.min(retry * 2, 5000); };
  sock.onmessage = (e) => onMessage(JSON.parse(e.data));
}
function send(msg) { if (sock && sock.readyState === 1) sock.send(JSON.stringify({ ...msg, token: store.token })); }

function onMessage(m) {
  if (m.type === "state") { state = m; render(); }
  else if (m.type === "control") {
    if (m.token) store.token = m.token;
    owner = !!m.owner; pin = m.pin || null;
    if (!owner && m.token === undefined && m.pin === null) store.token = null;
    render();
  }
  else if (m.type === "event") onEvents(m);
  else if (m.type === "error") toast(m.message, "var(--red)", 2600, true);
}

// ---------------------------------------------------------------- feedback
const LABELS = { score_180: ["180 !", "var(--gold)"], bust: ["BUST", "var(--red)"], ton: ["TON +", "var(--gold)"],
  bullseye: ["BULL !", "var(--red)"], game_won: ["VICTOIRE", "var(--gold)"], closed: ["FERMÉ", "var(--acc)"],
  triple: ["TRIPLE", "var(--acc)"], double: ["DOUBLE", "var(--gold)"], target_hit: ["✔", "var(--acc)"] };
function onEvents(m) {
  const ev = m.events || [];
  if (ev.includes("ignored")) { toast("Fléchette ignorée (tour terminé)", "var(--mut)", 1500, true); return; }
  for (const k of Object.keys(LABELS)) if (ev.includes(k)) {
    const [txt, col] = LABELS[k];
    toast(k === "triple" || k === "double" ? `${m.dart.code}` : txt, col, 1200);
    if (navigator.vibrate) navigator.vibrate(k === "bust" ? [80, 60, 80] : 40);
    break;
  }
}
let toastT;
function toast(text, color, ms, small) {
  const t = $("toast"); t.textContent = text; t.style.color = color; t.style.fontSize = small ? "1.1rem" : "";
  t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), ms);
}

// ---------------------------------------------------------------- render
const rgb = (c) => `rgb(${c.join(",")})`;
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function show(id, on) { $(id).classList.toggle("hidden", !on); }

function render() {
  show("waiting", !state);
  if (!state) return;
  $("board").textContent = state.board;
  $("dotScorer").classList.toggle("ok", state.scorer_connected);
  $("dotScorer").title = state.scorer_connected ? "Détection active" : "Détection hors ligne";
  const g = state.game;
  $("gameLabel").textContent = g ? g.label : "";
  $("pin").textContent = pin ? `PIN ${pin}` : ""; show("pin", owner && pin);
  show("lobby", !g); show("game", !!g);
  $("startBtn").disabled = players.length === 0 || (!state.control_free && !owner);
  show("busyNote", !state.control_free && !owner && !g);
  renderLobby();
  if (g) renderGame(g);
  show("winner", !!(g && g.finished));
  if (g && g.finished) { $("winnerName").textContent = g.players[g.winner].name; show("rematchBtn", owner || state.control_free); }
}

function renderLobby() {
  $("playerList").innerHTML = players.map((p, i) => `<li>${esc(p)}<button data-rm="${i}">✕</button></li>`).join("");
  show("optDoubleOut", pick.kind === "x01");
}

function dartClass(d) {
  if (!d) return "empty";
  return (d.code === "BULL" || d.code === "OUTER" ? "B" : d.code[0]) + (d.confidence < 0.6 ? " low" : "");
}

function renderGame(g) {
  const p = g.players[g.current];
  $("current").style.setProperty("--pc", rgb(p.color));
  $("curName").textContent = p.name;
  $("roundInfo").textContent = `· manche ${g.round}`;
  let main = "", sub = "";
  if (g.kind === "x01") { main = p.score; sub = p.checkout ? `Finish : ${p.checkout.join(" · ")}` : `Moyenne ${p.avg3}`; if (!p.opened) sub = "Commencez par un double"; }
  else if (g.kind === "cricket") { main = p.points; sub = "points"; }
  else if (g.kind === "atc") { main = p.target === 25 ? "BULL" : p.target; sub = "cible à toucher"; }
  $("curMain").textContent = main; $("curSub").textContent = sub;
  $("darts").innerHTML = [0, 1, 2].map((i) => {
    const d = g.turn[i];
    return `<button data-dart="${i}" class="${dartClass(d)}" ${owner && d ? "" : "disabled"}>${d ? d.code : "–"}</button>`;
  }).join("");
  $("turnInfo").textContent = g.turn.length ? `Tour : ${g.turn_total}` + (g.turn_complete ? " · retirez les fléchettes" : "") : "À vous de lancer";
  show("controls", owner && !g.finished); show("ownerActions", owner);
  show("spectator", !owner && !g.finished);
  $("scoreboard").innerHTML = g.kind === "cricket" ? cricketTable(g) : simpleTable(g);
}

function simpleTable(g) {
  const head = g.kind === "x01" ? "<th>Reste</th><th>Moy.</th><th>Dernier tour</th>" : "<th>Cible</th><th>Dernier tour</th>";
  const rows = g.players.map((p, i) => `<tr class="${i === g.current ? "cur" : ""}"><td><span class="sw" style="background:${rgb(p.color)}"></span>${esc(p.name)}</td>` +
    (g.kind === "x01" ? `<td><b>${p.score}</b></td><td>${p.avg3}</td>` : `<td><b>${p.target === 25 ? "Bull" : p.target}</b></td>`) +
    `<td>${p.last_turn.join(" ") || "–"}</td></tr>`).join("");
  return `<table><tr><th>Joueur</th>${head}</tr>${rows}</table>`;
}

function cricketTable(g) {
  const T = ["20", "19", "18", "17", "16", "15", "25"], sym = ["", "/", "X", "Ⓧ"];
  const head = g.players.map((p, i) => `<th style="color:${rgb(p.color)}">${esc(p.name)}${i === g.current ? " ●" : ""}</th>`).join("");
  const rows = T.map((t) => `<tr><td><b>${t === "25" ? "Bull" : t}</b></td>${g.players.map((p) => `<td class="mk ${p.marks[t] === 3 ? "c" : ""}">${sym[p.marks[t]]}</td>`).join("")}</tr>`).join("");
  return `<table><tr><th></th>${head}</tr>${rows}<tr><td>Points</td>${g.players.map((p) => `<td><b>${p.points}</b></td>`).join("")}</tr></table>`;
}

// ---------------------------------------------------------------- lobby actions
function savePlayers() { localStorage.setItem("odb_players", JSON.stringify(players)); render(); }
$("addPlayer").onsubmit = (e) => { e.preventDefault(); const n = $("playerName").value.trim(); if (n && players.length < 8) { players.push(n); $("playerName").value = ""; savePlayers(); } };
$("playerList").onclick = (e) => { const i = e.target.dataset.rm; if (i !== undefined) { players.splice(+i, 1); savePlayers(); } };
$("gamePick").onclick = (e) => {
  const b = e.target.closest("button"); if (!b) return;
  [...$("gamePick").children].forEach((x) => x.classList.toggle("sel", x === b));
  pick = { kind: b.dataset.kind, start: +b.dataset.start || undefined }; render();
};
function startGame(list) {
  const options = pick.kind === "x01" ? { start: pick.start, double_out: $("doubleOut").checked } : {};
  send({ type: "new_game", kind: pick.kind, players: list, options });
}
$("startBtn").onclick = () => startGame(players);
$("rematchBtn").onclick = () => { const g = state.game; pick = { kind: g.kind, start: g.options.start }; if (g.kind === "x01") $("doubleOut").checked = g.options.double_out; startGame(g.players.map((p) => p.name)); };
$("newBtn").onclick = () => { if (owner) send({ type: "end_game" }); else { state.game = null; render(); } };

// ---------------------------------------------------------------- game actions
$("undoBtn").onclick = () => send({ type: "undo" });
$("nextBtn").onclick = () => send({ type: "next_player" });
$("endBtn").onclick = () => { if (confirm("Terminer la partie en cours ?")) send({ type: "end_game" }); };
$("manualBtn").onclick = () => openKeypad(null);
$("darts").onclick = (e) => { const b = e.target.closest("button[data-dart]"); if (b && !b.disabled) openKeypad(+b.dataset.dart); };
$("claimBtn").onclick = () => { $("pinInput").value = ""; $("pinDlg").showModal(); };
$("pinDlg").onclose = () => { if ($("pinDlg").returnValue === "ok") send({ type: "claim", pin: $("pinInput").value }); };

// keypad
$("kpNums").innerHTML = Array.from({ length: 20 }, (_, i) => `<button data-n="${i + 1}">${i + 1}</button>`).join("");
function openKeypad(index) {
  kpTarget = index; $("kpTitle").textContent = index === null ? "Ajouter une fléchette" : `Corriger la fléchette ${index + 1}`;
  $("keypad").showModal();
}
$("keypad").onclick = (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.m) { kpMult = b.dataset.m; b.parentNode.querySelectorAll("[data-m]").forEach((x) => x.classList.toggle("sel", x === b)); return; }
  const code = b.dataset.n ? kpMult + b.dataset.n : b.dataset.code;
  if (code) send(kpTarget === null ? { type: "manual_dart", code } : { type: "edit_dart", index: kpTarget, code });
  $("keypad").close();
};

connect();
render();
