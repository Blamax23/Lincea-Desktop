/* Lincea Desktop — interface. Parle au Python via window.pywebview.api
   (voir lincea_desktop/api.py). Avec ?mock dans l'adresse, une fausse API
   (mock.js) permet de travailler le rendu dans un simple navigateur. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const LOG_MAX = 400;           // lignes affichées (le journal complet est dans le fichier log)
  const POLL_MS = 250;

  let api = null;
  let boot = null;
  let S = null;                  // réglages courants (même forme que sort_job.DEFAULT_SETTINGS)
  let running = false;
  let runKind = "tri";
  let lastSummary = null;
  let totals = { ok: 0, doubt: 0, none: 0, err: 0 };

  const MODES = {
    video: { title: "Trier les vidéos", input: "Vidéos à trier", start: "Lancer le tri",
             hint: "Chaque vidéo est rangée dans le dossier de son numéro.", unit: "vidéos" },
    photo: { title: "Trier les photos", input: "Photos à trier", start: "Lancer le tri des photos",
             hint: "Chaque photo est rangée dans le dossier de son numéro.", unit: "photos" },
  };

  // ── Démarrage ──────────────────────────────────────────────────────────
  function whenApiReady(cb) {
    if (new URLSearchParams(location.search).has("mock")) {
      const s = document.createElement("script");
      s.src = "mock.js";
      s.onload = () => cb(window.LinceaMock);
      document.head.appendChild(s);
      return;
    }
    if (window.pywebview && window.pywebview.api) return cb(window.pywebview.api);
    window.addEventListener("pywebviewready", () => cb(window.pywebview.api), { once: true });
  }

  whenApiReady(async (a) => {
    api = a;
    boot = await api.bootstrap();
    S = boot.settings;
    buildStatic();
    applySettings();
    bindForm();
    bindShell();
    renderAccount();
    if (boot.license_required && !(boot.license && boot.license.valid)) showAuth();
    else showApp();
    detectMachine(boot.first_run);
    refreshEstimate();
  });

  function showAuth() {
    document.body.dataset.view = "auth";
    $("#app").hidden = true;
    $("#auth").hidden = false;
    $("#login-demo").hidden = !boot.demo_login;
    setTimeout(() => $("#login-email").focus(), 50);
  }

  function showApp() {
    document.body.dataset.view = "app";
    $("#auth").hidden = true;
    $("#app").hidden = false;
    renderAccount();
    go("tri");
    renderReports(boot.reports);
    setTimeout(showPending, 900);
  }

  // ── Connexion / compte ─────────────────────────────────────────────────
  $("#login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = $("#login-btn");
    const err = $("#login-err");
    err.textContent = "";
    btn.disabled = true;
    btn.textContent = "Connexion…";
    const res = await api.login($("#login-email").value.trim(), $("#login-pwd").value);
    btn.disabled = false;
    btn.textContent = "Se connecter";
    if (res.error) { err.textContent = res.error; return; }
    $("#login-pwd").value = "";
    boot.license = res.license;
    showApp();
  });

  $$("[data-site]").forEach((a) => a.addEventListener("click", (ev) => {
    ev.preventDefault();
    api.open_url(a.dataset.site);
  }));

  function renderAccount() {
    const box = $("#account");
    const lic = boot.license;
    if (!boot.license_required) {
      box.classList.add("free");
      $("#acc-email").textContent = "Édition libre";
      $("#acc-plan").textContent = "Toutes les fonctions";
    } else if (lic && lic.valid) {
      box.classList.remove("free");
      $("#acc-avatar").textContent = (lic.email[0] || "?").toUpperCase();
      $("#acc-email").textContent = lic.email || "—";
      const plan = lic.plan ? lic.plan[0].toUpperCase() + lic.plan.slice(1) : "Licence";
      $("#acc-plan").textContent = `${plan} · ${lic.days_left} j restants`;
    }
    const canMontage = !boot.license_required || !!(lic && lic.valid && (lic.features || []).includes("montage"));
    $("#nav-montage").classList.toggle("locked", !canMontage);
  }

  $("#logout").addEventListener("click", async () => {
    if (running) return;
    const res = await api.logout();
    boot.license = res.license;
    showAuth();
  });

  // ── Navigation ─────────────────────────────────────────────────────────
  function go(page) {
    $$(".side-nav .srow").forEach((b) => {
      if (b.dataset.page === page) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    $$(".main > .page").forEach((p) => { p.hidden = p.id !== `page-${page}`; });
    if (page !== "verifier") pauseMedia();
    if (page === "verifier") verifierEnter();
    if (page === "montage") montageEnter();
    if (page === "signaler") reportEnter();
    if (page !== "verifier") autoTour(page);   // Vérifier : lancée une fois le dossier ouvert (ou non)
  }

  function bindShell() {
    $$(".side-nav .srow").forEach((b) => b.addEventListener("click", () => go(b.dataset.page)));
    // ⌘1 / ⌘2 / ⌘3 (Ctrl sous Windows) : les chiffres seuls servent à taper un numéro dans Vérifier.
    const mod = boot.platform === "darwin" ? "⌘" : "Ctrl ";
    $$(".side-nav kbd").forEach((k) => { k.textContent = mod + k.textContent; });
    document.addEventListener("keydown", (ev) => {
      if (document.body.dataset.view !== "app" || ev.altKey) return;
      if (!(boot.platform === "darwin" ? ev.metaKey : ev.ctrlKey)) return;
      const page = { 1: "tri", 2: "verifier", 3: "montage" }[ev.key];
      if (page && !$("#recap").open && !$("#ask").open && !$("#crash").open && !$("#bench").open) { ev.preventDefault(); go(page); }
    });
    bindVerifier();
    bindBench();
    bindCut();
    bindMontage();
    bindTour();
    bindReports();
    $$("[data-goto]").forEach((b) => b.addEventListener("click", () => go(b.dataset.goto)));
    $("#h-logs").addEventListener("click", () => api.open_logs());
    if (boot.platform !== "darwin") $$("kbd.mod").forEach((k) => { k.textContent = "Ctrl"; });
  }

  // ── Réglages ───────────────────────────────────────────────────────────
  function option(value, label) {
    const o = document.createElement("option");
    o.value = value;
    o.textContent = label;
    return o;
  }

  function buildStatic() {
    const model = $("#model");
    model.replaceChildren(...(boot.models.length
      ? boot.models.map((m) => option(m.file, m.label))
      : [option("", "Aucun modèle trouvé")]));
    if (!boot.models.some((m) => m.file === S.model_file)) S.model_file = boot.models[0]?.file || "";

    $("#review-model").replaceChildren(...boot.ai_models.map((n) => option(n, n)));
    if (!boot.ai_models.includes(S.review_model)) S.review_model = boot.ai_default;
    const note = $("#review-note");
    note.textContent = boot.has_ai_key ? "incluse dans l'abonnement" : "indisponible : aucune clé IA";
    $("#review-now").disabled = !boot.has_ai_key;

    const presets = $("#presets");
    presets.replaceChildren(...boot.presets.map((name) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = name;
      b.dataset.preset = name;
      b.setAttribute("aria-pressed", "false");
      b.addEventListener("click", () => applyPreset(name));
      return b;
    }));
  }

  function applySettings() {
    const form = $("#settings");
    for (const el of form.elements) {
      if (!el.name || !(el.name in S)) continue;
      if (el.type === "checkbox") el.checked = !!S[el.name];
      else el.value = S[el.name] ?? "";
    }
    $$("[data-adv]").forEach((el) => { el.value = S.adv[el.dataset.adv] ?? ""; });
    setMode(S.mode, false);
    renderStartlist();
    updateReady();
    countSoon();
  }

  let saveTimer = null;
  function saveSoon() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => api.save_settings(S), 400);
  }

  function bindForm() {
    const form = $("#settings");
    form.addEventListener("input", (ev) => {
      const el = ev.target;
      if (el.dataset.adv) {
        S.adv[el.dataset.adv] = el.value;
        if (el.dataset.adv === "yolo_imgsz" || el.dataset.adv === "top_k_candidates") markPreset(null);
        if (el.dataset.adv === "yolo_imgsz") refreshEstimate();
      } else if (el.name && el.name in S) {
        S[el.name] = el.type === "checkbox" ? el.checked : el.value;
      }
      el.classList.remove("bad");
      if (el.name === "input_dir") countSoon();
      updateReady();
      saveSoon();
    });
    form.addEventListener("submit", (ev) => { ev.preventDefault(); startSort(); });

    $$(".phead .seg [data-mode]").forEach((b) => b.addEventListener("click", () => {
      if (running) return;
      setMode(b.dataset.mode, true);
    }));

    $$("[data-browse]").forEach((b) => b.addEventListener("click", async () => {
      const input = $("#" + b.dataset.browse);
      const path = await api.pick_folder(input.value);
      if (!path) return;
      input.value = path;
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }));

    $("#sl-pick").addEventListener("click", async () => {
      const res = await api.pick_startlist();
      if (!res) return;
      if (res.error) { showStartError(res.error); return; }
      S.startlist_path = res.path;
      S.startlist_name = `${res.name} · ${res.count} numéros`;
      renderStartlist();
      saveSoon();
    });
    $("#sl-clear").addEventListener("click", () => {
      S.startlist_path = "";
      S.startlist_name = "";
      renderStartlist();
      saveSoon();
    });

    $("#auto-detect").addEventListener("click", () => detectMachine(true));
    $("#stop").addEventListener("click", () => {
      api.stop();
      $("#stop").disabled = true;
      setStatus("Arrêt demandé…");
    });
    $("#goto-verify").addEventListener("click", () => openVerifier(S.output_dir));
    $("#open-out").addEventListener("click", () => openPath(S.output_dir));
    $("#review-now").addEventListener("click", startReview);
  }

  function setMode(mode, save) {
    S.mode = mode === "photo" ? "photo" : "video";
    const m = MODES[S.mode];
    document.body.dataset.mode = S.mode;
    $$(".phead .seg [data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === S.mode)));
    $("#tri-h").textContent = m.title;
    $("#mode-hint").textContent = m.hint;
    $("#in-label").textContent = m.input;
    $("#start-t").textContent = m.start;
    $("#in-dir").placeholder = `Choisis le dossier des ${m.unit} à trier`;
    if (save) { saveSoon(); refreshEstimate(); countSoon(); updateReady(); }
  }

  function renderStartlist() {
    const name = $("#sl-name");
    const on = !!S.startlist_path;
    name.textContent = on ? (S.startlist_name || "Liste importée") : "Aucune liste";
    name.classList.toggle("on", on);
    $("#sl-clear").hidden = !on;
    updateReady();
  }

  function markPreset(name) {
    $$("#presets button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.preset === name)));
    updateReady();
  }

  // Ce qu'il reste à remplir, l'état de chaque section, le résumé des options.
  function updateReady() {
    const has = (k) => !!String(S[k] || "").trim();
    for (const [k, sel] of [["input_dir", "#in-dir"], ["output_dir", "#out-dir"]]) {
      $(sel).classList.toggle("need", !has(k));
      $(sel).classList.toggle("filled", has(k));
    }
    const items = [
      [has("input_dir"), MODES[S.mode].input],
      [has("output_dir"), "Dossier de sortie"],
      [has("model_file"), "Modèle"],
    ];
    const ok = items.every(([v]) => v);
    $("#step-1").classList.toggle("done", ok);
    const chip1 = $("#chip-1");
    chip1.className = `chip ${ok ? "ok" : "need"}`;
    chip1.textContent = ok ? "Prêt" : `${items.filter(([v]) => !v).length} à remplir`;

    const sl = !!S.startlist_path;
    $("#step-2").classList.toggle("done", sl);
    const chip2 = $("#chip-2");
    chip2.className = `chip ${sl ? "ok" : ""}`;
    chip2.textContent = sl ? "Importée" : "Facultatif";

    const multi = $("#sum-multi");
    multi.className = `chip ${S.multi_passage ? "acc" : ""}`;
    multi.textContent = S.multi_passage ? `Activé · écart ${S.passage_gap} s` : "Désactivé";
    const preset = $$("#presets button").find((b) => b.getAttribute("aria-pressed") === "true");
    const adv = $("#sum-adv");
    adv.className = "chip";
    adv.textContent = `${preset ? preset.dataset.preset : "Personnalisé"} · ${S.adv.yolo_imgsz} px`;

    const ready = $("#ready");
    const li = items.map(([v, label]) => {
      const el = document.createElement("li");
      el.className = v ? "ok" : "need";
      el.textContent = v ? label : `${label} à choisir`;
      return el;
    });
    if (S.move) {
      const el = document.createElement("li");
      el.className = "need";
      el.textContent = "Les originaux seront déplacés";
      li.push(el);
    }
    ready.replaceChildren(...li);
  }

  let countTimer = null;
  function countSoon() {
    clearTimeout(countTimer);
    const out = $("#in-count");
    if (!String(S.input_dir || "").trim()) { out.textContent = ""; return; }
    countTimer = setTimeout(async () => {
      const n = await api.count_media(S.input_dir, S.mode);
      const unit = MODES[S.mode].unit;
      out.classList.toggle("none", !n);
      out.textContent = n === null ? "Dossier introuvable"
        : n === 0 ? `Aucune ${unit.slice(0, -1)} dans ce dossier`
        : `${n.toLocaleString("fr-FR")} ${n > 1 ? unit : unit.slice(0, -1)} à trier`;
    }, 350);
  }

  async function applyPreset(name) {
    const values = await api.preset(name);
    fillAdvanced(values);
    markPreset(name);
  }

  function fillAdvanced(values) {
    for (const [k, v] of Object.entries(values || {})) {
      S.adv[k] = String(v);
      const el = $(`[data-adv="${k}"]`);
      if (el) el.value = String(v);
    }
    saveSoon();
    refreshEstimate();
  }

  async function detectMachine(apply) {
    const info = await api.machine();
    const ram = info.ram_gb ? `, ${info.ram_gb} Go de RAM` : "";
    $("#detect-info").textContent = `${info.why}${ram} : préréglage « ${info.preset} » recommandé.`;
    if (apply) {
      fillAdvanced(info.preset_values);
      markPreset(info.preset);
    } else {
      const v = info.preset_values || {};
      if (Object.keys(v).every((k) => String(S.adv[k]) === String(v[k]))) markPreset(info.preset);
    }
  }

  function refreshEstimate() {}  // estimation retirée de l'interface

  function openPath(path) {
    if (!path) { showStartError("Choisis d'abord un dossier de sortie."); return; }
    api.open_folder(path).then((r) => { if (r && r.error) showStartError(r.error); });
  }

  function showStartError(msg) {
    $("#start-err").textContent = msg;
  }

  // ── Exécution ──────────────────────────────────────────────────────────
  async function startSort() {
    if (running) return;
    showStartError("");
    const missing = [["input_dir", "#in-dir"], ["output_dir", "#out-dir"]].filter(([k]) => !String(S[k] || "").trim());
    missing.forEach(([, sel]) => $(sel).classList.add("bad"));
    if (missing.length) { showStartError("Choisis le dossier à trier et le dossier de sortie."); return; }
    clearTimeout(saveTimer);
    const res = await api.start_sort(S);
    if (res.error) { showStartError(res.error); return; }
    beginRun("tri");
  }

  async function startReview() {
    if (running) return;
    showStartError("");
    const res = await api.start_review(S);
    if (res.error) { showStartError(res.error); return; }
    beginRun("review");
  }

  function beginRun(kind) {
    running = true;
    runKind = kind;
    lastSummary = null;
    totals = { ok: 0, doubt: 0, none: 0, err: 0 };
    renderTotals();
    $("#log").replaceChildren();
    $("#log-empty").hidden = true;
    setProgress(0);
    $("#count").textContent = "";
    $("#timer").textContent = "00:00";
    $("#run-title").textContent = kind === "review" ? "Review IA" : "Exécution";
    setStatus(kind === "review" ? "Préparation de la review IA…" : "Chargement des modèles…");
    $("#run").dataset.state = "running";
    document.body.classList.add("busy");
    setFormLocked(true);
    $("#side-run").hidden = false;
    $("#side-run-t").textContent = kind === "review" ? "Review IA en cours" : "Tri en cours";
    poll();
  }

  function endRun() {
    running = false;
    $("#run").dataset.state = "idle";
    document.body.classList.remove("busy");
    setFormLocked(false);
    $("#side-run").hidden = true;
    if (runKind === "tri" && lastSummary) showRecap(lastSummary);
    else checkReports();
  }

  function setFormLocked(locked) {
    for (const el of $("#settings").elements) {
      if (el.id === "stop" || el.id === "open-out") continue;
      el.disabled = locked;
    }
    $("#stop").disabled = !locked;
    $$(".phead .seg button").forEach((b) => { b.disabled = locked; });
    $("#review-now").disabled = locked || !boot.has_ai_key;
    $("#logout").disabled = locked;
  }

  async function poll() {
    let res;
    try {
      res = await api.poll();
    } catch (e) {
      log(`Erreur de communication : ${e}`, "bad");
      res = { running: true, events: [] };
    }
    $("#timer").textContent = clock(res.elapsed || 0);
    if (res.events.length) handleEvents(res.events);   // "all_done" termine le run
    if (running && !res.running && !res.events.length) endRun();  // filet de sécurité
    if (running) setTimeout(poll, POLL_MS);
  }

  function handleEvents(events) {
    const frag = document.createDocumentFragment();
    const add = (text, cls) => {
      const li = document.createElement("li");
      li.textContent = text;
      if (cls) li.className = cls;
      frag.appendChild(li);
    };
    let done = false;
    for (const e of events) {
      switch (e.type) {
        case "info": case "review_info":
          add(e.message || "", /^─/.test(e.message || "") ? "sep" : ""); break;
        case "scan_done": {
          const n = e.total_videos || 0;
          setStatus(`${n} ${MODES[S.mode].unit} trouvées`);
          break;
        }
        case "video_start": {
          const i = +e.index || 0, tot = Math.max(+e.total || 1, 1);
          setStatus(e.video_name || "");
          $("#count").textContent = `${i} / ${tot}`;
          setProgress((i - 1) / tot);
          break;
        }
        case "passage_done": {
          const flag = e.reliable === false ? "  [à vérifier]" : "";
          const ab = (e.absorbed || []).length ? `  (lecture écartée, même voiture : ${e.absorbed.join(", ")})` : "";
          add(`passage ${e.timecode || ""} → ${e.number || ""}${flag}${ab}`, "pass");
          break;
        }
        case "video_done": {
          const i = +e.index || 0, tot = Math.max(+e.total || 1, 1);
          setProgress(i / tot);
          const skipped = e.skipped ? "  (déjà fait)" : "";
          if (e.status === "success") {
            if (e.doubt) { totals.doubt++; add(`${e.video_name} → ${e.number}  · à vérifier${skipped}`, "doubt"); }
            else { totals.ok++; add(`${e.video_name} → ${e.number}${skipped}`, "ok"); }
          } else if (e.status === "illegible") {
            totals.none++; add(`${e.video_name} : voiture vue, numéro illisible → à vérifier${skipped}`, "doubt");
          } else {
            totals.none++; add(`${e.video_name} : aucun numéro${skipped}`, "");
          }
          renderTotals();
          break;
        }
        case "video_error":
          totals.err++; renderTotals();
          add(`${e.video_name} : erreur — ${e.error || ""}`, "bad"); break;
        case "stopped":
          add(e.message === "Arret demande par l'utilisateur" ? "Arrêt demandé : le fichier en cours sera refait à la reprise." : e.message || "Arrêté", "doubt");
          break;
        case "finished": {
          const s = e.summary || {};
          lastSummary = s;
          totals = { ok: (s.success || 0) - (s.doubt || 0), doubt: s.doubt || 0, none: s.no_ocr || 0, err: s.errors || 0 };
          renderTotals();
          setProgress(1);
          setStatus(s.stopped ? "Tri arrêté." : `Tri terminé en ${human(s.elapsed_seconds || 0)}.`);
          break;
        }
        case "review_start":
          setStatus(`Review IA : ${e.total || 0} cas à relire`);
          add(`Review IA : ${e.total || 0} cas à relire`, "sep");
          setProgress(0); break;
        case "review_progress": {
          const d = +e.done || 0, tot = Math.max(+e.total || 1, 1);
          setProgress(d / tot);
          $("#count").textContent = `${d} / ${tot}`;
          add(`${e.crop || ""} : ${e.current} → ${e.read} (${e.decision})`);
          break;
        }
        case "review_item_error": add(`${e.crop || ""} : erreur — ${e.error || ""}`, "bad"); break;
        case "review_no_internet": case "review_quota": add(`Attention : ${e.message || ""}`, "doubt"); break;
        case "review_error": add(`Review IA : ${e.message || ""}`, "bad"); break;
        case "review_done": {
          const err = e.errors ? ` · ${e.errors} erreurs` : "";
          add(`Review IA terminée : ${e.calls || 0} appels · ${e.ok || 0} confirmés (dont ${e.promoted || 0} sortis de « à vérifier ») · ${e.moved || 0} corrigés · ${e.flagged || 0} à vérifier · ${e.unreadable || 0} illisibles${err}`, "sep");
          setStatus("Review IA terminée.");
          break;
        }
        case "fatal": add(`Erreur : ${e.error || ""}`, "bad"); setStatus("Traitement interrompu par une erreur."); break;
        case "all_done": done = true; break;
        default: break;
      }
    }
    appendLog(frag);
    if (done && running) endRun();
  }

  function log(text, cls) {
    const frag = document.createDocumentFragment();
    const li = document.createElement("li");
    li.textContent = text;
    if (cls) li.className = cls;
    frag.appendChild(li);
    appendLog(frag);
  }

  function appendLog(frag) {
    if (!frag.childNodes.length) return;
    const box = $("#log");
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.appendChild(frag);
    while (box.childElementCount > LOG_MAX) box.firstElementChild.remove();
    if (atBottom) box.scrollTop = box.scrollHeight;
    $("#log-empty").hidden = true;
  }

  function renderTotals() {
    $("#s-ok").textContent = totals.ok;
    $("#s-doubt").textContent = totals.doubt;
    $("#s-none").textContent = totals.none;
    $("#s-err").textContent = totals.err;
    $("#s-doubt").classList.toggle("on", totals.doubt > 0);
    $("#s-err").classList.toggle("on", totals.err > 0);
  }

  function setStatus(t) { $("#status").textContent = t; }
  function setProgress(x) { $("#bar").style.width = `${Math.max(0, Math.min(1, x)) * 100}%`; }

  // ── Récapitulatif ──────────────────────────────────────────────────────
  function showRecap(s) {
    const total = s.total || 0;
    const doubt = s.doubt || 0;
    const reliable = (s.success || 0) - doubt;
    const pct = total ? Math.round((reliable / total) * 100) : 0;
    const unit = MODES[S.mode].unit;
    $("#recap-h").textContent = s.stopped ? "Tri arrêté" : "Tri terminé";
    $("#recap-time").textContent = human(s.elapsed_seconds || 0);
    $("#recap-lead").textContent = `${reliable} ${unit} sur ${total} classées de façon fiable (${pct} %).`;
    const stats = [
      [reliable, "classées fiables"], [doubt, "à confirmer"],
      [s.no_ocr || 0, "sans numéro lisible"], [s.errors || 0, "erreurs"],
    ];
    $("#recap-stats").replaceChildren(...stats.map(([n, l]) => {
      const d = document.createElement("div");
      d.className = "stat";
      const b = document.createElement("b"); b.textContent = n;
      const sp = document.createElement("span"); sp.textContent = l;
      d.append(b, sp);
      return d;
    }));
    const note = $("#recap-note");
    const toCheck = doubt + (s.no_ocr || 0);
    if (s.stopped) {
      note.hidden = false;
      note.textContent = "Le tri a été arrêté avant la fin. Relance-le avec « Reprendre si interrompu » pour finir sans tout refaire.";
    } else if (toCheck) {
      note.hidden = false;
      note.textContent = `${toCheck} fichier(s) attendent une vérification dans « À vérifier » et « Sans résultat ».`;
    } else {
      note.hidden = true;
    }
    $("#recap-verify").hidden = !toCheck;
    $("#recap").showModal();
  }

  $("#recap-close").addEventListener("click", () => $("#recap").close());
  $("#recap-open").addEventListener("click", () => openPath(S.output_dir));
  $("#recap-verify").addEventListener("click", () => { $("#recap").close(); openVerifier(S.output_dir); });

  // ── Vérifier ───────────────────────────────────────────────────────────
  const V = { root: null, tree: null, numbers: [], folder: null, files: [], sel: -1, suggested: null, last: null, filter: "" };

  function isVerifier() { return !$("#page-verifier").hidden; }

  // TEMPORAIRE : compteur et dossier des corrections (a retirer en prod).
  async function refreshCorrections() {
    $("#v-cause").hidden = !boot.benchmark;      // banc d'essai : cause notée à chaque correction
    if (!api.corrections_info) return;
    const info = await api.corrections_info();
    $("#v-corrections").hidden = !info.enabled;
    if (info.enabled) $("#v-cause").hidden = false;
    $("#v-corrections-t").textContent = `Corrections (${info.count})`;
  }

  function verifierEnter() {
    refreshCorrections();
    if (V.root) { refreshVerifier(); return; }
    const last = String(S.output_dir || "").trim();
    $("#v-last").hidden = !last;
    $("#v-last-path").textContent = last ? last : "";
    showVerifierStart(true);
    if (last) openVerifier(last, true);
  }

  function showVerifierStart(on) {
    $("#v-start").hidden = !on;
    $("#v-main").hidden = on;
    if (isVerifier()) autoTour("verifier");
  }

  async function openVerifier(path, quiet) {
    if (!path) { go("verifier"); return; }
    const res = await api.verify_open(path);
    if (!isVerifier()) go("verifier");
    if (res.error) {
      showVerifierStart(true);
      if (!quiet) $("#v-last-path").textContent = `${path} — ${res.error}`;
      return;
    }
    V.root = path;
    V.folder = null;
    $("#v-root").textContent = path;
    showVerifierStart(false);
    applyTree(res);
    const first = firstTodoFolder() || (res.tree.numbers[0] && res.tree.numbers[0].rel);
    if (first) selectFolder(first);
    else showFiles([], "Ce dossier ne contient encore aucun résultat de tri.");
  }

  async function refreshVerifier() {
    const res = await api.verify_tree();
    if (res.error) { V.root = null; verifierEnter(); return; }
    applyTree(res);
    if (V.folder) selectFolder(V.folder, V.sel);
  }

  function walk(node, fn, depth = 0) {
    if (!node) return;
    fn(node, depth);
    node.children.forEach((c) => walk(c, fn, depth + 1));
  }

  function firstTodoFolder() {
    let found = null;
    walk(V.tree.doubt, (n) => { if (!found && n.count > 0) found = n.rel; });
    return found;
  }

  function applyTree(res) {
    V.tree = res.tree;
    V.numbers = res.numbers;
    $("#v-numbers").replaceChildren(...V.numbers.map((n) => option(n, "")));
    const todo = $("#v-todo");
    todo.hidden = false;
    todo.classList.toggle("done", V.tree.todo === 0);
    todo.textContent = V.tree.todo === 0 ? "✓ Tout est vérifié"
      : `${V.tree.todo} fichier${V.tree.todo > 1 ? "s" : ""} à vérifier`;
    renderFolders();
  }

  function folderRow(node, cls, icon, label) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `vrow ${cls}`;
    b.dataset.rel = node.rel;
    const ic = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    ic.setAttribute("class", "ic");
    ic.innerHTML = `<use href="#${icon}"/>`;
    const n = document.createElement("span");
    n.className = "n";
    n.textContent = label || node.label;
    const c = document.createElement("span");
    c.className = "c";
    c.textContent = node.total;
    if (!node.total) b.classList.add("empty");
    // Dossier qui ne contient que des sous-dossiers : simple en-tête, sauté par ↑↓.
    if (!node.count && node.children.length) b.disabled = true;
    b.append(ic, n, c);
    if (node.rel === V.folder) b.setAttribute("aria-current", "true");
    b.addEventListener("click", () => selectFolder(node.rel));
    return b;
  }

  function renderFolders() {
    const box = $("#v-folders");
    const f = V.filter.trim().toUpperCase();
    const match = (node) => !f || node.name.toUpperCase().startsWith(f);
    const rows = [];
    const sec = (t) => { const p = document.createElement("p"); p.className = "v-sec"; p.textContent = t; rows.push(p); };
    const t = V.tree;
    if (t.doubt) {
      const head = folderRow(t.doubt, "doubt group" + (t.doubt.total ? "" : " zero"), t.doubt.total ? "i-warn" : "i-check", "À vérifier");
      if (!f || t.doubt.children.some(match)) rows.push(head);
      for (const c of t.doubt.children) {
        if (c.name === "_ILLISIBLE") {
          if (f) continue;
          rows.push(folderRow(c, "doubt sub" + (c.total ? "" : " zero"), "i-help", "Numéro illisible"));
          c.children.forEach((g) => rows.push(folderRow(g, "doubt sub2" + (g.total ? "" : " zero"), "i-film", g.name)));
        } else if (match(c)) {
          rows.push(folderRow(c, "doubt sub num" + (c.total ? "" : " zero"), "i-folder", c.name));
        }
      }
    }
    if (t.nores && !f) rows.push(folderRow(t.nores, "", "i-empty", "Sans résultat"));
    const nums = t.numbers.filter(match);
    sec(`Numéros · ${t.numbers.length}`);
    nums.forEach((n) => rows.push(folderRow(n, "num", "i-folder", n.name)));
    if (!nums.length) {
      const p = document.createElement("p");
      p.className = "hint";
      p.style.padding = "4px 8px";
      p.textContent = f ? `Aucun numéro ne commence par « ${f} ».` : "Aucun numéro pour l'instant.";
      rows.push(p);
    }
    box.replaceChildren(...rows);
  }

  // Dossier précédent / suivant dans la liste de gauche (dans l'ordre affiché).
  function stepFolder(delta) {
    const rows = $$("#v-folders .vrow:not([disabled])");
    if (!rows.length) return;
    const i = rows.findIndex((b) => b.dataset.rel === V.folder);
    const next = rows[Math.max(0, Math.min(rows.length - 1, i < 0 ? 0 : i + delta))];
    if (next.dataset.rel === V.folder) return;
    next.scrollIntoView({ block: "nearest" });
    selectFolder(next.dataset.rel);
  }

  function folderNode(rel) {
    let found = null;
    const t = V.tree;
    [t.doubt, t.nores, ...t.numbers].forEach((root) => walk(root, (n) => { if (n.rel === rel) found = n; }));
    return found;
  }

  function folderTitle(rel) {
    const parts = rel.split("/");
    if (parts[0] === "_A_VERIFIER") {
      if (parts[1] === "_ILLISIBLE") return parts[2] ? `Illisible · ${parts[2]}` : "Numéro illisible";
      return parts[1] ? `À vérifier · <span class="mono">${esc(parts[1])}</span>` : "À vérifier";
    }
    if (parts[0] === "_SANS_RESULTAT") return "Sans résultat";
    return `Numéro <span class="mono">${esc(parts[0])}</span>`;
  }

  function esc(t) {
    const d = document.createElement("div");
    d.textContent = t;
    return d.innerHTML;
  }

  async function selectFolder(rel, keepIndex) {
    V.folder = rel;
    $$("#v-folders .vrow").forEach((b) => {
      if (b.dataset.rel === rel) b.setAttribute("aria-current", "true");
      else b.removeAttribute("aria-current");
    });
    const res = await api.verify_files(rel);
    if (res.error) {
      showFiles([], res.error);
      return;
    }
    V.suggested = res.suggested;
    $("#v-folder-t").innerHTML = folderTitle(rel);
    showFiles(res.files, "Ce dossier est vide.");
    if (res.files.length) selectFile(Math.min(keepIndex ?? 0, res.files.length - 1));
  }

  function showFiles(files, emptyMsg) {
    V.files = files;
    V.sel = -1;
    const n = files.length;
    $("#v-folder-n").textContent = n ? `${n} fichier${n > 1 ? "s" : ""}` : "";
    const grid = $("#v-grid");
    grid.replaceChildren(...files.map((f, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "vtile";
      b.setAttribute("role", "option");
      b.setAttribute("aria-selected", "false");
      const th = document.createElement("div");
      th.className = "vthumb";
      const img = document.createElement("img");
      img.loading = "lazy";
      img.alt = "";
      img.src = f.thumb;
      const k = document.createElement("span");
      k.className = "kind";
      k.textContent = f.kind === "photo" ? "photo" : (f.timecode || "vidéo");
      th.append(img, k);
      const nm = document.createElement("span");
      nm.className = "vname";
      nm.textContent = f.name;
      b.append(th, nm);
      b.addEventListener("click", () => selectFile(i));
      b.addEventListener("dblclick", () => api.verify_open_file(f.rel));
      return b;
    }));
    const empty = $("#v-files-empty");
    empty.hidden = n > 0;
    $("#v-files-msg").textContent = emptyMsg;
    const node = V.folder && folderNode(V.folder);
    const top = V.folder ? V.folder.split("/") : [];
    const deletable = node && !n && !node.children.length
      && ((top.length === 1 && !top[0].startsWith("_")) || (top.length === 2 && top[0] === "_A_VERIFIER"));
    $("#v-del-folder").hidden = !deletable;
    $("#v-mount").hidden = !(top.length === 1 && !top[0].startsWith("_") && files.some((f) => f.kind === "video"));
    if (!n) clearDetail();
  }

  function clearDetail() {
    pauseMedia();
    $("#v-media").innerHTML = '<p class="v-media-empty">Choisis un fichier.</p>';
    $("#v-info").hidden = true;
  }

  function pauseMedia() {
    const v = $("#v-media video");
    if (v) v.pause();
  }

  /** Coupe la vidéo ET sa connexion au fichier, avant de le ranger ou de le
   *  supprimer : sous Windows, un fichier en cours de lecture est verrouillé. */
  function releaseMedia() {
    for (const v of $$("#v-media video")) {
      v.pause();
      v.removeAttribute("src");
      v.load();
    }
  }

  function selectFile(i) {
    if (i < 0 || i >= V.files.length) return;
    V.sel = i;
    const f = V.files[i];
    $$("#v-grid .vtile").forEach((t, j) => t.setAttribute("aria-selected", String(j === i)));
    const tile = $$("#v-grid .vtile")[i];
    if (tile) tile.scrollIntoView({ block: "nearest" });

    const media = $("#v-media");
    pauseMedia();
    if (f.kind === "photo") {
      const img = document.createElement("img");
      img.className = "big";
      img.src = f.src;
      img.alt = f.name;
      media.replaceChildren(img);
    } else {
      const v = document.createElement("video");
      v.src = f.src;
      v.controls = true;
      v.playsInline = true;
      v.preload = "auto";
      // Son actif d'office (retour bêta), au volume choisi la dernière fois.
      v.muted = !!S.video_muted;
      v.volume = Math.min(1, Math.max(0, numOr(S.video_volume, 1)));
      let forcedMute = false;
      v.addEventListener("volumechange", () => {
        if (forcedMute) { forcedMute = false; return; }   // coupure imposée : pas un choix
        S.video_muted = v.muted;
        S.video_volume = Math.round(v.volume * 100) / 100;
        saveSoon();
      });
      v.addEventListener("error", () => videoFallback(f));
      media.replaceChildren(v);
      const p = v.play();
      if (p && p.catch) p.catch((e) => {
        if (e && e.name === "NotAllowedError" && !v.muted) {
          // Le système refuse une lecture automatique avec le son : en muet plutôt que rien.
          forcedMute = true;
          v.muted = true;
          v.play().catch(() => {});
          toast("Son coupé par le système pour la lecture automatique : clique sur le haut-parleur de la vidéo pour l'activer.");
        }
      });
    }

    const crop = $("#v-crop");
    if (f.crop_src) {
      const img = document.createElement("img");
      img.src = f.crop_src;
      img.alt = "Zone lue";
      crop.replaceChildren(img);
    } else {
      crop.textContent = "pas de zone";
    }
    const read = $("#v-read-n");
    const parts = V.folder.split("/");
    read.className = "mono";
    if (V.suggested) { read.textContent = `${V.suggested} ?`; read.classList.add("doubt"); }
    else if (parts[0] === "_SANS_RESULTAT") { read.textContent = "aucun numéro"; read.classList.add("none"); }
    else if (parts[0] === "_A_VERIFIER") { read.textContent = "illisible"; read.classList.add("none"); }
    else read.textContent = parts[0];
    $("#v-file-n").textContent = f.timecode ? `${f.name} · ${f.timecode}` : f.name;

    const confirm = $("#v-confirm");
    confirm.hidden = !V.suggested;
    if (V.suggested) $("#v-confirm-t").textContent = `C'est bien le ${V.suggested}`;
    $("#v-target-l").textContent = V.suggested ? "Sinon, ranger dans" : (parts[0].startsWith("_") ? "Ranger dans" : "Déplacer vers un autre dossier");
    $("#v-target").value = "";
    $("#v-nocar").hidden = parts[0] === "_SANS_RESULTAT";
    $("#v-info").hidden = false;
  }

  function videoFallback(f) {
    const box = document.createElement("div");
    box.className = "fallback";
    if (f.full_src) {
      const img = document.createElement("img");
      img.className = "big";
      img.src = f.full_src;
      const cap = document.createElement("p");
      cap.className = "v-media-cap";
      cap.textContent = "Format non lu dans l'app : image du passage. « Lecteur » ouvre la vidéo.";
      $("#v-media").replaceChildren(img, cap);
      return;
    }
    const p = document.createElement("p");
    p.textContent = "Ce format ne se lit pas dans l'app.";
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn sm";
    b.textContent = "Ouvrir dans le lecteur";
    b.addEventListener("click", () => api.verify_open_file(f.rel));
    box.append(p, b);
    $("#v-media").replaceChildren(box);
  }

  let toastTimer = null;
  function toast(msg, isErr, undo) {
    const t = $("#v-toast");
    clearTimeout(toastTimer);
    t.className = `v-toast${isErr ? " err" : ""}`;
    t.textContent = msg;
    if (undo) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = "Annuler";
      b.addEventListener("click", undo);
      t.append(" ", b);
    }
    toastTimer = setTimeout(() => { t.textContent = ""; }, 8000);
  }

  function busyHere() {
    if (running && runKind === "tri" && V.root === S.output_dir) {
      toast("Un tri écrit dans ce dossier : attends qu'il soit terminé pour corriger.", true);
      return true;
    }
    return false;
  }

  async function moveCurrent(target) {
    const f = V.files[V.sel];
    if (!f || busyHere()) return;
    target = String(target || "").trim();
    if (!target) { toast("Tape le bon numéro ou le nom du dossier.", true); $("#v-target").focus(); return; }
    const from = V.folder;
    const index = V.sel;
    releaseMedia();
    const cause = ($('input[name="v-cause"]:checked') || {}).value || "lecture";   // TEMPORAIRE
    const res = await api.verify_move(f.rel, target, cause);
    if (res.error) { toast(res.error, true); selectFile(V.sel); return; }
    $("#v-target").blur();
    applyTree(res);
    const label = res.folder === "_SANS_RESULTAT" ? "Sans résultat" : res.folder;
    V.last = { rel: res.rel, from, name: f.name };
    setTimeout(refreshCorrections, 900);   // TEMPORAIRE (copie faite en arriere-plan)
    await afterChange(from, index);
    toast(`${f.name} rangé dans ${label}.`, false, undoLast);
  }

  async function afterChange(from, index) {
    if (folderNode(from)) {
      await selectFolder(from, index);
      if (V.files.length) return;
    }
    const next = firstTodoFolder();
    if (next) await selectFolder(next);
    else {
      V.folder = from;
      renderFolders();
      showFiles([], V.tree.todo === 0 ? "Tout est vérifié. Bravo !" : "Ce dossier est vide.");
    }
  }

  async function undoLast() {
    const last = V.last;
    if (!last) return;
    V.last = null;
    releaseMedia();
    const res = await api.verify_restore(last.rel, last.from);
    if (res.error) { toast(res.error, true); return; }
    applyTree(res);
    await selectFolder(last.from);
    const i = V.files.findIndex((f) => f.rel === res.rel);
    if (i >= 0) selectFile(i);
    toast(`${last.name} remis à sa place.`);
    refreshCorrections();   // TEMPORAIRE
  }

  async function deleteCurrent() {
    const f = V.files[V.sel];
    if (!f || busyHere()) return;
    const ok = await ask({ title: "Supprimer ce fichier ?", text: `« ${f.name} » et ses images seront supprimés définitivement du dossier trié. L'original reste dans le dossier d'entrée s'il a été copié.`, ok: "Supprimer", danger: true });
    if (!ok) return;
    const from = V.folder;
    const index = V.sel;
    releaseMedia();
    const res = await api.verify_delete(f.rel);
    if (res.error) { toast(res.error, true); selectFile(V.sel); return; }
    applyTree(res);
    await afterChange(from, index);
    toast(`${f.name} supprimé.`);
  }

  function ask({ title, text, input, ok = "OK", danger = false }) {
    const d = $("#ask");
    $("#ask-h").textContent = title;
    $("#ask-p").textContent = text || "";
    $("#ask-p").hidden = !text;
    $("#ask-fld").hidden = !input;
    $("#ask-err").textContent = "";
    if (input) { $("#ask-l").textContent = input.label; $("#ask-in").value = ""; $("#ask-in").placeholder = input.placeholder || ""; }
    const yes = $("#ask-yes");
    yes.textContent = ok;
    yes.className = `btn ${danger ? "danger" : "primary"}`;
    return new Promise((resolve) => {
      const done = (v) => { d.close(); cleanup(); resolve(v); };
      const onSubmit = (ev) => {
        ev.preventDefault();
        if (input) {
          const v = $("#ask-in").value.trim();
          if (!v) { $("#ask-err").textContent = "Indique un nom."; return; }
          done(v);
        } else done(true);
      };
      const onNo = () => done(null);
      const onCancel = (ev) => { ev.preventDefault(); done(null); };
      const form = d.querySelector("form");
      form.addEventListener("submit", onSubmit);
      $("#ask-no").addEventListener("click", onNo);
      d.addEventListener("cancel", onCancel);
      function cleanup() {
        form.removeEventListener("submit", onSubmit);
        $("#ask-no").removeEventListener("click", onNo);
        d.removeEventListener("cancel", onCancel);
      }
      d.showModal();
      (input ? $("#ask-in") : $("#ask-no")).focus();
    });
  }


  // ── Banc d'essai (édition libre) : juger un modèle sur le dossier corrigé ──
  const B = { runs: [], report: null };

  function benchRender() {
    $("#bench-root").textContent = V.root || "Aucun dossier ouvert";
    $("#bench-truth").disabled = !V.root;
    $("#bench-runs").innerHTML = B.runs.map((r, i) =>
      `<li><span><b>${esc(r.label)}</b> <span class="hint mono">${esc(r.path)} · ${r.medias} fichiers</span></span>` +
      `<button type="button" class="btn sm ghost" data-rm="${i}" aria-label="Retirer">Retirer</button></li>`).join("");
    $("#bench-go").disabled = !V.root || !B.runs.length;
  }

  function benchTruthText(r) {
    const bits = [`Vérité écrite : ${r.files} fichiers, ${r.cars} voitures, ${r.none} sans voiture.`];
    if (r.todo) bits.push(`⚠️ Il reste ${r.todo} fichier(s) dans « À vérifier » : termine la vérification pour un résultat juste.`);
    if (r.unknown) bits.push(`⚠️ ${r.unknown} numéro(s) inconnus (« ? ») : ils ne seront pas comptés.`);
    r.warnings.forEach((w) => bits.push(`⚠️ ${w}`));
    r.alerts.forEach((a) => bits.push(`• ${a.fichier} : ${a.alerte}`));
    if (r.alerts_count > r.alerts.length) bits.push(`… et ${r.alerts_count - r.alerts.length} autres alertes (voir _BANC/verite.csv).`);
    return bits.join("\n");
  }

  function benchShow(rep) {
    B.report = rep;
    $("#bench-sum").innerHTML = rep.summary.map((s) => `<li>${esc(s)}</li>`).join("") +
      rep.notes.map((n) => `<li>⚠️ ${esc(n)}</li>`).join("");
    const pc = (v) => (v.pct == null ? "—" : String(v.pct.toFixed(1)).replace(".", ",") + " %");
    $("#bench-score").innerHTML = rep.scores.headline.map((r) =>
      `<div class="bench-big"><b>${esc(r.label)}</b><span class="hint">${esc(r.hint)}</span>` +
      r.values.map((v, i) => `<div><span class="hint">${esc(rep.labels[i])}${i ? "" : " (réf.)"}</span>` +
        `<strong>${pc(v)}</strong> <span class="hint">${v.count}/${v.total}</span></div>`).join("") + "</div>").join("");
    const head = `<tr><th>Critère</th>${rep.labels.map((l, i) => `<th>${esc(l)}${i ? "" : " (réf.)"}</th>`).join("")}</tr>`;
    const rows = rep.table.map((r) => `<tr><td>${esc(r.label)}</td>` + r.cells.map((c) => {
      const tag = c.trend === "better" ? "mieux" : c.trend === "worse" ? "moins bien" : "";
      return `<td>${esc(c.text)}${tag ? ` <span class="${c.trend}">${tag}${c.pct ? " " + esc(c.pct) : ""}</span>` : ""}</td>`;
    }).join("") + "</tr>").join("");
    const prow = rep.scores.detail.map((r) => `<tr><td>${esc(r.label)}</td>` +
      r.values.map((v) => `<td>${pc(v)} <span class="hint">(${v.count}/${v.total})</span></td>`).join("") + "</tr>").join("");
    $("#bench-table").innerHTML = head.replace("Critère", "Pourcentages") + prow + head + rows;
    $("#bench-result").hidden = false;
    $("#bench-open").hidden = false;
  }

  function bindBench() {
    if (!boot || !boot.benchmark) return;
    const d = $("#bench");
    const err = (m) => { $("#bench-err").textContent = m || ""; };
    $("#v-bench").hidden = false;
    $("#v-bench").addEventListener("click", () => {
      err(""); benchRender(); d.showModal();
    });
    $("#bench-close").addEventListener("click", () => d.close());
    $("#bench-truth").addEventListener("click", async () => {
      err("");
      const r = await api.bench_truth();
      if (r.error) { err(r.error); return; }
      $("#bench-truth-res").textContent = benchTruthText(r);
      $("#bench-truth-res").style.whiteSpace = "pre-line";
    });
    $("#bench-add").addEventListener("click", async () => {
      err("");
      const r = await api.bench_pick_run(V.root || S.output_dir || "");
      if (!r) return;
      if (r.error) { err(r.error); return; }
      if (r.path === V.root) { err("C'est le dossier de référence : choisis le tri de l'autre modèle."); return; }
      if (!B.runs.some((x) => x.path === r.path)) B.runs.push(r);
      benchRender();
    });
    $("#bench-runs").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-rm]");
      if (b) { B.runs.splice(+b.dataset.rm, 1); benchRender(); }
    });
    $("#bench-go").addEventListener("click", async () => {
      err("");
      $("#bench-go").disabled = true;
      const rep = await api.bench_report(B.runs.map((r) => r.path));
      $("#bench-go").disabled = false;
      if (rep.error) { err(rep.error); return; }
      benchShow(rep);
    });
    $("#bench-open").addEventListener("click", () => B.report && api.bench_open(B.report.page));
  }


  // ── Noter les coupes (édition libre) : référence faite à la main pour juger la coupe du montage ──
  const CN = { clips: [], sel: 0, running: false };
  const fmtS = (v) => (v == null ? "—" : v.toFixed(2).replace(".", ",") + " s");

  function cutRender() {
    const c = CN.clips[CN.sel];
    $("#cut-main").hidden = !CN.clips.length;
    $("#cut-start").hidden = !!CN.clips.length;
    if (!c) return;
    const done = (x) => x.skip || (x.arrival != null && x.leave != null);
    $("#cut-name").textContent = `${c.rel}${c.night ? " · nuit" : ""}`;
    $("#cut-prog").textContent = `${CN.sel + 1} / ${CN.clips.length} · ${CN.clips.filter(done).length} notés`;
    $("#cut-vals").textContent = c.skip ? "Clip ignoré." : `Entrée : ${fmtS(c.arrival)}   ·   Sortie : ${fmtS(c.leave)}   ·   Caméra baissée : ${fmtS(c.tilt)}   ·   Moteur éteint : ${fmtS(c.engine)}`;
    $("#cut-list").innerHTML = CN.clips.map((x, i) =>
      `<li><button type="button" data-i="${i}" class="${i === CN.sel ? "sel " : ""}${x.skip ? "skip " : done(x) ? "done" : ""}">${esc(x.rel)}</button></li>`).join("");
    $("#cut-go").disabled = !CN.clips.some((x) => !x.skip && x.arrival != null && x.leave != null);
  }

  function cutSelect(i) {
    if (i < 0 || i >= CN.clips.length) return;
    CN.sel = i;
    const v = $("#cut-v");
    v.src = CN.clips[i].url;
    const c = CN.clips[i];
    v.addEventListener("loadedmetadata", () => { v.currentTime = c.arrival != null ? c.arrival : 0; }, { once: true });
    cutRender();
  }

  async function cutMark(fields) {
    const c = CN.clips[CN.sel];
    const next = { arrival: c.arrival, leave: c.leave, skip: false, tilt: c.tilt, engine: c.engine, ...fields };
    const res = await api.cut_mark(c.rel, next.arrival, next.leave, next.skip, next.tilt, next.engine);
    if (res.error) { $("#cut-err").textContent = res.error; return; }
    $("#cut-err").textContent = "";
    CN.clips = res.clips;
    cutRender();
  }

  function cutResult(r) {
    const names = { numero: "Numéro seul", voiture: "Suivre la voiture" };
    const label = (m) => names[m] || m;
    const pct = (k, n) => (n ? `${k}/${n} (${Math.round(k / n * 100)} %)` : "—");
    const row = (title, key, f) => `<tr><td>${title}</td>` + r.methods.map((m) => `<td>${f(r[key][m])}</td>`).join("") + "</tr>";
    const block = (name, key) => `<tr><th colspan="${r.methods.length + 1}">${name}</th></tr>` +
      row("Voiture coupée à l'entrée", key, (s) => pct(s.cut_in, s.clips)) +
      row("Voiture coupée à la sortie", key, (s) => pct(s.cut_out, s.clips)) +
      row("Coupes parfaites", key, (s) => pct(s.perfect, s.clips)) +
      row("Plan vide en trop (moyenne)", key, (s) => (s.clips ? String(s.empty_mean).replace(".", ",") + " s" : "—")) +
      row("Écart médian à la vérité", key, (s) => (s.clips ? String(s.err_median).replace(".", ",") + " s" : "—"));
    $("#cut-table").innerHTML = `<tr><th>Critère</th>${r.methods.map((m) => `<th>${esc(label(m))}</th>`).join("")}</tr>` +
      block(`Tous les clips (${r.evaluated})`, "all") + block("De nuit", "night") + block("De jour", "day");
    $("#cut-sum").innerHTML = `<li>${r.evaluated} clips mesurés sur ${r.noted} notés. Marges du montage : 2 s avant, 2 s après ; « coupée » = voiture visible à l'écran après le début du clip (ou disparue avant la fin) de plus de 0,2 s.</li>`;
    $("#cut-result").hidden = false;
    $("#cut-open").hidden = false;
    $("#cut-open").onclick = () => api.open_folder(r.page);
  }

  function bindCut() {
    if (!boot || !boot.benchmark) return;
    const d = $("#cut");
    const err = (m) => { $("#cut-err").textContent = m || ""; };
    const v = $("#cut-v");
    $("#v-cut").hidden = false;
    $("#v-cut").addEventListener("click", async () => {
      err("");
      const res = await api.cut_open(false);
      if (res.error) { toast(res.error, true); return; }
      CN.clips = res.clips;
      CN.sel = Math.max(0, CN.clips.findIndex((c) => !(c.skip || (c.arrival != null && c.leave != null))));
      $("#cut-result").hidden = true;
      d.showModal();
      if (CN.clips.length) cutSelect(CN.sel); else cutRender();
    });
    d.addEventListener("click", (ev) => {   // le focus ne reste pas sur un bouton : les flèches pilotent la vidéo
      const b = ev.target.closest("button");
      if (b && b.id !== "cut-close") b.blur();
    });
    $("#cut-close").addEventListener("click", () => { v.pause(); d.close(); });
    d.addEventListener("close", () => v.pause());
    $("#cut-create").addEventListener("click", async () => {
      err("");
      $("#cut-create").disabled = true;
      const res = await api.cut_open(true);
      $("#cut-create").disabled = false;
      if (res.error) { err(res.error); return; }
      CN.clips = res.clips;
      cutSelect(0);
    });
    $("#cut-in").addEventListener("click", () => cutMark({ arrival: +v.currentTime.toFixed(2) }));
    $("#cut-out").addEventListener("click", () => cutMark({ leave: +v.currentTime.toFixed(2) }));
    $("#cut-tilt").addEventListener("click", () => cutMark({ tilt: +v.currentTime.toFixed(2) }));
    $("#cut-engine").addEventListener("click", () => cutMark({ engine: +v.currentTime.toFixed(2) }));
    $("#cut-skip").addEventListener("click", () => cutMark({ skip: !(CN.clips[CN.sel] || {}).skip }));
    $("#cut-prev").addEventListener("click", () => cutSelect(CN.sel - 1));
    $("#cut-next").addEventListener("click", () => cutSelect(CN.sel + 1));
    $("#cut-todo").addEventListener("click", () => {
      const n = CN.clips.length;
      for (let k = 1; k <= n; k++) {
        const i = (CN.sel + k) % n, c = CN.clips[i];
        if (!(c.skip || (c.arrival != null && c.leave != null))) { cutSelect(i); return; }
      }
      err("Tous les clips sont notés : tu peux mesurer.");
    });
    $("#cut-list").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-i]");
      if (b) cutSelect(+b.dataset.i);
    });
    v.addEventListener("timeupdate", () => { $("#cut-t").textContent = fmtS(v.currentTime); });
    v.addEventListener("seeked", () => { $("#cut-t").textContent = fmtS(v.currentTime); });
    d.addEventListener("keydown", (ev) => {
      if (!CN.clips.length || ev.target.closest("button")) return;
      const step = ev.shiftKey ? 1 : 0.1;
      if (ev.key === "ArrowRight") { v.currentTime = Math.min(v.duration || 1e9, v.currentTime + step); ev.preventDefault(); }
      else if (ev.key === "ArrowLeft") { v.currentTime = Math.max(0, v.currentTime - step); ev.preventDefault(); }
      else if (ev.key === " ") { (v.paused ? v.play() : v.pause()); ev.preventDefault(); }
      else if (ev.key === "i" || ev.key === "I") $("#cut-in").click();
      else if (ev.key === "o" || ev.key === "O") $("#cut-out").click();
      else if (ev.key === "c" || ev.key === "C") $("#cut-tilt").click();
      else if (ev.key === "m" || ev.key === "M") $("#cut-engine").click();
    });
    $("#cut-go").addEventListener("click", async () => {
      err("");
      $("#cut-go").disabled = true;
      $("#cut-go").textContent = "Mesure en cours…";
      const r = await api.cut_evaluate();
      $("#cut-go").textContent = "Mesurer";
      cutRender();
      if (r.error) { err(r.error); return; }
      cutResult(r);
    });
  }

  function bindVerifier() {
    $("#v-corrections").addEventListener("click", () => api.open_corrections());   // TEMPORAIRE
    $$("[data-open-output]").forEach((b) => b.addEventListener("click", () => openPath(S.output_dir)));
    const pick = async () => {
      const res = await api.verify_pick(V.root || S.output_dir || "");
      if (!res) return;
      if (res.error) { toast(res.error, true); return; }
      openVerifier(res.tree.root);
    };
    $("#v-pick").addEventListener("click", pick);
    $("#v-pick2").addEventListener("click", pick);
    $("#v-last").addEventListener("click", () => openVerifier(S.output_dir));
    $("#v-refresh").addEventListener("click", () => V.root && refreshVerifier());
    $("#v-filter").addEventListener("input", (ev) => { V.filter = ev.target.value; renderFolders(); });
    $("#v-confirm").addEventListener("click", () => moveCurrent(V.suggested));
    $("#v-move-form").addEventListener("submit", (ev) => { ev.preventDefault(); moveCurrent($("#v-target").value); });
    $("#v-nocar").addEventListener("click", () => moveCurrent("_SANS_RESULTAT"));
    $("#v-delete").addEventListener("click", deleteCurrent);
    $("#v-play").addEventListener("click", () => { const f = V.files[V.sel]; if (f) api.verify_open_file(f.rel); });
    $("#v-new").addEventListener("click", async () => {
      const name = await ask({ title: "Nouveau dossier", input: { label: "Numéro ou nom", placeholder: "ex. 42, 0B ou 09TRD" }, ok: "Créer" });
      if (!name) return;
      const res = await api.verify_create(name);
      if (res.error) { toast(res.error, true); return; }
      applyTree(res);
      toast(`Dossier ${res.name} créé.`);
    });
    $("#v-del-folder").addEventListener("click", async () => {
      const rel = V.folder;
      const ok = await ask({ title: "Supprimer ce dossier vide ?", text: `Le dossier « ${rel.split("/").pop()} » ne contient plus aucun fichier.`, ok: "Supprimer", danger: true });
      if (!ok) return;
      const res = await api.verify_delete_folder(rel);
      if (res.error) { toast(res.error, true); return; }
      applyTree(res);
      V.folder = null;
      const next = firstTodoFolder() || (V.tree.numbers[0] && V.tree.numbers[0].rel);
      if (next) selectFolder(next); else showFiles([], "Aucun dossier.");
    });

    document.addEventListener("keydown", (ev) => {
      if (!isVerifier() || $("#v-main").hidden || $("#ask").open || $("#recap").open || $("#crash").open || $("#bench").open) return;
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
      const el = ev.target instanceof Element ? ev.target : document.body;
      const inTarget = el === $("#v-target");
      if (inTarget) {
        if (ev.key === "Escape") { ev.target.value = ""; ev.target.blur(); }
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.target.blur(); } else return;
      } else if (el.id === "v-filter") {
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp" || ev.key === "Escape") ev.target.blur();
        if (ev.key === "Escape") return;
        if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
      } else if (el.closest("input, select, textarea")) return;
      const video = $("#v-media video");
      switch (ev.key) {
        // ↑↓ : dossier précédent / suivant ; ←→ : fichier ; ⇧←→ : ± 2 s dans la vidéo.
        case "ArrowDown": ev.preventDefault(); stepFolder(1); break;
        case "ArrowUp": ev.preventDefault(); stepFolder(-1); break;
        case "ArrowRight":
          ev.preventDefault();
          if (ev.shiftKey) { if (video) video.currentTime += 2; } else selectFile(V.sel + 1);
          break;
        case "ArrowLeft":
          ev.preventDefault();
          if (ev.shiftKey) { if (video) video.currentTime -= 2; } else selectFile(V.sel - 1);
          break;
        case " ": if (video) { ev.preventDefault(); video.paused ? video.play() : video.pause(); } break;
        case "Enter": if (V.suggested) { ev.preventDefault(); moveCurrent(V.suggested); } break;
        case "c": case "C": if (V.suggested) { ev.preventDefault(); moveCurrent(V.suggested); } break;
        case "n": case "N": ev.preventDefault(); moveCurrent("_SANS_RESULTAT"); break;
        // TEMPORAIRE : cause de l'erreur (lecture / détection), pour la récolte des corrections.
        case "l": case "L": case "d": case "D":
          if (!$("#v-cause").hidden) {
            ev.preventDefault();
            $(`input[name="v-cause"][value="${ev.key.toLowerCase() === "d" ? "detection" : "lecture"}"]`).checked = true;
          }
          break;
        case "Delete": case "Backspace": ev.preventDefault(); deleteCurrent(); break;
        default:
          // Taper un numéro n'importe où : il va dans le champ « bon numéro ».
          if (/^[0-9]$/.test(ev.key) && V.sel >= 0) {
            ev.preventDefault();
            const t = $("#v-target");
            t.focus();
            t.value = ev.key.toUpperCase();
          }
      }
    });
  }

  // ── Monter ─────────────────────────────────────────────────────────────
  // win : passage et duree de chaque clip (analyse) ; cuts : coupes reglees a la main.
  const M = { folder: null, clips: [], all: [], running: false, output: "", win: {}, cuts: {}, winLoading: false };
  const numOr = (v, d) => { const x = parseFloat(String(v ?? "").replace(",", ".")); return Number.isFinite(x) && x >= 0 ? x : d; };
  const HOW = { tri: "passage repris du tri", "détecté": "passage détecté", "non détecté": "voiture non détectée : clip entier" };

  function canMontage() {
    const lic = boot.license;
    return !boot.license_required || !!(lic && lic.valid && (lic.features || []).includes("montage"));
  }

  async function montageEnter(folder) {
    const ok = canMontage();
    $("#m-locked").hidden = ok;
    $("#m-main").hidden = !ok;
    if (!ok) return;
    const nums = await api.montage_numbers(S.output_dir || "");
    const sel = $("#m-number");
    sel.replaceChildren(option("", nums.length ? "— choisir un numéro —" : "Aucun numéro trié"),
      ...nums.map((n) => option(n.path, `${n.name}  ·  ${n.count} vidéo${n.count > 1 ? "s" : ""}`)));
    sel.disabled = !nums.length;
    if (folder) await loadMontageFolder(folder);
    else if (M.folder) sel.value = M.folder;
    renderMontage();
  }

  function mountNumber(folderRel) {
    go("montage");
    montageEnter(`${V.root}/${folderRel}`);
  }

  async function loadMontageFolder(path) {
    if (M.running) return;
    const res = await api.montage_clips(path);
    if (res.error) { $("#m-err").textContent = res.error; return; }
    $("#m-err").textContent = "";
    M.folder = path;
    M.carModel = res.car_model !== false;   // modèle « voiture » installé ?
    $("#m-car").disabled = !M.carModel;
    $("#m-car-s").textContent = M.carModel ? CAR_HINT : "Modèle de détection des voitures absent : option indisponible.";
    M.clips = res.clips;
    M.all = res.clips.slice();
    M.name = res.name;
    $("#m-out").value = res.output;
    $("#m-number").value = path;
    // Pilote et copilote changent à chaque film.
    $("#m-pilote").value = "";
    $("#m-copilote").value = "";
    M.cuts = {};
    $("#m-done").hidden = true;
    $("#m-run").hidden = true;
    renderMontage();
    if (S.montage.manual) loadCuts();
  }

  function fmtT(sec) {
    sec = Math.max(0, sec || 0);
    return `${Math.floor(sec / 60)}:${(sec % 60).toFixed(1).padStart(4, "0")}`;
  }

  // ── Coupes : automatiques (mêmes règles que montage_engine.auto_cut) ou à la main
  function autoCut(w, first) {
    const mb = numOr(S.montage.margin_before, 2), ma = numOr(S.montage.margin_after, 2), im = numOr(S.montage.intro_max, 7);
    const d = w.duration || 0;
    if (w.arrival == null) return { start: 0, end: d };
    const end = Math.min(d, w.leave + ma);
    if (first) return { start: Math.max(0, w.arrival - im), end };
    return { start: Math.max(0, w.arrival - mb), end };
  }

  function cutOf(c, i) {
    const w = M.win[c.path];
    if (!w || w.error) return null;
    return M.cuts[c.path] || autoCut(w, i === 0);
  }

  async function loadCuts() {
    const need = M.clips.filter((c) => !M.win[c.path]).map((c) => c.path);
    if (!need.length || M.winLoading) { renderMontage(); return; }
    M.winLoading = true;
    renderMontage();
    const res = await api.montage_windows({ clips: need, margin_before: S.montage.margin_before,
      margin_after: S.montage.margin_after, intro_max: S.montage.intro_max, car_cut: !!S.montage.car_cut });
    M.winLoading = false;
    if (res.error) $("#m-err").textContent = res.error;
    else for (const w of res.clips) M.win[w.path] = w;
    renderMontage();
  }

  function timeline(c, i) {
    const box = document.createElement("div");
    box.className = "m-tl";
    const w = M.win[c.path];
    if (!w || w.error) {
      box.classList.add("loading");
      box.innerHTML = `<div class="m-tl-bar"></div><div class="m-tl-lab"><span class="how"></span></div>`;
      box.querySelector(".how").textContent = w ? "Clip illisible" : "Analyse du passage…";
      return box;
    }
    box.innerHTML = `<div class="m-tl-bar"><span class="m-tl-pass"></span><span class="m-tl-sel"></span>
      <span class="m-tl-h" data-h="start" tabindex="0" role="slider" aria-label="Début de la coupe"></span>
      <span class="m-tl-h" data-h="end" tabindex="0" role="slider" aria-label="Fin de la coupe"></span></div>
      <div class="m-tl-lab"><span class="ts"></span><span class="how"></span><span class="te"></span>
      <button type="button" data-act="reset-cut" title="Revenir à la coupe automatique">Auto</button></div>`;
    paintTimeline(box, c, i);
    return box;
  }

  function paintTimeline(box, c, i) {
    const w = M.win[c.path], cut = cutOf(c, i), d = w.duration || 1;
    const pct = (t) => `${Math.max(0, Math.min(100, (t / d) * 100))}%`;
    const pass = box.querySelector(".m-tl-pass");
    pass.hidden = w.arrival == null;
    if (w.arrival != null) Object.assign(pass.style, { left: pct(w.arrival), width: pct(w.leave - w.arrival) });
    Object.assign(box.querySelector(".m-tl-sel").style, { left: pct(cut.start), width: pct(cut.end - cut.start) });
    const [hs, he] = box.querySelectorAll(".m-tl-h");
    hs.style.left = pct(cut.start);
    he.style.left = pct(cut.end);
    hs.setAttribute("aria-valuetext", fmtT(cut.start));
    he.setAttribute("aria-valuetext", fmtT(cut.end));
    box.querySelector(".ts").textContent = `début ${fmtT(cut.start)}`;
    box.querySelector(".te").textContent = `fin ${fmtT(cut.end)}`;
    const how = box.querySelector(".how");
    how.textContent = (HOW[w.how] || "") + (i === 0 && w.arrival != null ? " · carte jusqu'à l'arrivée" : "");
    how.classList.toggle("warn", w.how === "non détecté");
    box.querySelector("[data-act=reset-cut]").hidden = !M.cuts[c.path];
  }

  /** Déplace la poignée `which` (start | end) du clip i à l'instant t. */
  function setCut(i, which, t) {
    const c = M.clips[i], w = M.win[c.path];
    const cut = { ...cutOf(c, i) }, d = w.duration || 0, gap = 0.5;
    if (which === "start") cut.start = Math.max(0, Math.min(t, cut.end - gap));
    else cut.end = Math.min(d, Math.max(t, cut.start + gap));
    cut.start = Math.round(cut.start * 100) / 100;
    cut.end = Math.round(cut.end * 100) / 100;
    M.cuts[c.path] = cut;
    const box = $(`#m-list .m-item[data-i="${i}"] .m-tl`);
    if (box) paintTimeline(box, c, i);
  }

  function fmtDur(sec) {
    sec = Math.round(sec || 0);
    return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
  }

  function renderMontage() {
    const list = $("#m-list");
    list.replaceChildren(...M.clips.map((c, i) => {
      const li = document.createElement("li");
      li.className = "m-item";
      li.draggable = !M.running;
      li.dataset.i = i;
      li.innerHTML = `<span class="m-grip" title="Glisser pour changer l'ordre"><svg class="ic"><use href="#i-grip"/></svg></span>
        <span class="m-ord">${i + 1}</span>
        <span class="m-thumb"><img loading="lazy" alt=""></span>
        <span class="m-meta"><b></b><span></span></span>
        <span class="m-btns">
          <button type="button" class="btn ghost" data-act="up" title="Monter" ${i === 0 ? "disabled" : ""}><svg class="ic"><use href="#i-up"/></svg></button>
          <button type="button" class="btn ghost" data-act="down" title="Descendre" ${i === M.clips.length - 1 ? "disabled" : ""}><svg class="ic"><use href="#i-down2"/></svg></button>
          <button type="button" class="btn ghost danger-t" data-act="rm" title="Retirer du montage (le fichier n'est pas supprimé)"><svg class="ic"><use href="#i-x"/></svg></button>
        </span>`;
      li.querySelector("img").src = c.thumb;
      if (S.montage.manual) li.append(timeline(c, i));
      li.querySelector(".m-meta b").textContent = c.name;
      li.querySelector(".m-meta span").textContent = i === 0 ? `${fmtDur(c.duration)} · ouvre le film` : fmtDur(c.duration);
      return li;
    }));
    const n = M.clips.length;
    $("#m-empty").hidden = n > 0;
    $("#m-empty-t").textContent = M.folder ? "Aucun clip dans ce dossier." : "Choisis un numéro ou un dossier de clips.";
    const total = M.clips.reduce((t, c) => t + (c.duration || 0), 0);
    $("#m-total").textContent = n ? `${n} clip${n > 1 ? "s" : ""} · ${fmtDur(total)} de rushes, coupés au passage` : "";
    $("#m-restore").hidden = M.all.length === n;
    $("#m-step-1").classList.toggle("done", n > 0);
    const chip = $("#m-chip-1");
    chip.className = `chip ${n ? "ok" : "need"}`;
    chip.textContent = n ? (M.name ? `Numéro ${M.name}` : "Prêt") : "À choisir";
    renderCard();
    const out = $("#m-out").value.trim();
    $("#m-step-3").classList.toggle("done", !!out && n > 0);
    $("#m-chip-3").className = `chip ${out ? "" : "need"}`;
    $("#m-chip-3").textContent = out ? "" : "À choisir";
    const waiting = S.montage.manual && M.winLoading;
    $("#m-go").disabled = M.running || !n || !out || waiting;
    $("#m-go-t").textContent = waiting ? "Analyse des passages…" : n ? `Créer le montage de ${n} clip${n > 1 ? "s" : ""}` : "Créer le montage";
  }

  function metaValue(k) { return $(`[data-meta="${k}"]`).value.trim(); }

  function renderCard() {
    const bg = $("#m-card-bg");
    if (M.clips[0]) { bg.src = M.clips[0].thumb; bg.hidden = false; } else bg.hidden = true;
    const r = metaValue("rallye");
    const t = $("#m-card-rallye");
    t.textContent = r || "Nom du rallye";
    t.classList.toggle("ph", !r);
    $("#m-card-date").textContent = metaValue("date");
    $("#m-card-pilote").textContent = metaValue("pilote") ? `Pilote : ${metaValue("pilote")}` : "";
    $("#m-card-copilote").textContent = metaValue("copilote") ? `Copilote : ${metaValue("copilote")}` : "";
    $("#m-card-monteur").textContent = metaValue("monteur") ? `Montage : ${metaValue("monteur")}` : "";
    // Le logo n'apparait qu'apres la presentation : il n'est pas dessine sur la carte.
    $("#m-logo-n").textContent = S.montage.logo ? (S.montage.logo_name || "Logo") : "Aucun logo";
    $("#m-logo-n").classList.toggle("on", !!S.montage.logo);
    $("#m-logo-x").hidden = !S.montage.logo;
    $("#m-step-2").classList.toggle("done", !!r);
    // Titre trop long : réduit comme dans card.py (60 % de la largeur au plus).
    let size = 8.5;
    t.style.fontSize = `${size}cqh`;
    const maxW = $("#m-card").clientWidth * 0.6;
    while (maxW > 0 && t.scrollWidth > maxW && size > 5) { size *= 0.94; t.style.fontSize = `${size}cqh`; }
    $("#m-sum-cut").textContent = S.montage.manual
      ? `coupes à la main · présentation ${S.montage.intro_max} s`
      : `avant ${S.montage.margin_before} s · après ${S.montage.margin_after} s · présentation ${S.montage.intro_max} s`
        + (S.montage.car_cut ? " · coupe sur la voiture" : "");
  }

  function moveClip(from, to) {
    if (to < 0 || to >= M.clips.length || from === to) return;
    const [c] = M.clips.splice(from, 1);
    M.clips.splice(to, 0, c);
    renderMontage();
  }

  const CAR_HINT = "Le clip s'ouvre dès que la voiture apparaît et se ferme quand elle a disparu, et non quand le numéro devient lisible. Un peu plus long à préparer.";

  function bindMontage() {
    for (const el of $$("[data-meta]")) {
      const k = el.dataset.meta;
      if (k in S.montage) el.value = S.montage[k];
      el.addEventListener("input", () => {
        if (k in S.montage) { S.montage[k] = el.value; saveSoon(); }
        renderCard();
      });
    }
    for (const r of $$('input[name="m-mode"]')) {
      r.checked = r.value === (S.montage.mode || "rapide");
      r.addEventListener("change", () => { if (r.checked) { S.montage.mode = r.value; saveSoon(); } });
    }
    for (const el of $$("[data-mset]")) {
      el.value = S.montage[el.dataset.mset];
      el.addEventListener("input", () => {
        S.montage[el.dataset.mset] = el.value;
        saveSoon();
        if (S.montage.manual) renderMontage(); else renderCard();   // coupes auto recalculées
      });
    }
    $("#m-car").checked = !!S.montage.car_cut;
    $("#m-car").addEventListener("change", (ev) => {
      S.montage.car_cut = ev.target.checked;
      saveSoon();
      M.win = {};   // fenêtres recalculées avec ou sans le suivi de la voiture
      if (S.montage.manual) loadCuts(); else renderMontage();
    });
    $("#m-manual").checked = !!S.montage.manual;
    $("#m-manual").addEventListener("change", (ev) => {
      S.montage.manual = ev.target.checked;
      saveSoon();
      if (S.montage.manual) loadCuts(); else renderMontage();
    });
    if (S.montage.logo) api.montage_logo_preview(S.montage.logo).then((src) => { M.logoSrc = src; if (!src) S.montage.logo = ""; renderCard(); });

    $("#m-number").addEventListener("change", (ev) => { if (ev.target.value) loadMontageFolder(ev.target.value); });
    $("#m-pick").addEventListener("click", async () => {
      const p = await api.montage_pick_folder(M.folder || S.output_dir || "");
      if (p) loadMontageFolder(p);
    });
    $("#m-restore").addEventListener("click", () => { M.clips = M.all.slice(); renderMontage(); });
    $("#m-out").addEventListener("input", renderMontage);
    $("#m-out-pick").addEventListener("click", async () => {
      const p = await api.montage_pick_output($("#m-out").value);
      if (p) { $("#m-out").value = p; renderMontage(); }
    });
    $("#m-logo").addEventListener("click", async () => {
      const res = await api.montage_pick_logo();
      if (!res) return;
      if (res.error) { $("#m-err").textContent = res.error; return; }
      S.montage.logo = res.path;
      S.montage.logo_name = res.name;
      M.logoSrc = res.preview;
      saveSoon();
      renderCard();
    });
    $("#m-logo-x").addEventListener("click", () => { S.montage.logo = ""; S.montage.logo_name = ""; saveSoon(); renderCard(); });
    $("#v-mount").addEventListener("click", () => mountNumber(V.folder));

    const list = $("#m-list");
    // Frises des coupes à la main : poignées glissées, clic sur la frise, flèches.
    let drag = null;
    const timeAt = (bar, x, i) => {
      const r = bar.getBoundingClientRect();
      return Math.max(0, Math.min(1, (x - r.left) / r.width)) * (M.win[M.clips[i].path].duration || 0);
    };
    list.addEventListener("pointerdown", (ev) => {
      const bar = ev.target.closest(".m-tl-bar");
      if (!bar || M.running || bar.closest(".m-tl.loading")) return;
      const li = bar.closest(".m-item"), i = +li.dataset.i;
      let h = ev.target.closest(".m-tl-h");
      const t = timeAt(bar, ev.clientX, i);
      if (!h) {   // clic sur la frise : la poignée la plus proche y va
        const cut = cutOf(M.clips[i], i);
        h = bar.querySelector(`[data-h="${Math.abs(t - cut.start) <= Math.abs(t - cut.end) ? "start" : "end"}"]`);
        setCut(i, h.dataset.h, t);
      }
      ev.preventDefault();
      li.draggable = false;   // pas de glisser-déposer du clip pendant le réglage
      drag = { bar, i, which: h.dataset.h, li };
      bar.setPointerCapture(ev.pointerId);
      h.focus({ preventScroll: true });
    });
    list.addEventListener("pointermove", (ev) => { if (drag) setCut(drag.i, drag.which, timeAt(drag.bar, ev.clientX, drag.i)); });
    const endDrag = () => { if (drag) { drag.li.draggable = !M.running; drag = null; } };
    list.addEventListener("pointerup", endDrag);
    list.addEventListener("pointercancel", endDrag);
    list.addEventListener("keydown", (ev) => {
      const h = ev.target.closest(".m-tl-h");
      if (!h || M.running || (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight")) return;
      ev.preventDefault();
      const i = +h.closest(".m-item").dataset.i, cut = cutOf(M.clips[i], i);
      const step = (ev.shiftKey ? 1 : 0.1) * (ev.key === "ArrowLeft" ? -1 : 1);
      setCut(i, h.dataset.h, cut[h.dataset.h] + step);
    });
    list.addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-act]");
      if (!b || M.running) return;
      const i = +b.closest(".m-item").dataset.i;
      if (b.dataset.act === "reset-cut") { delete M.cuts[M.clips[i].path]; renderMontage(); return; }
      if (b.dataset.act === "up") moveClip(i, i - 1);
      else if (b.dataset.act === "down") moveClip(i, i + 1);
      else { M.clips.splice(i, 1); renderMontage(); }
    });
    let dragFrom = null;
    list.addEventListener("dragstart", (ev) => {
      const li = ev.target.closest(".m-item");
      if (!li) return;
      dragFrom = +li.dataset.i;
      li.classList.add("dragging");
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", String(dragFrom));
    });
    list.addEventListener("dragover", (ev) => {
      const li = ev.target.closest(".m-item");
      if (dragFrom === null || !li) return;
      ev.preventDefault();
      $$(".m-item.over").forEach((x) => x.classList.remove("over"));
      li.classList.add("over");
    });
    list.addEventListener("drop", (ev) => {
      const li = ev.target.closest(".m-item");
      if (dragFrom === null || !li) return;
      ev.preventDefault();
      moveClip(dragFrom, +li.dataset.i);
      dragFrom = null;
    });
    list.addEventListener("dragend", () => {
      dragFrom = null;
      $$(".m-item").forEach((x) => x.classList.remove("over", "dragging"));
    });

    $("#m-go").addEventListener("click", startMontage);
    $("#m-stop").addEventListener("click", () => { api.stop(); $("#m-stop").disabled = true; $("#m-status").textContent = "Arrêt demandé…"; });
    $("#m-open").addEventListener("click", () => api.open_folder(M.output));
    $("#m-reveal").addEventListener("click", () => api.reveal(M.output));
  }

  async function startMontage() {
    $("#m-err").textContent = "";
    const meta = {};
    for (const el of $$("[data-meta]")) meta[el.dataset.meta] = el.value.trim();
    meta.logo = S.montage.logo || "";
    M.output = $("#m-out").value.trim();
    const cuts = S.montage.manual ? M.clips.map((c, i) => {
      const cut = cutOf(c, i), w = M.win[c.path];
      return cut ? { start: cut.start, end: cut.end, arrival: w ? w.arrival : null } : null;
    }) : null;
    const res = await api.start_montage({ clips: M.clips.map((c) => c.path), metadata: meta, output: M.output,
      margin_before: S.montage.margin_before, margin_after: S.montage.margin_after,
      intro_max: S.montage.intro_max, mode: S.montage.mode || "rapide", cuts, car_cut: !!S.montage.car_cut });
    if (res.error) { $("#m-err").textContent = res.error; return; }
    M.running = true;
    running = true;
    runKind = "montage";
    document.body.classList.add("busy");
    $("#side-run").hidden = false;
    $("#side-run-t").textContent = "Montage en cours";
    $("#m-run").hidden = false;
    $("#m-done").hidden = true;
    $("#m-log").replaceChildren();
    $("#m-bar").style.width = "0%";
    $("#m-status").textContent = "Chargement du modèle…";
    $("#m-stop").disabled = false;
    renderMontage();
    montagePoll();
  }

  async function montagePoll() {
    const res = await api.poll();
    $("#m-timer").textContent = clock(res.elapsed || 0);
    const frag = document.createDocumentFragment();
    let done = false;
    for (const e of res.events) {
      const line = (t, cls) => { const li = document.createElement("li"); li.textContent = t; if (cls) li.className = cls; frag.appendChild(li); };
      if (e.type === "auto_start") $("#m-status").textContent = `${e.total} clip(s) à analyser`;
      else if (e.type === "auto_step") {
        if (e.index && e.total) {
          $("#m-bar").style.width = `${((e.index - 0.5) / (e.total + 1)) * 100}%`;
          $("#m-status").textContent = `Clip ${e.index} / ${e.total} : passage de la voiture, puis découpe`;
        } else if (/Assemblage/.test(e.message || "")) {
          $("#m-bar").style.width = `${(M.clips.length / (M.clips.length + 1)) * 100}%`;
          $("#m-status").textContent = "Assemblage final…";
        }
        line(e.message || "", /échec|non détectée/.test(e.message || "") ? "doubt" : "");
      } else if (e.type === "auto_done") {
        $("#m-bar").style.width = "100%";
        $("#m-status").textContent = e.ok ? "Montage terminé." : "L'assemblage a échoué.";
        $("#m-done").hidden = !e.ok;
        if (e.ok) M.output = e.output;
      } else if (e.type === "auto_stopped") { $("#m-status").textContent = "Montage arrêté."; line("Arrêté.", "doubt"); }
      else if (e.type === "montage_error") { $("#m-err").textContent = e.message || "Erreur"; line(e.message || "", "bad"); }
      else if (e.type === "fatal") { $("#m-err").textContent = e.error || "Erreur"; line(e.error || "", "bad"); }
      else if (e.type === "all_done") done = true;
    }
    const log = $("#m-log");
    log.appendChild(frag);
    log.scrollTop = log.scrollHeight;
    if (done || (!res.running && !res.events.length)) {
      M.running = false;
      running = false;
      document.body.classList.remove("busy");
      $("#side-run").hidden = true;
      $("#m-stop").disabled = true;
      renderMontage();
      checkReports();
      return;
    }
    setTimeout(montagePoll, POLL_MS);
  }

  // ── Visite guidée ──────────────────────────────────────────────────────
  // Chaque étape éclaire une zone de la page (le reste est grisé) et
  // l'explique ; lancée la première fois qu'on ouvre une page, puis avec « ? ».
  const k = (t) => `<kbd>${t}</kbd>`;
  const TOURS = {
    tri: [
      { el: ["#sec-files"], h: "Commence ici", p: "Deux dossiers suffisent pour trier : celui des vidéos, et celui où Lincea rangera le résultat." },
      { el: ["#in-dir"], up: ".fld", h: "Le dossier à trier", p: "« Parcourir » et choisis le dossier de la carte SD ou du disque. Lincea compte les fichiers trouvés, sous-dossiers compris." },
      { el: ["#out-dir"], up: ".fld", h: "Le dossier de sortie", p: "Un dossier par numéro y sera créé, plus « À vérifier » pour les cas douteux et « Sans résultat »." },
      { el: ["#sec-list"], h: "La liste des engagés", p: "Facultative mais très efficace : avec la liste officielle, Lincea confirme tout seul les bons numéros." },
      { el: ["#sec-options", "#multi-box", "#adv-box", "#sec-review"], h: "Les options", p: "Caméra fixe avec plusieurs voitures, réglages fins, relecture par l'IA. Les valeurs par défaut conviennent la plupart du temps." },
      { el: ["#ready", ".settings .actions"], h: "Lancer le tri", p: "Les points verts montrent ce qui est prêt. Un clic sur « Lancer le tri », et c'est parti." },
      { el: ["#run"], h: "Le suivi en direct", p: "Progression, compteurs et journal. À la fin, un récapitulatif te propose de passer à la vérification." },
      { el: ["#tour-btn"], pad: 6, h: "Revoir la visite", p: "Ce bouton relance la visite de la page où tu es, quand tu veux." },
    ],
    "verifier-start": [
      { el: [".ves-in"], h: "Vérifier un tri", p: "Ouvre le dossier de sortie d'un tri : Lincea t'emmène directement sur les fichiers à vérifier." },
      { el: ["#tour-btn"], pad: 6, h: "Une fois le dossier ouvert", p: "Clique « ? » pour découvrir les gestes rapides de la vérification." },
    ],
    verifier: [
      { el: [".v-tree"], h: "Les dossiers", p: `« À vérifier », en orange, contient ce que Lincea n'a pas su trancher. ${k("↑")} ${k("↓")} passent d'un dossier à l'autre.` },
      { el: [".v-files"], h: "Les fichiers", p: `Chaque vignette montre la zone du numéro lue par Lincea. ${k("←")} ${k("→")} passent d'un fichier à l'autre.` },
      { el: ["#v-media"], h: "La vidéo", p: `Elle se lance toute seule. ${k("Espace")} pour la pause, ${k("⇧")} ${k("←")} ${k("→")} pour reculer ou avancer de 2 s.` },
      { el: [".v-act"], h: "Corriger en un geste", p: `Bon numéro : ${k("C")}. Sinon tape le numéro, ou un nom de dossier comme 09TRD, puis ${k("Entrée")}. Pas de voiture : ${k("N")}. Une erreur ? « Annuler » juste après.` },
      { el: ["#v-todo"], pad: 6, h: "Le compteur", p: "Il descend à chaque fichier vérifié, jusqu'à « Tout est vérifié »." },
    ],
    montage: [
      { el: [".m-src"], h: "Choisis le numéro", p: "Les numéros du dernier tri sont proposés ; « Autre dossier » pour des rushes rangés ailleurs." },
      { el: [".m-list"], h: "L'ordre des clips", p: "Fais glisser les clips pour les réordonner. Le premier ouvre le film ; × retire un clip sans supprimer le fichier." },
      { el: ["#m-card"], h: "La carte de présentation", p: "Elle s'affiche sur le début du premier clip, en attendant la voiture. L'aperçu montre le rendu exact." },
      { el: ["#m-fields"], h: "Les informations", p: "Rallye, date, monteur et logo sont gardés d'un numéro à l'autre ; pilote et copilote changent à chaque film." },
      { el: ["#m-cut"], h: "La découpe", p: "Chaque clip est coupé au passage de la voiture, avec une marge avant et après." },
      { el: ["#m-out"], up: ".frag", h: "Créer le film", p: "Le film est enregistré dans _MONTAGES du tri. « Créer le montage » et suis l'avancement juste en dessous." },
    ],
    aide: [
      { el: [".help-steps"], h: "Les trois étapes", p: "Trier, vérifier, monter : chaque carte t'emmène sur la bonne page." },
      { el: [".help-grid"], h: "Dossiers et raccourcis", p: "Ce que contient chaque dossier de sortie, et tous les raccourcis clavier." },
      { el: [".faq-list"], h: "Questions fréquentes", p: "Les réponses aux questions qu'on se pose le plus souvent." },
    ],
  };
  const T = { steps: [], i: 0, key: null };

  function currentPage() {
    const p = $$(".main > .page").find((x) => !x.hidden);
    return p ? p.id.replace("page-", "") : "tri";
  }

  function tourKey(page) {
    if (page === "verifier") return $("#v-main").hidden ? "verifier-start" : "verifier";
    if (page === "montage" && !$("#m-locked").hidden) return null;
    return page;
  }

  function autoTour(page) {
    const key = tourKey(page);
    if (!key || !S.tours_seen || S.tours_seen[key] || !$("#tour").hidden || document.body.dataset.view !== "app") return;
    setTimeout(() => {
      if (currentPage() === page && tourKey(page) === key && $("#tour").hidden && !$("#recap").open) startTour(key);
    }, 450);
  }

  function visible(el) {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function stepTargets(step) {
    return step.el.map((sel) => {
      const el = $(sel);
      return el && step.up ? el.closest(step.up) : el;
    }).filter(visible);
  }

  function startTour(key) {
    key = key || tourKey(currentPage());
    if (!key || !TOURS[key]) return;
    T.key = key;
    T.steps = TOURS[key].filter((st) => stepTargets(st).length);
    if (!T.steps.length) return;
    S.tours_seen = { ...(S.tours_seen || {}), [key]: true };
    saveSoon();
    T.i = 0;
    pauseMedia();
    $("#tour").hidden = false;
    document.body.classList.add("touring");
    $("#tour-dots").replaceChildren(...T.steps.map(() => document.createElement("i")));
    const pop = $("#tour-pop");
    pop.classList.add("enter");
    showStep(true);
    requestAnimationFrame(() => pop.classList.remove("enter"));
  }

  function endTour() {
    $("#tour").hidden = true;
    document.body.classList.remove("touring");
  }

  function showStep(first) {
    const st = T.steps[T.i];
    const els = stepTargets(st);
    if (!els.length) { T.i < T.steps.length - 1 ? (T.i++, showStep()) : endTour(); return; }
    els[0].scrollIntoView({ block: els.length > 1 ? "start" : "nearest" });
    const hole = $("#tour-hole");
    if (first) hole.style.transition = "none";
    placeTour(els, st.pad ?? 8);
    if (first) { void hole.offsetWidth; hole.style.transition = ""; }
    $("#tour-n").textContent = `Étape ${T.i + 1} sur ${T.steps.length}`;
    $("#tour-h").textContent = st.h;
    $("#tour-p").innerHTML = st.p;
    $$("#tour-dots i").forEach((d, j) => d.classList.toggle("on", j === T.i));
    $("#tour-prev").hidden = T.i === 0;
    $("#tour-next").textContent = T.i === T.steps.length - 1 ? "Terminer" : "Suivant";
    $("#tour-next").focus({ preventScroll: true });
  }

  // Partie réellement visible d'un élément : coupée par les zones qui défilent.
  function visibleRect(el) {
    let { top, left, right, bottom } = el.getBoundingClientRect();
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const o = getComputedStyle(p).overflowY;
      if (o === "auto" || o === "scroll" || o === "hidden") {
        const r = p.getBoundingClientRect();
        top = Math.max(top, r.top); left = Math.max(left, r.left);
        right = Math.min(right, r.right); bottom = Math.min(bottom, r.bottom);
      }
    }
    return bottom - top > 4 && right - left > 4 ? { top, left, right, bottom } : null;
  }

  function placeTour(els, pad) {
    const vw = innerWidth, vh = innerHeight, m = 10;
    let top = Infinity, left = Infinity, right = -Infinity, bottom = -Infinity;
    for (const el of els) {
      const r = visibleRect(el);
      if (!r) continue;
      top = Math.min(top, r.top); left = Math.min(left, r.left);
      right = Math.max(right, r.right); bottom = Math.max(bottom, r.bottom);
    }
    if (top === Infinity) { const r = els[0].getBoundingClientRect(); ({ top, left, right, bottom } = r); }
    top = Math.max(m, top - pad); left = Math.max(m, left - pad);
    right = Math.min(vw - m, right + pad); bottom = Math.min(vh - m, bottom + pad);
    Object.assign($("#tour-hole").style, { top: `${top}px`, left: `${left}px`, width: `${right - left}px`, height: `${bottom - top}px` });

    const pop = $("#tour-pop");
    const pw = pop.offsetWidth, ph = pop.offsetHeight, gap = 16;
    let x, y;
    if (right + gap + pw <= vw - m) { x = right + gap; y = top; }
    else if (left - gap - pw >= m) { x = left - gap - pw; y = top; }
    else if (bottom + gap + ph <= vh - m) { x = left; y = bottom + gap; }
    else if (top - gap - ph >= m) { x = left; y = top - gap - ph; }
    else { x = (vw - pw) / 2; y = vh - ph - 24; }
    pop.style.left = `${Math.max(m, Math.min(vw - pw - m, x))}px`;
    pop.style.top = `${Math.max(m, Math.min(vh - ph - m, y))}px`;
  }

  function bindTour() {
    $("#tour-btn").addEventListener("click", () => ($("#tour").hidden ? startTour() : endTour()));
    $("#tour-next").addEventListener("click", () => { if (T.i < T.steps.length - 1) { T.i++; showStep(); } else endTour(); });
    $("#tour-prev").addEventListener("click", () => { if (T.i > 0) { T.i--; showStep(); } });
    $("#tour-skip").addEventListener("click", endTour);
    addEventListener("resize", () => { if (!$("#tour").hidden) showStep(); });
    // Pendant la visite, le clavier ne pilote qu'elle (pas les raccourcis des pages).
    addEventListener("keydown", (ev) => {
      if ($("#tour").hidden) return;
      ev.stopImmediatePropagation();
      if (ev.key === "Escape") { ev.preventDefault(); endTour(); }
      else if (ev.key === "ArrowRight" || ev.key === "Enter") { ev.preventDefault(); $("#tour-next").click(); }
      else if (ev.key === "ArrowLeft") { ev.preventDefault(); $("#tour-prev").click(); }
    }, true);
  }

  // ── Signaler un problème / rapports d'erreur ───────────────────────────
  // Rien ne part sans l'accord de l'utilisateur (case non cochée par défaut) ;
  // une erreur ou un plantage est montré avant envoi, sauf envoi automatique.
  let R = { consent: false, auto: false, queued: 0, pending: [] };
  let rCat = "probleme";
  let rPreviewTimer = null;
  let rShots = [];               // captures ajoutées : { id, thumb, size, width, height }
  const MAX_SHOTS = 3;
  const SHOT_WIDTH = 1920;

  function renderReports(st) {
    if (st) R = st;
    $("#r-ok").checked = R.consent;
    $("#r-beta").hidden = $("#crash-beta").hidden = !R.beta_discord;   // TEMPORAIRE (bêta)
    $("#r-auto").checked = R.auto;
    $("#r-auto").disabled = !R.consent;
    $("#r-auto").closest("label").classList.toggle("off", !R.consent);
    $("#r-need").hidden = R.consent;
    $("#r-send").disabled = !R.consent;
    const n = R.queued;
    $("#r-queue").textContent = n ? `${n} rapport${n > 1 ? "s" : ""} en attente d'envoi : ${n > 1 ? "ils partiront" : "il partira"} dès que la connexion le permet.` : "";
    const badge = $("#nav-report-badge");
    badge.hidden = !R.pending.length;
    badge.textContent = String(R.pending.length);
  }

  function reportForm() {
    return { category: rCat, message: $("#r-msg").value, attach_log: $("#r-attach").checked, page: currentPage(),
             images: rShots.map((x) => x.id) };
  }

  const ko = (n) => `${Math.max(1, Math.round(n / 1024))} Ko`;

  function shotItem(x, removable) {
    const li = document.createElement("li");
    const img = document.createElement("img");
    img.src = x.thumb;
    img.alt = `Capture ${x.width} × ${x.height}`;
    const meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = `${x.width}×${x.height} · ${ko(x.size)}`;
    li.append(img, meta);
    if (removable) {
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "rm";
      rm.title = "Retirer cette capture";
      rm.setAttribute("aria-label", "Retirer cette capture");
      rm.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-x"/></svg>';
      rm.addEventListener("click", () => removeShot(x.id));
      li.append(rm);
    }
    return li;
  }

  function renderShots() {
    $("#r-shots").replaceChildren(...rShots.map((x) => shotItem(x, true)));
    $("#r-shots-warn").hidden = !rShots.length;
    $("#r-drop").classList.toggle("full", rShots.length >= MAX_SHOTS);
  }

  /** Image du presse-papiers, glissée ou choisie : réduite ici (1920 px de large au
   *  plus) pour un passage léger vers Python, qui l'enregistre en JPEG ~80 (1,5 Mo max). */
  async function addShotFile(file) {
    const err = $("#r-shots-err");
    if (rShots.length >= MAX_SHOTS) { err.textContent = `${MAX_SHOTS} captures au plus : retires-en une d'abord.`; return; }
    if (!file || !/^image\//.test(file.type)) { err.textContent = "Seules les images sont acceptées (PNG, JPEG, WebP)."; return; }
    err.textContent = "";
    let dataUrl;
    try {
      dataUrl = await shrinkImage(file);
    } catch (e) {
      err.textContent = "Cette image n'a pas pu être lue.";
      return;
    }
    const res = await api.report_add_image(dataUrl);
    if (res.error) { err.textContent = res.error; return; }
    rShots.push(res.image);
    renderShots();
    refreshPreview();
  }

  async function shrinkImage(file) {
    const url = URL.createObjectURL(file);
    try {
      const img = await new Promise((resolve, reject) => {
        const i = new Image();
        i.onload = () => resolve(i);
        i.onerror = reject;
        i.src = url;
      });
      const scale = Math.min(1, SHOT_WIDTH / img.naturalWidth);
      const c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(img.naturalWidth * scale));
      c.height = Math.max(1, Math.round(img.naturalHeight * scale));
      const g = c.getContext("2d");
      g.fillStyle = "#fff";            // transparence (PNG) : fond blanc, comme le JPEG final
      g.fillRect(0, 0, c.width, c.height);
      g.drawImage(img, 0, 0, c.width, c.height);
      return c.toDataURL("image/jpeg", 0.92);
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  async function addShotFiles(files) {
    for (const f of [...files].filter((x) => /^image\//.test(x.type))) await addShotFile(f);
  }

  async function removeShot(id) {
    await api.report_remove_image(id);
    rShots = rShots.filter((x) => x.id !== id);
    $("#r-shots-err").textContent = "";
    renderShots();
    refreshPreview();
  }

  // Toujours calculé (taille totale à vérifier) ; affiché quand l'aperçu est ouvert.
  async function refreshPreview() {
    const res = await api.report_preview(reportForm());
    $("#r-pre").textContent = res.json || "";
    $("#r-pre-att").textContent = res.attachment
      ? `Journal joint : ${res.attachment.name} (${ko(res.attachment.size)}, texte nettoyé).`
      : "Aucun journal joint.";
    const shots = res.images || [];
    $("#r-pre-shots").replaceChildren(...shots.map((x) => shotItem(x, false)));
    $("#r-pre-size").textContent = `${shots.length ? `${shots.length} capture${shots.length > 1 ? "s" : ""} (JPEG, 1920 px de large au plus). ` : "Aucune capture. "}Envoi total : ${ko(res.total || 0)} sur 4 Mo au plus.`;
    $("#r-too-big").textContent = res.too_big ? res.too_big_message : "";
    $("#r-send").disabled = !R.consent || !!res.too_big;
  }

  function setResult(el, res) {
    el.className = `r-result ${res.status === "sent" ? "ok" : res.status === "retry" ? "wait" : "err"}`;
    el.textContent = res.message || "";
  }

  async function reportEnter() {
    renderReports(await api.report_status());
    rShots = (await api.report_images()).images || [];
    renderShots();
    if (R.pending.length) showPending();
  }

  async function checkReports() {
    renderReports(await api.report_status());
    showPending();
  }

  function bindReports() {
    $$("#r-form .seg button").forEach((b) => b.addEventListener("click", () => {
      rCat = b.dataset.cat;
      $$("#r-form .seg button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      $("#r-msg").placeholder = rCat === "suggestion" ? "Ex. : pouvoir renommer un dossier de numéro depuis Vérifier." : "Ex. : le tri s'arrête à la vidéo 12, avec le message « … ».";
      $("#r-msg").previousElementSibling.textContent = rCat === "suggestion" ? "Ton idée" : "Que s'est-il passé ?";
      refreshPreview();
    }));
    $("#r-msg").addEventListener("input", () => { clearTimeout(rPreviewTimer); rPreviewTimer = setTimeout(refreshPreview, 400); });
    $("#r-attach").addEventListener("change", refreshPreview);
    // Captures : coller (⌘V / Ctrl+V n'importe où sur la page), glisser-déposer, ou choisir.
    document.addEventListener("paste", (ev) => {
      if (currentPage() !== "signaler" || document.body.dataset.view !== "app") return;
      const files = [...(ev.clipboardData ? ev.clipboardData.items : [])]
        .filter((it) => it.kind === "file" && /^image\//.test(it.type)).map((it) => it.getAsFile()).filter(Boolean);
      if (!files.length) return;                 // du texte : collage normal
      ev.preventDefault();
      addShotFiles(files);
    });
    const drop = $("#r-drop");
    const form = $("#r-form");
    form.addEventListener("dragover", (ev) => {
      if (![...ev.dataTransfer.types].includes("Files")) return;
      ev.preventDefault();
      drop.classList.add("over");
    });
    form.addEventListener("dragleave", (ev) => { if (!form.contains(ev.relatedTarget)) drop.classList.remove("over"); });
    form.addEventListener("drop", (ev) => {
      if (!ev.dataTransfer.files.length) return;
      ev.preventDefault();
      drop.classList.remove("over");
      addShotFiles(ev.dataTransfer.files);
    });
    $("#r-pick").addEventListener("click", () => $("#r-file").click());
    $("#r-file").addEventListener("change", async (ev) => {
      await addShotFiles(ev.target.files);
      ev.target.value = "";
    });
    $("#r-preview").addEventListener("toggle", refreshPreview);
    $("#r-ok").addEventListener("change", async (ev) => {
      renderReports(await api.report_set_consent(ev.target.checked));
    });
    $("#r-auto").addEventListener("change", async (ev) => {
      renderReports(await api.report_set_auto(ev.target.checked));
    });
    $("#r-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const out = $("#r-result");
      if (!$("#r-msg").value.trim()) { setResult(out, { status: "rejected", message: "Décris le problème en quelques mots." }); $("#r-msg").focus(); return; }
      const btn = $("#r-send");
      btn.disabled = true;
      btn.textContent = "Envoi…";
      const res = await api.report_send(reportForm());
      btn.textContent = "Envoyer";
      setResult(out, res);
      if (res.status === "sent" || res.status === "retry") {
        $("#r-msg").value = "";
        $("#r-attach").checked = false;
        $("#r-preview").open = false;
        rShots = [];
        renderShots();
        $("#r-too-big").textContent = "";
      }
      renderReports(await api.report_status());
    });

    const yes = $("#crash-yes");
    $("#crash-ok").addEventListener("change", () => { yes.disabled = !$("#crash-ok").checked; });
    $("#crash-no").addEventListener("click", async () => {
      const item = $("#crash").item;
      $("#crash").close();
      if (item) renderReports((await api.report_decide(item.id, false)).reports);
      setTimeout(showPending, 300);
    });
    $("#crash").addEventListener("cancel", (ev) => { ev.preventDefault(); $("#crash-no").click(); });
    $("#crash form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const d = $("#crash");
      if (!d.item) { d.close(); setTimeout(showPending, 300); return; }   // « Fermer » après l'envoi
      yes.disabled = true;
      if (!R.consent) renderReports(await api.report_set_consent(true));
      if ($("#crash-auto").checked) renderReports(await api.report_set_auto(true));
      const res = await api.report_decide(d.item.id, true);
      renderReports(res.reports);
      d.item = null;
      $("#crash-opts").hidden = true;
      $("#crash-no").hidden = true;
      setResult($("#crash-result"), res);
      yes.textContent = "Fermer";
      yes.disabled = false;
      yes.focus();
    });
  }

  /** Montre la prochaine erreur ou le prochain plantage en attente d'une décision. */
  function showPending(tries = 0) {
    const item = R.pending[0];
    const d = $("#crash");
    if (!item || d.open || document.body.dataset.view !== "app") return;
    if (running || $("#ask").open || $("#recap").open || !$("#tour").hidden) {
      if (tries < 20) setTimeout(() => showPending(tries + 1), 3000);
      return;
    }
    d.item = item;
    const crash = item.kind === "crash";
    $("#crash-h").textContent = crash ? "Lincea s'est arrêté de façon inattendue" : "Une erreur a interrompu le traitement";
    const times = item.occurrences > 1 ? ` (survenu ${item.occurrences} fois)` : "";
    $("#crash-p").textContent = (crash ? `Lors de la dernière utilisation, une erreur a fermé l'application${times}.` : `Le traitement s'est arrêté sur une erreur${times}.`) +
      " Envoyer le rapport nous aide à la corriger.";
    $("#crash-msg").textContent = item.title;
    $("#crash-pre").textContent = item.preview;
    $("#crash-opts").hidden = false;
    $("#crash-ok-l").hidden = R.consent;
    $("#crash-ok").checked = false;
    $("#crash-auto").checked = false;
    $("#crash-result").textContent = "";
    $("#crash-no").hidden = false;
    const yes = $("#crash-yes");
    yes.textContent = "Envoyer le rapport";
    yes.disabled = !R.consent;
    pauseMedia();
    d.showModal();
    $("#crash-no").focus();
  }

  // Erreurs JavaScript non gérées (et appels Python qui ont échoué) : en file,
  // montrées ensuite comme les autres. Une seule fois par message et par session.
  const uiErrors = new Set();
  function reportUiError(message, stack) {
    if (!api || !api.report_ui_error || !message) return;
    const key = String(message).slice(0, 200);
    if (uiErrors.has(key) || uiErrors.size >= 20) return;
    uiErrors.add(key);
    Promise.resolve(api.report_ui_error(String(message), String(stack || "")))
      .then((st) => { if (st) renderReports(st); }).catch(() => {});
  }
  addEventListener("error", (ev) => reportUiError(ev.message, ev.error && ev.error.stack));
  addEventListener("unhandledrejection", (ev) => {
    const r = ev.reason;
    reportUiError(r && r.message ? r.message : String(r), r && r.stack);
  });

  // ── Formats ────────────────────────────────────────────────────────────
  function clock(sec) {
    sec = Math.max(0, Math.floor(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const mm = String(m).padStart(2, "0"), ss = String(s).padStart(2, "0");
    return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function human(sec) {
    sec = Math.max(0, Math.round(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    if (h) return `${h} h ${String(m).padStart(2, "0")} min`;
    if (m) return `${m} min ${String(s).padStart(2, "0")} s`;
    return `${s} s`;
  }
})();
