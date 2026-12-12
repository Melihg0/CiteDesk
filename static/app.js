// CiteDesk arayüzü: belge listesi, yükleme + durum sorgulama, sohbet, silme, kalan haklar, kanıt kartları ve PDF paneli.
// Backend ile yalnızca göreli /api/... adresleri üzerinden konuşur. Metinler i18n.js'te, PDF paneli viewer.js'te.

const MAX_DOCS = 5;            // backend CHAT_MAX_DOCUMENTS
const MAX_CHARS = 2000;        // backend CHAT_MESSAGE_MAX_CHARS
const MAX_FILE_MB = 20;        // backend MAX_UPLOAD_BYTES
const POLL_MS = 3000;          // işlenen belge varken listenin yenilenme aralığı
const SIDEBAR_KEY = "citedesk.sidebar";  // sol kenar tercihi (localStorage)
const WEB_KEY = "citedesk.web";          // "Web'de de ara" tercihi (localStorage)
// Tarayıcı saklamayı engelliyorsa (ör. çerezler kapalı) tercihler hatasız atlanır, uygulama yine açılır
const storage = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { return; } },
};
const LEGAL_SOURCE_TYPES = ["pdf", "web"];  // backend LEGAL_SOURCE_TYPES
const ANALYSIS_POLL_MS = 3000;              // hukuk analizi hazırlanırken durumun sorulma aralığı
const LEVEL_KEYS = { low: "level_low", medium: "level_medium", high: "level_high" };  // risk ve bayrak önemi

const SUGGESTIONS = [
  { icon: "book-open", key: "suggestion_overview" },
  { icon: "list-checks", key: "suggestion_findings" },
  { icon: "flask-conical", key: "suggestion_method" },
];
const THINKING_STEPS = ["step_route", "step_search", "step_write", "step_verify"];
const THINKING_STEPS_WEB = ["step_route", "step_search", "step_web", "step_write", "step_verify"];

const state = {
  documents: [],          // GET /api/documents (ready + processing gösterilir)
  documentsLoaded: false, // liste bir kez geldiyse listede olmayan belge silinmiş demektir
  chatDocIds: [],         // açık sohbetin belgeleri; silinenler üstte "Belge silinmiş" görünür
  chats: [],              // GET /api/chat (geçmiş sohbetler, en yeni üstte)
  lastQuotes: null,       // bir önceki cevabın alıntıları (Set); aynı kanıt tekrar gelirse kartlar yerine küçük işaret
  statusById: {},         // önceki durumlar: hazır / hata geçişini yakalamak için
  selected: new Set(),
  chatId: null,
  mode: "general",        // "general" | "legal"; sohbetin modu sohbet boyunca sabit
  analysisEntry: null,    // açık hukuk sohbetinin analiz balonu (durumu sorulurken güncellenir)
  analysisTimer: null,
  sending: false,
  hasMessages: false,
  entries: [],            // ekrandaki asistan balonları: { kind, node, ... }; dil değişince yerinde yeniden çizilir
  session: null,          // GET /api/session (kalan haklar)
  pollTimer: null,
  viewer: { docId: null, title: "", page: null, searchText: "", language: null, kind: null },
  sidebarCollapsed: storage.get(SIDEBAR_KEY) === "collapsed",  // kullanıcının kalıcı tercihi
  sidebarBeforeViewer: null,   // PDF açılmadan önceki kenar durumu (panel kapanınca geri dönülür)
};

const $ = (id) => document.getElementById(id);
const els = {
  app: $("app"), docList: $("docList"), chatList: $("chatList"), chatCount: $("chatCount"),
  tabDocs: $("tabDocs"), tabChats: $("tabChats"), selCount: $("selCount"), chips: $("selectedChips"),
  thread: $("thread"), messages: $("messages"), input: $("input"), send: $("sendBtn"),
  charCount: $("charCount"), composerBox: $("composerBox"), fileInput: $("fileInput"),
  dropzone: $("dropzone"), newChat: $("newChatBtn"), menuBtn: $("menuBtn"),
  viewerTitle: $("viewerTitle"), viewerPage: $("viewerPage"), viewerBody: $("viewerBody"),
  viewerExternal: $("viewerExternal"), viewerClose: $("viewerClose"), toasts: $("toasts"),
  collapseBtn: $("collapseBtn"), railExpand: $("railExpand"), railNewChat: $("railNewChat"),
  railUpload: $("railUpload"), railCount: $("railCount"), quota: $("quota"),
  ytForm: $("ytForm"), ytInput: $("ytInput"), ytButton: $("ytButton"), viewerIcon: $("viewerIcon"),
  webForm: $("webForm"), webInput: $("webInput"), webButton: $("webButton"), webToggle: $("webToggle"),
  modeButtons: document.querySelectorAll("[data-mode]"),
};

// Bağlantıyla eklenen kaynak türleri: form, uç nokta ve toast metinleri
const LINK_SOURCES = {
  youtube: { type: "youtube", endpoint: "/api/documents/upload-youtube", form: els.ytForm, input: els.ytInput, button: els.ytButton,
             startedKey: "youtube_started", alreadyKey: "youtube_already" },
  web: { type: "web", endpoint: "/api/documents/upload-web", form: els.webForm, input: els.webInput, button: els.webButton,
         startedKey: "web_started", alreadyKey: "web_already" },
};

// ---------- Yardımcılar ----------
function icons() {
  if (window.lucide) window.lucide.createIcons();
}

// Başlığın yanındaki küçük "i": guide.js dokununca ya da üstüne gelince kısa açıklamayı gösterir
function infoTip(key) {
  return `<button class="info-tip" type="button" data-tip-key="${key}" aria-expanded="false" aria-label="${escapeHtml(t("guide_info_label"))}"><i data-lucide="info"></i></button>`;
}

function el(tag, className, html) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (html !== undefined) node.innerHTML = html;
  return node;
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

// Modelin yazdığı sade markdown'u (paragraf, madde, **kalın**, `kod`) güvenli HTML'e çevirir
function renderMarkdown(text) {
  const inline = (s) => escapeHtml(s)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
  const blocks = String(text || "").trim().split(/\n{2,}/);
  return blocks.map((block) => {
    const lines = block.split("\n").filter((l) => l.trim());
    if (lines.length && lines.every((l) => /^\s*[-*•]\s+/.test(l))) {
      return "<ul>" + lines.map((l) => `<li>${inline(l.replace(/^\s*[-*•]\s+/, ""))}</li>`).join("") + "</ul>";
    }
    if (lines.length && lines.every((l) => /^\s*\d+[.)]\s+/.test(l))) {
      return "<ol>" + lines.map((l) => `<li>${inline(l.replace(/^\s*\d+[.)]\s+/, ""))}</li>`).join("") + "</ol>";
    }
    if (lines.length && /^#{1,4}\s+/.test(lines[0])) {
      const head = `<h4>${inline(lines[0].replace(/^#{1,4}\s+/, ""))}</h4>`;
      const rest = lines.slice(1);
      return head + (rest.length ? `<p>${rest.map(inline).join("<br>")}</p>` : "");
    }
    // Karışık blok: madde satırlarını listeye, diğerlerini paragrafa koy
    let html = "", list = [];
    const flush = () => { if (list.length) { html += "<ul>" + list.join("") + "</ul>"; list = []; } };
    let para = [];
    const flushPara = () => { if (para.length) { html += `<p>${para.join("<br>")}</p>`; para = []; } };
    for (const line of lines) {
      if (/^\s*[-*•]\s+/.test(line)) { flushPara(); list.push(`<li>${inline(line.replace(/^\s*[-*•]\s+/, ""))}</li>`); }
      else { flush(); para.push(inline(line)); }
    }
    flushPara(); flush();
    return html;
  }).join("");
}

