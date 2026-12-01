// ---------- theme: dark by default; the choice is remembered in this browser ----------
const themeBtn = document.getElementById("theme-toggle");
if (themeBtn) themeBtn.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  const flip = () => { document.documentElement.dataset.theme = next; };
  localStorage.setItem("theme", next);
  if (!document.startViewTransition) return flip();
  document.documentElement.classList.add("vt-quiet");            // cross-fade the whole page between themes
  document.startViewTransition(flip).finished.finally(() => document.documentElement.classList.remove("vt-quiet"));
});

// ---------- live logs (server-sent events); reload when the set of running stages changes ----------
document.querySelectorAll("[data-stream]").forEach((box) => {
  const es = new EventSource(box.dataset.stream);
  es.onmessage = (e) => {
    box.textContent += JSON.parse(e.data) + "\n";
    box.scrollTop = box.scrollHeight;
  };
  es.addEventListener("state", () => { es.close(); setTimeout(() => location.reload(), 800); });
});
document.querySelectorAll(".log").forEach((b) => (b.scrollTop = b.scrollHeight));

// ---------- stage strip: refresh round and score while something is running ----------
(function liveStrip() {
  let last = "";
  const tick = async () => {
    const strip = document.getElementById("strip");
    if (!strip || !strip.dataset.live) return;
    try {
      const html = await (await fetch(strip.dataset.url)).text();
      const cur = document.getElementById("strip");
      // Swap only when something changed: replacing the element restarts its animations.
      if (cur && html !== last && !cur.contains(document.activeElement)) { cur.outerHTML = html; last = html; }
    } catch { /* server restarting: try again next tick */ }
    setTimeout(tick, 3000);
  };
  setTimeout(tick, 3000);
})();

// ---------- run status in the header, tab title, and desktop notifications ----------
(function status() {
  const runEl = document.getElementById("runstate");
  const bell = document.getElementById("notify-toggle");
  const canNotify = "Notification" in window;
  const baseTitle = document.title;
  if (bell && canNotify) {
    const sync = () => { bell.hidden = Notification.permission !== "default"; };
    bell.addEventListener("click", async () => { await Notification.requestPermission(); sync(); });
    sync();
  }
  const poll = async () => {
    try {
      const d = await (await fetch("/status.json")).json();
      if (runEl) {
        runEl.classList.toggle("is-live", d.running > 0);
        runEl.lastElementChild.textContent = d.pause ? `Paused until ${d.pause.until}`
          : d.running ? `${d.running} run${d.running > 1 ? "s" : ""} active` : "Idle";
      }
      document.title = (d.pause ? "⏸ " : d.running ? "⏳ " : d.needs_you ? "● " : "") + baseTitle;
      if (!!d.pause !== !!document.querySelector(".pausebar") && !document.querySelector('.panel.on[data-panel="edit"]')) location.reload();
      let seen = JSON.parse(sessionStorage.getItem("seenJobs") || "null");
      if (seen === null) seen = d.finished.map((j) => j.id);          // first load: don't replay old runs
      for (const j of d.finished) {
        if (seen.includes(j.id)) continue;
        seen.push(j.id);
        if (canNotify && Notification.permission === "granted" && (document.hidden || location.pathname !== j.url)) {
          const n = new Notification(j.title, { body: j.body, tag: j.id });
          n.onclick = () => { window.focus(); location.href = j.url; };
        }
      }
      sessionStorage.setItem("seenJobs", JSON.stringify(seen));
    } catch { /* server not reachable right now */ }
  };
  poll();
  setInterval(poll, 4000);
})();

// ---------- copy buttons: <button data-copy="#elementId"> ----------
document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-copy]");
  if (!btn) return;
  const el = document.querySelector(btn.dataset.copy);
  await navigator.clipboard.writeText(("value" in el ? el.value : el.innerText).trim());
  if (btn.classList.contains("done")) return;
  const old = btn.textContent;
  btn.textContent = "Copied ✓"; btn.classList.add("done");
  setTimeout(() => { btn.textContent = old; btn.classList.remove("done"); }, 1400);
});

// ---------- selects that submit their form on change (dashboard status) ----------
document.addEventListener("change", (e) => {
  if (e.target.matches("[data-autosubmit]")) e.target.form.submit();
});

// ---------- gap form: show "where/how" only for Yes; "new text" only for Reword ----------
document.querySelectorAll("[data-toggle]").forEach((sel) => {
  const target = document.getElementById(sel.dataset.toggle);
  const want = sel.dataset.when;
  const sync = () => {
    const checked = sel.type === "radio" ? document.querySelector(`input[name="${sel.name}"]:checked`) : sel;
    target.style.display = checked && checked.value === want ? "" : "none";
  };
  document.querySelectorAll(`[name="${sel.name}"]`).forEach((x) => x.addEventListener("change", sync));
  sync();
});

