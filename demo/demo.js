/* The demo page's script.

   Python does all the basketball: this file downloads Pyodide (Python compiled to
   run in a browser), hands it the same engine files the real app uses, and draws
   whatever fantasy_assistant/demo.py returns. No lock-in math happens here.

     load()      once: start Python, load the engine and players.json
     newWeek(n)  deal week #n (the number is the random seed, so the same number
                 always gives the same teams and the same scores)
     playNight() play the next day
     draw()      show the week, from the JSON that DemoWeek.to_dict() makes
*/

// Python 3.13, the version the project's tests run on.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.29.5/full/";
const ENGINE_FILES = ["__init__.py", "demo.py", "lineup.py", "lockin.py", "settings.py", "winprob.py"];
const HIGHEST_RANDOM_WEEK = 9999;

// The two things the page asks Python to do. Both return the whole week as JSON.
const PYTHON = `
import json
from fantasy_assistant import demo

def deal(seed):
    global week
    week = demo.new_week(players, seed)
    return json.dumps(week.to_dict())

def play_night():
    week.play_night()
    return json.dumps(week.to_dict())
`;

const byId = (id) => document.getElementById(id);
let python;                     // Pyodide, once it's loaded
let week;                       // the week on screen (DemoWeek.to_dict())
let weekNumber;
const weeksSeen = new Set();    // so "New teams" never repeats a week during a visit


// ---------- Python ----------

/* A file's text. A dropped connection gets one more try after half a second. */
async function download(path) {
  const response = await fetch(path).catch(async () => {
    await new Promise((resume) => setTimeout(resume, 500));
    return fetch(path);
  });
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.text();
}

async function load() {
  const startPython = async () => {
    const { loadPyodide } = await import(PYODIDE + "pyodide.mjs");
    return loadPyodide({ indexURL: PYODIDE });
  };
  const [pyodide, players, ...files] = await Promise.all([
    startPython(),
    download("players.json"),
    ...ENGINE_FILES.map((name) => download("../fantasy_assistant/" + name)),
  ]);
  // Put the engine where Python's import can find it: the browser's own little file system.
  pyodide.FS.mkdirTree("/home/pyodide/fantasy_assistant");
  files.forEach((text, i) =>
    pyodide.FS.writeFile("/home/pyodide/fantasy_assistant/" + ENGINE_FILES[i], text));
  pyodide.runPython(PYTHON);
  pyodide.globals.set("players_json", players);
  pyodide.runPython("players = json.loads(players_json)");
  python = pyodide;
}

/* Run one slow step with the buttons off. The short pause lets the browser show the
   message first, because the page can't redraw while Python is working. */
async function busy(message, step) {
  byId("play").disabled = byId("new-teams").disabled = true;
  say(message);
  await new Promise((resume) => setTimeout(resume, 20));
  step();
  byId("new-teams").disabled = false;
  byId("play").disabled = week.finished;
}

function newWeek(number, note = "") {
  return busy("Dealing two fair teams…", () => {
    week = JSON.parse(python.globals.get("deal")(number));
    weekNumber = number;
    weeksSeen.add(number);
    // The address bar always holds the link that replays this week.
    history.replaceState(null, "", "?week=" + number);
    draw();
    say(`${note}Up next: ${week.days[0].name}.`);
  });
}

function playNight() {
  const day = week.days[week.nights.length].name;
  return busy(`Playing ${day}…`, () => {
    week = JSON.parse(python.globals.get("play_night")());
    draw();
    say(week.finished ? "The week is over. Deal new teams to play another."
                      : `Up next: ${week.days[week.nights.length].name}.`);
  });
}

function randomWeek() {
  let number;
  do number = 1 + Math.floor(Math.random() * HIGHEST_RANDOM_WEEK);
  while (weeksSeen.has(number) && weeksSeen.size < HIGHEST_RANDOM_WEEK);
  return number;
}


// ---------- Drawing ----------

/* A new element. Text always goes in as text, never as HTML. */
function el(tag, className = "", ...children) {
  const node = document.createElement(tag);
  node.className = className;
  node.append(...children);
  return node;
}

function say(message, isError = false) {
  byId("status").textContent = message;
  byId("status").className = isError ? "error" : "";   // also ends the loading look
}

