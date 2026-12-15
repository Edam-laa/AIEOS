"use strict";

const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="aieos-token"]').content;
const active = new Set(["queued", "running", "approval_required", "waiting_quota"]);
const statusLabels = {
  queued: "En file", running: "En cours", approval_required: "Autorisation requise",
  waiting_quota: "En attente de quota", completed: "Terminée", needs_review: "À examiner",
  cancelled: "Annulée", interrupted: "Interrompue"
};
const engines = {local: "Ollama", codex: "Codex", coding: "Codex · développement", python: "Python"};
const state = {
  id: null, project: null, list: [], files: [], uploads: [], flight: false, busy: false,
  current: null, models: {local: [], codex: [], errors: []}, eventTurn: null,
  eventCursor: 0, turnKey: "", selection: 0, recommendation: 0, updatePending: false, submitAttempt: null,
  resumeFrom: null
};
const project = $("project");
const composer = $("composer");
const prompt = $("prompt");
const dialog = $("dialog");
const content = $("dialog-content");
const messages = $("messages");
const uid = () => crypto.randomUUID().replaceAll("-", "");
const time = value => new Date(value).toLocaleTimeString("fr-FR", {hour: "2-digit", minute: "2-digit", second: "2-digit"});
const pairs = values => values.filter(Boolean).join(" · ");

function el(tag, text = "", className = "") {
  const result = document.createElement(tag);
  result.textContent = text;
  if (className) result.className = className;
  return result;
}

function button(text, action, className = "secondary-button") {
  const control = el("button", text, className);
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

async function api(path, payload, raw = false) {
  const headers = {"X-AIEOS-Token": token};
  const options = {headers, cache: "no-store"};
  if (payload !== undefined) {
    options.method = "POST";
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || "Connexion AIEOS indisponible.");
  }
  return raw ? response.blob() : response.json();
}

function requestError(error) {
  const notice = $("notice");
  notice.textContent = error?.message || "";
  notice.hidden = !error;
}

function dialogError(error) {
  let message = content.querySelector(".dialog-message");
  if (!message) {
    message = el("p", "", "dialog-message");
    message.setAttribute("role", "alert");
    content.append(message);
  }
  message.textContent = error.message;
}

function openDialog(title) {
  $("dialog-title").textContent = title;
  content.replaceChildren();
  if (!dialog.open) dialog.showModal();
}

function codexLink(thread) {
  return /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(thread || "")
    ? "codex://threads/" + thread : "";
}

function nativeLink(thread) {
  const href = codexLink(thread);
  if (!href) return null;
  const link = el("a", "Ouvrir dans Codex ↗", "secondary-button");
  link.href = href;
  return link;
}

async function loadProjects(select) {
  const projects = await api("/api/projects");
  project.replaceChildren(...Object.keys(projects).map(name => new Option(name, name)));
  if (Object.hasOwn(projects, select)) project.value = select;
  state.project = project.value;
  $("current-project").textContent = state.project;
}

async function loadList() {
  state.list = await api("/api/conversations");
  drawList();
}

function drawList() {
  const threads = $("threads");
  threads.replaceChildren();
  const found = state.list.filter(item => item.project === state.project);
  if (!found.length) threads.append(el("p", "Aucune conversation enregistrée", "thread-empty"));
  for (const row of found) {
    const entry = button(row.title, () => selectConversation(row.id), "thread-button");
    entry.title = row.title;
    if (row.id === state.id) entry.setAttribute("aria-current", "page");
    threads.append(entry);
  }
}

function toggleSidebar(open) {
  $("sidebar").classList.toggle("open", open);
  $("toggle-sidebar").setAttribute("aria-expanded", String(open));
}

function toggleJournal(open) {
  $("journal").hidden = !open;
  $("toggle-journal").setAttribute("aria-expanded", String(open));
  if (open) readEvents().catch(requestError);
}