// Saniyeyi "m:ss" ya da bir saati aşarsa "h:mm:ss" yazar
function formatTime(totalSeconds) {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(seconds / 3600), m = Math.floor((seconds % 3600) / 60), s = String(seconds % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

function watchUrl(videoId, seconds) {
  return `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}&t=${Math.max(0, Math.floor(seconds))}s`;
}

function findDocument(docId) {
  return state.documents.find((d) => d.doc_id === docId);
}

// Kaynak sayfada alıntıyı vurgulayan metin parçası bağlantısı (#:~:text=). Kısa eşleşmede metnin tamamı, uzunda
// başı ve sonu (textStart,textEnd) kullanılır; tarayıcı destekmiyorsa sayfa vurgusuz açılır. encodeURIComponent
// "-" karakterini kodlamaz, ama metin parçası sözdiziminde anlamı var: ayrıca kodlanır
const FRAGMENT_EDGE_WORDS = 4;
function textFragmentUrl(sourceUrl, text) {
  const words = (text || "").split(/\s+/).filter(Boolean);
  if (!words.length) return sourceUrl;
  const trim = (word) => word.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "");
  const part = (list) => {
    const edge = [...list];
    edge[0] = trim(edge[0]);
    edge[edge.length - 1] = trim(edge[edge.length - 1]);
    return encodeURIComponent(edge.join(" ").trim()).replace(/-/g, "%2D");
  };
  const parts = words.length <= FRAGMENT_EDGE_WORDS * 2
    ? [part(words)]
    : [part(words.slice(0, FRAGMENT_EDGE_WORDS)), part(words.slice(-FRAGMENT_EDGE_WORDS))];
  // Adreste zaten # varsa yönerge onun arkasına eklenir (#bolum:~:text=...); ikinci # bağlantıyı bozar
  const separator = sourceUrl.includes("#") ? ":~:text=" : "#:~:text=";
  return parts.every(Boolean) ? `${sourceUrl}${separator}${parts.join(",")}` : sourceUrl;
}

// Web belgesinin adresi yalnızca http(s) ise bağlantı olarak kullanılır
function webSourceUrl(doc) {
  return doc && doc.source_url && /^https?:\/\//i.test(doc.source_url) ? doc.source_url : null;
}

function locationLabel(item) {
  if (item.source_type === "youtube") return formatTime(item.location);
  return t(item.source_type === "web" ? "location_section" : "location_page", { location: item.location });
}

function toast(kind, title, body = "") {
  const icon = { success: "circle-check", error: "circle-alert", info: "info" }[kind] || "info";
  const node = el("div", `toast ${kind}`,
    `<i data-lucide="${icon}"></i><div><b>${escapeHtml(title)}</b>${body ? escapeHtml(body) : ""}</div>`);
  els.toasts.appendChild(node);
  icons();
  setTimeout(() => { node.classList.add("leaving"); setTimeout(() => node.remove(), 300); }, kind === "error" ? 7000 : 4000);
}

// fetch sarmalayıcı: hata olursa backend'in "detail" mesajını (arayüz dilinde) taşıyan bir Error fırlatır
async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw Object.assign(new Error(t("error_network")), { status: 0 });
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = t("error_invalid_request");
    if (!detail) {
      detail = response.status === 524 || response.status === 504
        ? t("error_timeout")
        : t("error_status", { status: response.status });
    }
    throw Object.assign(new Error(detail), { status: response.status, code: data && data.code });
  }
  return data;
}

// ---------- Oturum ----------
function waitLabel(seconds) {
  return seconds >= 3600
    ? t("wait_hours", { count: Math.ceil(seconds / 3600) })
    : t("wait_minutes", { count: Math.max(1, Math.ceil(seconds / 60)) });
}

// Kalan hakları kenarda gösterir; ilk çağrı oturum cookie'sini de oluşturur
async function loadSession() {
  try {
    state.session = await api("/api/session");
  } catch {
    return;   // gösterge gelmezse uygulama yine çalışır
  }
  renderQuota();
}

function renderQuota() {
  const session = state.session;
  if (!session) return;
  els.quota.hidden = !session.limits_enabled;
  els.quota.innerHTML = `<div class="quota-head">${t("quota_head", { hours: session.window_hours })}</div>` +
    [["quota_uploads", session.uploads], ["quota_questions", session.questions]].map(([label, quota]) => `
      <div class="quota-row${quota.remaining ? "" : " empty-quota"}">
        <span>${t(label)}</span><b>${quota.remaining}/${quota.limit}</b>
        <small>${quota.reset_in_seconds ? t("quota_reset", { wait: waitLabel(quota.reset_in_seconds) }) : ""}</small>
      </div>`).join("");
}

// ---------- Belgeler ----------
async function loadDocuments({ notify = true } = {}) {
  let docs;
  try {
    docs = await api("/api/documents");
  } catch (error) {
    if (!state.documents.length) els.docList.innerHTML = `<li class="doc-empty">${escapeHtml(error.message)}</li>`;
    return;
  }

  // Durum geçişleri: processing → ready / failed
  for (const doc of docs) {
    const before = state.statusById[doc.doc_id];
    if (notify && before === "processing" && doc.status === "ready") {
      toast("success", t("doc_ready"), doc.title);
      autoSelect(doc);
    }
    if (notify && before === "processing" && doc.status === "failed") {
      toast("error", t("doc_failed", { title: doc.title }), doc.error_message || "");
      state.selected.delete(doc.doc_id);
    }
    state.statusById[doc.doc_id] = doc.status;
  }

  state.documents = docs.filter((d) => d.status === "ready" || d.status === "processing");
  state.documentsLoaded = true;
  // Artık listede olmayan ya da hazır olmayan belgeleri seçimden çıkar
  for (const id of [...state.selected]) {
    if (!state.documents.some((d) => d.doc_id === id && d.status === "ready")) state.selected.delete(id);
  }
  renderDocuments();
  markDeletedEvidence();
  schedulePolling();
}

function documentExists(docId) {
  return !state.documentsLoaded || state.documents.some((d) => d.doc_id === docId);
}

// Silinen belgenin kanıt kartları ve sayfa işaretleri PDF açmaz, silindiğini gösterir
function markDeletedEvidence() {
  els.thread.querySelectorAll("[data-doc-id]").forEach((node) =>
    node.classList.toggle("gone", !documentExists(node.dataset.docId)));
}

async function deleteDocument(doc) {
  if (!window.confirm(t("doc_delete_confirm", { title: doc.title }))) return;
  try {
    await api(`/api/documents/${encodeURIComponent(doc.doc_id)}`, { method: "DELETE" });
  } catch (error) {
    if (error.status !== 404) {   // 404: başka sekmede silinmiş, liste yenilenir
      toast("error", t("doc_delete_failed"), error.message);
      return;
    }
  }
  state.selected.delete(doc.doc_id);
  delete state.statusById[doc.doc_id];
  if (state.viewer.docId === doc.doc_id) closeViewer();
  toast("success", t("doc_deleted_toast"), doc.title);
  await loadDocuments();
}