const points = (x) => x.toFixed(1);
const signed = (n) => (n > 0 ? "+" : n < 0 ? "−" : "±") + Math.abs(n);
const shortName = (name) => name.replace(/^(\S)\S*\s/, "$1. ");   // "Kel'el Ware" -> "K. Ware"

function draw() {
  const tonight = week.nights.at(-1);   // the last night played, if any
  drawScoreboard(tonight);
  drawCalls(tonight);
  drawChart();
  drawLineups();
}

function drawScoreboard(tonight) {
  const link = byId("week-link");
  link.textContent = `Week #${weekNumber}`;
  link.href = "?week=" + weekNumber;
  byId("night-label").textContent = tonight ? `After ${tonight.name}` : "Before Monday's games";
  byId("my-total").textContent = points(week.mine.total);
  byId("their-total").textContent = points(week.theirs.total);
  byId("odds").textContent = (tonight ? tonight.percent : week.opening) + "%";
  byId("odds-change").textContent = tonight ? `${signed(tonight.change)} tonight` : "";

  const result = byId("result");
  result.hidden = !week.finished;
  if (week.finished) {
    const mine = points(week.mine.total), theirs = points(week.theirs.total);
    result.textContent = {
      win: `Final: you won, ${mine} to ${theirs}`,
      loss: `Final: they won, ${theirs} to ${mine}`,
      tie: `Final: a tie at ${mine}`,
    }[week.result];
  }
}

function drawCalls(tonight) {
  byId("calls-title").textContent = tonight ? `${tonight.name}'s calls` : "Tonight's calls";
  byId("my-calls").replaceChildren(...callList(tonight?.mine,
    tonight ? "None of your open players had a game." : "Nobody has played yet."));
  byId("their-calls-box").hidden = !tonight;
  if (tonight) {
    byId("their-calls-title").textContent = `Their calls (${tonight.theirs.length})`;
    byId("their-calls").replaceChildren(...callList(tonight.theirs,
      "None of their open players had a game."));
  }
}

function callList(calls, ifNone) {
  if (!calls?.length) return [el("p", "muted", ifNone)];
  const order = ["LOCK", "FINAL", "WAIT"];   // the locks are the news, so they come first
  const sorted = [...calls].sort((a, b) => order.indexOf(a.verdict) - order.indexOf(b.verdict));
  return sorted.map((c) => el("article", "call",
    el("div", "call-top",
      el("span", "tag " + c.verdict.toLowerCase(), c.verdict),
      el("span", "call-name", c.name),
      el("span", "call-score", c.score === null ? "Sat out" : points(c.score))),
    el("p", "muted", [c.slot, c.team + (c.opponent ? " " + c.opponent : "")].join(" · ")),
    el("p", "", c.reason)));
}

function drawLineups() {
  byId("lineups").replaceChildren(...week.mine.slots.map((slot, i) => el("li", "",
    lineupSide(slot, "mine"), el("span", "slot", slot.label),
    lineupSide(week.theirs.slots[i], "theirs"))));

  // A player can be benched to make room for a lock; he's back in a slot when he plays.
  const benched = [["You", week.mine], ["Them", week.theirs]]
    .filter(([, team]) => team.bench.length)
    .map(([who, team]) => `${who}: ${team.bench.map((p) => shortName(p.name)).join(", ")}.`);
  byId("bench").textContent = benched.length
    ? `On the bench until their next game. ${benched.join(" ")}` : "";
}

function lineupSide(slot, side) {
  const p = slot.player;
  if (!p) return el("div", "side " + side, el("span", "side-status", "Empty"));
  const name = el("span", "side-name", shortName(p.name));
  name.title = `${p.name}, ${p.team}, averages ${points(p.average)}`;
  const status = {
    LOCK: "Locked",
    FINAL: p.sat_out ? "Final, sat out" : "Final",
    WAIT: `Open, ${p.sat_out ? "sat out, " : ""}next ${p.games[0]?.day}`,
  }[slot.status];
  return el("div", "side " + side, name,
    p.played ? el("span", "side-score", points(slot.score))
             : el("span", "side-score pending", `avg ${points(p.average)}`),
    el("span", "side-status " + slot.status.toLowerCase(), status));
}


// ---------- The win probability chart ----------

const CHART = { width: 360, height: 190, left: 40, right: 24, top: 22, bottom: 26 };

