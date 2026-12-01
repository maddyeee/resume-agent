// What makes the pages behave like an app: toasts, search, board filters, the pipeline (drag and drop),
// the tabs on an application page, and the small motion (count-up numbers, cursor glow, tilting pages).
// app.js holds the logic that talks to the server; nothing here is needed for a page to work.
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  // Run a change inside a view transition, so named elements (the pins, the preview) glide to their new place.
  const morph = (fn) => {
    if (!document.startViewTransition || reduce) return fn();
    document.documentElement.classList.add("vt-quiet");
    document.startViewTransition(fn).finished.finally(() => document.documentElement.classList.remove("vt-quiet"));
  };

  // ---------- segmented controls: slide the thumb under the selected button ----------
  const placeThumbs = () => $$(".seg").forEach((seg) => {
    const on = $("button.on", seg), th = $(".thumb", seg);
    if (!on || !th || !on.offsetWidth) return;
    th.style.width = on.offsetWidth + "px";
    th.style.transform = `translateX(${on.offsetLeft}px)`;
  });
  addEventListener("resize", placeThumbs);

  // ---------- numbers count up to their value ----------
  const countUp = (el) => {
    const raw = el.dataset.count, end = parseFloat(raw);
    if (!isFinite(end) || reduce || el.dataset.counted === raw) return;
    el.dataset.counted = raw;
    const dec = (raw.split(".")[1] || "").length, t0 = performance.now(), dur = 900;
    const step = (t) => {
      const k = Math.min(1, (t - t0) / dur);
      el.textContent = k < 1 ? (end * (1 - Math.pow(1 - k, 3))).toFixed(dec) : raw;
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
    setTimeout(() => (el.textContent = raw), dur + 500);        // a hidden tab gets no animation frames
  };
  const refresh = (root = document) => { $$("[data-count]", root).forEach(countUp); placeThumbs(); };
  window.UI = { refresh };

  // ---------- toasts ----------
  const dismiss = (t) => {
    if (!t || t.classList.contains("out")) return;
    t.classList.add("out");
    setTimeout(() => t.remove(), 320);
  };
  $$(".toast").forEach((t, i) => setTimeout(() => dismiss(t), 7000 + i * 700));
  $("#toasts")?.addEventListener("click", (e) => e.target.closest("[data-dismiss]") && dismiss(e.target.closest(".toast")));

  // ---------- a confirm sheet (never the browser's own dialog) ----------
  const confirmSheet = (title, body, yes = "Confirm") => new Promise((res) => {
    const d = $("#confirm");
    $("[data-title]", d).textContent = title;
    $("[data-body]", d).textContent = body;
    $("[data-yes]", d).textContent = yes;
    const done = (v) => { d.close(); res(v); };
    $("[data-yes]", d).onclick = () => done(true);
    $("[data-no]", d).onclick = () => done(false);
    d.oncancel = () => res(false);
    d.showModal();
  });

  // ---------- submit buttons show that something is happening ----------
  document.addEventListener("submit", (e) => (e.submitter || $("button:not([type=button])", e.target))?.classList.add("busy"));
  addEventListener("pageshow", () => $$("button.busy").forEach((b) => b.classList.remove("busy")));

  // ---------- search: applications and pages from anywhere; on the board it filters as you type ----------
  const q = $("#q"), box = $("#q-results"), nav = JSON.parse($("#nav-data").textContent);
  let cur = -1, links = [];
  const mark = () => links.forEach((a, i) => a.classList.toggle("cur", i === cur));
  const openBox = (yes) => { box.hidden = !yes; q.setAttribute("aria-expanded", String(yes)); };
  const render = () => {
    const t = q.value.trim().toLowerCase();
    const apps = nav.apps.filter((a) => !t || `${a.role} ${a.company} ${a.status}`.toLowerCase().includes(t)).slice(0, 7);
    const pages = nav.pages.filter((p) => !t || p.title.toLowerCase().includes(t));
    let html = "";
    if (apps.length) html += `<div class="group">Applications</div>` + apps.map((a) =>
      `<a href="${esc(a.url)}" role="option"><span class="avatar tone" style="--h:${a.hue}">${esc((a.company || "?")[0].toUpperCase())}</span>` +
      `<span class="grow">${esc(a.role)}<span class="muted small"> · ${esc(a.company)}</span></span>` +
      `<span class="pill">${esc(a.score ?? a.status)}</span></a>`).join("");
    if (pages.length) html += `<div class="group">Go to</div>` + pages.map((p) => `<a href="${esc(p.url)}" role="option"><span class="grow">${esc(p.title)}</span></a>`).join("");
    box.innerHTML = html || `<div class="none">Nothing matches “${esc(q.value)}”.</div>`;
    links = $$("a", box);
    cur = t && links.length ? 0 : -1;
    mark();
    openBox(true);
  };
  q.addEventListener("focus", render);
  q.addEventListener("input", render);
  q.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (links.length) { cur = (cur + (e.key === "ArrowDown" ? 1 : -1) + links.length) % links.length; mark(); links[cur].scrollIntoView({ block: "nearest" }); }
    } else if (e.key === "Enter" && cur >= 0) { e.preventDefault(); location.href = links[cur].href; }
    else if (e.key === "Escape") { q.value = ""; q.dispatchEvent(new Event("input")); openBox(false); q.blur(); }
  });
  document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#search")) openBox(false); });
  document.addEventListener("keydown", (e) => {
    const typing = e.target.closest("input, textarea, select, [contenteditable]");
    if ((e.key === "/" && !typing) || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k")) { e.preventDefault(); q.focus(); q.select(); }
    else if (e.key.toLowerCase() === "n" && !typing && !e.metaKey && !e.ctrlKey && !e.altKey) location.href = nav.pages[1].url;
  });

  // ---------- dashboard: filter the board; tiles and chips are the same filter ----------
  const board = $("#board"), none = $("#noresults");
  if (board) {
    const pins = $$(".pin[data-tags]", board);
    let f = sessionStorage.getItem("boardFilter") || "all";
    const apply = (animate = true) => {
      const t = q.value.trim().toLowerCase();
      let shown = 0;
      const run = () => {
        shown = 0;
        pins.forEach((p) => {
          const ok = (f === "all" || p.dataset.tags.split(" ").includes(f)) && (!t || p.dataset.text.includes(t));
          p.hidden = !ok;
          shown += ok;
        });
        none.hidden = shown > 0 || board.hidden;
        $$("[data-filter]").forEach((b) => b.classList.toggle("on", b.dataset.filter === f && !(f === "all" && b.classList.contains("tile"))));
      };
      animate ? morph(run) : run();
      return shown;
    };
    document.addEventListener("click", (e) => {
      const b = e.target.closest("[data-filter]");
      if (!b) return;
      e.preventDefault();
      f = b.dataset.filter === f ? "all" : b.dataset.filter;
      sessionStorage.setItem("boardFilter", f);
      if (board.hidden) setView("board", false);
      apply();
      if (b.classList.contains("tile")) $(".toolbar").scrollIntoView({ block: "start" });
    });
    q.addEventListener("input", () => apply());
    if (!apply(false) && pins.length) { f = "all"; apply(false); }      // a remembered filter that matches nothing now

    // Board or pipeline
    const seg = $("#viewseg"), lanes = $("#lanes");
    var setView = (v, animate = true) => {
      const run = () => {
        board.hidden = v !== "board";
        lanes.hidden = v === "board";
        $("#filters").hidden = v !== "board";
        if (v !== "board") none.hidden = true;
        $$("button", seg).forEach((b) => b.classList.toggle("on", b.dataset.view === v));
        placeThumbs();
      };
      animate ? morph(run) : run();
      localStorage.setItem("dashView", v);
      if (v === "board") apply(false);
    };
    seg.addEventListener("click", (e) => { const b = e.target.closest("[data-view]"); if (b) setView(b.dataset.view); });
    setView(location.hash === "#pipeline" || (!location.hash && localStorage.getItem("dashView") === "lanes") ? "lanes" : "board", false);

    // Pipeline: drag a card to another column to change its status.
    let dragged = null;
    const sent = lanes.dataset.submitted.split(" ");
    lanes.addEventListener("dragstart", (e) => {
      const m = e.target.closest(".mini");
      if (!m) return;
      dragged = m;
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", m.dataset.id);
      requestAnimationFrame(() => m.classList.add("drag"));
    });
    lanes.addEventListener("dragend", () => {
      dragged?.classList.remove("drag");
      $$(".lane.over", lanes).forEach((l) => l.classList.remove("over"));
      dragged = null;
    });
    lanes.addEventListener("dragover", (e) => {
      const l = e.target.closest(".lane");
      if (!l || !dragged) return;
      e.preventDefault();
      $$(".lane.over", lanes).forEach((x) => x !== l && x.classList.remove("over"));
      l.classList.add("over");
    });
    lanes.addEventListener("drop", async (e) => {
      const l = e.target.closest(".lane"), m = dragged;
      if (!l || !m) return;
      e.preventDefault();
      const to = l.dataset.status;
      if (to === m.dataset.status) return;
      if (sent.includes(to) && !sent.includes(m.dataset.status)) {
        const ok = await confirmSheet(`Mark as ${to}?`, `“${m.dataset.role}” will be recorded as sent, and a copy of the resume as it is now is kept as what you sent.`, `Mark ${to}`);
        if (!ok) return;
      }
      morph(() => { $(".hint", l)?.remove(); l.append(m); });
      const form = $("#laneform");                      // the form has a field named "action", so set the attribute
      form.setAttribute("action", m.dataset.action);
      form.elements.status.value = to;
      form.submit();
    });
  }

  // ---------- application page: tabs, and the preview that can be put away ----------
  const bar = $("#tabbar");
  if (bar) {
    const key = "tab:" + bar.dataset.key, panels = $$(".panel[data-panel]"), btns = $$("[data-go]", bar);
    const names = panels.map((p) => p.dataset.panel);
    const go = (name, remember = true) => {
      if (!names.includes(name)) return;
      panels.forEach((p) => p.classList.toggle("on", p.dataset.panel === name));
      btns.forEach((b) => b.classList.toggle("on", b.dataset.go === name));
      placeThumbs();
      $("button.on", bar)?.scrollIntoView({ block: "nearest", inline: "nearest" });
      if (name === "edit") $("#editor")?.dispatchEvent(new Event("toggle"));     // text boxes re-measure once visible
      if (remember) { sessionStorage.setItem(key, name); refresh($(`.panel[data-panel="${name}"]`)); }
    };
    bar.addEventListener("click", (e) => { const b = e.target.closest("[data-go]"); if (b) go(b.dataset.go); });
    document.addEventListener("click", (e) => { if (e.target.closest("[data-open-tab]")) go("edit"); }, true);
    const want = location.hash.slice(1), kept = sessionStorage.getItem(key);
    go(names.includes(want) ? want : names.includes(kept) ? kept : bar.dataset.first, false);
    addEventListener("keydown", (e) => {                 // 1-9 jump between tabs
      if (e.target.closest("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey) return;
      const b = btns[+e.key - 1];
      if (b) go(b.dataset.go);
    });

    const pt = $("#preview-toggle"), ws = $("#ws");
    if (pt) {
      const setP = (hide) => {
        ws.classList.toggle("no-preview", hide);
        pt.textContent = hide ? "Show preview" : "Hide preview";
        localStorage.setItem("hidePreview", hide ? "1" : "");
        placeThumbs();
      };
      pt.addEventListener("click", () => morph(() => setP(!ws.classList.contains("no-preview"))));
      setP(localStorage.getItem("hidePreview") === "1");
    }
  }

  // ---------- cursor: a soft glow on cards, and resume pages on the board lean toward it ----------
  if (matchMedia("(hover: hover)").matches && !reduce) {
    document.addEventListener("pointermove", (e) => {
      const c = e.target.closest?.(".card, .tile, .ask");
      if (c) {
        const r = c.getBoundingClientRect();
        c.style.setProperty("--mx", e.clientX - r.left + "px");
        c.style.setProperty("--my", e.clientY - r.top + "px");
      }
      const m = e.target.closest?.(".pin-media"), img = m && $("img", m);
      if (img) {
        const r = m.getBoundingClientRect();
        img.style.setProperty("--ry", ((e.clientX - r.left) / r.width - .5) * 9 + "deg");
        img.style.setProperty("--rx", (.5 - (e.clientY - r.top) / r.height) * 7 + "deg");
      }
    }, { passive: true });
    document.addEventListener("pointerout", (e) => {
      const m = e.target.closest?.(".pin-media");
      if (m && !m.contains(e.relatedTarget)) { const img = $("img", m); img?.style.removeProperty("--rx"); img?.style.removeProperty("--ry"); }
    });
  }

  refresh();
  document.fonts?.ready.then(placeThumbs);
})();