function schedulePolling() {
  const anyProcessing = state.documents.some((d) => d.status === "processing");
  if (anyProcessing && !state.pollTimer) {
    state.pollTimer = setInterval(() => loadDocuments(), POLL_MS);
  } else if (!anyProcessing && state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function renderDocuments() {
  els.docList.innerHTML = "";
  if (!state.documents.length) {
    els.docList.innerHTML = `<li class="doc-empty">${t("doc_empty")}</li>`;
  }
  for (const doc of state.documents) {
    const processing = doc.status === "processing";
    const selected = state.selected.has(doc.doc_id);
    const video = doc.source_type === "youtube";
    const web = doc.source_type === "web";
    const scanning = processing && doc.ocr_pages?.length === 0;
    const ocr = !processing && doc.ocr_pages?.length > 0;
    const sub = processing
      ? t(scanning ? "doc_processing_scan" : video ? "doc_processing_video" : web ? "doc_processing_web" : "doc_processing")
      : [doc.page_count && plural("pages", doc.page_count), doc.chunk_count && plural("chunks", doc.chunk_count),
        ocr && t("doc_ocr_badge")].filter(Boolean).join(" · ");
    const ineligible = isLegal() && !legalEligible(doc);
    const li = el("li", `doc${selected ? " selected" : ""}${processing ? " processing" : ""}${ineligible ? " ineligible" : ""}`);
    li.innerHTML = `
      <span class="doc-check"><i data-lucide="${processing ? "loader-circle" : "check"}"></i></span>
      <div class="doc-meta">
        <div class="doc-title" title="${escapeHtml(doc.title)}">${escapeHtml(doc.title)}</div>
        <div class="doc-sub"${ocr ? ` title="${escapeHtml(t("ocr_note"))}"` : ""}>${escapeHtml(sub)}</div>
      </div>
      ${processing ? "" : `<button class="doc-open" type="button" title="${t(video ? "doc_open_video" : web ? "doc_open_web" : "doc_open")}"><i data-lucide="eye"></i></button>
      <button class="doc-open row-delete" type="button" title="${t("doc_delete")}"><i data-lucide="trash-2"></i></button>`}`;
    if (!processing) {
      li.addEventListener("click", () => toggleDocument(doc.doc_id));
      li.querySelector(".doc-open").addEventListener("click", (event) => {
        event.stopPropagation();
        openViewer(doc.doc_id, doc.title, video ? 0 : 1);
      });
      li.querySelector(".row-delete").addEventListener("click", (event) => {
        event.stopPropagation();
        deleteDocument(doc);
      });
    }
    els.docList.appendChild(li);
  }
  renderSelection();
  icons();
}

function toggleDocument(docId) {
  if (isLegal()) {
    toggleLegalDocument(docId);
    return;
  }
  if (state.selected.has(docId)) {
    state.selected.delete(docId);
  } else {
    if (state.selected.size >= MAX_DOCS) {
      toast("info", t("doc_limit", { limit: MAX_DOCS }));
      return;
    }
    state.selected.add(docId);
  }
  renderDocuments();
}

function selectedDocuments() {
  return state.documents.filter((d) => state.selected.has(d.doc_id));
}

function renderSelection() {
  const docs = selectedDocuments();
  els.selCount.textContent = `${docs.length}/${MAX_DOCS}`;
  els.railCount.textContent = docs.length;
  els.railCount.dataset.tip = docs.length ? docs.map((d) => d.title).join(", ") : t("no_selection");
  const deleted = state.chatDocIds.filter((id) => !documentExists(id)).length;
  const deletedChips = `<span class="chip gone"><i data-lucide="file-x"></i><span>${t("doc_gone")}</span></span>`.repeat(deleted);
  els.chips.innerHTML = deletedChips + (docs.length
    ? docs.map((d) => `<span class="chip"><i data-lucide="${sourceIcon(d.source_type)}"></i><span>${escapeHtml(d.title)}</span></span>`).join("")
    : `<span class="chips-empty">${t(deleted ? "pick_to_continue" : "pick_to_ask")}</span>`);
  if (isLegal()) {
    els.input.placeholder = !docs.length ? t("legal_pick") : state.chatId ? t("legal_placeholder") : t("legal_placeholder_start");
  } else {
    els.input.placeholder = docs.length
      ? (docs.length === 1 ? t("placeholder_one") : t("placeholder_many", { count: docs.length }))
      : t("placeholder_none");
  }
  els.composerBox.classList.toggle("disabled", !canAsk());
  if (!state.hasMessages) renderEmptyState();
  updateSendButton();
}

function sourceIcon(sourceType) {
  return { youtube: "circle-play", web: "globe" }[sourceType] || "file-text";
}

// ---------- Hukuk modu: seçim kuralları ----------
function isLegal() {
  return state.mode === "legal";
}

function legalEligible(doc) {
  return LEGAL_SOURCE_TYPES.includes(doc.source_type);
}

// Soru sorulabilir mi: belge seçili olmalı; hukuk modunda ayrıca analizle açılmış sohbet olmalı
function canAsk() {
  return state.selected.size > 0 && (!isLegal() || Boolean(state.chatId));
}

// Hazır olan yeni belgeyi seçer: genel modda sınıra kadar ekler; hukuk modunda yalnızca sohbet başlamadıysa ve tür uygunsa tek seçim
function autoSelect(doc) {
  if (!isLegal()) {
    if (state.selected.size < MAX_DOCS) state.selected.add(doc.doc_id);
  } else if (!state.chatId && legalEligible(doc)) {
    state.selected = new Set([doc.doc_id]);
  }
}

// Hukuk modunda tek belge seçilir; analiz başladıktan sonra belge değişmez
function toggleLegalDocument(docId) {
  const doc = findDocument(docId);
  if (state.chatId) {
    toast("info", t("legal_doc_fixed"));
    return;
  }
  if (!doc || !legalEligible(doc)) {
    toast("info", t("legal_source_only"));
    return;
  }
  state.selected = state.selected.has(docId) ? new Set() : new Set([docId]);
  renderDocuments();
}

// Modu değiştirir; sohbetin modu sabit olduğu için yeni sohbet açılır. Hukuk modunda seçimde uygun ilk belge kalır
function setMode(mode) {
  if (mode === state.mode || state.sending) return;
  state.mode = mode;
  if (isLegal()) {
    const first = selectedDocuments().find(legalEligible);
    state.selected = new Set(first ? [first.doc_id] : []);
  }
  renderModeSwitch();
  renderDocuments();   // seçim ve uygun olmayan belgelerin görünümü
  newChat();
}

function renderModeSwitch() {
  els.modeButtons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.mode === state.mode)));
  els.app.classList.toggle("legal-mode", isLegal());
}

// ---------- Yükleme ----------
async function uploadFile(file) {
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    toast("error", t("pdf_only"), file.name);
    return;
  }
  if (file.size > MAX_FILE_MB * 1024 * 1024) {   // büyük dosya boşuna gönderilmesin
    toast("error", t("file_too_large", { limit: MAX_FILE_MB }), file.name);
    els.fileInput.value = "";
    return;
  }
  const form = new FormData();
  form.append("uploaded_file", file);
  setUploading(true);
  try {
    const result = await api("/api/documents/upload-pdf", { method: "POST", body: form });
    state.statusById[result.doc_id] = "processing";
    // Taranmış belgede parça sayısı henüz belli değil
    const detail = result.total_chunks === null ? t("upload_scanned") : plural("chunks", result.total_chunks);
    toast("info", t("upload_started"), `${result.title} · ${plural("pages", result.total_pages)}, ${detail}`);
    await loadDocuments();
  } catch (error) {
    toast("error", t("upload_failed"), error.message);
  } finally {
    loadSession();
    setUploading(false);
    els.fileInput.value = "";
  }
}