function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function drawChart() {
  // One point before the week starts, then one per night played.
  const nights = [{ name: "Before Monday", percent: week.opening, change: null }, ...week.nights];
  const labels = ["Start", ...week.days.map((d) => d.name.slice(0, 3))];
  const { width, height, left, right, top, bottom } = CHART;
  const step = (width - left - right) / (labels.length - 1);
  const x = (i) => left + i * step;
  const y = (percent) => top + (1 - percent / 100) * (height - top - bottom);

  const chart = svg("svg", { viewBox: `0 0 ${width} ${height}`, role: "img",
    "aria-label": "Your win probability: " + nights.map((n) => `${n.name} ${n.percent}%`).join(", ") });
  for (const percent of [0, 50, 100]) {
    chart.append(
      svg("line", { class: percent === 50 ? "even" : "grid",
                    x1: left, x2: width - right, y1: y(percent), y2: y(percent) }),
      svg("text", { x: left - 10, y: y(percent) + 4, "text-anchor": "end" }, percent + "%"));
  }
  labels.forEach((label, i) => chart.append(
    svg("text", { x: x(i), y: height - 6, "text-anchor": "middle" }, label)));

  const crosshair = svg("line", { class: "crosshair", y1: top, y2: height - bottom, visibility: "hidden" });
  chart.append(crosshair, svg("polyline", { class: "odds-line",
    points: nights.map((n, i) => `${x(i)},${y(n.percent)}`).join(" ") }));
  nights.forEach((n, i) => chart.append(
    svg("circle", { class: "dot", cx: x(i), cy: y(n.percent), r: 5 })));

  // Only the latest point gets a number. It goes above its dot, or below when that
  // would run into the 50% line or the top. The starting point's number goes to the
  // right, clear of the axis labels.
  const last = nights.length - 1, percent = nights[last].percent;
  const below = percent > 85 || (percent > 25 && percent <= 50);
  chart.append(svg("text", { class: "end-label", x: x(last) + (last ? 0 : 8),
    "text-anchor": last ? "middle" : "start",
    y: y(percent) + (below ? 22 : -11) }, percent + "%"));

  // Point at a night, or tap it, to read it.
  const tip = el("div", "tip");
  tip.hidden = true;
  const hide = () => { tip.hidden = true; crosshair.setAttribute("visibility", "hidden"); };
  nights.forEach((n, i) => {
    const hit = svg("rect", { class: "hit", x: x(i) - step / 2, y: 0, width: step, height });
    const show = () => {
      tip.textContent = `${n.name}: ${n.percent}%` + (n.change === null ? "" : ` (${signed(n.change)})`);
      tip.style.left = Math.min(78, Math.max(22, 100 * x(i) / width)) + "%";
      tip.hidden = false;
      crosshair.setAttribute("x1", x(i));
      crosshair.setAttribute("x2", x(i));
      crosshair.setAttribute("visibility", "visible");
    };
    hit.addEventListener("pointerenter", show);
    hit.addEventListener("click", show);
    chart.append(hit);
  });
  chart.addEventListener("pointerleave", hide);
  byId("chart").replaceChildren(chart, tip);

  byId("odds-table").replaceChildren(...nights.map((n) => el("tr", "",
    el("td", "", n.name), el("td", "", n.percent + "%"),
    el("td", "", n.change === null ? "" : signed(n.change)))));
}


// ---------- Start ----------

/* If something breaks, say so and leave the buttons off. */
function failed(error) {
  console.error(error);
  byId("play").disabled = byId("new-teams").disabled = true;
  say(location.protocol === "file:" ? "This page has to come from a web server, not straight from the file."
    : python ? "Something went wrong. Reload the page to start this week again."
    : "The demo couldn't load. Check your connection, then reload the page.", true);
}

async function start() {
  // index.html already says "Loading the Python engine", so it shows before this script runs.
  await load();
  // ?week=4821 replays that week; anything else gets a random one.
  const asked = new URLSearchParams(location.search).get("week");
  if (/^\d{1,9}$/.test(asked ?? "")) return newWeek(Number(asked));
  return newWeek(randomWeek(), asked === null ? "" : "That link's week number isn't valid, so here's a random week. ");
}

byId("play").addEventListener("click", () => playNight().catch(failed));
byId("new-teams").addEventListener("click", () => newWeek(randomWeek()).catch(failed));
start().catch(failed);
