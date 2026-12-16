"use strict";
/* chartabs review workbench — vanilla JS over the JSON API in chartabs/server.py */

const S = { patients: [], mrn: null, p: null, questions: [], docs: {}, traceStack: [], pressed: null, view: null, history: [], docFilter: "", pal: { items: [], idx: 0 } };
const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SVC = { individual: "Individual", group: "Group", family: "Family", medication_management: "Medication", care_coordination: "Coordination", collateral: "Collateral" };
const DISP = { no_show: "No-show", cancelled_clinic: "Clinic cancelled", cancelled_patient: "Patient cancelled", absent: "Patient not present", attended: "Attended", attended_partial: "Attended part" };
const STATUS = { met: "Met", not_met: "Not met", undetermined: "Cannot be determined", no_goal: "No goal" };
const ROLE = { clinical_note: "Clinical note", attendance: "Attendance record", correction: "Signed correction", retransmission: "Resent copy", draft: "Unsigned draft", schedule: "Scheduling record", measure: "Measure", plan: "Treatment plan", authorization: "Authorization" };
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const fmtLong = (iso) => { const d = d8(iso); return `${MONL[d.getMonth()]} ${d.getDate()}`; };
const firstName = () => (S.p.abstraction.patient.name || "the patient").split(" ")[0];
const goEnc = (k) => { location.hash = `#/episode/${encodeURIComponent(k)}`; };
const goAsk = (q) => { location.hash = `#/questions/q/${encodeURIComponent(q)}`; };
const apiLine = (...paths) => `<p class="apiline">Data behind this view: ${paths.map((x) => `<a href="${esc(x)}" target="_blank" rel="noopener">GET ${esc(x)}</a>`).join(", ")}</p>`;

async function api(path, opts) {
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}
const d8 = (iso) => new Date(iso + "T12:00:00");
const fmtDay = (iso) => { const d = d8(iso); return `${DOW[(d.getDay() + 6) % 7]} ${MON[d.getMonth()]} ${d.getDate()}`; };
const fmtShort = (iso) => { const d = d8(iso); return `${MON[d.getMonth()]} ${d.getDate()}`; };
const addDays = (iso, n) => { const d = d8(iso); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10); };
const rng = (a, b, u = "") => (a === b ? `${a}${u}` : `${a}–${b}${u}`);
const hrs = (m) => (m / 60).toFixed(2);
const toMin = (t) => { const [h, m] = t.split(":").map(Number); return h * 60 + m; };
const fmtMin = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
const parseIvs = (s) => (s ? [...String(s).matchAll(/(\d{1,2}:\d{2})\s*[–-]\s*(\d{1,2}:\d{2})/g)].map((m) => [toMin(m[1]), toMin(m[2])]) : []);

function toast(msg, ms = 3800) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), ms);
}