// Yükleme alanının başlığı data-i18n anahtarını değiştirir: dil değişse de doğru metin kalır
function setUploading(busy) {
  const title = els.dropzone.querySelector(".dz-title");
  els.dropzone.classList.toggle("busy", busy);
  title.dataset.i18n = busy ? "uploading" : "upload_pdf";
  title.textContent = t(title.dataset.i18n);
}

// Bağlantıyla kaynak ekler (YouTube ya da web): adres sunucuda kontrol edilir, metin arka planda getirilir
async function addLink(event, source) {
  event.preventDefault();
  const url = source.input.value.trim();
  if (!url) return;
  setLinkBusy(source, true);
  try {
    const result = await api(source.endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    source.input.value = "";
    if (result.already_added) {
      toast("info", t(source.alreadyKey), result.title);
      if (result.status === "ready") autoSelect({ doc_id: result.doc_id, source_type: source.type });
    } else {
      state.statusById[result.doc_id] = "processing";
      toast("info", t(source.startedKey), result.title);
    }
    await loadDocuments();
  } catch (error) {
    toast("error", t("upload_failed"), error.message);
  } finally {
    loadSession();
    setLinkBusy(source, false);
  }
}

function setLinkBusy(source, busy) {
  const label = source.button.querySelector("span");
  source.form.classList.toggle("busy", busy);
  label.dataset.i18n = busy ? "link_adding" : "link_add";
  label.textContent = t(label.dataset.i18n);
}

// ---------- Sohbet ----------
function renderEmptyState() {
  if (isLegal()) {
    renderLegalStart();
    return;
  }
  const hasSelection = state.selected.size > 0;
  const feature = (icon, name) => `<div class="feature"><i data-lucide="${icon}"></i>
    <b>${t(`feature_${name}_title`)}</b><span>${t(`feature_${name}_text`)}</span></div>`;
  els.thread.innerHTML = `
    <div class="empty">
      <div class="empty-mark"><i data-lucide="${hasSelection ? "messages-square" : "library"}"></i></div>
      <h1>${t(hasSelection ? "empty_ready_title" : "empty_welcome_title")}</h1>
      <p>${t(hasSelection ? "empty_ready_text" : "empty_welcome_text")}</p>
      ${hasSelection ? `<div class="suggestions">${SUGGESTIONS.map((s) =>
        `<button class="suggestion" type="button" data-key="${s.key}"><i data-lucide="${s.icon}"></i>${escapeHtml(t(s.key))}</button>`).join("")}</div>`
      : `<div class="features">${feature("badge-check", "quote")}${feature("file-search", "page")}${feature("languages", "language")}</div>`}
      <button class="guide-link" type="button" data-guide-open><i data-lucide="circle-help"></i>${t("guide_link")}</button>
    </div>`;
  els.thread.querySelectorAll(".suggestion").forEach((b) =>
    b.addEventListener("click", () => sendMessage(t(b.dataset.key))));
  icons();
}

// ---------- Hukuk analizi ----------
// Hukuk modunun boş ekranı: belge seçiliyse analiz dili ve "Analizi başlat"
function renderLegalStart() {
  const doc = selectedDocuments()[0];
  const previous = els.thread.querySelector("#legalLanguage");   // liste yenilenince seçilen dil kalsın
  const chosen = previous ? previous.value : uiLanguage;
  const options = ["tr", "en"].map((code) =>
    `<option value="${code}"${code === chosen ? " selected" : ""}>${t(code === "tr" ? "language_name_tr" : "language_name_en")}</option>`).join("");
  els.thread.innerHTML = `
    <div class="empty legal-empty">
      <div class="empty-mark"><i data-lucide="scale"></i></div>
      <h1>${t("legal_empty_title")}</h1>
      <p>${t("legal_empty_text")}</p>
      ${doc ? `<div class="legal-start">
        <span class="chip"><i data-lucide="${sourceIcon(doc.source_type)}"></i><span>${escapeHtml(doc.title)}</span></span>
        <label class="legal-lang">${t("legal_language")} <select id="legalLanguage">${options}</select></label>
        <button class="btn btn-primary" id="legalStart" type="button"><i data-lucide="scan-search"></i>${t("legal_start")}</button>
      </div>
      <p class="legal-start-note">${t("legal_start_note")}</p>`
      : `<p class="legal-pick"><i data-lucide="mouse-pointer-click"></i>${t("legal_pick")}</p>`}
      <p class="legal-disclaimer-line">${t("legal_disclaimer")}</p>
    </div>`;
  const button = els.thread.querySelector("#legalStart");
  if (button) button.addEventListener("click", () => startAnalysis(doc.doc_id, els.thread.querySelector("#legalLanguage").value));
  icons();
}

// Analizi başlatır: sunucu hukuk sohbetini açar ve analizi arka plana verir; balon hazır olana kadar durumu sorar
async function startAnalysis(docId, language) {
  if (state.sending) return;
  state.sending = true;
  const button = els.thread.querySelector("#legalStart");
  if (button) button.disabled = true;
  try {
    const result = await api("/api/legal/analyses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_id: docId, language }),
    });
    state.chatId = result.chat_id;
    state.chatDocIds = [docId];
    startThread();
    showAnalysis({ ...result, language, partial: false, error_message: null, analysis: null });
    loadChats();
  } catch (error) {
    toast("error", t("legal_start_failed"), error.message);
    if (button) button.disabled = false;
    if (error.status === 404 || error.status === 409) loadDocuments();
  } finally {
    state.sending = false;
    loadSession();
    renderSelection();
    els.input.focus();
  }
}

function showAnalysis(view) {
  const entry = { kind: "analysis", view };
  state.analysisEntry = entry;
  appendAssistant(entry);
  icons();
  if (view.status === "processing") pollAnalysis(entry);
}

function stopAnalysisPolling() {
  clearTimeout(state.analysisTimer);
  state.analysisTimer = null;
  state.analysisEntry = null;
}

// Analiz bitene kadar belli aralıklarla sorar; sohbet değişirse durur
function pollAnalysis(entry) {
  clearTimeout(state.analysisTimer);
  state.analysisTimer = setTimeout(async () => {
    if (state.analysisEntry !== entry) return;
    try {
      entry.view = await api(`/api/legal/analyses/${encodeURIComponent(entry.view.chat_id)}`);
    } catch (error) {
      if (state.analysisEntry !== entry) return;
      if (error.status !== 404) {   // geçici hata: tekrar sorulur
        pollAnalysis(entry);
        return;
      }
      entry.view = { ...entry.view, status: "failed", error_message: error.message };
    }
    if (state.analysisEntry !== entry) return;
    renderEntry(entry);
    icons();
    if (entry.view.status === "processing") pollAnalysis(entry);
    else if (entry.view.status === "ready") toast("success", t("legal_ready"));
  }, ANALYSIS_POLL_MS);
}

// Dil değişince sunucunun yazdığı hata metni yeniden okunur (analizin kendisi yazıldığı dilde kalır)
async function refreshAnalysis() {
  const entry = state.analysisEntry;
  if (!entry || entry.view.status !== "failed") return;
  try {
    const view = await api(`/api/legal/analyses/${encodeURIComponent(entry.view.chat_id)}`);
    if (state.analysisEntry !== entry) return;
    entry.view = view;
    renderEntry(entry);
    icons();
  } catch {
    // eski metin kalır
  }
}