// ---------- skill gaps: collect the checked keywords into the hidden field ----------
const kws = document.getElementById("kws");
if (kws) document.addEventListener("change", (e) => {
  if (e.target.name !== "kw") return;
  kws.value = [...document.querySelectorAll("input[name=kw]:checked")].map((x) => x.value).join(", ");
});

// ---------- keywords in context: click a keyword (chip or mark) to focus it in both panes ----------
document.addEventListener("click", (e) => {
  const t = e.target.closest("#compare [data-k]");
  if (!t) return;
  const cmp = document.querySelector("#compare .cmp");
  const k = t.dataset.k;
  const wasOn = cmp.dataset.focus === k;
  document.querySelectorAll("#compare .on").forEach((x) => x.classList.remove("on"));
  cmp.classList.toggle("focus", !wasOn);
  if (wasOn) { delete cmp.dataset.focus; return; }
  cmp.dataset.focus = k;
  document.querySelectorAll(`#compare [data-k="${k}"]`).forEach((x) => x.classList.add("on"));
  cmp.querySelectorAll(".pane").forEach((p) => {
    const m = p.querySelector("mark.on");
    if (m) p.scrollTop = m.offsetTop - 60;
  });
});

// ---------- resume editor: two views of one resume ----------
// Fields: edit a line, it is saved and re-checked after a short pause.
// LaTeX:  edit the .tex itself and press Compile; pdfLaTeX builds it and the same checks run.
(function editor() {
  const ed = document.getElementById("editor");
  if (!ed) return;
  const locked = !!ed.dataset.locked;
  const statusEl = document.getElementById("edit-status");
  const fields = document.getElementById("fields-pane");
  const tex = document.getElementById("tex-src");
  const gutter = document.getElementById("tex-gutter");
  const errList = document.getElementById("tex-errors");
  const bank = JSON.parse(document.getElementById("bank-items").textContent);
  const tpl = (id) => document.getElementById(id).content.firstElementChild.cloneNode(true);
  const setStatus = (text, cls = "") => { statusEl.textContent = text; statusEl.className = "small " + (cls || "muted"); };
  const post = async (url, data) => {
    const fd = new FormData();
    fd.append("_token", ed.dataset.token);
    for (const [k, v] of Object.entries(data)) fd.append(k, v);
    return (await fetch(url, { method: "POST", body: fd })).json();
  };
  // Text boxes grow to fit their content (a hidden pane has no height yet, so re-measure when it shows).
  const autosize = (t) => { t.style.height = "auto"; t.style.height = t.scrollHeight + 2 + "px"; };
  const sizeAll = () => fields.querySelectorAll("textarea").forEach(autosize);

  // ----- LaTeX pane: line numbers, jump to a line
  let texDirty = false, badLines = new Set();
  const syncGutter = () => {
    const n = tex.value.split("\n").length;
    gutter.innerHTML = Array.from({ length: n }, (_, i) => (badLines.has(i + 1) ? `<b>${i + 1}</b>` : i + 1)).join("\n");
    gutter.scrollTop = tex.scrollTop;
  };
  const gotoLine = (n) => {
    const lines = tex.value.split("\n");
    if (n < 1 || n > lines.length) return;
    const pos = lines.slice(0, n - 1).reduce((a, l) => a + l.length + 1, 0);
    tex.focus();
    tex.setSelectionRange(pos, pos + lines[n - 1].length);
    tex.scrollTop = Math.max(0, (n - 8) * parseFloat(getComputedStyle(tex).lineHeight));
  };
  // Which source line holds the text a check complained about (e.g. experience[some-job].bullets[1]).
  const lineOf = (where) => {
    const L = tex.value.split("\n").map((x) => x.trim());
    const at = (marker) => L.indexOf(marker);
    const m = where.match(/^(?:experience|projects)\[(.+?)\](?:\.bullets\[(\d+)\])?/);
    if (m) {
      const i = at(`%% ra:item ${m[1]}`);
      if (i < 0) return 0;
      if (m[2] === undefined) return i + 2;
      for (let j = i + 1, k = -1; j < L.length && !L[j].startsWith("%% ra:"); j++)
        if (L[j].startsWith("\\item") && ++k === +m[2]) return j + 1;
      return i + 1;
    }
    if (where === "summary") return at("%% ra:summary") + 2 || 0;
    if (where.startsWith("skills[")) return at("%% ra:skills") + 2 || 0;
    return 0;
  };
  const showTexProblems = (list, cls) => {
    badLines = new Set(list.map((e) => e.line).filter(Boolean));
    errList.innerHTML = "";
    for (const e of list) {
      const li = document.createElement("li");
      if (cls) li.className = cls;
      if (e.line) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "secondary"; b.textContent = `line ${e.line}`; b.dataset.line = e.line;
        li.append(b);
      }
      li.append(document.createTextNode(e.message));
      errList.append(li);
    }
    syncGutter();
  };

  // ----- tabs
  const showTab = (name) => {
    ed.dataset.tab = name;
    ed.querySelectorAll("[role=tab]").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.tab === name)));
    ed.querySelectorAll("[data-pane]").forEach((p) => (p.hidden = p.dataset.pane !== name));
    if (name === "fields") sizeAll(); else syncGutter();
  };
  ed.querySelectorAll("[role=tab]").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-open-tab]");
    if (!a) return;
    ed.open = true;
    showTab(a.dataset.openTab);
  });
  ed.addEventListener("toggle", () => showTab(ed.dataset.tab));
  showTab(ed.dataset.tab || "fields");

  // ----- fields pane helpers
  const addBullet = (entry, text = "") => {
    const b = tpl("tpl-bullet");
    b.querySelector("textarea").value = text;
    entry.querySelector(".bullets").append(b);
    autosize(b.querySelector("textarea"));
    return b;
  };
  const collect = () => {
    const entries = (sec) => [...fields.querySelectorAll(`[data-sec="${sec}"] .entry`)].map((en) => ({
      id: en.dataset.id,
      title: en.querySelector('[data-f="title"]').value,
      bullets: [...en.querySelectorAll('[data-f="bullet"]')].map((t) => t.value),
    }));
    return {
      summary: fields.querySelector('[data-f="summary"]').value,
      experience: entries("experience"), projects: entries("projects"),
      skills: [...fields.querySelectorAll(".skill")].map((r) => ({
        label: r.querySelector('[data-f="label"]').value, items: r.querySelector('[data-f="items"]').value })),
    };
  };
  const showViolations = (list) => {
    fields.querySelectorAll(".bad").forEach((x) => x.classList.remove("bad"));
    fields.querySelectorAll(".viol").forEach((x) => (x.textContent = ""));
    const flag = (box, text) => {
      if (!box) return;
      box.classList.add("bad");
      const v = box.querySelector(".viol");
      if (v) v.textContent = (v.textContent ? v.textContent + " · " : "") + text;
    };
    for (const v of list) {
      let m = v.where.match(/^(experience|projects)\[(.+?)\](?:\.bullets\[(\d+)\])?/);
      if (m) {
        const en = fields.querySelector(`[data-sec="${m[1]}"] .entry[data-id="${m[2]}"]`);
        flag(en && (m[3] !== undefined ? en.querySelectorAll(".bullet")[+m[3]] : en.querySelector(".bullet")), v.detail);
      } else if (v.where === "summary") {
        flag(fields.querySelector("#ed-summary").closest(".bullet"), v.detail);
      } else if ((m = v.where.match(/^skills\[(.+)\]$/))) {
        const row = [...fields.querySelectorAll(".skill")].find((r) => r.querySelector('[data-f="label"]').value.trim() === m[1]);
        if (row) row.classList.add("bad");
      }
    }
  };

  // ----- one place that applies a finished check, whichever view it came from
  const apply = (d, from) => {
    for (const [id, key] of [["scorecard", "score"], ["fixes", "fixes"], ["compare", "compare"]]) {
      const el = document.getElementById(id);
      if (el) el.innerHTML = d.html[key];
    }
    const bar = document.getElementById("srcbar");
    if (bar) bar.outerHTML = d.html.srcbar;
    window.UI?.refresh();                                  // new numbers count up; ui.js
    if (from === "latex") { fields.innerHTML = d.html.fields; if (!fields.hidden) sizeAll(); }
    else if (!texDirty) tex.value = d.tex;                 // the template re-typeset the fields: show the new source
    showViolations(d.violations);
    showTexProblems(d.violations.map((v) => ({ line: lineOf(v.where), message: v.detail })));
    const reset = document.getElementById("tex-reset-btn");
    if (reset) reset.hidden = !d.manual;
    document.getElementById("tex-draft")?.remove();
    const pdf = document.getElementById("pdf");
    if (pdf) pdf.src = `${pdf.dataset.src}?t=${Date.now()}#toolbar=0&navpanes=0&view=FitH`;
    const failed = Object.entries(d.gates).filter(([, ok]) => !ok).length;
    const pages = d.pages === 1 ? "1 page" : `${d.pages} pages`;
    setStatus(`${from === "latex" ? "Compiled" : "Saved"} · ${pages} · ${d.score} / 100` +
              (failed ? ` · ${failed} check${failed > 1 ? "s" : ""} failing` : d.passed ? " · passes" : " · below target"),
              failed ? "err" : d.passed ? "ok" : "");
  };

  if (locked) {                                            // the tailor is writing: look, don't touch
    tex.readOnly = true;
    document.getElementById("tex-compile").disabled = true;
    fields.querySelectorAll("fieldset").forEach((f) => (f.disabled = true));
    errList.addEventListener("click", (e) => e.target.dataset.line && gotoLine(+e.target.dataset.line));
    tex.addEventListener("scroll", () => (gutter.scrollTop = tex.scrollTop));
    return;
  }

  // ----- fields: save and re-check shortly after the last keystroke
  let timer, seq = 0;
  const check = async () => {
    const mine = ++seq;
    setStatus("Checking…");
    let d;
    try { d = await post(ed.dataset.url, { payload: JSON.stringify(collect()) }); }
    catch { return setStatus("Could not reach the server.", "err"); }
    if (mine !== seq) return;                       // a newer edit is already being checked
    if (!d.ok) return setStatus(d.error, "err");
    apply(d, "fields");
  };
  const schedule = () => { clearTimeout(timer); setStatus("Edited…"); timer = setTimeout(check, 900); };

  fields.addEventListener("input", (e) => {
    if (e.target.matches("textarea")) autosize(e.target);
    if (e.target.matches("textarea, input")) schedule();
  });
  fields.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-act]");
    if (!btn || btn.tagName === "SELECT") return;
    const act = btn.dataset.act;
    if (act === "add-bullet") return addBullet(btn.closest(".entry")).querySelector("textarea").focus();
    if (act === "add-skill") return document.getElementById("ed-skills").append(tpl("tpl-skill"));
    if (act === "check-now") { clearTimeout(timer); return check(); }
    if (act === "remove-bullet") btn.closest(".bullet").remove();
    if (act === "remove-skill") btn.closest(".skill").remove();
    if (act === "remove-entry") btn.closest(".entry").remove();
    schedule();
  });
  fields.addEventListener("change", (e) => {
    const sel = e.target.closest("select[data-act]");
    if (!sel || !sel.value) return;
    if (sel.dataset.act === "bank-bullet") addBullet(sel.closest(".entry"), sel.value);
    if (sel.dataset.act === "add-project") {
      const id = sel.value, item = bank[id];
      if (!fields.querySelector(`[data-sec="projects"] .entry[data-id="${id}"]`)) {
        const en = tpl("tpl-entry");
        en.dataset.id = id;
        en.querySelector(".strong").textContent = item.title;
        const pick = en.querySelector('select[data-act="bank-bullet"]');
        item.bullets.forEach((b) => { pick.append(new Option(b, b)); addBullet(en, b); });
        fields.querySelector('[data-sec="projects"]').append(en);
      }
    }
    sel.value = "";
    schedule();
  });

  // ----- LaTeX: compile on demand (half-typed LaTeX never compiles, so no auto-save here)
  const compile = async () => {
    const btn = document.getElementById("tex-compile");
    btn.disabled = true;
    setStatus("Compiling with pdfLaTeX…");
    let d;
    try { d = await post(ed.dataset.latexUrl, { source: tex.value }); }
    catch { btn.disabled = false; return setStatus("Could not reach the server.", "err"); }
    btn.disabled = false;
    if (!d.ok) {
      showTexProblems(d.errors);
      setStatus(d.stage === "compile" ? "pdfLaTeX stopped on an error. The PDF is unchanged; your text is kept as a draft."
                : "It compiles, but a block can't be matched to your bank. Nothing was replaced.", "err");
      if (d.errors[0]?.line) gotoLine(d.errors[0].line);
      return;
    }
    texDirty = false;
    apply(d, "latex");
  };
  let lineCount = tex.value.split("\n").length;
  tex.addEventListener("input", () => {
    texDirty = true;
    setStatus("LaTeX edited · not compiled yet");
    const n = tex.value.split("\n").length;
    if (n !== lineCount) { lineCount = n; syncGutter(); }
  });
  tex.addEventListener("scroll", () => (gutter.scrollTop = tex.scrollTop));
  tex.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && (e.key === "Enter" || e.key.toLowerCase() === "s")) { e.preventDefault(); compile(); }
  });
  document.getElementById("tex-compile").addEventListener("click", compile);
  errList.addEventListener("click", (e) => e.target.dataset.line && gotoLine(+e.target.dataset.line));
  window.addEventListener("beforeunload", (e) => { if (texDirty) e.preventDefault(); });
})();