function resetDraft() {
  prompt.value = "";
  for (const file of state.uploads) if (file.preview) URL.revokeObjectURL(file.preview);
  state.uploads = [];
  state.files = [];
  state.submitAttempt = null;
  state.resumeFrom = null;
  drawAttachments();
  requestError(null);
  scheduleRecommendation();
}

async function selectConversation(id, {reset = true, keepJournal = false} = {}) {
  const seq = ++state.selection;
  state.id = id;
  state.current = null;
  state.eventTurn = null;
  state.turnKey = "";
  state.busy = !!id;
  state.updatePending = false;
  if (!keepJournal) toggleJournal(false);
  toggleSidebar(false);
  const url = new URL(location.href);
  if (id) url.searchParams.set("conversation", id);
  else url.searchParams.delete("conversation");
  history.replaceState({}, "", url);
  if (reset) resetDraft();
  drawConversation();
  if (!id) {
    drawList();
    prompt.focus();
    return;
  }
  try {
    const current = await api("/api/conversation?id=" + encodeURIComponent(id));
    if (seq !== state.selection) return;
    state.project = current.project;
    project.value = current.project;
    state.current = current;
    drawList();
    drawConversation();
    jumpToLatest();
  } catch (error) {
    if (seq !== state.selection) return;
    state.busy = false;
    updateSend();
    requestError(error);
  }
}

function jumpToLatest() {
  messages.scrollTop = messages.scrollHeight;
}

