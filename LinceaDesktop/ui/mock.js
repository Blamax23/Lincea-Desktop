/* Fausse API pour travailler le rendu dans un navigateur (index.html?mock).
   ?mock&login affiche l'écran de connexion. Jamais chargée dans l'app. */
(() => {
  const q = new URLSearchParams(location.search);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  let cutSet = null;
  let queue = [];
  let running = false;
  let t0 = 0;
  let stopped = false;
  const lic = { valid: true, email: "maxime@exemple.fr", plan: "studio", days_left: 12, features: ["tri", "montage"] };

  async function simulate(mode) {
    const unit = mode === "photo" ? "IMG_" : "C1";
    const files = Array.from({ length: 14 }, (_, i) => `${unit}${String(100 + i).padStart(3, "0")}.${mode === "photo" ? "JPG" : "MP4"}`);
    const push = (e) => queue.push(e);
    push({ type: "info", message: "Moteur selectionne: rallye" });
    push({ type: "info", message: "Chargement YOLO..." });
    await wait(500);
    push({ type: "info", message: "YOLO tourne sur : GPU Apple (MPS)" });
    push({ type: "info", message: "Chargement OCR..." });
    await wait(500);
    push({ type: "scan_done", total_videos: files.length });
    const summary = { total: files.length, success: 0, doubt: 0, no_ocr: 0, errors: 0, processed: 0, stopped: false };
    const nums = ["12", "45", "7", "103", "0A", "88", "21", "64", "5", "17", "9", "230", "41", "3"];
    for (let i = 0; i < files.length; i++) {
      if (stopped) { summary.stopped = true; push({ type: "stopped", message: "Arret demande par l'utilisateur" }); break; }
      push({ type: "video_start", index: i + 1, total: files.length, video_name: files[i] });
      await wait(420);
      const r = i % 7;
      if (r === 3) {
        push({ type: "passage_done", video_name: files[i], timecode: "00h00m04s", number: nums[i], reliable: false });
        push({ type: "video_done", index: i + 1, total: files.length, video_name: files[i], status: "success", number: nums[i], doubt: true });
        summary.success++; summary.doubt++;
      } else if (r === 5) {
        push({ type: "video_done", index: i + 1, total: files.length, video_name: files[i], status: "no_ocr" });
        summary.no_ocr++;
      } else {
        push({ type: "passage_done", video_name: files[i], timecode: "00h00m03s", number: nums[i], reliable: true });
        push({ type: "video_done", index: i + 1, total: files.length, video_name: files[i], status: "success", number: nums[i], doubt: false });
        summary.success++;
      }
      summary.processed++;
    }
    push({ type: "info", message: "Récap écrit : _RECAP.csv" });
    push({ type: "info", message: "Temps par étape : ocr 58 % · apex 29 % · decodage 11 % · image_complete 2 % (+ chargement des modèles 2 s) — détail : _MESURES.json" });
    summary.elapsed_seconds = (performance.now() - t0) / 1000;
    push({ type: "finished", summary });
    push({ type: "all_done" });
    running = false;
  }

  // ── Vérifier : petit système de fichiers en mémoire ──
  const svg = (txt, bg) => "data:image/svg+xml," + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 100"><rect width="160" height="100" fill="${bg}"/><rect x="40" y="22" width="80" height="56" rx="6" fill="#f5f5f0"/><text x="80" y="64" font-family="Arial" font-weight="700" font-size="34" text-anchor="middle" fill="#1c1c1e">${txt}</text></svg>`);
  const scene = (txt) => "data:image/svg+xml," + encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200"><rect width="320" height="200" fill="#6b7f8c"/><rect y="130" width="320" height="70" fill="#7d6e5a"/><rect x="90" y="95" width="150" height="55" rx="12" fill="#c43b2f"/><rect x="140" y="104" width="50" height="30" rx="3" fill="#fff"/><text x="165" y="127" font-family="Arial" font-weight="700" font-size="20" text-anchor="middle">${txt}</text><circle cx="120" cy="152" r="14" fill="#222"/><circle cx="212" cy="152" r="14" fill="#222"/></svg>`);
  const fs = {
    "_A_VERIFIER/12": ["C1203.MP4", "C1210.MP4"],
    "_A_VERIFIER/71": ["C1188.MP4"],
    "_A_VERIFIER/_ILLISIBLE/C1150": ["C1150.MP4"],
    "_SANS_RESULTAT": ["C1100.MP4", "C1101.MP4"],
    "7": ["C1102.MP4", "C1140.MP4", "C1177.MP4"],
    "12": ["C1103.MP4"],
    "45": ["C1104.MP4", "C1129.MP4"],
    "103": ["C1105.MP4"],
    "0A": ["C1099.MP4"],
  };
  const shown = {};
  const nk = (a, b) => a.localeCompare(b, "fr", { numeric: true });
  function node(rel, label) {
    const kids = Object.keys(fs).filter((k) => k.startsWith(rel + "/") && !k.slice(rel.length + 1).includes("/"));
    const sub = [...new Set(Object.keys(fs).filter((k) => k.startsWith(rel + "/")).map((k) => rel + "/" + k.slice(rel.length + 1).split("/")[0]))].sort(nk);
    const children = sub.map((r) => node(r));
    const count = (fs[rel] || []).length;
    void kids;
    return { name: rel.split("/").pop(), label: label || rel.split("/").pop(), rel, count, total: count + children.reduce((t, c) => t + c.total, 0), children };
  }
  function tree() {
    const nums = Object.keys(fs).filter((k) => !k.startsWith("_") && !k.includes("/")).sort(nk);
    const doubt = node("_A_VERIFIER", "À vérifier");
    return { tree: { root: "/Users/maxime/Rallyes/Tri ES1", doubt, nores: node("_SANS_RESULTAT", "Sans résultat"), numbers: nums.map((n) => node(n)), todo: doubt.total, classified: 0 }, numbers: nums };
  }
  function prune() { for (const k of Object.keys(fs)) if (k.startsWith("_A_VERIFIER/") && !fs[k].length) delete fs[k]; }
  function findFile(rel) { const i = rel.lastIndexOf("/"); return [rel.slice(0, i), rel.slice(i + 1)]; }

  const R = { consent: false, auto: false, queued: 0, pending: q.has("crash") ? [{ id: "c1", kind: "crash", occurrences: 2,
    title: "KeyError: 'number'", created: "2026-10-21T08:12:00Z", attach_log: false,
    preview: JSON.stringify({ kind: "crash", message: "KeyError: 'number'\n\nTraceback (most recent call last):\n  File \"~/Lincea/engine.py\", line 812, in decide_passage", error_type: "KeyError", app_version: "dev", platform: "macOS 15.2 arm64", context: { thread: "principal", where: "engine.py:decide_passage" }, consent: { given: true, version: "2026-10" } }, null, 2) }] : [] };
  let shots = [];
  const rep = () => ({ ...R, consent_version: "2026-10", privacy_path: "fr/legal/privacy", pending: [...R.pending] });

  window.LinceaMock = {
    verify_open: async () => tree(),
    verify_pick: async () => tree(),
    verify_tree: async () => tree(),
    verify_files: async (rel) => {
      const parts = rel.split("/");
      const sug = parts.length === 2 && parts[0] === "_A_VERIFIER" && parts[1] !== "_ILLISIBLE" ? parts[1] : null;
      const read = sug || (rel.startsWith("_") ? "?" : parts[0]);
      return { suggested: sug, files: (fs[rel] || []).map((name, i) => {
        const key = rel + name;
        shown[key] = shown[key] || scene(read);
        return { name, rel: `${rel}/${name}`, kind: "video", timecode: `00:00:0${(i % 8) + 2}`,
          thumb: svg(read, "#2a2a2c"), crop_src: rel.startsWith("_SANS") ? null : svg(read, "#3a3a3c"),
          src: "missing.mp4", full_src: shown[key] };
      }) };
    },
    verify_move: async (rel, target) => {
      target = String(target).toUpperCase() === "_SANS_RESULTAT" ? "_SANS_RESULTAT" : String(target).toUpperCase();
      if (/[\/\\:*?"<>|]/.test(target) || target.startsWith("_") && target !== "_SANS_RESULTAT") return { error: "Nom de dossier interdit." };
      const [dir, name] = findFile(rel);
      fs[dir] = fs[dir].filter((n) => n !== name);
      (fs[target] = fs[target] || []).push(name);
      prune();
      return { rel: `${target}/${name}`, folder: target, ...tree() };
    },
    verify_restore: async (rel, folder) => {
      const [dir, name] = findFile(rel);
      fs[dir] = fs[dir].filter((n) => n !== name);
      (fs[folder] = fs[folder] || []).push(name);
      return { rel: `${folder}/${name}`, ...tree() };
    },
    verify_delete: async (rel) => { const [dir, name] = findFile(rel); fs[dir] = fs[dir].filter((n) => n !== name); prune(); return { ok: true, ...tree() }; },
    verify_create: async (name) => { name = name.toUpperCase(); if (fs[name]) return { error: `Le dossier « ${name} » existe déjà.` }; fs[name] = []; return { name, ...tree() }; },
    verify_delete_folder: async (rel) => { delete fs[rel]; return { ok: true, ...tree() }; },
    verify_open_file: async () => true,
    corrections_info: async () => ({ enabled: true, count: 3, path: "/Users/maxime/Lincea_corrections" }),
    open_corrections: async () => true,
    bench_truth: async () => ({ path: "/Users/maxime/Rallyes/Tri ES1/_BANC/verite.csv", files: 42, cars: 45, none: 3, unknown: 0, todo: 2, alerts_count: 1,
      alerts: [{ fichier: "ES1/C0042.MP4", alerte: "encore dans _A_VERIFIER (non vérifié)" }], warnings: [] }),
    bench_pick_run: async () => ({ path: "/Users/maxime/Rallyes/Tri ES1 apex-3", folder: "Tri ES1 apex-3", model: "apex-3", medias: 42, label: "apex-3" }),
    bench_report: async () => ({
      reference: "apex-2", labels: ["apex-2", "apex-3"], files: 42, page: "/Users/maxime/Lincea_benchmarks/x/compte-rendu.html", folder: "/Users/maxime/Lincea_benchmarks/x",
      summary: ["apex-3 par rapport à apex-2 : moins d'erreurs silencieuses (3 → 1), plus de fichiers justes sans intervention (30 → 35) ; temps de tri +12 %. 6 critère(s) en progrès, 1 en recul.",
        "Erreurs de apex-2 corrigées par toi : 6 de lecture, 3 de détection.",
        "apex-3 : corrige 5/6 erreurs de lecture et 1/3 de détection ; 2 nouvelle(s) erreur(s) (détection 1, lecture 0, ambiguës 1)."],
      notes: [],
      scores: {
        headline: [
          { label: "Réussite globale", hint: "fichiers justes sans intervention", values: [{ count: 30, total: 42, pct: 71.4 }, { count: 35, total: 42, pct: 83.3 }] },
          { label: "Fiabilité", hint: "rien de faux n'est passé inaperçu", values: [{ count: 39, total: 42, pct: 92.9 }, { count: 41, total: 42, pct: 97.6 }] },
        ],
        detail: [
          { label: "Voitures : bon numéro, classé fiable", values: [{ count: 31, total: 45, pct: 68.9 }, { count: 37, total: 45, pct: 82.2 }] },
          { label: "Voitures perdues (illisibles ou manquées)", values: [{ count: 6, total: 45, pct: 13.3 }, { count: 3, total: 45, pct: 6.7 }] },
        ],
      },
      table: [
        { label: "Fichiers évalués", cells: [{ text: "42", trend: "", pct: "" }, { text: "42", trend: "", pct: "" }] },
        { label: "Justes sans intervention", cells: [{ text: "30 (71,4 %)", trend: "", pct: "" }, { text: "35 (83,3 %)", trend: "better", pct: "" }] },
        { label: "ERREURS SILENCIEUSES (fichiers)", cells: [{ text: "3", trend: "", pct: "" }, { text: "1", trend: "better", pct: "" }] },
        { label: "Temps de tri (hors chargement)", cells: [{ text: "6 min 10 s", trend: "", pct: "" }, { text: "6 min 54 s", trend: "worse", pct: "+12 %" }] },
      ],
    }),
    bench_open: async () => true,
    cut_open: async (create) => {
      if (!cutSet && !create) return { clips: [], noted: 0 };
      cutSet = cutSet || ["12/C0001.MP4", "12/C0002.MP4", "7/C0455.MP4", "30/C1020.MP4"].map((rel, i) => ({ rel, duration: 12, night: i % 2 === 1, url: "", arrival: null, leave: null, skip: false }));
      return { clips: cutSet, noted: 0 };
    },
    cut_mark: async (rel, arrival, leave, skip, tilt, engine) => {
      const c = cutSet.find((x) => x.rel === rel); Object.assign(c, { arrival, leave, skip, tilt, engine });
      return { clips: cutSet, noted: cutSet.filter((x) => x.skip || (x.arrival != null && x.leave != null)).length };
    },
    cut_evaluate: async () => { await wait(600); const s = (a, b, c, d, e) => ({ clips: 4, cut_in: a, cut_out: b, perfect: c, empty_mean: d, err_median: e });
      return { methods: ["numero", "voiture"], evaluated: 4, noted: 4, page: "/Users/maxime/Lincea_benchmarks/coupes/x",
        all: { numero: s(2, 3, 1, 1.4, 0.9), voiture: s(0, 1, 3, 1.9, 0.3) }, night: { numero: s(1, 2, 0, 1.2, 1.1), voiture: s(0, 1, 1, 2, 0.4) }, day: { numero: s(1, 1, 1, 1.5, 0.7), voiture: s(0, 0, 2, 1.8, 0.2) } }; },
    montage_numbers: async () => Object.keys(fs).filter((k) => !k.startsWith("_") && !k.includes("/")).sort(nk).map((n) => ({ name: n, path: `/Users/maxime/Rallyes/Tri ES1/${n}`, count: fs[n].length })),
    montage_clips: async (path) => { const n = path.split("/").pop(); return { name: n, car_model: true, output: `/Users/maxime/Rallyes/Tri ES1/_MONTAGES/${n}.mp4`, clips: (fs[n] || []).map((name, i) => ({ name, path: `${path}/${name}`, duration: 14 + i * 7, thumb: scene(n) })) }; },
    montage_pick_folder: async () => null,
    montage_windows: async (p) => { await wait(700); return { clips: p.clips.map((path, i) => {
      const [folder, n] = path.split("/").slice(-2); const duration = 14 + Math.max(0, (fs[folder] || []).indexOf(n)) * 7;
      return i === 1 ? { path, duration, arrival: null, leave: null, how: "non détecté" }
        : { path, duration, arrival: 3.2 + i, leave: duration - 3.5, how: i === 2 ? "détecté" : "tri" }; }) }; },
    montage_pick_logo: async () => ({ path: "/x/logo.png", name: "logo-ecurie.png", preview: svg("LOGO", "#c43b2f") }),
    montage_logo_preview: async () => null,
    montage_pick_output: async (c) => c,
    start_montage: async (p) => { queue = []; running = true; t0 = performance.now(); (async () => {
      queue.push({ type: "auto_start", total: p.clips.length });
      for (let i = 0; i < p.clips.length; i++) { queue.push({ type: "auto_step", index: i + 1, total: p.clips.length, message: `Analyse ${i + 1}/${p.clips.length} : ${p.clips[i].split("/").pop()}` }); await wait(900); }
      queue.push({ type: "auto_step", message: "Assemblage final…" }); await wait(700);
      queue.push({ type: "auto_done", ok: true, output: p.output }); queue.push({ type: "all_done" }); running = false; })(); return { ok: true }; },
    reveal: async () => true,
    open_logs: async () => true,
    count_media: async (folder, mode) => (folder ? (mode === "photo" ? 0 : 142) : null),

    // ── Signaler un problème (?crash : un plantage attend une décision) ──
    report_status: async () => rep(),
    report_set_consent: async (g) => { R.consent = !!g; if (!g) { R.auto = false; R.pending = []; } return rep(); },
    report_set_auto: async (on) => { R.auto = !!on && R.consent; return rep(); },
    report_images: async () => ({ images: [...shots] }),
    report_add_image: async (dataUrl) => { if (shots.length >= 3) return { error: "3 captures au plus : retires-en une d'abord." };
      const img = await new Promise((r) => { const i = new Image(); i.onload = () => r(i); i.src = dataUrl; });
      const x = { id: Math.random().toString(16).slice(2).padEnd(32, "0"), thumb: dataUrl, size: Math.round(dataUrl.length * 0.75 * 0.6), width: img.naturalWidth, height: img.naturalHeight };
      shots.push(x); return { image: { ...x } }; },
    report_remove_image: async (id) => { shots = shots.filter((x) => x.id !== id); return { images: [...shots] }; },
    report_preview: async (f) => ({ images: shots.filter((x) => (f.images || []).includes(x.id)).map((x, i) => ({ ...x, name: `capture-${i + 1}.jpg` })),
      total: 2400 + shots.reduce((t, x) => t + x.size, 0) + (f.attach_log ? 182400 : 0), too_big: false, too_big_message: "", json: JSON.stringify({ kind: "feedback", message: f.message || "…", app_version: "dev", platform: "macOS 15.2 arm64",
      context: { category: f.category, page: f.page, license: true }, log_excerpt: "2026-10-21 10:02:11 INFO rallye.desktop: Tri de ~/Rallyes/ES1 …",
      consent: { given: true, version: "2026-10" } }, null, 2), attachment: f.attach_log ? { name: "lincea.log", size: 182400 } : null }),
    report_send: async (f) => { await wait(500); shots = []; if (!R.consent) return { status: "rejected", message: "Donne ton accord pour envoyer des rapports." };
      return q.has("offline") ? { status: "retry", message: "Hors ligne : le rapport partira dès que possible." } : { status: "sent", reference: "R-7F3A2C", message: "Merci, référence R-7F3A2C" }; },
    report_decide: async (id, send) => { R.pending = R.pending.filter((p) => p.id !== id); await wait(300);
      return { ...(send ? { status: "sent", reference: "R-1B9E04", message: "Merci, référence R-1B9E04" } : { status: "dropped" }), reports: rep() }; },
    report_ui_error: async () => rep(),

    bootstrap: async () => ({
      reports: rep(),
      license_required: !q.has("free"),
      benchmark: q.has("free"),
      license: q.has("login") ? { valid: false } : lic,
      demo_login: true,
      first_run: false,
      settings: {
        mode: "video", input_dir: "/Users/maxime/Rallyes/Mont-Blanc 2026/ES1", output_dir: "/Users/maxime/Rallyes/Tri ES1",
        model_file: "apex-2.pt", target_fps: "0", video_output: true, move: false, resume: true,
        startlist_path: "", startlist_name: "", startlist_strict: false,
        adv: { yolo_imgsz: "960", top_k_candidates: "30", yolo_conf: "0.20", ocr_min_confidence: "0.20", sharpness_min: "15", min_distinct_frames: "2" },
        early_accept: false, fast_variants: false, enable_detection: false, debug: false,
        multi_passage: false, passage_gap: "2.0", passage_min_frames: "2", video_margin: "5.0",
        review_after: false, review_model: "",
        tours_seen: q.has("tour") ? {} : { tri: true, verifier: true, "verifier-start": true, montage: true, aide: true },
        montage: { rallye: "Rallye du Mont-Blanc", date: "12 septembre 2026", monteur: "Maxime", logo: "", logo_name: "",
          margin_before: "2", margin_after: "2", intro_max: "7", manual: q.has("manuel"), car_cut: true, mode: "rapide" },
      },
      models: [{ file: "apex-2.pt", label: "Apex 2" }, { file: "apex-2-nano.pt", label: "Apex 2 Nano" }],
      ai_models: ["Gemini 2.5 Flash", "Gemini 2.5 Pro"],
      ai_default: "Gemini 2.5 Flash",
      has_ai_key: true,
      presets: ["Rapide", "Équilibré", "Précis"],
      site_url: "https://lincea.app",
      platform: "darwin",
    }),
    machine: async () => { await wait(300); return { gpu: "mps", preset: "Équilibré", why: "GPU Apple MPS détecté", ram_gb: 16, preset_values: { yolo_imgsz: "960", top_k_candidates: "30" } }; },
    login: async (email) => { await wait(400); return email ? { license: { ...lic, email } } : { error: "Identifiants invalides." }; },
    logout: async () => ({ license: { valid: false } }),
    save_settings: async () => true,
    models: async () => [],
    estimate: async (imgsz, mode) => `≈ ${Math.round(12 * (imgsz / 960))} s par ${mode === "photo" ? "photo" : "vidéo"} (mesuré)`,
    preset: async (name) => ({ Rapide: { yolo_imgsz: "512", top_k_candidates: "16" }, "Équilibré": { yolo_imgsz: "960", top_k_candidates: "30" }, "Précis": { yolo_imgsz: "1280", top_k_candidates: "40" } })[name],
    pick_folder: async () => "/Users/maxime/Rallyes/Choisi",
    pick_startlist: async () => ({ path: "/tmp/startlist.csv", name: "engages-mont-blanc.pdf", count: 112 }),
    open_folder: async () => true,
    open_url: async () => true,
    start_sort: async (s) => { queue = []; running = true; stopped = false; t0 = performance.now(); simulate(s.mode); return { ok: true }; },
    start_review: async () => ({ error: "Démo : review IA non simulée." }),
    stop: async () => { stopped = true; return true; },
    poll: async () => { const events = queue; queue = []; return { running, events, elapsed: running || events.length ? (performance.now() - t0) / 1000 : 0 }; },
  };
})();