/* ------------------------------------------------------------------ boot + routing */
async function boot() {
  try {
    S.patients = await api("/api/patients");
    S.questions = await api("/api/questions");
  } catch (e) { $("#main").innerHTML = `<p class="err">Could not reach the API: ${esc(e.message)}</p>`; return; }
  if (!S.patients.length) { $("#main").innerHTML = `<div class="empty">No patients yet. Use “Re-process documents” to build the abstraction.</div>`; return; }
  await loadPatient(S.patients[0].mrn);
  window.addEventListener("hashchange", route);
  route();
}
async function loadPatient(mrn) {
  S.mrn = mrn; S.p = await api(`/api/patient/${encodeURIComponent(mrn)}`);
  const ab = S.p.abstraction, pt = ab.patient;
  const initials = (pt.name || "?").split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  $("#who").innerHTML = `<span class="avatar">${esc(initials)}</span><div><div class="nm">${esc(pt.name)}</div>
    <div class="meta">MRN ${esc(pt.mrn)}, episode ${fmtShort(S.p.period.start)} to ${fmtShort(S.p.period.end)}, ${S.p.period.start.slice(0, 4)}</div></div>`;
  $("#runinfo").innerHTML = `<b>${ab.generated.documents} documents</b>Abstraction <code>${esc(ab.generated.digest.slice(0, 8))}</code><br>${esc(ab.generated.extractor.split(":").slice(0, 2).join(" "))}`;
}
function route() {
  let [view, arg, arg2] = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  if (!VIEWS[view]) view = "episode";
  document.querySelectorAll(".rail a").forEach((a) => (a.dataset.view === view ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  const same = S.view === view;
  closePanelUI();
  S.view = view;
  if (view === "episode") {
    if (!same) { viewEpisode(); $("#main").scrollTop = 0; }
    if (arg && arg.startsWith("w:")) openWeek(arg.slice(2));
    else if (arg) openEncounter(arg);
    else {
      const back = S.pressed && document.querySelector(`.chip[data-enc="${CSS.escape(S.pressed)}"], [data-week="${CSS.escape(S.pressed)}"]`);
      markPressed(null);
      if (back) back.focus({ preventScroll: true });
    }
    return;
  }
  VIEWS[view](arg, arg2);
  if (!same) $("#main").scrollTop = 0;
}
function markPressed(key) {
  S.pressed = key;
  document.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", c.dataset.enc === key));
  document.querySelectorAll(".wk").forEach((c) => c.classList.toggle("sel", c.dataset.wk === key));
}

/* ------------------------------------------------------------------ episode */
function encClass(e) {
  if (e.status === "not_attended") return "absent";
  if (!e.therapy_service) return "other";
  return e.service;
}
function chip(e) {
  const unres = !e.minutes.resolved || e.status === "unresolved";
  const label = e.status === "not_attended" ? (DISP[e.disposition] || "Not attended") : `${rng(e.minutes.low, e.minutes.high)} min`;
  const sub = e.therapy_service ? (e.status === "not_attended" ? "not counted" : e.key) : (e.status === "not_attended" ? "not counted" : "not therapy");
  return `<button class="chip ${encClass(e)} ${unres ? "unresolved" : ""}" data-enc="${esc(e.key)}" aria-pressed="${S.pressed === e.key}"
    title="${esc(e.key)}: ${esc(SVC[e.service] || e.service)} — open the trace">
    <span class="s">${esc(SVC[e.service] || e.service || "Contact")}</span><span class="m">${esc(e.status === "not_attended" ? "" : rng(e.minutes.low, e.minutes.high))}</span>
    <span class="d">${esc(e.status === "not_attended" ? label : sub)}</span></button>`;
}
function weekCell(w) {
  const max = Math.max(w.goal_minutes || 150, w.minutes_high, 1) * 1.15;
  const pct = (m) => `${(100 * m) / max}%`;
  const days = [];
  for (let i = 0; i < Math.max(w.goal_days || 0, w.days_high); i++)
    days.push(`<i class="${i < w.days_low ? "on" : ""} ${i >= w.days_high ? "need" : ""}"></i>`);
  let why = "";
  if (w.status === "not_met") why = w.shortfall.join("; ");
  if (w.status === "undetermined") why = `Total is ${w.minutes_low}–${w.minutes_high} min; depends on ${w.uncertain.join(", ")}`;
  if (w.status === "met") why = "Both thresholds reached";
  if (w.partial) why += `. Partial week: ${w.in_period_days} of 7 days in episode`;
  if (w.status === "met" && !w.partial) why = "";
  return `<div class="wk ${w.status}" data-wk="${w.week_start}">
    <div class="wk-top"><span class="st">${w.status === "undetermined" ? "Undetermined" : STATUS[w.status]}</span><span class="mm"><b>${rng(w.minutes_low, w.minutes_high)}</b> / ${w.goal_minutes} min</span></div>
    <div class="gauge" role="img" aria-label="${rng(w.minutes_low, w.minutes_high)} of ${w.goal_minutes} minutes">
      <div class="fill" style="width:${pct(w.minutes_low)}"></div>
      ${w.minutes_high > w.minutes_low ? `<div class="rng" style="left:${pct(w.minutes_low)};width:${pct(w.minutes_high - w.minutes_low)}"></div>` : ""}
      <div class="goal" style="left:${pct(w.goal_minutes)}"></div></div>
    <div class="wk-bot"><span class="dots">${days.join("")}<span>&nbsp;${rng(w.days_low, w.days_high)} of ${w.goal_days} days</span></span><button class="linkb" type="button" data-week="${w.week_start}">Calculation</button></div>
    ${why ? `<div class="why">${esc(why)}</div>` : ""}</div>`;
}
function viewEpisode() {
  const P = S.p, ab = P.abstraction, plan = ab.plans[0];
  const encs = ab.encounters;
  const byDate = {};
  encs.forEach((e) => (byDate[e.date] = byDate[e.date] || []).push(e));
  const met = P.weeks.filter((w) => w.status === "met").length;
  const und = P.weeks.filter((w) => w.status === "undetermined").length;
  const unresolved = encs.filter((e) => e.conflicts.some((c) => c.status === "unresolved"));
  const setAside = encs.filter((e) => e.conflicts.some((c) => c.status === "resolved" && c.superseded));
  const notCounted = encs.filter((e) => e.status === "not_attended" || !e.therapy_service);
  const goal = plan ? `Goal from the treatment plan: at least ${plan.min_days} therapy days and ${plan.min_minutes} patient-present minutes in each ${plan.week_start === 0 ? "Monday–Sunday" : "Sunday–Saturday"} week. Individual, group and family therapy count; medication visits, coordination and partner-only contacts do not.` : "No treatment-plan goal is documented.";

  let rows = `<div class="cal-row" aria-hidden="true">${DOW.map((d) => `<div class="cal-dow">${d}</div>`).join("")}<div class="cal-dow sum">Week against goal</div></div>`;
  for (const w of P.weeks) {
    let cells = "";
    for (let i = 0; i < 7; i++) {
      const iso = addDays(w.week_start, i);
      const inP = iso >= P.period.start && iso <= P.period.end;
      const list = byDate[iso] || [];
      const therapy = list.some((e) => e.therapy_service && e.status === "attended");
      cells += `<div class="day ${inP ? "" : "out"} ${therapy ? "therapy" : ""}"><span class="dn"><span class="dw">${DOW[i]} </span>${d8(iso).getDate()}${i === 0 || d8(iso).getDate() === 1 ? " " + MON[d8(iso).getMonth()] : ""}</span>${list.map(chip).join("")}</div>`;
    }
    rows += `<div class="cal-row">${cells}${weekCell(w)}</div>`;
  }
  const li = (e, txt) => `<li><button data-enc="${esc(e.key)}">${esc(e.key)}</button> ${esc(fmtShort(e.date))}: ${esc(txt)}</li>`;
  $("#main").innerHTML = `
    <div class="view-head"><div><h1>Care delivered, ${fmtShort(P.period.start)}–${fmtShort(P.period.end)}</h1><p>${esc(goal)}</p></div></div>
    <div class="facts">
      <div class="fact"><div class="n">${P.sessions.total[0] === P.sessions.total[1] ? P.sessions.total[0] : `<span class="range">${rng(...P.sessions.total)}</span>`}</div><div class="l">therapy sessions attended<br>${Object.entries(P.sessions.by_type).map(([k, v]) => `${v} ${SVC[k].toLowerCase()}`).join(", ")}</div></div>
      <div class="fact"><div class="n">${rng(...P.sessions.days)}</div><div class="l">distinct therapy days</div></div>
      <div class="fact"><div class="n">${P.minutes[0] === P.minutes[1] ? P.minutes[0] : `<span class="range">${rng(...P.minutes)}</span>`}</div><div class="l">patient-present minutes<br>${rng(hrs(P.minutes[0]), hrs(P.minutes[1]))} hours</div></div>
      <div class="fact"><div class="n">${met} of ${P.weeks.length}</div><div class="l">weeks met the goal${und ? `, ${und} cannot be determined` : ""}</div></div>
      <div class="fact"><div class="n">${P.consecutive.verdict === "yes" ? "Yes" : P.consecutive.verdict === "no" ? "No" : "Depends"}</div><div class="l">two consecutive weeks below goal</div></div>
    </div>
    <div class="cal" role="region" aria-label="Episode calendar">${rows}</div>
    <div class="legend">
      <span><i class="sw ind"></i>Individual</span><span><i class="sw grp"></i>Group</span><span><i class="sw fam"></i>Family</span>
      <span><i class="sw oth"></i>Not therapy</span><span><i class="sw abs"></i>Scheduled, not attended</span><span><i class="sw unr"></i>Minutes unresolved</span>
      <span class="hint">Select a session to see how its minutes were derived</span>
    </div>
    ${symptomSection()}
    <div class="callouts">
      <div class="callout"><h3>Unresolved in the record</h3><ul>${unresolved.map((e) => li(e, `${e.conflicts.filter((c) => c.status === "unresolved").map((c) => c.field.replace(/_/g, " ")).join(", ")} — sources of equal authority disagree (${rng(e.minutes.low, e.minutes.high)} min)`)).join("") || "<li>Nothing unresolved.</li>"}</ul></div>
      <div class="callout"><h3>Values set aside, with reasons</h3><ul>${setAside.map((e) => li(e, e.conflicts.filter((c) => c.status === "resolved" && c.superseded).map((c) => `${c.superseded.doc_id} ${c.field.replace(/_/g, " ")} ${c.superseded.value}`).join("; "))).join("") || "<li>No conflicting values.</li>"}</ul></div>
      <div class="callout"><h3>Records that are not sessions</h3><ul>${notCounted.map((e) => li(e, e.status === "not_attended" ? (DISP[e.disposition] || "not attended") : `${SVC[e.service]} — not psychotherapy`)).join("")}</ul></div>
    </div>`;
  $("#main").insertAdjacentHTML("beforeend", apiLine(`/api/patient/${S.mrn}`));
  const fn = firstName();
  const work = [`How many therapy sessions did ${fn} attend, by service type?`, null, `How many therapy minutes and hours did ${fn} receive each week?`,
    `Did ${fn} meet the treatment plan goal each week?`, `Did ${fn} meet the treatment plan goal each week?`];
  document.querySelectorAll("#main .fact").forEach((f, i) => { if (work[i]) f.insertAdjacentHTML("beforeend", `<a class="work" href="#/questions/q/${encodeURIComponent(work[i])}">See the working</a>`); });
  document.querySelectorAll("#main [data-enc]").forEach((b) => b.addEventListener("click", () => goEnc(b.dataset.enc)));
  document.querySelectorAll("#main [data-week]").forEach((b) => b.addEventListener("click", () => { location.hash = `#/episode/w:${b.dataset.week}`; }));
  document.querySelectorAll("#main [data-doc]").forEach((b) => {
    const go = () => openDoc(b.dataset.doc, { start: +b.dataset.start, end: +b.dataset.end, line: +b.dataset.line });
    b.addEventListener("click", go); b.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); go(); } });
  });
}

