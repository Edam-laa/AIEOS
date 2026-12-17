"use strict";

const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="aieos-token"]').content;
const active = new Set(["queued", "running", "approval_required", "waiting_quota"]);
const statusLabels = {
  queued: "En file", running: "En cours", approval_required: "Autorisation requise",
  waiting_quota: "En attente de quota", completed: "Terminée", needs_review: "À examiner",
  cancelled: "Annulée", interrupted: "Interrompue"
};
const engines = {local: "Ollama", local_edit: "Ollama · copie protégée", codex: "Codex", coding: "Codex · développement", python: "Python"};
const state = {
  id: null, project: null, list: [], files: [], uploads: [], flight: false, busy: false,
  current: null, models: {local: [], codex: [], errors: []}, eventTurn: null,
  eventCursor: 0, turnKey: "", selection: 0, recommendation: 0, updatePending: false, submitAttempt: null,
  resumeFrom: null, escalateFrom: null, editedFrom: null,
  preview: {id: null, cursor: 0, items: new Map()}, activity: new Map(), listRequest: 0, modelRequest: 0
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
const isImage = name => /\.(png|jpe?g)$/i.test(name);

function resizePrompt() {
  if (CSS.supports("field-sizing", "content")) return;
  prompt.style.height = "auto";
  prompt.style.height = prompt.scrollHeight + "px";
}

function copyButton(label, text) {
  let timer;
  const control = button(label, async () => {
    try {
      await navigator.clipboard.writeText(text);
      control.textContent = "Copié";
      clearTimeout(timer);
      timer = setTimeout(() => { control.textContent = label; }, 1500);
    } catch {
      requestError(new Error("Le navigateur a refusé l’accès au presse-papiers."));
    }
  });
  return control;
}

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
  releasePreview();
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
  const seq = ++state.listRequest;
  const query = $("thread-search").value.trim();
  const rows = await api("/api/conversations?q=" + encodeURIComponent(query));
  if (seq !== state.listRequest || query !== $("thread-search").value.trim()) return;
  state.list = rows;
  drawList();
}

function drawList() {
  const threads = $("threads");
  threads.replaceChildren();
  const found = state.list.filter(item => item.project === state.project);
  if (!found.length) threads.append(el("p", $("thread-search").value.trim() ? "Aucun résultat" : "Aucune conversation enregistrée", "thread-empty"));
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
  state.escalateFrom = null;
  state.editedFrom = null;
  prompt.value = "";
  resizePrompt();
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
  state.activity.clear();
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

function inlineMarkdown(node, value) {
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\))/g;
  let end = 0;
  for (const match of value.matchAll(pattern)) {
    node.append(document.createTextNode(value.slice(end, match.index)));
    const tokenText = match[0];
    if (tokenText.startsWith("`")) node.append(el("code", tokenText.slice(1, -1)));
    else if (tokenText.startsWith("**")) node.append(el("strong", tokenText.slice(2, -2)));
    else if (tokenText.startsWith("*")) node.append(el("em", tokenText.slice(1, -1)));
    else {
      const split = tokenText.indexOf("](");
      const link = el("a", tokenText.slice(1, split));
      link.href = tokenText.slice(split + 2, -1);
      link.rel = "noopener noreferrer";
      link.target = "_blank";
      node.append(link);
    }
    end = match.index + tokenText.length;
  }
  node.append(document.createTextNode(value.slice(end)));
}