function richText(value) {
  const target = el("div", "", "message-content");
  const parts = String(value).split(/^```[^\r\n]*\r?\n/m);
  if (parts.length === 1) {
    target.textContent = String(value);
    return target;
  }
  for (const [index, part] of parts.entries()) {
    if (index % 2 === 0) {
      target.append(document.createTextNode(part));
      continue;
    }
    const close = part.search(/^\s*```/m);
    const codeText = close < 0 ? part : part.slice(0, close);
    const block = el("pre");
    block.append(el("code", codeText));
    target.append(block);
    if (close >= 0) target.append(document.createTextNode(part.slice(close).replace(/^\s*```\s*/, "")));
  }
  return target;
}

function attachmentChip(name) {
  const chip = el("span", "", "attachment");
  chip.append(el("span", name));
  return chip;
}

async function showAttachment(upload, image) {
  const data = await api("/api/attachment?id=" + encodeURIComponent(upload.id), undefined, true);
  if (image && !image.isConnected) return;
  const url = URL.createObjectURL(data);
  if (image) {
    image.src = url;
    const release = () => URL.revokeObjectURL(url);
    image.addEventListener("load", release, {once: true});
    image.addEventListener("error", release, {once: true});
  } else {
    const link = el("a");
    link.href = url;
    link.download = upload.name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
  }
}

function turnNode(turn, latest) {
  const card = el("article", "", "turn");
  const user = el("div", "", "user-message");
  const userMeta = el("div", "", "message-meta");
  userMeta.append(el("strong", "Vous"), el("time", time(turn.created)));
  user.append(userMeta);
  if (turn.request.prompt.trim()) user.append(richText(turn.request.prompt));
  if (turn.attachments.length || turn.request.files.length) {
    const attachments = el("div", "", "attachments");
    for (const path of turn.request.files) attachments.append(attachmentChip(path));
    for (const upload of turn.attachments) {
      const chip = attachmentChip(upload.name);
      if (upload.mime) {
        const image = el("img");
        image.alt = "";
        chip.prepend(image);
        showAttachment(upload, image).catch(() => image.remove());
      }
      chip.append(button("↓", () => showAttachment(upload).catch(requestError), "icon-download"));
      chip.lastChild.setAttribute("aria-label", "Télécharger " + upload.name);
      attachments.append(chip);
    }
    user.append(attachments);
  }
  const assistant = el("div", "", "assistant-message");
  const meta = el("div", "", "message-meta");
  const result = turn.result || {};
  const route = turn.request.route;
  const status = el("span", statusLabels[turn.status] || turn.status, "status");
  status.dataset.status = turn.status;
  meta.append(el("strong", "AIEOS"), el("span", pairs([engines[route.engine], result.model || route.model])), status);
  assistant.append(meta);
  if (result.answer) assistant.append(richText(result.answer));
  if (result.reason) assistant.append(richText(result.reason));
  if (result.verification) assistant.append(el("p", result.verification, "message-meta"));
  if (turn.status === "approval_required") assistant.append(el("p", route.reason, "message-content"));
  if (turn.status === "waiting_quota" && result.quota?.retry_not_before_utc) {
    const retry = new Date(result.quota.retry_not_before_utc).toLocaleString("fr-FR");
    assistant.append(el("p", "Réinitialisation de la fenêtre attendue le " + retry, "message-meta"));
  }
  if (["queued", "running"].includes(turn.status)) {
    assistant.append(el("p", turn.status === "queued" ? "La demande est dans la file d’exécution." : "La demande est en cours de traitement.", "message-content"));
  }
  const actions = el("div", "", "message-actions");
  actions.append(button("Journal", () => {
    selectEventTurn(turn.id);
    toggleJournal(true);
  }));
  const link = nativeLink(turn.thread_id);
  if (link) actions.append(link);
  const delegation = latest && !active.has(turn.status) &&
    result.tasks?.find(task => task.status === "needs_review" &&
      (task.engine === "codex" || task.suggested_engine === "codex") &&
      task.depends_on.every(id => result.tasks.some(dep => dep.id === id && dep.analysis?.answer)));
  if (delegation) {
    actions.append(button("Préparer " + delegation.id + " dans Codex", () => {
      if (prompt.value.trim() || state.files.length || state.uploads.length) {
        requestError(new Error("Envoyez votre brouillon ou ouvrez une demande vide avant de préparer cette sous-tâche."));
        return;
      }
      const predecessors = result.tasks.filter(dep => delegation.depends_on.includes(dep.id));
      const handoff = predecessors.map(dep => dep.id + "\n" + dep.analysis.answer).join("\n\n");
      prompt.value = "Sous-tâche " + delegation.id + "\n" + delegation.goal + "\n\nCritère\n" +
        delegation.acceptance + (handoff ? "\n\nRésultats locaux précédents\n" + handoff : "");
      state.files = delegation.files;
      $("mode").value = "codex";
      $("mode").dispatchEvent(new Event("change"));
      drawAttachments();
      prompt.focus();
    }));
  }
  if (latest && turn.status === "completed" && result.codex_scope && link) {
    actions.append(button("Poursuivre la session Codex", () => {
      state.resumeFrom = turn.id;
      $("mode").value = "codex";
      $("model").value = "";
      $("effort").value = "";
      $("advanced").open = true;
      loadModels().catch(requestError);
      drawAttachments();
      scheduleRecommendation();
      prompt.focus();
    }));
  }
  if (result.receipt) actions.append(button("Rapport", () => showReport(result.receipt).catch(requestError)));
  if (result.receipt?.kind === "coding" && result.diff_available) {
    actions.append(button("Voir le diff", () => showDiff(result.receipt.id).catch(requestError)));
  }
  if (latest && ["approval_required", "waiting_quota"].includes(turn.status)) {
    actions.append(button(turn.status === "waiting_quota" ? "Revérifier et autoriser" : "Examiner et autoriser",
                          () => reviewCloud(turn), "primary-button"));
    actions.append(button("Annuler la demande", () => decide(turn, false).catch(requestError)));
  }
  assistant.append(actions);
  card.append(user, assistant);
  return card;
}

function drawConversation() {
  const turns = state.current?.turns || [];
  const latest = turns.at(-1);
  const key = revision(latest);
  const nearBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 100;
  $("current-project").textContent = state.project || "";
  $("current-title").textContent = state.current?.title || "Nouvelle conversation";
  $("welcome").hidden = turns.length > 0;
  const topLink = $("top-codex");
  const thread = turns.findLast(turn => codexLink(turn.thread_id))?.thread_id;
  topLink.hidden = !thread;
  if (thread) topLink.href = codexLink(thread);
  if (key !== state.turnKey || (!key && $("turns").childElementCount)) {
    $("turns").replaceChildren(...turns.map(t => turnNode(t, t === latest)));
    state.turnKey = key;
    if (nearBottom) jumpToLatest();
  }
  state.busy = !!(latest && active.has(latest.status)) || (!!state.id && !state.current);
  if (latest && !state.eventTurn) selectEventTurn(latest.id);
  else if (!latest) selectEventTurn(null);
  updateSend();
}

function revision(turn) {
  return turn ? pairs([turn.id, turn.status, turn.updated, turn.thread_id]) : "";
}

function updateSend() {
  $("send").disabled = state.flight || state.busy || (!prompt.value.trim() && !state.uploads.length);
}

function selectEventTurn(id) {
  state.eventTurn = id;
  state.eventCursor = 0;
  $("event-list").replaceChildren();
  $("journal-empty").hidden = false;
  $("journal-empty").textContent = id ? "En attente d’événements." : "Choisissez une mission dans la conversation pour consulter ses événements.";
}

function eventNode(event) {
  const row = el("li", "", "event");
  const detail = event.kind === "Statut" ? statusLabels[event.detail] || event.detail : event.detail;
  row.append(el("strong", event.kind), el("time", time(event.created)), el("p", detail));
  const data = event.data || {};
  if (data.remaining) {
    row.append(el("p", "Restant · 5 h " + (data.remaining.primary ?? "—") + " % · semaine " + (data.remaining.secondary ?? "—") + " %"));
  }
  if (data.test_count != null) row.append(el("p", data.test_count + " test(s) · " + (data.passed ? "réussis" : "échec")));
  if (Array.isArray(data.files)) row.append(el("p", data.files.join(", ")));
  const tokens = [["input_tokens", "entrée"], ["output_tokens", "sortie"], ["cached_input_tokens", "cache"]]
    .filter(([name]) => data[name] != null).map(([name, label]) => data[name] + " " + label);
  if (tokens.length) row.append(el("p", tokens.join(" · ")));
  return row;
}

async function readEvents() {
  if ($("journal").hidden || !state.eventTurn) return;
  const turn = state.eventTurn;
  const cursor = state.eventCursor;
  const response = await api("/api/events?turn=" + turn + "&after=" + cursor);
  if (turn !== state.eventTurn || cursor !== state.eventCursor) return;
  $("event-list").append(...response.map(eventNode));
  if (response.length) {
    $("journal-empty").hidden = true;
    state.eventCursor = response.at(-1).id;
  }
}

async function updateConversation() {
  if (!state.id || state.updatePending) return;
  state.updatePending = true;
  const selection = state.selection;
  try {
    const current = await api("/api/latest?conversation=" + state.id);
    if (selection !== state.selection) return;
    if (revision(current) !== state.turnKey) {
      const next = await api("/api/conversation?id=" + state.id);
      if (selection !== state.selection) return;
      const titleChanged = state.current?.title !== next.title;
      state.current = next;
      drawConversation();
      if (titleChanged) await loadList();
    }
    await readEvents();
  } finally {
    if (selection === state.selection) state.updatePending = false;
  }
}

function reviewCloud(turn) {
  const r = turn.request;
  openDialog("Autoriser cette exécution Codex");
  content.append(el("p", pairs([engines[r.route.engine], r.route.model || "Modèle CLI par défaut",
                               r.route.effort ? "Effort " + r.route.effort : "",
                               "Estimation " + r.estimate + " %", "Réserve " + r.reserve + " %"])));
  const scopeText = r.resume_from
    ? "Codex reprend sa session précédente avec les fichiers déjà autorisés. Ce message lui est transmis."
    : "Cette demande et les fichiers ci-dessous peuvent être transmis à Codex. L’historique AIEOS reste local.";
  content.append(el("p", scopeText, "muted"));
  if (r.route.engine === "coding") content.append(el("p", r.route.reason));
  const scope = Object.keys(r.manifest).concat(turn.attachments.map(file => file.name), r.resume_files || []);
  if (scope.length) content.append(el("p", "Fichiers autorisés"));
  if (scope.length) content.append(el("pre", scope.join("\n")));
  const instructions = Object.keys(r.codex_instructions || {});
  if (instructions.length) {
    content.append(el("p", "Instructions globales chargées par Codex"));
    content.append(el("pre", instructions.join("\n")));
  }
  if (r.prompt) content.append(el("pre", r.prompt));
  const actions = el("div", "", "dialog-actions");
  const allow = button("Autoriser et vérifier le quota", async () => {
    allow.disabled = true;
    try {
      await decide(turn, true);
      dialog.close();
    } catch (error) {
      dialogError(error);
      allow.disabled = false;
    }
  }, "primary-button");
  actions.append(button("Revenir", () => dialog.close()), allow);
  content.append(actions);
}

async function decide(turn, approved) {
  await api("/api/authorize", {id: turn.id, approved});
  selectEventTurn(turn.id);
  if (approved && matchMedia("(min-width: 1051px)").matches) toggleJournal(true);
  await updateConversation();
}

function drawAttachments() {
  const rack = $("attachments");
  rack.replaceChildren();
  if (state.resumeFrom) {
    const chip = el("span", "", "project-chip");
    chip.append(el("span", "Reprise de la session Codex"));
    chip.append(button("×", () => {
      state.resumeFrom = null;
      drawAttachments();
      scheduleRecommendation();
    }));
    chip.lastChild.setAttribute("aria-label", "Annuler la reprise Codex");
    rack.append(chip);
  }
  for (const path of state.files) {
    const chip = el("span", "", "project-chip");
    chip.append(el("span", path));
    const remove = button("×", () => {
      state.files = state.files.filter(file => file !== path);
      drawAttachments();
      scheduleRecommendation();
    });
    remove.setAttribute("aria-label", "Retirer " + path);
    chip.append(remove);
    rack.append(chip);
  }
  for (const upload of state.uploads) {
    const chip = attachmentChip(upload.file.name);
    if (upload.preview) {
      const image = el("img");
      image.src = upload.preview;
      image.alt = "";
      chip.prepend(image);
    }
    const remove = button("×", () => {
      if (upload.preview) URL.revokeObjectURL(upload.preview);
      state.uploads = state.uploads.filter(item => item !== upload);
      drawAttachments();
      scheduleRecommendation();
    });
    remove.setAttribute("aria-label", "Retirer " + upload.file.name);
    chip.append(remove);
    rack.append(chip);
  }
  rack.hidden = !rack.childElementCount;
  updateSend();
}

function addFiles(files) {
  requestError(null);
  for (const file of files) {
    if (state.uploads.some(upload => upload.file.name.toLowerCase() === file.name.toLowerCase())) continue;
    const total = state.uploads.reduce((size, upload) => size + upload.file.size, file.size);
    if (state.uploads.length >= 8 || total > 20 * 1024 ** 2 || !file.size || file.size > 8 * 1024 ** 2) {
      requestError(new Error("Joignez jusqu’à 8 fichiers, 8 Mio chacun et 20 Mio au total."));
      continue;
    }
    const preview = /\.(png|jpe?g)$/i.test(file.name) ? URL.createObjectURL(file) : null;
    state.uploads.push({file, preview});
  }
  drawAttachments();
  scheduleRecommendation();
}

async function chooseProjectFiles() {
  openDialog("Fichiers du projet");
  const wait = el("p", "Lecture de l’inventaire…", "muted");
  content.append(wait);
  const selectedProject = state.project;
  const rows = await api("/api/files?project=" + encodeURIComponent(selectedProject));
  if ($("dialog-title").textContent !== "Fichiers du projet" || selectedProject !== state.project) return;
  wait.remove();
  const selected = new Set(state.files);
  const filter = el("input");
  filter.type = "search";
  filter.placeholder = "Rechercher un fichier";
  filter.setAttribute("aria-label", "Rechercher un fichier");
  const list = el("div", "", "dialog-list");
  function draw() {
    const value = filter.value.toLowerCase();
    list.replaceChildren();
    for (const file of rows.filter(row => row.path.toLowerCase().includes(value))) {
      const checkbox = el("input");
      checkbox.type = "checkbox";
      checkbox.checked = selected.has(file.path);
      const label = el("label");
      label.append(checkbox, el("span", file.path), el("span", Math.ceil(file.bytes / 1024) + " Kio", "muted"));
      checkbox.addEventListener("change", () => {
        if (checkbox.checked && selected.size >= 20) {
          checkbox.checked = false;
          dialogError(new Error("Sélectionnez jusqu’à 20 fichiers."));
        } else if (checkbox.checked) selected.add(file.path);
        else selected.delete(file.path);
      });
      list.append(label);
    }
    if (!list.childElementCount) list.append(el("p", "Aucun fichier correspondant", "muted"));
  }
  const actions = el("div", "", "dialog-actions");
  actions.append(button("Utiliser la sélection", () => {
    state.files = Array.from(selected);
    drawAttachments();
    scheduleRecommendation();
    dialog.close();
  }, "primary-button"));
  filter.addEventListener("input", draw);
  draw();
  content.append(filter, list, actions);
  filter.focus();
}

function names(id) {
  return $(id).value.split(/[,;\n]/).map(part => part.trim().replaceAll("\\", "/")).filter(Boolean);
}

function draft() {
  const mode = $("mode").value;
  const development = mode === "auto" || mode === "coding";
  return {
    prompt: prompt.value, mode, model: $("model").value || null, effort: $("effort").value || null,
    files: state.files, tests: development ? names("tests") : [], includes: development ? names("includes") : [],
    estimate: $("estimate").value, reserve: $("reserve").value || "10", resume_from: state.resumeFrom
  };
}

let recTimer;
function scheduleRecommendation() {
  window.clearTimeout(recTimer);
  const seq = ++state.recommendation;
  const selection = draft();
  if (!selection.prompt.trim() && !state.uploads.length) {
    $("recommendation").lastChild.textContent = " Exécution locale par défaut";
    return;
  }
  recTimer = setTimeout(async () => {
    try {
      const data = await api("/api/recommend", {...selection, project: state.project, attachments: state.uploads.map(item => item.file.name)});
      if (seq !== state.recommendation) return;
      const reason = state.resumeFrom ? "Reprise de la session Codex sur autorisation." : data.reason;
      $("recommendation").lastChild.textContent = " " + pairs([reason, "~" + data.tokens + " tokens dans le prompt"]);
    } catch (error) {
      if (seq === state.recommendation) $("recommendation").lastChild.textContent = " " + error.message;
    }
  }, 450);
}

function encodedFile(upload) {
  return new Promise((accept, reject) => {
    const reader = new FileReader();
    reader.onload = () => accept({name: upload.file.name, data: reader.result.split(",", 2)[1]});
    reader.onerror = () => reject(new Error("Impossible de lire " + upload.file.name));
    reader.readAsDataURL(upload.file);
  });
}

async function send(event) {
  event.preventDefault();
  if ($("send").disabled || !composer.reportValidity()) return;
  const selection = draft();
  const uploads = [...state.uploads];
  const seq = state.selection;
  const signature = JSON.stringify([selection, uploads.map(item => [item.file.name, item.file.size, item.file.lastModified])]);
  state.flight = true;
  requestError(null);
  updateSend();
  try {
    if (!state.submitAttempt || state.submitAttempt.signature !== signature) {
      state.submitAttempt = {signature, id: uid(), conversation: state.id};
    }
    const attempt = state.submitAttempt;
    if (!attempt.conversation) attempt.conversation = (await api("/api/conversation", {project: state.project})).id;
    const pieces = await Promise.all(uploads.map(encodedFile));
    await api("/api/turn", {...selection, id: attempt.id, conversation: attempt.conversation, attachments: pieces});
    if (seq !== state.selection) {
      await loadList();
      return;
    }
    resetDraft();
    await selectConversation(attempt.conversation, {reset: false, keepJournal: true});
    if (matchMedia("(min-width: 1051px)").matches) toggleJournal(true);
    await loadList();
  } catch (error) {
    if (seq === state.selection) requestError(error);
  } finally {
    state.flight = false;
    updateSend();
  }
}

async function loadModels(refresh = false) {
  const mode = $("mode").value;
  const engine = mode === "codex" || mode === "coding" ? "codex" : "local";
  const models = await api("/api/models?provider=" + engine + "&refresh=" + Number(refresh));
  if (mode !== $("mode").value) return;
  state.models = models;
  const modelSelect = $("model");
  const prev = modelSelect.value;
  modelSelect.replaceChildren(new Option("Par défaut", ""), ...models[engine].map(item =>
    new Option(item.model + (item.vision ? " · image" : ""), item.model)));
  if (models[engine].some(item => item.model === prev)) modelSelect.value = prev;
  modelSelect.disabled = mode === "auto";
  $("model-status").textContent = models.errors.join(" · ");
  loadEffort();
}

function loadEffort() {
  const item = [...state.models.local, ...state.models.codex].find(x => x.model === $("model").value);
  const control = $("effort");
  const last = control.value;
  control.replaceChildren(new Option("Par défaut", ""), ...(item?.efforts || []).map(e => new Option(e, e)));
  control.value = item?.efforts.includes(last) ? last : "";
  control.disabled = !item?.efforts.length || $("mode").value === "auto";
}

function projectDialog() {
  openDialog("Ajouter un projet");
  const inputs = [["Nom du projet", "Projet"], ["Dossier absolu", "C:\\Projets\\exemple"]];
  const controls = inputs.map(([name, example]) => {
    const label = el("label", name, "field");
    const input = el("input");
    input.placeholder = example;
    label.append(input);
    content.append(label);
    return input;
  });
  const add = button("Ajouter le projet", async () => {
    add.disabled = true;
    const [name, path] = controls.map(input => input.value.trim());
    try {
      await api("/api/project", {name, path});
      await loadProjects(name);
      await selectConversation(null);
      dialog.close();
    } catch (error) {
      dialogError(error);
    } finally {
      add.disabled = false;
    }
  }, "primary-button");
  const actions = el("div", "", "dialog-actions");
  actions.append(add);
  content.append(actions);
  controls[0].focus();
}

async function missionHistory() {
  openDialog("Rapports de missions");
  const rows = await api("/api/history");
  if ($("dialog-title").textContent !== "Rapports de missions") return;
  const list = el("div", "", "dialog-list");
  for (const row of rows) {
    const date = row.created_utc ? new Date(row.created_utc).toLocaleString("fr-FR") : "";
    list.append(button(pairs([row.project, row.engine, statusLabels[row.status] || row.status, date]),
                       () => showReport(row).catch(dialogError)));
  }
  if (!rows.length) list.append(el("p", "Aucun rapport enregistré.", "muted"));
  content.append(list);
}

async function showReport(row) {
  openDialog("Rapport de mission");
  const details = await api("/api/report?kind=" + encodeURIComponent(row.kind) + "&id=" + encodeURIComponent(row.id));
  if ($("dialog-title").textContent !== "Rapport de mission") return;
  if (details.summary) content.append(el("pre", details.summary));
  const report = details.report;
  const link = nativeLink(report.codex?.thread_id || report.result?.thread_id || report.thread_id);
  if (link) content.append(link);
  const json = el("details");
  json.append(el("summary", "Données du rapport"), el("pre", JSON.stringify(report, null, 2)));
  content.append(json);
}

async function showDiff(id) {
  openDialog("Diff du candidat");
  const data = await api("/api/diff?id=" + encodeURIComponent(id));
  if ($("dialog-title").textContent === "Diff du candidat") content.append(el("pre", data.diff));
}

async function capabilities() {
  openDialog("Capacités configurées");
  const data = await api("/api/capabilities?project=" + encodeURIComponent(state.project));
  if ($("dialog-title").textContent !== "Capacités configurées") return;
  for (const [label, key] of [["Skills", "skills"], ["Serveurs MCP", "mcp_configured"], ["Sous-agents", "custom_agents"]]) {
    content.append(el("strong", label));
    const items = data[key];
    content.append(el("p", items.map(item => item.name + (item.enabled === false ? " (désactivé)" : "")).join(", ") || "Aucune entrée découverte."));
  }
  content.append(el("p", data.limits, "muted"));
  for (const warning of data.warnings || []) content.append(el("p", warning, "notice"));
}

composer.addEventListener("submit", send);
composer.addEventListener("dragover", event => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  composer.classList.add("dragging");
});
composer.addEventListener("dragleave", event => {
  if (!composer.contains(event.relatedTarget)) composer.classList.remove("dragging");
});
composer.addEventListener("drop", event => {
  if (!event.dataTransfer.files.length) return;
  event.preventDefault();
  composer.classList.remove("dragging");
  addFiles(event.dataTransfer.files);
});
prompt.addEventListener("input", () => {
  updateSend();
  scheduleRecommendation();
});
prompt.addEventListener("keydown", event => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
    event.preventDefault();
    composer.requestSubmit();
  }
});
$("attach").addEventListener("click", () => $("attachment-input").click());
$("attachment-input").addEventListener("change", event => {
  addFiles(event.target.files);
  event.target.value = "";
});
$("pick-files").addEventListener("click", () => chooseProjectFiles().catch(dialogError));
$("add-project").addEventListener("click", projectDialog);
$("new-thread").addEventListener("click", () => selectConversation(null));
project.addEventListener("change", () => {
  state.project = project.value;
  selectConversation(null);
});
$("toggle-sidebar").addEventListener("click", () => toggleSidebar(!$("sidebar").classList.contains("open")));
$("toggle-journal").addEventListener("click", () => toggleJournal($("journal").hidden));
$("close-journal").addEventListener("click", () => toggleJournal(false));
$("close-dialog").addEventListener("click", () => dialog.close());
$("history").addEventListener("click", () => missionHistory().catch(dialogError));
$("capabilities").addEventListener("click", () => capabilities().catch(dialogError));
$("mode").addEventListener("change", () => {
  if ($("mode").value !== "codex") {
    state.resumeFrom = null;
    drawAttachments();
  }
  $("model").value = "";
  $("effort").value = "";
  if ($("mode").value !== "auto") $("advanced").open = true;
  loadModels().catch(requestError);
  scheduleRecommendation();
});
$("model").addEventListener("change", () => {
  loadEffort();
  scheduleRecommendation();
});
for (const id of ["effort", "tests", "includes", "estimate", "reserve"]) {
  $(id).addEventListener("input", scheduleRecommendation);
}
$("refresh-models").addEventListener("click", () => loadModels(true).then(scheduleRecommendation).catch(requestError));
for (const control of document.querySelectorAll("[data-suggestion]")) {
  control.addEventListener("click", () => {
    const type = control.dataset.suggestion;
    prompt.value = {
      first: "Lis la première ligne du fichier sélectionné.",
      summarize: "Résume le document joint et relève les points importants.",
      explain: "Explique le rôle du code sélectionné et ses points d’entrée."
    }[type];
    updateSend();
    scheduleRecommendation();
    if (type === "summarize") $("attachment-input").click();
    else chooseProjectFiles().catch(dialogError);
  });
}

async function initialize() {
  updateSend();
  await loadProjects();
  await loadList();
  const saved = new URL(location.href).searchParams.get("conversation");
  const last = state.list.find(row => row.id === saved) || state.list.find(row => row.project === state.project);
  if (last) await selectConversation(last.id, {reset: false});
  loadModels().catch(requestError);
  setInterval(() => {
    if (state.id && (state.busy || !$("journal").hidden)) updateConversation().catch(requestError);
  }, 900);
}
initialize().catch(requestError);