/* ------------------------------------------------------------------ trace panel */
function symptomSection() {
  const P = S.p, ab = P.abstraction, all = ab.measures.filter((m) => m.completed);
  if (!all.length) return "";
  const inst = all[0].instrument, pts = all.filter((m) => m.instrument === inst);
  const BANDS = ({ "PHQ-9": [[0, "minimal"], [5, "mild"], [10, "moderate"], [15, "moderately severe"], [20, "severe"]],
                   "GAD-7": [[0, "minimal"], [5, "mild"], [10, "moderate"], [15, "severe"]] })[inst] || [];
  const max = ({ "PHQ-9": 27, "GAD-7": 21 })[inst] || Math.ceil(Math.max(...pts.map((m) => m.score)) * 1.2);
  const W = 620, H = 230, l = 30, r = 128, t = 16, b = 30;
  const t0 = d8(P.period.start).getTime(), t1 = d8(P.period.end).getTime();
  const x = (iso) => l + 8 + ((d8(iso).getTime() - t0) / (t1 - t0 || 1)) * (W - l - r - 16);
  const y = (v) => t + (1 - v / max) * (H - t - b);
  let g = "";
  BANDS.forEach(([lo, name], i) => {
    const hi = i + 1 < BANDS.length ? BANDS[i + 1][0] : max;
    g += `<line x1="${l}" x2="${W - r}" y1="${y(lo)}" y2="${y(lo)}" class="grid"/><text x="${l - 6}" y="${y(lo) + 4}" text-anchor="end" class="ax">${lo}</text>
      <text x="${W - r + 10}" y="${y((lo + hi) / 2) + 4}" class="ax">${name}</text>`;
  });
  P.weeks.forEach((w) => { if (w.week_start >= P.period.start) g += `<text x="${x(w.week_start)}" y="${H - 8}" text-anchor="middle" class="ax">${fmtShort(w.week_start)}</text>`; });
  if (pts.length > 1) g += `<path class="area" d="${pts.map((m, i) => `${i ? "L" : "M"}${x(m.completed)},${y(m.score)}`).join(" ")} L${x(pts[pts.length - 1].completed)},${y(0)} L${x(pts[0].completed)},${y(0)} Z"/>`;
  g += `<path d="${pts.map((m, i) => `${i ? "L" : "M"}${x(m.completed)},${y(m.score)}`).join(" ")}" class="ln"/>`;
  const copies = [];
  pts.forEach((m) => (m.copies || []).filter((c) => c.derived_copy).forEach((c) => {
    const src = ab.sources.find((sx) => sx.doc_id === c.doc_id), day = src && src.recorded_at ? src.recorded_at.slice(0, 10) : null;
    copies.push({ m, doc: c.doc_id, day });
    if (day && day >= P.period.start && day <= P.period.end)
      g += `<line x1="${x(m.completed)}" x2="${x(day)}" y1="${y(m.score)}" y2="${y(m.score)}" class="cp"/>
        <g class="pt" tabindex="0" role="button" data-doc="${esc(c.doc_id)}" aria-label="${esc(c.doc_id)}: copy of the ${fmtShort(m.completed)} score, filed ${fmtShort(day)}"><circle cx="${x(day)}" cy="${y(m.score)}" r="5.5" class="hollow"/></g>
        <text x="${x(day)}" y="${y(m.score) - 12}" text-anchor="middle" class="ax">copy filed ${fmtShort(day)}</text>`;
  }));
  pts.forEach((m) => { const ev = m.evidence[0] || {};
    g += `<g class="pt" tabindex="0" role="button" data-doc="${esc(m.primary_source)}" data-start="${ev.start}" data-end="${ev.end}" data-line="${ev.line}" aria-label="${inst} ${m.score} on ${fmtShort(m.completed)}, open ${esc(m.primary_source)}">
      <circle cx="${x(m.completed)}" cy="${y(m.score)}" r="6"/><text x="${x(m.completed)}" y="${y(m.score) - 12}" text-anchor="middle" class="val">${m.score}</text></g>`; });
  const a = pts[0], z = pts[pts.length - 1], d = a.score - z.score;
  const lead = pts.length > 1 && d > 0
    ? `Self-reported ${inst} fell from ${a.score} to ${z.score}: ${d} points, ${Math.round((100 * d) / a.score)}%, across ${pts.length} questionnaires the patient completed.`
    : `${pts.length} ${inst} questionnaire${pts.length === 1 ? "" : "s"} completed.`;
  const q = `Summarize the symptom course for ${firstName()} and which conclusions about progress are supported.`;
  return `<section class="sym"><div><h2>Symptom scores</h2>
      <svg viewBox="0 0 ${W} ${H}" role="group" aria-label="${inst} scores over the episode">${g}</svg></div>
    <div class="sym-notes"><p>${esc(lead)}</p>
      <table class="t"><thead><tr><th>Completed</th><th>Score</th><th>Band</th><th>Record</th></tr></thead><tbody>
      ${pts.map((m) => { const ev = m.evidence[0] || {}; return `<tr><td>${fmtShort(m.completed)}</td><td><b>${m.score}</b></td><td>${esc(m.severity_label || "")}</td>
        <td><button class="cite" data-doc="${esc(m.primary_source)}" data-start="${ev.start}" data-end="${ev.end}" data-line="${ev.line}">${esc(m.primary_source)}</button></td></tr>`; }).join("")}
      ${copies.map((c) => `<tr class="copyrow"><td>${c.day ? "filed " + fmtShort(c.day) : ""}</td><td>${c.m.score}</td><td>copy of ${fmtShort(c.m.completed)}, not a new assessment</td>
        <td><button class="cite" data-doc="${esc(c.doc)}">${esc(c.doc)}</button></td></tr>`).join("")}</tbody></table>
      <p class="small muted">Bands are the published ${inst} ranges, not statements in the record. <a href="#/questions/q/${encodeURIComponent(q)}">Read what the record does and does not support</a></p></div></section>`;
}
function openWeek(ws) {
  const w = S.p.weeks.find((k) => k.week_start === ws);
  if (!w) return;
  const es = S.p.abstraction.encounters.filter((e) => e.date >= w.period_start && e.date <= w.period_end);
  const counted = es.filter((e) => w.contributing.includes(e.key)), rest = es.filter((e) => !w.contributing.includes(e.key));
  const gap = (lo, hi, goal, unit) => (lo >= goal ? `reaches the goal of ${goal}` : hi < goal ? `${goal - hi} ${unit} short of ${goal}` : `the goal of ${goal} falls inside this range`);
  const why = (e) => (e.status === "not_attended" ? DISP[e.disposition] || "Not attended" : `${SVC[e.service] || e.service} is not psychotherapy under the plan`);
  const encB = (e) => `<button class="cite" data-enc="${esc(e.key)}">${esc(e.key)}</button>`;
  const html = `
    <div class="tsec"><div class="big">${rng(w.minutes_low, w.minutes_high)} <small>of ${w.goal_minutes} min</small></div>
      <p class="small muted" style="margin:8px 0 0"><span class="pill ${w.status}">${STATUS[w.status]}</span> ${fmtDay(w.period_start)} to ${fmtDay(w.period_end)}${w.partial ? `, ${w.in_period_days} of 7 days fall inside the episode` : ""}</p></div>
    <div class="tsec"><h3>Minutes</h3><table class="t"><thead><tr><th>Day</th><th>Encounter</th><th>Type</th><th class="num">Minutes</th></tr></thead><tbody>
      ${counted.map((e) => `<tr><td>${fmtDay(e.date)}</td><td>${encB(e)}</td><td>${esc(SVC[e.service])}</td><td class="num">${rng(e.minutes.low, e.minutes.high)}</td></tr>`).join("") || `<tr><td colspan="4">No therapy delivered this week.</td></tr>`}
      <tr class="sum"><td colspan="3">Total: ${esc(gap(w.minutes_low, w.minutes_high, w.goal_minutes, "min"))}</td><td class="num">${rng(w.minutes_low, w.minutes_high)}</td></tr></tbody></table></div>
    <div class="tsec"><h3>Therapy days</h3><p style="margin:0">${rng(w.days_low, w.days_high)} of ${w.goal_days}: ${w.therapy_dates.map(fmtDay).join(", ") || "none"}. This ${esc(gap(w.days_low, w.days_high, w.goal_days, w.goal_days - w.days_high === 1 ? "day" : "days"))}.</p></div>
    ${w.status === "undetermined" ? `<div class="tsec"><h3>Why this cannot be determined</h3><p style="margin:0">The record supports at least ${w.minutes_low} and at most ${w.minutes_high} minutes, and the ${w.goal_minutes}-minute goal sits between them. It turns on ${w.uncertain.map((k) => `<button class="cite" data-enc="${esc(k)}">${esc(k)}</button>`).join(", ")}, where sources of equal weight disagree.</p></div>` : ""}
    ${rest.length ? `<div class="tsec"><h3>In this week but not counted</h3><table class="t"><tbody>${rest.map((e) => `<tr><td>${fmtDay(e.date)}</td><td>${encB(e)}</td><td>${esc(why(e))}</td></tr>`).join("")}</tbody></table></div>` : ""}`;
  markPressed(ws);
  openPanel(`<h2>Week of ${fmtShort(w.week_start)}</h2><div class="small muted">against the treatment-plan goal</div>`, html);
  $("#trace-nav").innerHTML = "";
}
function openPanel(title, html, push) {
  const tr = $("#trace");
  if (!push) S.traceStack = [];
  S.traceStack.push({ title, html });
  renderPanel();
  tr.classList.add("open"); tr.setAttribute("aria-hidden", "false"); document.body.classList.add("panel-open");
  tr.focus({ preventScroll: true });
}
function renderPanel() {
  const top = S.traceStack[S.traceStack.length - 1];
  $("#trace-title").innerHTML = top.title;
  $("#trace-body").innerHTML = top.html;
  $("#trace-back").hidden = S.traceStack.length < 2;
  $("#trace-nav").hidden = S.traceStack.length > 1;
  $("#trace-body").scrollTop = 0;
  wirePanel();
  const f = $("#trace-body .focus"); if (f) f.scrollIntoView({ block: "center" });
}
function closePanelUI() {
  $("#trace").classList.remove("open"); $("#trace").setAttribute("aria-hidden", "true"); document.body.classList.remove("panel-open");
  S.traceStack = []; $("#trace-nav").innerHTML = "";
}
function closePanel() {
  if (/^#\/episode\/.+/.test(location.hash)) { location.hash = "#/episode"; return; }
  closePanelUI();
}
function setNav(key) {
  const es = S.p.abstraction.encounters, i = es.findIndex((k) => k.key === key), prev = es[i - 1], next = es[i + 1];
  $("#trace-nav").innerHTML = `<button class="icon" id="nav-prev" type="button" ${prev ? "" : "disabled"} aria-label="Previous encounter" title="Previous encounter (left arrow)">&larr;</button>
    <button class="icon" id="nav-next" type="button" ${next ? "" : "disabled"} aria-label="Next encounter" title="Next encounter (right arrow)">&rarr;</button>`;
  if (prev) $("#nav-prev").addEventListener("click", () => goEnc(prev.key));
  if (next) $("#nav-next").addEventListener("click", () => goEnc(next.key));
}
function wirePanel() {
  document.querySelectorAll("#trace-body [data-doc]").forEach((b) =>
    b.addEventListener("click", () => openDoc(b.dataset.doc, { start: +b.dataset.start, end: +b.dataset.end, line: +b.dataset.line }, true)));
  document.querySelectorAll("#trace-body [data-enc]").forEach((b) => b.addEventListener("click", () => goEnc(b.dataset.enc)));
}
function quoteBtn(ev) {
  return `<button class="quote" data-doc="${esc(ev.doc_id)}" data-start="${ev.start}" data-end="${ev.end}" data-line="${ev.line}">
    <span class="ref">${esc(ev.doc_id)}, line ${ev.line}</span><mark>${esc(ev.quote)}</mark></button>`;
}
function axis(e) {
  const rows = [];
  const sched = parseIvs(e.scheduled), excl = parseIvs(e.excluded_intervals);
  if (sched.length) rows.push({ lab: "<b>Scheduled</b>", segs: sched.map((s) => ["sched", s]) });
  for (const c of e.candidates) if (c.intervals) rows.push({ lab: `<b>${esc(c.doc_id)}</b><br>${esc(c.basis.split(":")[0])}`, segs: parseIvs(c.intervals).map((s) => ["present", s]) });
  if (excl.length) rows.push({ lab: "<b>Excluded</b><br>no therapy", segs: excl.map((s) => ["excl", s]) });
  const seenAlt = new Set();
  for (const c of e.conflicts) {
    if (c.status !== "resolved" || !c.superseded || !["arrival", "departure"].includes(c.field) || !e.arrival || !e.departure) continue;
    const a = toMin(c.field === "arrival" ? c.superseded.value : e.arrival), b = toMin(c.field === "departure" ? c.superseded.value : e.departure);
    if (seenAlt.has(a + "-" + b + c.superseded.doc_id)) continue; seenAlt.add(a + "-" + b + c.superseded.doc_id);
    const counted = [toMin(e.arrival), toMin(e.departure)];
    const extra = [];
    if (a < counted[0]) extra.push(["excess", [a, counted[0]]]);
    if (b > counted[1]) extra.push(["excess", [counted[1], b]]);
    rows.push({ lab: `<b>${esc(c.superseded.doc_id)}</b><br>set aside${c.alt_minutes != null ? `, would be ${c.alt_minutes}` : ""}`, segs: [["ghost", [a, b]], ...extra] });
  }
  const all = rows.flatMap((r) => r.segs.map((s) => s[1])).flat();
  if (!all.length) return "";
  let lo = Math.floor(Math.min(...all) / 15) * 15, hi = Math.ceil(Math.max(...all) / 15) * 15;
  if (hi - lo < 60) hi = lo + 60;
  const x = (m) => `${(100 * (m - lo)) / (hi - lo)}%`;
  const step = hi - lo > 150 ? 30 : 15;
  let ticks = "";
  for (let t = lo; t <= hi; t += step) ticks += `<span style="left:${x(t)}">${fmtMin(t)}</span>`;
  return `<div class="axis">${rows.map((r) => `<div class="axis-row"><div class="lab">${r.lab}</div><div class="track">${r.segs.map(([k, [a, b]]) =>
    `<div class="seg ${k}" style="left:${x(a)};width:calc(${x(b)} - ${x(a)})" title="${fmtMin(a)}–${fmtMin(b)}"></div>`).join("")}</div></div>`).join("")}
    <div class="ticks">${ticks}</div></div>`;
}
function openEncounter(key, fresh, push) {
  const e = S.p.abstraction.encounters.find((x) => x.key === key);
  if (!e) { toast(`No encounter ${key} in this abstraction.`); return; }
  S.pressed = key;
  document.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", c.dataset.enc === key));
  const unres = !e.minutes.resolved;
  const steps = [];
  for (const d of e.decisions) if (d.rule !== "presence") steps.push(`<li>${esc(d.text)}</li>`);
  for (const d of e.decisions) if (d.rule === "presence") steps.unshift(`<li>${esc(d.text)}</li>`);
  for (const c of e.candidates) steps.push(`<li><b>${esc(c.doc_id)}</b>: ${esc(c.basis)} gives <b>${c.minutes} min</b>${c.note ? ` <span class="muted">(${esc(c.note)})</span>` : ""}</li>`);
  for (const c of e.conflicts) {
    if (c.status === "resolved" && c.superseded)
      steps.push(`<li class="k">Set aside ${esc(c.field.replace(/_/g, " "))} <b>${esc(c.superseded.value)}</b> from ${esc(c.superseded.doc_id)}; kept <b>${esc(c.kept.value)}</b> from ${esc(c.kept.doc_id)}. ${esc(c.basis)}.${c.alt_minutes != null ? ` Using it would give ${c.alt_minutes} min${c.alt_overlap ? ` and ${esc(c.alt_overlap)}` : ""}.` : ""}</li>`);
    else if (c.status === "unresolved")
      steps.push(`<li class="u"><b>Unresolved ${esc(c.field.replace(/_/g, " "))}:</b> ${c.values && c.values.length ? c.values.map((v) => `${esc(v.doc_id)} says ${esc(v.value)}${v.intervals ? ` (${esc(v.intervals)})` : ""}`).join("; ") : esc(c.detail || "")}. Reported as a range.</li>`);
  }
  const evs = [];
  const seen = new Set();
  const addEv = (x) => { if (x && !seen.has(x.doc_id + x.start)) { seen.add(x.doc_id + x.start); evs.push(x); } };
  e.candidates.forEach((c) => c.evidence.forEach(addEv));
  e.decisions.forEach((d) => (d.evidence || []).forEach(addEv));
  e.reasons.forEach(addEv);
  const html = `
    <div class="tsec"><div class="big">${rng(e.minutes.low, e.minutes.high)} <small>min counted</small></div>
      <p class="small muted" style="margin:8px 0 0">${esc(SVC[e.service] || e.service)} on ${fmtDay(e.date)}.
      <span class="pill ${e.status}">${esc(e.status.replace("_", " "))}</span> ${e.disposition && !(e.status === "attended" && e.disposition === "attended") ? `<span class="pill">${esc(DISP[e.disposition] || e.disposition)}</span>` : ""}
      ${unres ? `<span class="pill unresolved">minutes unresolved</span>` : ""} ${e.therapy_service ? "" : `<span class="pill">not psychotherapy</span>`}</p></div>
    ${axis(e) ? `<div class="tsec"><h3>Time</h3>${axis(e)}</div>` : ""}
    <div class="tsec"><h3>How this was decided</h3><ol class="steps">${steps.join("") || "<li>Single source; nothing to reconcile.</li>"}</ol></div>
    ${e.reasons.length ? `<div class="tsec"><h3>Documented reason</h3>${e.reasons.map(quoteBtn).join("")}</div>` : ""}
    <div class="tsec"><h3>Source passages</h3>${evs.filter((x) => !e.reasons.includes(x)).map(quoteBtn).join("") || `<p class="muted small">No passages cited.</p>`}</div>
    <div class="tsec"><h3>Every record about this encounter</h3><table class="t"><thead><tr><th>Document</th><th>Type</th><th>Weight</th><th>Says</th></tr></thead><tbody>
      ${e.sources.map((s) => `<tr><td><button class="cite" data-doc="${esc(s.doc_id)}">${esc(s.doc_id)}</button></td><td><span class="tag role-${s.role}">${esc(ROLE[s.role] || s.role)}</span></td>
      <td>${s.rank}${s.establishes ? "" : " <span class='muted'>(cannot establish)</span>"}</td><td>${esc(DISP[s.disposition] || s.disposition || "—")}</td></tr>`).join("")}</tbody></table></div>`;
  openPanel(`<h2>${esc(e.key)}</h2><div class="small muted">${esc(SVC[e.service] || "")}, ${fmtDay(e.date)}</div>`, html, push);
  setNav(e.key);
}

async function getDoc(id) {
  if (!S.docs[id]) S.docs[id] = await api(`/api/doc/${encodeURIComponent(id)}`);
  return S.docs[id];
}
function docHTML(d, focus) {
  const text = d.text;
  // boundaries from all cited spans; focus span marked separately
  const marks = d.spans.map((s) => [s.start, s.end, s.used_by]);
  const pts = new Set([0, text.length]);
  marks.forEach(([a, b]) => { pts.add(a); pts.add(b); });
  if (focus && focus.start >= 0 && focus.end > focus.start) { pts.add(focus.start); pts.add(focus.end); }
  const cuts = [...pts].sort((a, b) => a - b);
  let out = "";
  for (let i = 0; i < cuts.length - 1; i++) {
    const a = cuts[i], b = cuts[i + 1], seg = text.slice(a, b);
    const cov = marks.filter(([s, e]) => s <= a && e >= b);
    const isF = focus && focus.end > focus.start && focus.start <= a && focus.end >= b;
    if (cov.length || isF) {
      const used = [...new Set(cov.flatMap((c) => c[2]))];
      out += `<mark class="${isF ? "focus" : ""}" title="${esc(used.length ? "Used by " + used.join(", ") : "Cited in the abstraction")}">${esc(seg)}</mark>`;
    } else out += esc(seg);
  }
  // split into numbered lines while keeping <mark> tags balanced
  const lines = out.split("\n");
  let open = null;
  return lines.map((ln, i) => {
    let html = (open ? open : "") + ln;
    const opens = [...ln.matchAll(/<mark[^>]*>/g)], closes = ln.match(/<\/mark>/g) || [];
    const lastOpen = ln.lastIndexOf("<mark"), lastClose = ln.lastIndexOf("</mark>");
    if (lastOpen > lastClose) { open = opens[opens.length - 1][0]; html += "</mark>"; }
    else if (open && closes.length === 0) { html += "</mark>"; }
    else open = null;
    const no = i + 1;
    const isFocus = focus && (focus.line === no) && !(focus.end > focus.start);
    return `<div class="ln ${isFocus ? "focus" : ""}"><span>${no}</span><span>${html || " "}</span></div>`;
  }).join("");
}
async function openDoc(id, focus = {}, push) {
  try {
    const d = await getDoc(id);
    const html = `<div class="docmeta"><span class="tag role-${d.role}">${esc(ROLE[d.role] || d.role)}</span>
      <span class="small muted">${esc(d.files[0])}${d.files.length > 1 ? ` (+${d.files.length - 1} identical copies)` : ""}</span></div>
      <p class="small muted" style="margin:0 0 12px">Highlighted passages are cited somewhere in the abstraction; hover to see which encounter uses them.</p>
      <div class="docv">${docHTML(d, focus)}</div>`;
    openPanel(`<h2>${esc(id)}</h2><div class="small muted">${focus.line ? `line ${focus.line}` : "source document"}</div>`, html, push);
  } catch (e) { toast(e.message); }
}

/* ------------------------------------------------------------------ markdown answers */
function inline(s) {
  let h = esc(s).replace(/\\\*/g, "&#42;").replace(/\\\|/g, "|");
  h = h.replace(/\[((?:[A-Za-z0-9.\-_]+:L\d+)(?:,\s*[A-Za-z0-9.\-_]+:L\d+)*)\]/g, (_, refs) =>
    refs.split(/,\s*/).map((r) => { const [doc, l] = r.split(":L"); return `<button class="cite" data-doc="${doc}" data-line="${l}" title="Open ${doc}, line ${l}">${doc}:${l}</button>`; }).join(""));
  h = h.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
       .replace(/(^|[\s(])_([^_]+)_(?=[\s.,)]|$)/g, "$1<em>$2</em>").replace(/(^|[\s(])\*([^*]+)\*(?=[\s.,)]|$)/g, "$1<em>$2</em>");
  return h;
}
function md(src) {
  src = src.replace(/\n### Evidence[\s\S]*?(?=\n## |\n### (?!Evidence)|$)/g, "\n");
  const L = src.split("\n"); let out = "", i = 0, list = false, para = [];
  const flush = () => { if (para.length) { out += `<p>${inline(para.join(" "))}</p>`; para = []; } if (list) { out += "</ul>"; list = false; } };
  while (i < L.length) {
    const l = L[i];
    if (/^\s*\|/.test(l)) {
      flush(); const rows = [];
      while (i < L.length && /^\s*\|/.test(L[i])) rows.push(L[i++]);
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim());
      const head = cells(rows[0]), body = rows.slice(2).map(cells);
      out += `<table><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>${body.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
      continue;
    }
    const m = l.match(/^(#{2,4})\s+(.*)/);
    if (m) { flush(); out += `<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`; }
    else if (/^\s*-\s+/.test(l)) { if (para.length) { out += `<p>${inline(para.join(" "))}</p>`; para = []; } if (!list) { out += "<ul>"; list = true; } out += `<li>${inline(l.replace(/^\s*-\s+/, ""))}</li>`; }
    else if (/^---\s*$/.test(l)) { flush(); }
    else if (!l.trim()) flush();
    else para.push(l);
    i++;
  }
  flush(); return out;
}
function wireCites(root) {
  root.querySelectorAll(".cite[data-doc]").forEach((b) => b.addEventListener("click", () => openDoc(b.dataset.doc, { line: +b.dataset.line || 0 })));
}

/* ------------------------------------------------------------------ questions */
function suggestions() {
  const fn = firstName(), wk = S.p.weeks, encs = S.p.abstraction.encounters;
  const missed = encs.find((e) => e.therapy_service && e.status === "not_attended" && e.conflicts.length) || encs.find((e) => e.status === "not_attended");
  return [
    wk.length > 2 ? `How many group sessions did ${fn} attend in the week of ${fmtLong(wk[2].week_start)}?` : null,
    wk.length ? `Did ${fn} meet the plan goal in the week of ${fmtLong(wk[wk.length - 1].week_start)}?` : null,
    "Which patients had two consecutive weeks below their treatment-plan goal?",
    missed ? `What happened on ${fmtLong(missed.date)}?` : null,
    "List every documented encounter.",
  ].filter(Boolean);
}
function viewQuestions(arg, arg2) {
  const qs = S.questions, custom = arg === "q" ? arg2 : null;
  $("#main").innerHTML = `
    <div class="view-head"><div><h1>Questions</h1><p>Every answer is computed from the saved abstraction, not by re-reading documents. Highlighted references open the source line.</p></div></div>
    <form class="ask" id="askf"><input id="askq" name="q" value="${esc(custom || "")}" placeholder="Ask about sessions, minutes, weekly goals, a specific date or symptom course" aria-label="Question" autocomplete="off"><button class="btn" type="submit">Answer</button></form>
    <div class="suggest">${suggestions().map((x) => `<button type="button">${esc(x)}</button>`).join("")}</div>
    <div class="split"><div class="side"><div class="list">${qs.map((q) => `<button data-q="${esc(q.id)}" aria-current="${arg === q.id}"><span class="qid">${esc(q.id)}</span><span class="qt">${esc(q.question)}</span></button>`).join("")}</div>
      ${S.history.length ? `<h3 class="lh">Asked this session</h3><div class="list">${S.history.map((h) => `<button data-h="${esc(h)}" aria-current="${custom === h}"><span class="qt">${esc(h)}</span></button>`).join("")}</div>` : ""}</div>
    <div class="sheet" id="ans"><div class="empty">Choose a development question, or ask your own above.</div></div></div>`;
  $("#askf").addEventListener("submit", (ev) => { ev.preventDefault(); const q = $("#askq").value.trim(); if (q) goAsk(q); else { toast("Type a question first."); $("#askq").focus(); } });
  document.querySelectorAll(".suggest button").forEach((b) => b.addEventListener("click", () => goAsk(b.textContent)));
  document.querySelectorAll(".list [data-q]").forEach((b) => b.addEventListener("click", () => { location.hash = `#/questions/${b.dataset.q}`; }));
  document.querySelectorAll(".list [data-h]").forEach((b) => b.addEventListener("click", () => goAsk(b.dataset.h)));
  if (custom) { if (!S.history.includes(custom)) S.history.unshift(custom); return ask(custom); }
  const q = qs.find((k) => k.id === arg) || (arg ? null : qs[0]);
  if (q) ask(q.question, q.id);
}
async function ask(q, id) {
  const box = $("#ans");
  box.innerHTML = `<div class="skel" aria-label="Answering">${"<i></i>".repeat(7)}</div>`;
  try {
    const t0 = performance.now(); const r = await api(`/api/ask?q=${encodeURIComponent(q)}`); const rt = performance.now() - t0;
    box.innerHTML = `<div class="answer-meta"><span>Computed in ${r.data.latency_ms} ms on the server (${rt.toFixed(0)} ms round trip)</span><span>Routed to: ${r.data.intents.join(", ")}</span><span>${r.data.collection ? "Collection-wide" : "Patient " + esc(r.data.patients.join(", "))}</span>
      <span class="tools"><button class="linkb" id="copymd" type="button">Copy as Markdown</button><a href="/api/ask?q=${encodeURIComponent(q)}" target="_blank" rel="noopener">JSON</a></span></div><div class="md">${md(r.markdown)}</div>`;
    wireCites(box);
    $("#copymd").addEventListener("click", async () => { try { await navigator.clipboard.writeText(r.markdown); toast("Answer copied as Markdown, with its evidence table."); } catch (e) { toast("Copying is blocked in this browser. Use the JSON link instead."); } });
  } catch (e) { box.innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

/* ------------------------------------------------------------------ documents */
async function viewDocuments(arg) {
  const src = S.p.abstraction.sources;
  if (!$("#docsheet")) {
    $("#main").innerHTML = `
      <div class="view-head"><div><h1>Source documents</h1><p>${src.length} unique documents. Each is weighted by what it is: a signed correction outranks the original roster, and a resent copy or unsigned draft can raise a conflict but never establishes care.</p></div></div>
      <div class="split"><div class="side"><input class="filter" id="docf" type="search" value="${esc(S.docFilter)}" placeholder="Filter by ID, type or file name" aria-label="Filter documents">
        <div class="list" id="doclist">${src.map((x) => `<button data-d="${esc(x.doc_id)}" data-text="${esc((x.doc_id + " " + (ROLE[x.role] || x.role) + " " + x.files.join(" ") + (x.signed ? "" : " unsigned")).toLowerCase())}">
        <span class="qid">${esc(x.doc_id)} <span class="tag role-${x.role}">${esc(ROLE[x.role] || x.role)}</span>${x.signed ? "" : ` <span class="tag">unsigned</span>`}</span>
        <span class="qt">${esc(x.files[0])}</span></button>`).join("")}</div><p class="small muted" id="docn"></p></div>
      <div class="sheet" id="docsheet"></div></div>`;
    const apply = () => { S.docFilter = $("#docf").value; const words = S.docFilter.toLowerCase().split(/\s+/).filter(Boolean); let n = 0;
      document.querySelectorAll("#doclist button").forEach((b) => { const ok = words.every((w) => b.dataset.text.includes(w)); b.hidden = !ok; n += ok; });
      $("#docn").textContent = words.length ? (n ? `${n} of ${src.length} documents` : "No document matches. Clear the filter to see all of them.") : ""; };
    $("#docf").addEventListener("input", apply); apply();
    document.querySelectorAll("#doclist [data-d]").forEach((b) => b.addEventListener("click", () => (location.hash = `#/documents/${b.dataset.d}`)));
  }
  document.querySelectorAll("#doclist [data-d]").forEach((b) => b.setAttribute("aria-current", b.dataset.d === arg));
  const sheet = $("#docsheet");
  if (!arg) { sheet.innerHTML = `<div class="empty">Choose a document to read it with its cited passages highlighted.</div>`; return; }
  try {
    const d = await getDoc(arg);
    const ext = Object.entries(d.extractions);
    const claims = ext.length ? ext[0][1].claims : [];
    const used = [...new Set(d.spans.flatMap((x) => x.used_by))];
    sheet.innerHTML = `<div class="docmeta"><h2 style="margin-right:8px">${esc(arg)}</h2><span class="tag role-${d.role}">${esc(ROLE[d.role] || d.role)}</span><span class="small muted">${esc(d.files.join(", "))}</span></div>
      ${used.length ? `<p class="small" style="margin:0 0 12px">Used by ${used.map((k) => `<a href="#/episode/${encodeURIComponent(k)}">${esc(k)}</a>`).join(", ")}</p>` : ""}
      <div class="docv">${docHTML(d, {})}</div>
      ${claims.length ? `<h3 style="margin:22px 0 8px">What the extractor read from it</h3><table class="t"><thead><tr><th>Encounter</th><th>Date</th><th>Service</th><th>Says</th><th>Times</th></tr></thead><tbody>
      ${claims.map((c) => `<tr><td>${esc(c.encounter_id || "")}</td><td>${esc(c.date || "")}</td><td>${esc(SVC[c.service] || c.service || "")}</td><td>${esc(DISP[c.disposition] || c.disposition || "")}${c.corrections.length ? ` corrects ${c.corrections.map((k) => `${k.field} ${k.old} to ${k.new}`).join(", ")}` : ""}</td>
      <td>${c.intervals.map((iv) => `${esc(iv.kind.replace("_", " "))} ${iv.start}–${iv.end}`).join("<br>") || (c.arrival ? `arrived ${c.arrival.value}, left ${c.departure ? c.departure.value : "?"}` : "")}</td></tr>`).join("")}</tbody></table>
      <p class="small muted">Extractor: ${esc(ext[0][0])}</p>` : ""}${apiLine(`/api/doc/${arg}`)}`;
    $("#main").scrollTop = 0;
  } catch (e) { sheet.innerHTML = `<p class="err">${esc(e.message)}</p>`; }
}

/* ------------------------------------------------------------------ pipeline */
function diffTable(dd, labels) {
  const rows = dd.encounters.filter((r) => !r.same);
  const cell = (x) => (x ? `${esc(x.status.replace("_", " "))}, ${rng(x.low, x.high)} min` : "—");
  return `<table class="t"><thead><tr><th>Encounter</th><th>${esc(labels[0])}</th><th>${esc(labels[1])}</th></tr></thead><tbody>
    ${rows.map((r) => `<tr class="diff"><td>${esc(r.key)} <span class="muted small">${esc(((r.a || r.b).date || "").slice(5))} ${esc(SVC[(r.a || r.b).service] || "")}</span></td><td>${cell(r.a)}</td><td>${cell(r.b)}</td></tr>`).join("")
      || `<tr><td colspan="3">All ${dd.encounters.length} encounters identical.</td></tr>`}</tbody></table>
    <table class="t" style="margin-top:12px"><thead><tr><th>Week of</th><th>${esc(labels[0])}</th><th>${esc(labels[1])}</th></tr></thead><tbody>
    ${dd.weeks.map((w) => { const f = (x) => `${STATUS[x.status]}, ${rng(x.minutes_low, x.minutes_high)} min, ${x.days_low} d`; const same = f(w.a) === f(w.b);
      return `<tr class="${same ? "" : "diff"}"><td>${fmtShort(w.week_start)}</td><td>${f(w.a)}</td><td>${f(w.b)}</td></tr>`; }).join("")}</tbody></table>`;
}
async function viewPipeline() {
  $("#main").innerHTML = `<div class="empty">Loading pipeline state…</div>`;
  const [sys, abl, cmp] = await Promise.all([api("/api/system"), api(`/api/ablate/${S.mrn}`), api(`/api/compare/${S.mrn}`)]);
  const lastProc = sys.runs.find((r) => r.command === "process");
  const st = lastProc ? lastProc.stats : {};
  const ex = sys.extractors.find((x) => x.extractor.startsWith("rules")) || {};
  const b = sys.bench;
  const kb = (n) => `${(n / 1024).toFixed(0)} KiB`;
  $("#main").innerHTML = `
    <div class="view-head"><div><h1>Pipeline</h1><p>Each stage is cached by content, so a re-run only pays for what changed. Duplicate files collapse to one document; extraction is keyed by content hash and extractor version; a patient is re-reconciled only when its inputs change; questions read the result.</p></div>
      <div class="small muted">Extractor ${esc(sys.versions.extractor)}, reconciler ${esc(sys.versions.reconciler)}</div></div>
    <div class="stages">
      <div class="stage"><div class="t">Files</div><div class="n">${sys.inventory.files}</div><div class="d">stat-checked; ${st.files_rehashed ?? "—"} re-read last run</div></div>
      <div class="stage"><div class="t">Documents</div><div class="n">${sys.inventory.documents}</div><div class="d">unique by whitespace-insensitive hash${st.duplicate_files ? `; ${st.duplicate_files} duplicate files` : ""}</div></div>
      <div class="stage"><div class="t">Extraction cache</div><div class="n">${ex.n ?? 0}</div><div class="d">${st.extraction_cache_hits ?? 0} hits, ${st.extracted ?? 0} extracted last run; ${ex.ms ? (ex.ms / ex.n).toFixed(1) + " ms/doc" : ""}</div></div>
      <div class="stage"><div class="t">Patients</div><div class="n">${sys.inventory.patients}</div><div class="d">${st.patients_reconciled ?? 0} reconciled, ${st.patients_skipped_unchanged ?? 0} unchanged last run</div></div>
      <div class="stage"><div class="t">Weekly table</div><div class="n">${sys.inventory.weeks}</div><div class="d">materialised rows for collection questions; store ${kb(sys.inventory.store_bytes)}</div></div>
    </div>
    <div class="grid2">
      <section class="block"><h2>Why authority beats recency</h2><p>The same cached claims, reconciled two ways in ${abl.ms} ms. Letting the latest document win counts a no-show from an unsigned draft, trusts a resent copy over a signed correction, and hides a real disagreement.</p>
        ${diffTable(abl, abl.labels)}
        ${abl.checks_b.filter((c) => c.severity === "error").map((c) => `<p class="small err" style="margin-top:8px">Consistency check fails under latest-wins: ${esc(c.detail)}</p>`).join("")}</section>
      <section class="block"><h2>Rule extractor against the LLM extractor</h2>
        ${cmp.available ? `<p>Same reconciler and arithmetic; only extraction differs. LLM run: ${cmp.usage.documents} documents, ${cmp.usage.tokens_in.toLocaleString()} input and ${cmp.usage.tokens_out.toLocaleString()} output tokens, $${cmp.usage.cost_usd}, ${(cmp.usage.extract_ms / 1000).toFixed(0)} s of model time.</p>${diffTable(cmp, cmp.labels)}`
          : `<p>No LLM run found. Run <code>python -m chartabs process --extractor llm</code> to compare extractors here.</p>`}</section>
    </div>
    ${b ? `<section class="block"><h2>Scale-out benchmark</h2><p>The supplied records cloned into synthetic patients with new identifiers, each missing a few random documents. Measured on ${esc(b.machine.platform.split("-")[0])}, Python ${esc(b.machine.python)}.</p>
      <table class="t"><thead><tr><th>Patients</th><th>Documents</th><th>Cold build</th><th>Documents/s</th><th>Warm re-scan</th><th>Store</th><th>Collection question</th><th>Patient question</th></tr></thead><tbody>
      <tr><td>1</td><td>31</td><td>${b.cold.t_total_s} s</td><td>${(31 / b.cold.t_total_s).toFixed(0)}</td><td>${b.warm.t_total_s} s</td><td>${kb(b.store_bytes_supplied_corpus)}</td><td>${b.collection_question[0].median_ms} ms</td><td>${b.questions[0].median_ms} ms</td></tr>
      ${b.scale.map((s) => `<tr><td>${s.patients}</td><td>${s.documents.toLocaleString()}</td><td>${s.cold_total_s.toFixed(1)} s</td><td>${s.docs_per_s.toFixed(0)}</td><td>${s.warm_rescan_s.toFixed(2)} s</td><td>${(s.store_bytes / 2 ** 20).toFixed(0)} MiB</td><td>${s.collection_question_ms} ms</td><td>${s.patient_question_ms} ms</td></tr>`).join("")}
      </tbody></table></section>` : ""}
    <section class="block"><h2>Run log</h2><p>Every command is recorded in the store.</p>
      <table class="t"><thead><tr><th>When</th><th>Command</th><th>Files</th><th>Extracted</th><th>Cache hits</th><th>Reconciled</th><th>Total</th></tr></thead><tbody>
      ${sys.runs.slice(0, 12).map((r) => `<tr><td>${new Date(r.started_at * 1000).toLocaleString()}</td><td>${esc(r.command)}</td><td>${r.stats.files ?? ""}</td><td>${r.stats.extracted ?? ""}</td><td>${r.stats.extraction_cache_hits ?? ""}</td><td>${r.stats.patients_reconciled ?? ""}</td><td>${r.stats.t_total_s != null ? (r.stats.t_total_s * 1000).toFixed(1) + " ms" : ""}</td></tr>`).join("")}</tbody></table></section>${apiLine("/api/system", `/api/ablate/${S.mrn}`, `/api/compare/${S.mrn}`)}`;
}

/* ------------------------------------------------------------------ global wiring */
$("#trace-close").addEventListener("click", closePanel);
$("#trace-back").addEventListener("click", () => { S.traceStack.pop(); renderPanel(); });

function palItems() {
  const ab = S.p.abstraction, it = [];
  [["Episode", "#/episode"], ["Questions", "#/questions"], ["Documents", "#/documents"], ["Pipeline", "#/pipeline"]].forEach(([t, h]) => it.push({ k: "View", t, s: "", h }));
  ab.encounters.forEach((e) => it.push({ k: "Encounter", t: `${e.key} ${SVC[e.service] || ""}`, s: `${fmtDay(e.date)}, ${e.status === "not_attended" ? (DISP[e.disposition] || "not attended").toLowerCase() : rng(e.minutes.low, e.minutes.high) + " min"}`, h: `#/episode/${encodeURIComponent(e.key)}` }));
  S.p.weeks.forEach((w) => it.push({ k: "Week", t: `Week of ${fmtShort(w.week_start)}`, s: `${STATUS[w.status]}, ${rng(w.minutes_low, w.minutes_high)} min`, h: `#/episode/w:${w.week_start}` }));
  ab.sources.forEach((x) => it.push({ k: "Document", t: x.doc_id, s: `${ROLE[x.role] || x.role}, ${x.files[0]}`, h: `#/documents/${encodeURIComponent(x.doc_id)}` }));
  S.questions.forEach((q) => it.push({ k: "Question", t: q.id, s: q.question, h: `#/questions/${q.id}` }));
  return it;
}
function palRender() {
  const q = $("#pal-in").value.trim(), words = q.toLowerCase().split(/\s+/).filter(Boolean);
  let it = palItems().filter((x) => words.every((w) => (x.k + " " + x.t + " " + x.s).toLowerCase().includes(w))).slice(0, q ? 9 : 8);
  if (q) it.push({ k: "Ask", t: q, s: "Answer this from the abstraction", h: `#/questions/q/${encodeURIComponent(q)}` });
  S.pal.items = it; S.pal.idx = Math.min(S.pal.idx, it.length - 1); if (S.pal.idx < 0) S.pal.idx = 0;
  $("#pal-list").innerHTML = it.map((x, i) => `<button type="button" role="option" aria-selected="${i === S.pal.idx}" data-i="${i}"><span class="k">${x.k}</span><span class="t">${esc(x.t)}</span><span class="s">${esc(x.s)}</span></button>`).join("");
  document.querySelectorAll("#pal-list button").forEach((b) => b.addEventListener("click", () => palGo(+b.dataset.i)));
  const sel = $('#pal-list [aria-selected="true"]'); if (sel) sel.scrollIntoView({ block: "nearest" });
}
function palOpen() { if (!S.p) return; $("#pal").hidden = false; $("#pal-in").value = ""; S.pal.idx = 0; palRender(); $("#pal-in").focus(); }
function palClose() { $("#pal").hidden = true; }
function palGo(i) { const x = S.pal.items[i]; if (!x) return; palClose(); if (location.hash === x.h) route(); else location.hash = x.h; }
$("#pal-open").addEventListener("click", palOpen);
$("#pal").addEventListener("mousedown", (e) => { if (e.target.id === "pal") palClose(); });
$("#pal-in").addEventListener("input", () => { S.pal.idx = 0; palRender(); });
$("#pal-in").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const n = S.pal.items.length; S.pal.idx = (S.pal.idx + (e.key === "ArrowDown" ? 1 : n - 1)) % n; palRender(); }
  else if (e.key === "Enter") { e.preventDefault(); palGo(S.pal.idx); }
});
document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("#pal").hidden ? palOpen() : palClose(); return; }
  if (e.key === "Escape") { if (!$("#pal").hidden) palClose(); else if ($("#trace").classList.contains("open")) closePanel(); return; }
  if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "/") { e.preventDefault(); palOpen(); }
  else if ($("#trace").classList.contains("open") && S.traceStack.length === 1) {
    if (e.key === "ArrowLeft" && $("#nav-prev") && !$("#nav-prev").disabled) $("#nav-prev").click();
    if (e.key === "ArrowRight" && $("#nav-next") && !$("#nav-next").disabled) $("#nav-next").click();
  }
});
$("#reprocess").addEventListener("click", async () => {
  const b = $("#reprocess"); b.disabled = true; b.textContent = "Processing…";
  try {
    const s = await api("/api/process", { method: "POST" });
    toast(`${s.files} files: ${s.extracted} extracted, ${s.extraction_cache_hits} from cache, ${s.patients_reconciled} patient(s) re-reconciled in ${(s.t_total_s * 1000).toFixed(0)} ms`);
    S.docs = {}; S.patients = await api("/api/patients"); await loadPatient(S.mrn); S.view = null; route();
  } catch (e) { toast(`Processing failed: ${e.message}`); }
  finally { b.disabled = false; b.textContent = "Re-process documents"; }
});
const VIEWS = { episode: viewEpisode, questions: viewQuestions, documents: viewDocuments, pipeline: viewPipeline };
$("#trace").setAttribute("tabindex", "-1");
$("#pal-key").textContent = /Mac|iPhone|iPad/.test(navigator.platform) ? "\u2318K" : "Ctrl K";
boot();