function buildAnalysis(view) {
  const bubble = el("div", "bubble legal");
  bubble.appendChild(el("div", "legal-disclaimer", `<i data-lucide="scale"></i>${t("legal_disclaimer")}`));
  if (view.status === "processing") {
    bubble.appendChild(el("div", "thinking", `<span class="dots"><i></i><i></i><i></i></span>
      <span class="thinking-text">${t("legal_processing")}</span>`));
    bubble.appendChild(el("p", "legal-note", t("legal_processing_note")));
    return bubble;
  }
  if (view.status === "failed" || !view.analysis) {
    bubble.appendChild(el("div", "label error", `<i data-lucide="circle-alert"></i>${t("legal_failed")}`));
    if (view.error_message) bubble.appendChild(el("div", "prose", `<p>${escapeHtml(view.error_message)}</p>`));
    return bubble;
  }

  const analysis = view.analysis;
  const doc = findDocument(view.doc_id);
  const source = { doc_id: view.doc_id, source_title: doc ? doc.title : "", source_type: doc ? doc.source_type : "pdf" };
  bubble.appendChild(el("div", `risk-badge risk-${analysis.risk_level}`,
    `<i data-lucide="shield-alert"></i>${t("legal_risk")}: <b>${t(LEVEL_KEYS[analysis.risk_level])}</b>`));
  if (view.partial) {
    bubble.appendChild(el("div", "web-note", `<i data-lucide="triangle-alert"></i><span>${t("legal_partial")}</span>`));
  }

  if (doc?.ocr_pages?.length) {
    bubble.appendChild(el("p", "ocr-note", `<i data-lucide="scan-text"></i><span>${t("ocr_note")}</span>`));
  }

  const parties = analysis.parties.map((party) =>
    `<li><b>${escapeHtml(party.name)}</b><span>${escapeHtml(party.role)}</span></li>`).join("");
  bubble.appendChild(el("div", "legal-section", `<h4>${t("legal_parties")}</h4><ul class="legal-parties">${parties}</ul>`));
  const summary = el("div", "legal-section", `<h4>${t("legal_summary")}</h4>`);
  summary.appendChild(el("div", "prose", renderMarkdown(analysis.summary)));
  bubble.appendChild(summary);

  const groups = [
    ["legal_red_flags", "flag", analysis.red_flags],
    ["legal_key_clauses", "clause", analysis.key_clauses],
    ["legal_negotiable", "term", analysis.negotiable_terms],
  ];
  for (const [headKey, kind, items] of groups) {
    if (!items.length) continue;
    const section = el("div", "legal-section", `<h4>${t(headKey)}</h4>`);
    items.forEach((item) => section.appendChild(buildLegalItem(item, kind, source)));
    bubble.appendChild(section);
  }
  return bubble;
}

// Analiz maddesi: başlık, açıklama ve belgedeki alıntı. Doğrulanan alıntı belgede o yeri açar (kanıt kartları gibi)
function buildLegalItem(item, kind, source) {
  const card = el("div", `legal-item ${kind}${kind === "flag" ? ` sev-${item.severity}` : ""}`);
  if (kind === "flag") {
    card.appendChild(el("div", "legal-item-head", `<span class="sev">${t(LEVEL_KEYS[item.severity])}</span>
      <b>${escapeHtml(item.title)}</b><small>${escapeHtml(t("legal_against", { party: item.against_party }))}</small>`));
  } else if (kind === "clause") {
    card.appendChild(el("div", "legal-item-head", `<b>${escapeHtml(item.title)}</b>`));
  }
  if (item.explanation) card.appendChild(el("p", "legal-item-text", escapeHtml(item.explanation)));

  const evidence = { ...source, location: item.location, quote: item.quote, match_text: item.match_text };
  const quote = el(item.verified ? "button" : "div", `legal-quote${item.verified ? "" : " unverified"}`);
  quote.innerHTML = `
    ${kind === "term" ? `<span class="legal-quote-label">${t("legal_current")}</span>` : ""}
    <span class="ev-quote">“${escapeHtml(item.quote)}”</span>
    <span class="ev-foot">${item.verified
      ? `<span class="ev-page"><i data-lucide="arrow-up-right"></i>${escapeHtml(locationLabel(evidence))}</span>
         <span class="ev-gone"><i data-lucide="file-x"></i>${t("doc_gone")}</span>`
      : `<span class="legal-unverified"><i data-lucide="circle-help"></i>${t("legal_unverified")}</span>`}</span>`;
  if (item.verified) {
    quote.type = "button";
    quote.dataset.docId = source.doc_id;
    quote.title = t(source.source_type === "web" ? "open_web_section" : "open_page");
    quote.addEventListener("click", () => {
      quote.classList.add("expanded");
      openEvidence(evidence);
    });
  }
  card.appendChild(quote);
  if (kind === "term") {
    card.appendChild(el("div", "legal-suggest",
      `<i data-lucide="lightbulb"></i><span><b>${t("legal_suggestion")}:</b> ${escapeHtml(item.suggested_change)}</span>`));
  }
  return card;
}

function startThread() {
  if (!state.hasMessages) {
    els.thread.innerHTML = "";
    state.hasMessages = true;
    state.entries = [];
  }
}

function scrollToBottom() {
  els.messages.scrollTop = els.messages.scrollHeight;
}

function appendUserMessage(text) {
  const row = el("div", "msg user");
  row.appendChild(el("div", "bubble", escapeHtml(text)));
  els.thread.appendChild(row);
}

// Asistan satırı ekler; entry, balon dil değişince yeniden çizilebilsin diye saklanır
function appendAssistant(entry) {
  entry.node = el("div", "msg assistant", `<div class="avatar"><i data-lucide="quote"></i></div><div class="bubble"></div>`);
  state.entries.push(entry);
  els.thread.appendChild(entry.node);
  renderEntry(entry);
}

// Balonu seçili dilde (yeniden) çizer; açık kanıt kartları açık kalır
function renderEntry(entry) {
  const old = entry.node.querySelector(".bubble");
  const opened = [...old.querySelectorAll(".ev-card")].map((card) => card.className);
  let bubble;
  if (entry.kind === "pending") bubble = buildThinking(entry);
  else if (entry.kind === "error") bubble = buildError(entry.message);
  else if (entry.kind === "analysis") bubble = buildAnalysis(entry.view);
  else bubble = buildAnswer(entry, entry === state.entries.findLast((e) => e.kind === "answer"));
  bubble.querySelectorAll(".ev-card").forEach((card, index) => { if (opened[index]) card.className = opened[index]; });
  old.replaceWith(bubble);
}

// Bekleme metni aşamaları (backend tek cevap döndürür; bu yalnızca görsel bilgi)
function buildThinking(entry) {
  return el("div", "bubble", `<div class="thinking"><span class="dots"><i></i><i></i><i></i></span>
    <span class="thinking-text">${t(entry.steps[entry.step])}</span></div>`);
}

function startThinking(steps) {
  const entry = { kind: "pending", steps, step: 0 };
  appendAssistant(entry);
  entry.timer = setInterval(() => {
    entry.step = Math.min(entry.step + 1, entry.steps.length - 1);
    const text = entry.node.querySelector(".thinking-text");
    if (text) text.textContent = t(entry.steps[entry.step]);
  }, 2200);
  return entry;
}

// Bekleyen balonu cevaba ya da hataya çevirir
function finishThinking(entry, result) {
  clearInterval(entry.timer);
  Object.assign(entry, result);
  renderEntry(entry);
}

// Önceki cevabın kanıtları: alıntılar ve "belge|sayfa" anahtarları
function quoteSet(evidence) {
  return {
    quotes: new Set(evidence.map((item) => item.quote.trim())),
    pages: new Set(evidence.map((item) => `${item.doc_id}|${item.location}`)),
  };
}