function richText(value) {
  const target = el("div", "", "message-content");
  const lines = String(value).replaceAll("\r\n", "\n").split("\n");
  const cells = line => line.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/g)
    .map(cell => cell.trim().replaceAll("\\|", "|"));
  const listItem = /^\s*(?:([-*+])|(\d+)\.)\s+(.+)/;
  const followsTable = i => lines[i]?.includes("|") && lines[i + 1]?.includes("|") &&
    cells(lines[i + 1]).length === cells(lines[i]).length &&
    cells(lines[i + 1]).every(cell => /^:?-{3,}:?$/.test(cell));
  for (let i = 0; i < lines.length;) {
    const line = lines[i++];
    const fence = line.match(/^\s*(`{3,}|~{3,})[^\n]*$/);
    const heading = line.match(/^(#{1,6})\s+(.+)/);
    const item = line.match(listItem);
    if (fence) {
      const code = [];
      const close = new RegExp("^\\s*" + fence[1][0] + "{" + fence[1].length + ",}\\s*$");
      while (i < lines.length && !close.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      const wrapper = el("div", "", "code-block");
      const pre = el("pre");
      const literal = code.join("\n");
      pre.append(el("code", literal));
      wrapper.append(copyButton("Copier le code", literal), pre);
      target.append(wrapper);
    } else if (followsTable(i - 1)) {
      const table = el("table");
      const header = el("thead");
      const body = el("tbody");
      const titles = cells(line);
      const row = (values, tag) => {
        const tr = el("tr");
        for (const value of values) {
          const cell = el(tag);
          inlineMarkdown(cell, value);
          tr.append(cell);
        }
        return tr;
      };
      header.append(row(titles, "th"));
      i++;
      while (i < lines.length && lines[i].includes("|") && cells(lines[i]).length === titles.length) {
        body.append(row(cells(lines[i++]), "td"));
      }
      table.append(header, body);
      const wrapper = el("div", "", "table-scroll");
      wrapper.append(table);
      target.append(wrapper);
    } else if (heading) {
      const title = el("h" + heading[1].length);
      inlineMarkdown(title, heading[2]);
      target.append(title);
    } else if (item) {
      const list = el(item[2] ? "ol" : "ul");
      if (item[2]) list.start = Number(item[2]);
      let current = item;
      while (current && Boolean(current[2]) === Boolean(item[2])) {
        const li = el("li");
        inlineMarkdown(li, current[3]);
        list.append(li);
        current = lines[i]?.match(listItem);
        if (current && Boolean(current[2]) === Boolean(item[2])) i++;
      }
      target.append(list);
    } else if (line.trim()) {
      const paragraph = [line];
      while (lines[i]?.trim() && !/^\s*(?:`{3,}|~{3,}|#{1,6}\s)/.test(lines[i]) &&
             !listItem.test(lines[i]) && !followsTable(i)) paragraph.push(lines[i++]);
      const block = el("p");
      inlineMarkdown(block, paragraph.join("\n"));
      target.append(block);
    }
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

let previewUrl;
let dialogVersion = 0;
function releasePreview() {
  dialogVersion++;
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
}

async function previewAttachment(name, source) {
  openDialog(name);
  const version = dialogVersion;
  const blob = await source();
  if (!dialog.open || version !== dialogVersion) return;
  previewUrl = URL.createObjectURL(blob);
  const download = el("a", "Télécharger le fichier", "secondary-button");
  download.href = previewUrl;
  download.download = name;
  const preview = el("div");
  content.append(preview, download);
  if (isImage(name)) {
    const image = el("img", "", "attachment-preview");
    image.alt = name;
    image.src = previewUrl;
    preview.append(image);
  } else if (!/\.(pdf|docx|zip|xlsx)$/i.test(name)) {
    const text = await blob.slice(0, 64 * 1024).text();
    if (!dialog.open || version !== dialogVersion) return;
    preview.append(el("pre", text + (blob.size > 64 * 1024 ? "\n…" : "")));
  } else {
    preview.append(el("p", "Extraction de l’aperçu…", "muted"));
    try {
      const attachment = await encodedFile({file:new File([blob], name)});
      const data = await api("/api/attachment/preview", {attachment});
      preview.replaceChildren(el("pre", data.text || "Aucun texte à prévisualiser."));
    } catch (error) {
      preview.replaceChildren(el("p", error.message, "muted"));
    }
  }
}

function canRegenerate(turn) {
  const r = turn.request;
  return ["completed", "needs_review", "cancelled", "interrupted"].includes(turn.status) &&
    ["local", "python", "codex"].includes(r.route.engine) &&
    !(r.tests?.length || r.includes?.length || r.resume_from || r.escalate_from || r.delegation ||
      turn.result?.tasks?.length || turn.result?.receipt?.kind === "coding") && Boolean(r.manifest);
}

async function editPrompt(turn) {
  if (state.flight || state.busy) return;
  if (prompt.value.trim() || state.uploads.length || state.files.length) {
    requestError(new Error("Envoyez ou videz votre brouillon avant de modifier un ancien prompt."));
    return;
  }
  const r = turn.request;
  const seq = state.selection;
  state.flight = true;
  updateSend();
  try {
    const files = await Promise.all(turn.attachments.map(async upload => new File([
      await api("/api/attachment?id=" + encodeURIComponent(upload.id), undefined, true)
    ], upload.name, {type: upload.mime || "application/octet-stream"})));
    if (seq !== state.selection) return;
    resetDraft();
    state.editedFrom = turn.id;
    state.files = [...r.files];
    prompt.value = r.user_prompt ?? r.prompt;
    $("mode").value = r.mode || "auto";
    $("tests").value = (r.tests || []).join(", ");
    $("includes").value = (r.includes || []).join(", ");
    $("estimate").value = r.estimate ?? "";
    $("reserve").value = r.reserve ?? 10;
    addFiles(files);
    resizePrompt();
    prompt.focus();
    await loadModels(false, r.model, r.effort);
  } finally {
    state.flight = false;
    updateSend();
    scheduleRecommendation();
  }
}

function regenerate(turn) {
  if (state.flight || state.busy) return;
  openDialog("Régénérer la réponse");
  content.append(el("p", turn.request.route.engine === "codex"
    ? "La nouvelle demande Codex nécessitera votre autorisation et une nouvelle vérification du quota."
    : "Une nouvelle réponse sera ajoutée à la conversation. La réponse précédente est conservée."));
  const id = uid();
  const actions = el("div", "", "dialog-actions");
  const control = button("Régénérer", async () => {
    control.disabled = true;
    state.flight = true;
    updateSend();
    try {
      await api("/api/turn", {id, conversation: turn.conversation, regenerate_from: turn.id});
      dialog.close();
      await updateConversation();
      jumpToLatest();
    } catch (error) {
      dialogError(error);
      control.disabled = false;
    } finally {
      state.flight = false;
      updateSend();
    }
  }, "primary-button");
  actions.append(button("Revenir", () => dialog.close()), control);
  content.append(actions);
}

function activityBlock(turn) {
  const block = el("details", "", "turn-activity");
  block.dataset.activity = turn.id;
  const list = el("ol");
  block.append(el("summary", "Activité"), list);
  const record = state.activity.get(turn.id);
  if (record?.open) {
    list.append(...record.events.map(eventNode));
    block.open = true;
  }
  block.addEventListener("toggle", () => {
    if (!block.isConnected) return;
    const current = state.activity.get(turn.id) || {cursor: 0, events: []};
    current.open = block.open;
    state.activity.set(turn.id, current);
    if (block.open) readActivity(block, turn.id).catch(requestError);
  });
  return block;
}

async function readActivity(block, id) {
  const record = state.activity.get(id);
  if (!block.open || !record || record.pending) return;
  record.pending = true;
  try {
    const response = await api("/api/events?turn=" + id + "&after=" + record.cursor);
    if (state.activity.get(id) !== record || !response.length) return;
    const events = response.filter(event => event.kind !== "Réponse partielle");
    record.cursor = response.at(-1).id;
    record.events.push(...events);
    const current = document.querySelector('[data-activity="' + id + '"] ol');
    if (current) current.append(...events.map(eventNode));
  } finally {
    record.pending = false;
  }
}

function turnNode(turn, latest) {
  const card = el("article", "", "turn");
  const user = el("div", "", "user-message");
  const userMeta = el("div", "", "message-meta");
  userMeta.append(el("strong", "Vous"), el("time", time(turn.created)));
  user.append(userMeta);
  const userPrompt = turn.request.user_prompt ?? turn.request.prompt;
  if (userPrompt.trim()) user.append(richText(userPrompt));
  if (!active.has(turn.status)) {
    const edit = button("Modifier le prompt", () => editPrompt(turn).catch(requestError));
    edit.disabled = active.has(state.current?.turns.at(-1)?.status);
    user.append(edit);
  }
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
      const view = button("Aperçu", () => previewAttachment(upload.name, () =>
        api("/api/attachment?id=" + encodeURIComponent(upload.id), undefined, true)).catch(dialogError));
      view.setAttribute("aria-label", "Prévisualiser " + upload.name);
      chip.append(view);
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
  if (result.partial_answer) {
    assistant.append(el("p", "Réponse partielle", "message-meta"), richText(result.partial_answer));
  }
  if (result.reason) assistant.append(richText(result.reason));
  if (result.verification) assistant.append(el("p", result.verification, "message-meta"));
  if (result.efficiency?.local_calls != null) {
    const m = result.efficiency;
    assistant.append(el("p", pairs([m.local_calls + " appels locaux", m.cloud_turns + " tours cloud",
      m.deterministic_operations + " opérations Python", m.cache_hits + " réutilisations",
      m.retries ? m.retries + " reprises" : "", m.local_failures ? m.local_failures + " échecs locaux" : ""]),
    "message-meta"));
  }
  if (turn.status === "approval_required") assistant.append(el("p", route.reason, "message-content"));
  if (turn.status === "waiting_quota" && result.quota?.retry_not_before_utc) {
    const retry = new Date(result.quota.retry_not_before_utc).toLocaleString("fr-FR");
    assistant.append(el("p", "Réinitialisation de la fenêtre attendue le " + retry, "message-meta"));
  }
  if (["queued", "running"].includes(turn.status)) {
    assistant.append(el("p", turn.status === "queued" ? "La demande est dans la file d’exécution." : "La demande est en cours de traitement.", "message-content"));
    const preview = el("div");
    preview.dataset.preview = turn.id;
    assistant.append(preview);
  }
  const actions = el("div", "", "message-actions");
  if (result.answer || result.partial_answer) {
    actions.append(copyButton("Copier la réponse", result.answer || result.partial_answer));
  }
  if (canRegenerate(turn)) {
    const control = button("Régénérer", () => regenerate(turn));
    control.disabled = active.has(state.current?.turns.at(-1)?.status);
    actions.append(control);
  }
  if (latest && (turn.status === "queued" || turn.status === "running" && turn.interrupt_state)) {
    const requested = turn.interrupt_state === "requested";
    const control = button(requested ? "Arrêt demandé" : "Arrêter", async () => {
      control.disabled = true;
      try {
        await api("/api/stop", {id: turn.id});
        await updateConversation();
      } catch (error) {
        control.disabled = false;
        requestError(error);
      }
    });
    control.disabled = requested;
    actions.append(control);
  }
  actions.append(button("Journal", () => {
    selectEventTurn(turn.id);
    toggleJournal(true);
  }));
  const link = nativeLink(turn.thread_id);
  if (link) actions.append(link);
  const delegation = latest && !active.has(turn.status) &&
    result.tasks?.find(task => task.status === "approval_required" && task.engine === "codex" &&
      task.depends_on.every(id => result.tasks.some(dep => dep.id === id && dep.analysis?.answer)));
  if (delegation) {
    actions.append(button("Préparer " + delegation.id + " dans Codex", () => {
      if (prompt.value.trim() || state.files.length || state.uploads.length) {
        requestError(new Error("Envoyez votre brouillon ou ouvrez une demande vide avant de préparer cette sous-tâche."));
        return;
      }
      prompt.value = "Autorise " + delegation.id + " du plan";
      $("mode").value = "codex";
      $("mode").dispatchEvent(new Event("change"));
      $("advanced").open = true;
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
  if (latest && ["needs_review", "interrupted"].includes(turn.status) &&
      ["local", "python"].includes(route.engine) && turn.request.manifest) {
    actions.append(button("Reprendre localement", async () => {
      if (state.flight) return;
      state.flight = true;
      updateSend();
      try {
        await api("/api/turn", {id: uid(), conversation: state.id, retry_from: turn.id});
        await updateConversation();
      } catch (error) {
        requestError(error);
      } finally {
        state.flight = false;
        updateSend();
      }
    }));
  }
  if (latest && result.escalation_available) {
    actions.append(button("Préparer une analyse Codex", () => {
      if (prompt.value.trim() || state.files.length || state.uploads.length) return;
      prompt.value = turn.request.prompt;
      state.escalateFrom = turn.id;
      state.files = [...turn.request.files];
      $("mode").value = "codex";
      $("mode").dispatchEvent(new Event("change"));
      $("advanced").open = true;
      drawAttachments();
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
  assistant.append(actions, activityBlock(turn));
  card.append(user, assistant);
  return card;
}

function drawConversation() {
  const turns = state.current?.turns || [];
  const latest = turns.at(-1);
  const key = revision(latest);
  const nearBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 100;
  const previousScroll = messages.scrollTop;
  $("current-project").textContent = state.project || "";
  $("current-title").textContent = state.current?.title || "Nouvelle conversation";
  $("manage-thread").hidden = !state.current;
  $("welcome").hidden = turns.length > 0;
  const topLink = $("top-codex");
  const thread = turns.findLast(turn => codexLink(turn.thread_id))?.thread_id;
  topLink.hidden = !thread;
  if (thread) topLink.href = codexLink(thread);
  if (key !== state.turnKey || (!key && $("turns").childElementCount)) {
    $("turns").replaceChildren(...turns.map(t => turnNode(t, t === latest)));
    state.turnKey = key;
    if (nearBottom) jumpToLatest();
    else messages.scrollTop = previousScroll;
  }
  state.busy = !!(latest && active.has(latest.status)) || (!!state.id && !state.current);
  if (latest && !state.eventTurn) selectEventTurn(latest.id);
  else if (!latest) selectEventTurn(null);
  updateSend();
}

function revision(turn) {
  return turn ? pairs([turn.id, turn.status, turn.updated, turn.thread_id, turn.interrupt_state]) : "";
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
  if (event.kind === "Appel local" && data.num_ctx) {
    const phases = {extraction: "Extraction", compression: "Compression", synthesis: "Synthèse",
                    final: "Réponse finale", edit: "Correction"};
    row.append(el("p", pairs([phases[data.phase], "Contexte " + data.num_ctx,
      "Plafond " + data.num_predict, data.effort && "Raisonnement " + data.effort])));
  }
  if (data.seconds != null && data.phase) row.append(el("p", data.seconds + " s"));
  if (event.kind === "Ressources locales") {
    const values = [data.ram_available_mib != null && "RAM libre " + data.ram_available_mib + " Mio",
                    data.vram_free_mib != null && "VRAM libre " + data.vram_free_mib + " Mio",
                    data.offload_percent != null && "Modèle en VRAM " + data.offload_percent + " %"];
    if (values.some(Boolean)) row.append(el("p", pairs(values)));
  }
  if (event.kind === "Contexte préparé") {
    row.append(el("p", pairs([data.prompt_estimated_tokens + " estimés dans la demande",
      data.prepared_estimated_tokens + " dans le message préparé", data.sources_estimated_tokens + " dans les sources",
      data.attachments_estimated_tokens + " dans les pièces texte", data.image_count + " image(s)",
      data.instruction_files + " fichier(s) d’instructions", data.native_history_reused ? "Session reprise" : ""])));
  }
  return row;
}

async function readEvents() {
  if ($("journal").hidden || !state.eventTurn) return;
  const turn = state.eventTurn;
  const cursor = state.eventCursor;
  const response = await api("/api/events?turn=" + turn + "&after=" + cursor);
  if (turn !== state.eventTurn || cursor !== state.eventCursor) return;
  $("event-list").append(...response.filter(event => event.kind !== "Réponse partielle").map(eventNode));
  if (response.length) {
    $("journal-empty").hidden = true;
    state.eventCursor = response.at(-1).id;
  }
}

async function readPreview(turn) {
  if (!turn || !["queued", "running"].includes(turn.status)) return;
  if (state.preview.id !== turn.id) state.preview = {id: turn.id, cursor: 0, items: new Map(), progress: ""};
  const preview = state.preview;
  const seq = state.selection;
  const events = await api("/api/events?turn=" + turn.id + "&after=" + preview.cursor);
  if (seq !== state.selection || preview !== state.preview) return;
  for (const event of events) {
    preview.cursor = event.id;
    if (event.kind === "Réponse partielle") {
      const data = event.data || {};
      const item = data.item || event.detail;
      const text = data.reset ? "" : data.text ?? ((preview.items.get(item) || "") + (data.delta || ""));
      preview.items.set(item, text.slice(0, 256000));
    } else if (["Lecture", "Moteur", "Sous-tâche", "Commande en cours", "Commande", "Tests indépendants",
                "Fragments", "Compression", "Reprise locale", "Activité agent Codex"].includes(event.kind)) {
      preview.progress = event.kind + " · " + event.detail;
    }
  }
  const node = document.querySelector('[data-preview="' + turn.id + '"]');
  if (node && (events.length || !node.childElementCount)) {
    const nearBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 100;
    node.replaceChildren(...[...preview.items.values()].filter(Boolean).map(richText));
    if (preview.progress) node.append(el("p", preview.progress, "message-meta"));
    if (nearBottom) jumpToLatest();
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
    await readPreview(state.current?.turns.at(-1));
    const latest = state.current?.turns.at(-1);
    const inline = latest && document.querySelector('[data-activity="' + latest.id + '"]');
    if (inline) await readActivity(inline, latest.id);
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
  const native = el("input");
  native.type = "checkbox";
  native.checked = localStorage.getItem("aieos-open-native") === "true";
  const nativeLabel = el("label");
  nativeLabel.append(native, document.createTextNode(" Ouvrir cette session dans Codex sur Windows"));
  content.append(nativeLabel);
  const actions = el("div", "", "dialog-actions");
  const allow = button("Autoriser et vérifier le quota", async () => {
    allow.disabled = true;
    try {
      await decide(turn, true, native.checked);
      localStorage.setItem("aieos-open-native", String(native.checked));
      dialog.close();
    } catch (error) {
      dialogError(error);
      allow.disabled = false;
    }
  }, "primary-button");
  actions.append(button("Revenir", () => dialog.close()), allow);
  content.append(actions);
}

async function decide(turn, approved, openNative = false) {
  await api("/api/authorize", {id: turn.id, approved, open_native: openNative});
  selectEventTurn(turn.id);
  if (approved && matchMedia("(min-width: 1051px)").matches) toggleJournal(true);
  await updateConversation();
}

function drawAttachments() {
  const rack = $("attachments");
  rack.replaceChildren();
  if (state.editedFrom) {
    const chip = el("span", "", "project-chip");
    const remove = button("×", () => { state.editedFrom = null; drawAttachments(); });
    remove.setAttribute("aria-label", "Retirer la référence au message modifié");
    chip.append(el("span", "Modification d’un ancien prompt"), remove);
    rack.append(chip);
  }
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
    const view = button("Aperçu", () => previewAttachment(upload.file.name, async () => upload.file).catch(dialogError));
    view.setAttribute("aria-label", "Prévisualiser " + upload.file.name);
    chip.append(view, remove);
    rack.append(chip);
  }
  rack.hidden = !rack.childElementCount;
  renderModels();
  updateSend();
}

function addFiles(files) {
  requestError(null);
  for (const file of files) {
    const extension = file.name.split(".").at(-1).toLowerCase();
    if (!$("attachment-input").accept.split(",").includes("." + extension)) {
      requestError(new Error("Format de pièce jointe non pris en charge : " + file.name));
      continue;
    }
    if (state.uploads.some(upload => upload.file.name.toLowerCase() === file.name.toLowerCase())) continue;
    const total = state.uploads.reduce((size, upload) => size + upload.file.size, file.size);
    if (state.uploads.length >= 8 || total > 20 * 1024 ** 2 || !file.size || file.size > 8 * 1024 ** 2) {
      requestError(new Error("Joignez jusqu’à 8 fichiers, 8 Mio chacun et 20 Mio au total."));
      continue;
    }
    const preview = isImage(file.name) ? URL.createObjectURL(file) : null;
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
    estimate: $("estimate").value, reserve: $("reserve").value || "10", resume_from: state.resumeFrom,
    escalate_from: mode === "codex" ? state.escalateFrom : null, edited_from: state.editedFrom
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

function manualEngine() {
  return ["codex", "coding"].includes($("mode").value) ? "codex" : "local";
}

async function loadModels(refresh = false, preferred, effort) {
  const mode = $("mode").value;
  const engine = manualEngine();
  const seq = ++state.modelRequest;
  const models = await api("/api/models?provider=" + engine + "&refresh=" + Number(refresh));
  if (mode !== $("mode").value || seq !== state.modelRequest) return;
  state.models = models;
  renderModels(preferred, effort);
}

function renderModels(preferred, effort) {
  const mode = $("mode").value;
  const engine = manualEngine();
  const vision = state.uploads.some(upload => isImage(upload.file.name));
  const compatible = state.models[engine].filter(item =>
    (vision ? item.vision : (item.completion ?? engine === "codex")) &&
    (mode !== "coding" || item.tools !== false));
  const modelSelect = $("model");
  const prev = preferred ?? modelSelect.value;
  modelSelect.replaceChildren(new Option(vision ? "Vision automatique" : "Par défaut", ""),
    ...compatible.map(item => new Option(item.model, item.model)));
  if (compatible.some(item => item.model === prev)) modelSelect.value = prev;
  modelSelect.disabled = mode === "auto";
  $("model-status").textContent = pairs([...(state.models.errors || []),
    vision && mode !== "auto" && !compatible.length ? "Aucun modèle vision déclaré pour ce moteur." : ""]);
  loadEffort(effort);
}

function loadEffort(preferred) {
  const item = state.models[manualEngine()].find(x => x.model === $("model").value);
  const control = $("effort");
  const last = preferred ?? control.value;
  control.replaceChildren(new Option("Par défaut", ""), ...(item?.efforts || []).map(e => new Option(e, e)));
  control.value = item?.efforts?.includes(last) ? last : "";
  control.disabled = !item?.efforts?.length || $("mode").value === "auto";
  const flag = value => value === true ? "oui" : value === false ? "non" : "non déclaré";
  $("model-capabilities").textContent = item ? pairs([
    "Texte " + flag(item.completion), "Vision " + flag(item.vision), "Outils " + flag(item.tools),
    "Raisonnement " + flag(item.reasoning)]) : "";
}

function manageConversation() {
  const current = state.current;
  if (!current) return;
  openDialog("Gérer la conversation");
  const field = el("label", "Titre", "field");
  const title = el("input");
  title.maxLength = 120;
  title.value = current.title;
  field.append(title);
  const actions = el("div", "", "dialog-actions");
  const save = button("Renommer", async () => {
    save.disabled = true;
    try {
      await api("/api/conversation/rename", {id: current.id, title: title.value});
      if (state.id === current.id && state.current) {
        state.current.title = title.value.trim();
        drawConversation();
      }
      dialog.close();
      await loadList();
    } catch (error) {
      dialogError(error);
    } finally {
      save.disabled = false;
    }
  }, "primary-button");
  const remove = button("Supprimer…", () => {
    openDialog("Supprimer la conversation ?");
    content.append(el("p", "Les messages, événements et pièces jointes de cette conversation seront supprimés d’AIEOS. Les rapports indépendants et la session Codex native restent accessibles."));
    const confirm = button("Supprimer la conversation", async () => {
      confirm.disabled = true;
      try {
        await api("/api/conversation/delete", {id: current.id, confirmed: true});
        dialog.close();
        if (state.id === current.id) await selectConversation(null);
        await loadList();
      } catch (error) {
        dialogError(error);
        confirm.disabled = false;
      }
    }, "primary-button");
    const row = el("div", "", "dialog-actions");
    row.append(button("Revenir", manageConversation), confirm);
    content.append(row);
  });
  actions.append(remove, save);
  content.append(field, actions);
  title.focus();
  title.select();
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

async function projectMemory() {
  const name = state.project;
  const conversation = state.current?.project === name ? state.current.id : null;
  openDialog("Mémoire · " + name);
  const fields = el("div", "", "dialog-list");
  const actions = el("div", "", "dialog-actions");
  const results = el("div", "", "dialog-list");
  const notice = el("p", "", "muted");
  notice.setAttribute("aria-live", "polite");
  content.append(fields, actions, notice, results);
  const field = (text, control) => {
    const label = el("label", text, "field");
    label.append(control);
    fields.append(label);
    return control;
  };
  const query = field("Rechercher", el("input"));
  query.maxLength = 400;
  const call = (path, payload) => api("/api/memory" + path, {project:name, ...payload});
  const labels = {
    episodic:"Mission ou résultat", semantic:"Connaissance ou décision", procedural:"Méthode",
    user_claim:"Déclaration utilisateur", hypothesis:"Hypothèse", verified:"Résultat vérifié"
  };
  async function load(synthesize = false, offset = 0) {
    actions.querySelectorAll("button").forEach(control => control.disabled = true);
    notice.textContent = synthesize ? "Synthèse Ollama en cours…" : "";
    try {
      const options = $("mode").value === "local" ? {model:$("model").value, effort:$("effort").value} : {};
      const data = await call("", {query:query.value.trim(), synthesize, offset, ...options});
      results.replaceChildren();
      notice.textContent = data.warning || (data.local_calls ? "Synthèse locale à vérifier avec les sources." : "");
      if (data.local_calls) {
        const counts = [data.input_tokens, data.output_tokens];
        results.append(el("p", pairs([data.model,
          counts.every(Number.isInteger) ? `${counts[0]} tokens en entrée, ${counts[1]} en sortie` : "Tokens non observés"]), "muted"));
      }
      if (data.answer || data.partial) results.append(el("pre", data.answer || data.partial));
      if (!data.rows.length) results.append(el("p", "Aucun souvenir trouvé.", "muted"));
      for (const row of data.rows) {
        const detail = el("details");
        detail.append(el("summary", `[${row.id}] ${row.topic} · ${labels[row.evidence]}${row.replaced ? " · Remplacé" : ""}`),
                      el("p", row.body),
                      el("p", [labels[row.category], row.source, row.created, row.conversation].filter(Boolean).join(" · "), "muted"));
        detail.append(copyButton("Copier le souvenir", `[${row.id}] ${row.topic} · ${labels[row.evidence]}${row.replaced ? " · Remplacé" : ""}\n${row.body}\nSource : ${row.source} · ${row.created}`));
        if (!row.replaced) detail.append(button("Remplacer", () => edit(row)));
        detail.append(button("Supprimer", async () => {
          if (!window.confirm("Supprimer ce souvenir de la mémoire du projet ?")) return;
          try {
            await call("/delete", {id:row.id,confirmed:true});
            await load();
          } catch (error) { dialogError(error); }
        }));
        results.append(detail);
      }
      if (!query.value.trim() && offset) results.append(button("Page précédente", () => load(false,offset - 40)));
      if (!query.value.trim() && data.rows.length === 40) results.append(button("Page suivante", () => load(false,offset + 40)));
    } catch (error) {
      notice.textContent = error.message;
    } finally {
      actions.querySelectorAll("button").forEach(control => control.disabled = false);
    }
  }
  function search() {
    fields.replaceChildren(query.parentElement);
    actions.replaceChildren(button("Rechercher", () => load()),
                            button("Synthétiser avec Ollama", () => {
                              if (query.value.trim()) load(true);
                              else notice.textContent = "Saisissez d’abord une question.";
                            }), button("Ajouter un souvenir", () => edit()));
    return load();
  }
  function edit(row) {
    const queryLabel = query.parentElement;
    fields.replaceChildren(queryLabel);
    const editor = el("div", "", "dialog-list");
    fields.append(editor);
    function input(label, control) {
      field(label, control);
      editor.append(control.parentElement);
      return control;
    }
    const topic = input("Sujet", el("input"));
    topic.maxLength = 80;
    topic.value = row?.topic || "";
    topic.readOnly = Boolean(row);
    const body = input("Souvenir à valider", el("textarea"));
    body.maxLength = 600;
    body.value = row?.body || "";
    const source = input("Référence de la source", el("input"));
    source.maxLength = 180;
    source.value = row?.source || "";
    function select(label, keys, value) {
      const control = input(label, el("select"));
      control.replaceChildren(...keys.map(key => new Option(labels[key],key)));
      control.value = value;
      return control;
    }
    const category = select("Catégorie", ["episodic","semantic","procedural"],row?.category || "semantic");
    const evidence = select("Niveau de preuve", ["user_claim","hypothesis","verified"],row?.evidence || "user_claim");
    results.replaceChildren();
    notice.textContent = "Enregistrez uniquement ce que vous avez relu et approuvé.";
    const save = button(row ? "Valider le remplacement" : "Valider le souvenir", async () => {
      save.disabled = true;
      try {
        await call("/save",{topic:topic.value, body:body.value, source:source.value, category:category.value,
                            evidence:evidence.value, conversation:row?.conversation || conversation,
                            replace:row?.id, confirmed:true});
        query.value = "";
        await search();
      } catch (error) {
        notice.textContent = error.message;
      } finally { save.disabled = false; }
    }, "primary-button");
    actions.replaceChildren(save, button("Annuler", search));
    body.focus();
  }
  query.addEventListener("keydown", event => {
    if (event.key === "Enter" && actions.firstChild?.textContent === "Rechercher") load();
  });
  await search();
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
  resizePrompt();
  updateSend();
  scheduleRecommendation();
});
prompt.addEventListener("paste", event => {
  const clipboard = event.clipboardData;
  if (!clipboard) return;
  const images = [...clipboard.items].filter(item => item.kind === "file" && ["image/png", "image/jpeg"].includes(item.type))
    .map(item => item.getAsFile()).filter(Boolean);
  if (!images.length) return;
  event.preventDefault();
  const text = clipboard.getData("text/plain");
  if (text) prompt.setRangeText(text, prompt.selectionStart, prompt.selectionEnd, "end");
  addFiles(images.map(file => new File([file], "capture-" + uid().slice(0, 12) +
    (file.type === "image/jpeg" ? ".jpg" : ".png"), {type: file.type})));
  resizePrompt();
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
$("manage-thread").addEventListener("click", manageConversation);
let searchTimer;
$("thread-search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadList().catch(requestError), 160);
});
project.addEventListener("change", () => {
  state.project = project.value;
  selectConversation(null);
});
$("toggle-sidebar").addEventListener("click", () => toggleSidebar(!$("sidebar").classList.contains("open")));
$("toggle-journal").addEventListener("click", () => toggleJournal($("journal").hidden));
$("close-journal").addEventListener("click", () => toggleJournal(false));
$("close-dialog").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", releasePreview);
$("history").addEventListener("click", () => missionHistory().catch(dialogError));
$("capabilities").addEventListener("click", () => capabilities().catch(dialogError));
$("project-memory").addEventListener("click", () => projectMemory().catch(dialogError));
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
    resizePrompt();
    updateSend();
    scheduleRecommendation();
    if (type === "summarize") $("attachment-input").click();
    else chooseProjectFiles().catch(dialogError);
  });
}

async function initialize() {
  resizePrompt();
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