// Kanıtlardan biri OCR ile okunan bir sayfadansa "rakamları kontrol edin" notu; değilse null
function ocrNote(evidence) {
  const fromScan = evidence.some((item) => findDocument(item.doc_id)?.ocr_pages?.includes(item.location));
  return fromScan ? el("p", "ocr-note", `<i data-lucide="scan-text"></i><span>${t("ocr_note")}</span>`) : null;
}

// match_text: alıntının belgedeki asıl yazımı (PDF içinde bu aranır)
function openEvidence(item) {
  openViewer(item.doc_id, item.source_title, item.location, item.match_text || item.quote);
}

// Aynı kanıt tekrar geldiğinde (ör. "Daha basit anlat"): yazı yok, yalnızca PDF'te o sayfaya götüren küçük işaretler
function buildCompactEvidence(evidence) {
  const row = el("div", "ev-compact", `<i data-lucide="quote"></i>`);
  const seen = new Set();
  for (const item of evidence) {
    const key = `${item.doc_id}|${item.location}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const chip = el("button", "ev-chip", `<i data-lucide="arrow-up-right"></i>${escapeHtml(locationLabel(item))}`);
    chip.type = "button";
    chip.dataset.docId = item.doc_id;
    chip.title = `${item.source_title}: “${item.quote}”`;
    chip.addEventListener("click", () => openEvidence(item));
    row.appendChild(chip);
  }
  return row;
}

// Web araması cevabı: belge cevabından ayrı bölüm; kartlar sayfayı yeni sekmede, alıntıyı vurgulayan bağlantıyla açar
function buildWebSection(data) {
  const section = el("div", "web-answer");
  section.appendChild(el("div", "web-answer-head",
    `<i data-lucide="globe"></i>${t("web_head")} <small>${t("web_head_note")}</small>${infoTip("guide_read_3_text")}`));
  section.appendChild(el("div", "prose", renderMarkdown(data.web_answer)));
  if (!data.web_evidence.length) return section;
  const box = el("div", "evidence");
  box.appendChild(el("div", "evidence-head", `<i data-lucide="quote"></i>${t("web_sources")}`));
  data.web_evidence.forEach((item, index) => {
    const url = /^https?:\/\//i.test(item.url || "") ? textFragmentUrl(item.url, item.match_text || item.quote) : null;
    const card = el("button", "ev-card web");
    card.type = "button";
    card.title = t("open_web_page");
    card.innerHTML = `
      <span class="ev-num">${index + 1}</span>
      <div class="ev-quote">“${escapeHtml(item.quote)}”</div>
      <div class="ev-foot">
        <span class="ev-source"><i data-lucide="globe"></i><span>${escapeHtml(item.source_title)}</span></span>
        <span class="ev-page"><i data-lucide="arrow-up-right"></i>${escapeHtml(locationLabel(item))}</span>
        ${item.unofficial ? `<span class="ev-unofficial"><i data-lucide="triangle-alert"></i>${t("unofficial_source")}</span>` : ""}
        <span class="ev-verified"><i data-lucide="check"></i>${t("verified")}</span>
      </div>`;
    if (url) card.addEventListener("click", () => window.open(url, "_blank", "noopener,noreferrer"));
    box.appendChild(card);
    if (url) {
      const link = el("a", "ev-yt-link");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = t("web_link");
      box.appendChild(link);
    }
  });
  section.appendChild(box);
  return section;
}

function buildAnswer({ data, previousQuotes }, isLast) {
  const bubble = el("div", "bubble");
  const count = data.evidence.length;
  // Tekrar sayılır: bütün kanıtlar önceki cevabın sayfalarından ve en az bir alıntı aynı
  // (devam sorusu aynı chunk'ları kullanır; model aynı sayfadan başka bir cümle de seçebilir)
  const repeated = count > 0 && previousQuotes !== null
    && data.evidence.every((item) => previousQuotes.pages.has(`${item.doc_id}|${item.location}`))
    && data.evidence.some((item) => previousQuotes.quotes.has(item.quote.trim()));

  if (data.status === "found") {
    bubble.appendChild(el("div", "label found",
      `<i data-lucide="badge-check"></i>${t("status_found")} <small>${plural("verified_count", count)}</small>`));
  } else if (data.status === "summary") {
    bubble.appendChild(el("div", "label summary", `<i data-lucide="sparkles"></i>${t("status_summary")}`));
  } else {
    bubble.appendChild(el("div", "label not-found", `<i data-lucide="search-x"></i>${t("status_not_found")}`));
  }

  if (data.document_answer) {
    bubble.appendChild(el("div", "prose", renderMarkdown(data.document_answer)));
  }

  if (repeated) {
    bubble.appendChild(buildCompactEvidence(data.evidence));
  } else if (count) {
    const box = el("div", "evidence");
    box.appendChild(el("div", "evidence-head", `<i data-lucide="quote"></i>${t("sources")}${infoTip("guide_read_2_text")}`));
    data.evidence.forEach((item, index) => {
      const card = el("button", "ev-card");
      card.type = "button";
      card.dataset.docId = item.doc_id;
      card.title = t({ youtube: "open_moment", web: "open_web_section" }[item.source_type] || "open_page");
      card.innerHTML = `
        <span class="ev-num">${index + 1}</span>
        <div class="ev-quote">“${escapeHtml(item.quote)}”</div>
        <div class="ev-foot">
          <span class="ev-source"><i data-lucide="${sourceIcon(item.source_type)}"></i><span>${escapeHtml(item.source_title)}</span></span>
          <span class="ev-page"><i data-lucide="arrow-up-right"></i>${escapeHtml(locationLabel(item))}</span>
          <span class="ev-gone"><i data-lucide="file-x"></i>${t("doc_gone")}</span>
          <span class="ev-verified"><i data-lucide="check"></i>${t("verified")}</span>
        </div>`;
      card.addEventListener("click", () => {
        document.querySelectorAll(".ev-card.active").forEach((c) => c.classList.remove("active"));
        card.classList.add("active", "expanded");
        openEvidence(item);
        // Sohbet sütunu daralınca tıklanan kart ekranda kalsın
        requestAnimationFrame(() => card.scrollIntoView({ block: "nearest", behavior: "smooth" }));
      });
      box.appendChild(card);
      const video = item.source_type === "youtube" ? findDocument(item.doc_id) : null;
      const page = item.source_type === "web" ? webSourceUrl(findDocument(item.doc_id)) : null;
      if (video && video.video_id) {   // gömülü oynatıcı açılmasa da çalışan bağlantı
        const link = el("a", "ev-yt-link");
        link.href = watchUrl(video.video_id, item.location);
        link.target = "_blank";
        link.rel = "noopener";
        link.dataset.docId = item.doc_id;
        link.textContent = t("youtube_link", { time: formatTime(item.location) });
        box.appendChild(link);
      } else if (page) {               // web sayfası panelde değil yeni sekmede açılır
        const link = el("a", "ev-yt-link");
        link.href = textFragmentUrl(page, item.match_text || item.quote);
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.dataset.docId = item.doc_id;
        link.textContent = t("web_link");
        box.appendChild(link);
      }
    });
    bubble.appendChild(box);
  }
  const note = ocrNote(data.evidence);
  if (note) bubble.appendChild(note);

  if (data.web_answer) bubble.appendChild(buildWebSection(data));
  if (data.web_notice) {
    bubble.appendChild(el("div", "web-note", `<i data-lucide="info"></i><span>${escapeHtml(data.web_notice)}</span>`));
  }

  if (data.explanation) {
    const explain = el("div", "explain");
    explain.innerHTML = `
      <div class="explain-head"><i data-lucide="lightbulb"></i>${t("explanation_head")} <small>${t("explanation_note")}</small>${infoTip("guide_read_4_text")}</div>
      <div class="prose">${renderMarkdown(data.explanation)}</div>`;
    bubble.appendChild(explain);
  }

  // "Bulunamadı" cevabında sadeleştirilecek bir anlatım yoktur. Düğme yalnızca son cevapta durur
  if (isLast && (data.status === "found" || data.status === "summary")) {
    const actions = el("div", "actions");
    const button = el("button", "action", `<i data-lucide="wand-sparkles"></i>${escapeHtml(t("simplify"))}`);
    button.type = "button";
    button.addEventListener("click", () => sendMessage(t("simplify"), "simplify"));
    actions.appendChild(button);
    bubble.appendChild(actions);
  }
  return bubble;
}

function buildError(message) {
  const bubble = el("div", "bubble");
  bubble.appendChild(el("div", "label error", `<i data-lucide="circle-alert"></i>${t("answer_failed")}`));
  bubble.appendChild(el("div", "prose", `<p>${escapeHtml(message)}</p>`));
  return bubble;
}

// action "simplify": düğmeden gelen istek; sunucu soru çözümlemeden son cevabı sadeleştirir
async function sendMessage(rawText, action = null) {
  const text = (rawText ?? els.input.value).trim();
  const docIds = [...state.selected];
  if (!text || state.sending) return;
  if (!docIds.length) {
    toast("info", t(state.chatId ? "pick_to_continue" : "pick_to_ask"));
    return;
  }
  if (!canAsk()) {   // hukuk modu: önce analiz
    toast("info", t("legal_placeholder_start"));
    return;
  }
  if (text.length > MAX_CHARS) {
    toast("error", t("message_too_long", { limit: MAX_CHARS }));
    return;
  }

  state.sending = true;
  startThread();
  appendUserMessage(text);
  if (rawText === undefined) {
    els.input.value = "";
    autoGrow();
  }
  updateSendButton();
  const useWeb = els.webToggle.checked;
  const pending = startThinking(action === "simplify" ? ["step_simplify"] : (useWeb ? THINKING_STEPS_WEB : THINKING_STEPS));
  icons();
  scrollToBottom();

  try {
    const response = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_ids: docIds, message: text, chat_id: state.chatId, action, use_web: useWeb, mode: state.mode }),
    });
    state.chatId = response.chat_id;
    state.chatDocIds = docIds;
    renderSelection();
    // Hızlı devam düğmesi yalnızca son cevapta kalsın
    els.thread.querySelectorAll(".actions").forEach((node) => node.remove());
    finishThinking(pending, { kind: "answer", data: response, previousQuotes: state.lastQuotes });
    markDeletedEvidence();
    state.lastQuotes = quoteSet(response.evidence);
    loadChats();
  } catch (error) {
    if (error.code === "chat_not_found") {   // sohbet silinmiş: sonraki soru yeni sohbet açar
      state.chatId = null;
      state.chatDocIds = [];
      loadChats();
    }
    finishThinking(pending, { kind: "error", message: error.message });
    if (error.code === "sources_not_found" || error.status === 409) loadDocuments();
  } finally {
    loadSession();
    state.sending = false;
    updateSendButton();
    icons();
    scrollToBottom();
    els.input.focus();
  }
}

function newChat() {
  stopAnalysisPolling();
  state.chatId = null;
  state.chatDocIds = [];
  state.lastQuotes = null;
  state.hasMessages = false;
  state.entries = [];
  renderSelection();
  renderEmptyState();
  renderChats();
  closeViewer();
  els.input.focus();
}

// ---------- Dil ----------
// Sayfa yenilenmeden: sabit metinler hemen, sunucudan gelen metinler yeniden okunarak değişir. Belge seçimi,
// PDF paneli, yazılan taslak ve cevap bekleyen balon korunur
async function switchLanguage(language) {
  if (language === uiLanguage) return;
  setLanguage(language);
  document.dispatchEvent(new CustomEvent("citedesk:language"));   // guide.js: açık rehber ve not yeni dille çizilir
  renderDocuments();   // seçili belge çipleri ve boş durum da yeniden çizilir
  renderChats();
  renderQuota();
  state.entries.forEach(renderEntry);
  markDeletedEvidence();
  if (state.viewer.docId) {
    // Görüntüleyicinin kendi dili yeniden yüklenince değişir
    renderViewerPage();
    openViewer(state.viewer.docId, state.viewer.title, state.viewer.page, state.viewer.searchText);
  }
  icons();
  loadDocuments();   // belge hata mesajları
  refreshAnalysis();
  await refreshNotFoundText();
}

// "Bulunamadı" metnini ve web araması notunu sunucu yazar: açık sohbet yeniden okunur ve o balonlar güncellenir
async function refreshNotFoundText() {
  const chatId = state.chatId;
  const isFixed = (status, explanation) => status === "not_found" && !explanation;
  const shown = () => state.entries.filter((e) => e.kind === "answer" && isFixed(e.data.status, e.data.explanation));
  const noted = () => state.entries.filter((e) => e.kind === "answer" && e.data.web_notice);
  if (!chatId || !(shown().length || noted().length)) return;
  let history;
  try {
    history = await api(`/api/chat/${encodeURIComponent(chatId)}`);
  } catch {
    return;
  }
  if (chatId !== state.chatId) return;
  const fresh = history.messages.findLast((m) => m.role === "assistant" && isFixed(m.status, m.explanation));
  const freshNote = history.messages.findLast((m) => m.role === "assistant" && m.web_notice);
  if (fresh) {
    for (const entry of shown()) {
      entry.data = { ...entry.data, document_answer: fresh.content };
      renderEntry(entry);
    }
  }
  if (freshNote) {
    for (const entry of noted()) {
      entry.data = { ...entry.data, web_notice: freshNote.web_notice };
      renderEntry(entry);
    }
  }
  icons();
}

// ---------- Geçmiş sohbetler ----------
// SQLite CURRENT_TIMESTAMP UTC'dir ("2026-11-29 10:09:45"); yerel saate göre kısa göreli zaman yazar
function timeAgo(utcText) {
  const date = new Date(utcText.replace(" ", "T") + "Z");
  const minutes = Math.floor((Date.now() - date.getTime()) / 60000);
  if (minutes < 1) return t("time_now");
  if (minutes < 60) return t("time_minutes", { count: minutes });
  if (minutes < 24 * 60) return t("time_hours", { count: Math.floor(minutes / 60) });
  if (minutes < 48 * 60) return t("time_yesterday");
  return date.toLocaleDateString(DATE_LOCALES[uiLanguage], { day: "numeric", month: "short" });
}

async function loadChats() {
  try {
    state.chats = await api("/api/chat");
  } catch {
    return;   // liste gelmezse sohbet yine çalışır; sessiz geç
  }
  renderChats();
}

function setTab(name) {
  const docs = name === "docs";
  els.tabDocs.classList.toggle("active", docs);
  els.tabChats.classList.toggle("active", !docs);
  els.docList.hidden = !docs;
  els.chatList.hidden = docs;
}

function renderChats() {
  els.chatCount.textContent = state.chats.length;
  els.chatList.innerHTML = state.chats.length ? "" : `<li class="doc-empty">${t("chats_empty")}</li>`;
  for (const chat of state.chats) {
    const li = el("li", `chat-item${chat.chat_id === state.chatId ? " active" : ""}`);
    const questions = Math.ceil(chat.message_count / 2);
    const legal = chat.mode === "legal";
    const title = chat.title || (legal ? legalChatTitle(chat) : t("chat_untitled"));
    li.title = title;
    li.innerHTML = `
      <i data-lucide="${legal ? "scale" : "message-square"}"></i>
      <div class="chat-meta">
        <div class="chat-title">${escapeHtml(title)}</div>
        <div class="chat-sub">${escapeHtml(timeAgo(chat.updated_at))} · ${plural("questions", questions)} · ${plural("documents", chat.doc_ids.length)}</div>
      </div>
      <button class="doc-open row-delete" type="button" title="${t("chat_delete")}"><i data-lucide="trash-2"></i></button>`;
    li.addEventListener("click", () => openChat(chat.chat_id));
    li.querySelector(".row-delete").addEventListener("click", (event) => {
      event.stopPropagation();
      deleteChat(chat);
    });
    els.chatList.appendChild(li);
  }
  icons();
}

// Henüz soru sorulmamış hukuk sohbetinin başlığı: belgenin adı
function legalChatTitle(chat) {
  const doc = findDocument(chat.doc_ids[0]);
  return doc ? `${t("legal_chat_prefix")} · ${doc.title}` : t("legal_chat_prefix");
}

async function deleteChat(chat) {
  if (state.sending && chat.chat_id === state.chatId) {
    toast("info", t("chat_delete_busy"));
    return;
  }
  const title = chat.title || (chat.mode === "legal" ? legalChatTitle(chat) : t("chat_untitled"));
  if (!window.confirm(t("chat_delete_confirm", { title: title.slice(0, 80) }))) return;
  try {
    await api(`/api/chat/${encodeURIComponent(chat.chat_id)}`, { method: "DELETE" });
  } catch (error) {
    if (error.status !== 404) {
      toast("error", t("chat_delete_failed"), error.message);
      return;
    }
  }
  if (chat.chat_id === state.chatId) newChat();
  await loadChats();
}

// Eski sohbeti açar: mesajları aynı kartlarla yeniden çizer, sohbetin belgelerini seçer; yeni soru aynı chat_id ile devam eder
async function openChat(chatId) {
  if (state.sending) return;
  let history;
  try {
    history = await api(`/api/chat/${encodeURIComponent(chatId)}`);
  } catch (error) {
    toast("error", t("chat_open_failed"), error.message);
    return;
  }

  // Hukuk sohbetinin analizi: mesajlardan önce gösterilir
  let analysis = null;
  if (history.mode === "legal") {
    try {
      analysis = await api(`/api/legal/analyses/${encodeURIComponent(chatId)}`);
    } catch (error) {
      analysis = { chat_id: chatId, doc_id: history.doc_ids[0], status: "failed", error_message: error.message, analysis: null };
    }
  }

  stopAnalysisPolling();
  state.mode = history.mode === "legal" ? "legal" : "general";
  renderModeSwitch();
  const readyIds = new Set(state.documents.filter((d) => d.status === "ready").map((d) => d.doc_id));
  const available = history.doc_ids.filter((id) => readyIds.has(id));
  state.selected = new Set(available.slice(0, MAX_DOCS));
  state.chatId = chatId;
  state.chatDocIds = history.doc_ids;
  state.hasMessages = false;
  closeViewer();
  renderDocuments();
  startThread();
  if (analysis) showAnalysis(analysis);

  let previousQuotes = null;
  for (const message of history.messages) {
    if (message.role === "user") {
      appendUserMessage(message.content);
      continue;
    }
    appendAssistant({
      kind: "answer",
      data: {
        status: message.status || "not_found",
        document_answer: message.content,
        explanation: message.explanation,
        evidence: message.evidence,
        web_answer: message.web_answer,
        web_evidence: message.web_evidence,
        web_notice: message.web_notice,
      },
      previousQuotes,
    });
    previousQuotes = quoteSet(message.evidence);
  }
  // Her balon çizilirken o an sonuncuydu; düğme yalnızca gerçek son cevapta kalsın
  state.entries.slice(0, -1).forEach(renderEntry);
  state.lastQuotes = previousQuotes;
  markDeletedEvidence();

  renderChats();
  icons();
  els.app.classList.remove("menu-open");
  // Eski sohbet açılınca son mesaja yumuşak kaydırmadan, anında git
  requestAnimationFrame(() => els.messages.scrollTo({ top: els.messages.scrollHeight, behavior: "instant" }));
}

// ---------- Yazma kutusu ----------
function autoGrow() {
  els.input.style.height = "auto";
  els.input.style.height = Math.min(els.input.scrollHeight, 200) + "px";
  const length = els.input.value.length;
  els.charCount.textContent = `${length} / ${MAX_CHARS}`;
  els.charCount.classList.toggle("warn", length > MAX_CHARS * 0.9);
}

function updateSendButton() {
  els.send.disabled = state.sending || !els.input.value.trim() || !canAsk();
}

// ---------- Sol kenar ----------
function applySidebar() {
  els.app.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
}

// Kullanıcı düğmeyle açıp kapatır; PDF açık değilse tercih kalıcı olarak saklanır
function toggleSidebar() {
  state.sidebarCollapsed = !state.sidebarCollapsed;
  if (!els.app.classList.contains("viewer-open")) {
    storage.set(SIDEBAR_KEY, state.sidebarCollapsed ? "collapsed" : "open");
  } else {
    state.sidebarBeforeViewer = state.sidebarCollapsed;  // panel kapanınca kullanıcının son seçimi kalsın
  }
  applySidebar();
}

// ---------- Olaylar ----------
els.input.addEventListener("input", () => { autoGrow(); updateSendButton(); });
els.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    sendMessage();
  }
});
els.send.addEventListener("click", () => sendMessage());
els.webToggle.checked = storage.get(WEB_KEY) === "on";
els.webToggle.addEventListener("change", () => storage.set(WEB_KEY, els.webToggle.checked ? "on" : "off"));
els.newChat.addEventListener("click", newChat);
els.modeButtons.forEach((button) => button.addEventListener("click", () => setMode(button.dataset.mode)));
els.viewerClose.addEventListener("click", closeViewer);
document.querySelectorAll("[data-lang]").forEach((button) =>
  button.addEventListener("click", () => switchLanguage(button.dataset.lang)));
els.menuBtn.addEventListener("click", () => els.app.classList.toggle("menu-open"));
els.collapseBtn.addEventListener("click", toggleSidebar);
els.tabDocs.addEventListener("click", () => setTab("docs"));
els.tabChats.addEventListener("click", () => setTab("chats"));
els.railExpand.addEventListener("click", toggleSidebar);
els.railNewChat.addEventListener("click", newChat);
els.railUpload.addEventListener("click", () => els.fileInput.click());
els.fileInput.addEventListener("change", () => uploadFile(els.fileInput.files[0]));
els.ytForm.addEventListener("submit", (event) => addLink(event, LINK_SOURCES.youtube));
els.webForm.addEventListener("submit", (event) => addLink(event, LINK_SOURCES.web));

["dragenter", "dragover"].forEach((type) => els.dropzone.addEventListener(type, (event) => {
  event.preventDefault();
  els.dropzone.classList.add("drag");
}));
["dragleave", "drop"].forEach((type) => els.dropzone.addEventListener(type, (event) => {
  event.preventDefault();
  els.dropzone.classList.remove("drag");
}));
els.dropzone.addEventListener("drop", (event) => uploadFile(event.dataTransfer.files[0]));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && els.app.classList.contains("viewer-open")) closeViewer();
});

// ---------- Başlangıç ----------
applySidebar();
renderModeSwitch();
renderEmptyState();
// Önce oturum: cookie'siz paralel istekler ayrı ayrı oturum açar
loadSession().then(() => {
  loadDocuments({ notify: false });
  loadChats();
});
autoGrow();
