// CiteDesk arayüzü: belge listesi, yükleme + durum sorgulama, sohbet, silme, kalan haklar, kanıt kartları ve PDF paneli.
// Backend ile yalnızca göreli /api/... adresleri üzerinden konuşur. Metinler i18n.js'te, PDF paneli viewer.js'te.

const MAX_DOCS = 5;            // backend CHAT_MAX_DOCUMENTS
const MAX_CHARS = 2000;        // backend CHAT_MESSAGE_MAX_CHARS
const MAX_FILE_MB = 20;        // backend MAX_UPLOAD_BYTES
const POLL_MS = 3000;          // işlenen belge varken listenin yenilenme aralığı
const SIDEBAR_KEY = "citedesk.sidebar";  // sol kenar tercihi (localStorage)
const WEB_KEY = "citedesk.web";          // "Web'de de ara" tercihi (localStorage)
const INTRO_KEY = "citedesk.intro";      // kılavuz belgesi listede: "shown" (rehber açılınca) / "hidden" (kullanıcı gizledi)
// Tarayıcı saklamayı engelliyorsa (ör. çerezler kapalı) tercihler hatasız atlanır, uygulama yine açılır
const storage = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { return; } },
};
const LEGAL_SOURCE_TYPES = ["pdf", "web"];  // backend LEGAL_SOURCE_TYPES
const ANALYSIS_POLL_MS = 3000;              // hukuk analizi hazırlanırken durumun sorulma aralığı
const LEVEL_KEYS = { low: "level_low", medium: "level_medium", high: "level_high" };  // risk ve bayrak önemi

const YOUTUBE_SITES = ["youtube.com", "youtu.be"];  // backend is_youtube_host: bu alan adları ve alt alanları (music. vb.) video sayılır

const SUGGESTIONS = [
  { icon: "book-open", key: "suggestion_overview" },
  { icon: "list-checks", key: "suggestion_findings" },
  { icon: "flask-conical", key: "suggestion_method" },
];
// Yalnızca kılavuz belgesi seçiliyken önerilen sorular (kılavuzun konularına göre)
const INTRO_SUGGESTIONS = [
  { icon: "circle-help", key: "suggestion_intro_what" },
  { icon: "file-plus", key: "suggestion_intro_sources" },
  { icon: "badge-check", key: "suggestion_intro_verify" },
];
const THINKING_STEPS = ["step_route", "step_search", "step_write", "step_verify"];
const THINKING_STEPS_WEB = ["step_route", "step_search", "step_web", "step_write", "step_verify"];

const state = {
  documents: [],          // GET /api/documents (ready + processing gösterilir; kılavuz yalnızca rehber açıldıysa, en üstte)
  introDocs: [],          // herkese açık kılavuz belgeleri (shared, her dilde bir tane); listede gizli olsa da kanıtları açılır
  documentsLoaded: false, // liste bir kez geldiyse listede olmayan belge silinmiş demektir
  chatDocIds: [],         // açık sohbetin belgeleri; silinenler üstte "Belge silinmiş" görünür
  chats: [],              // GET /api/chat (geçmiş sohbetler, en yeni üstte)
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
  dropzone: $("dropzone"), newChat: $("newChatBtn"), menuBtn: $("menuBtn"), chatTitle: $("chatTitle"), composer: $("composer"),
  viewerTitle: $("viewerTitle"), viewerPage: $("viewerPage"), viewerBody: $("viewerBody"),
  viewerExternal: $("viewerExternal"), viewerClose: $("viewerClose"), toasts: $("toasts"),
  collapseBtn: $("collapseBtn"), railExpand: $("railExpand"), railNewChat: $("railNewChat"),
  railUpload: $("railUpload"), legalNewChat: $("legalNewChat"), railCount: $("railCount"), quota: $("quota"), viewerIcon: $("viewerIcon"),
  docsPanel: $("docsPanel"), addSource: $("addSourceBtn"), addDialog: $("addDialog"), addClose: $("addClose"),
  linkForm: $("linkForm"), linkInput: $("linkInput"), linkButton: $("linkButton"), linkKind: $("linkKind"), linkHint: $("linkHint"), addError: $("addError"),
  webToggle: $("webToggle"), webNotice: $("webNotice"),
  modeButtons: document.querySelectorAll("[data-mode]"),
};

// Bağlantıyla eklenen kaynak türleri: uç nokta, simge, ipucu ve toast metinleri. Tür adresin alan adından anlaşılır
const LINK_SOURCES = {
  youtube: { type: "youtube", endpoint: "/api/documents/upload-youtube", icon: "circle-play", hintKey: "youtube_hint",
             startedKey: "youtube_started", alreadyKey: "youtube_already" },
  web: { type: "web", endpoint: "/api/documents/upload-web", icon: "globe", hintKey: "web_hint",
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
  return state.documents.find((d) => d.doc_id === docId) || state.introDocs.find((d) => d.doc_id === docId);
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

// Kalan haklar tek satır: "4/5 yükleme · 26/30 soru"; yenilenme zamanı üstüne gelince, hak bitince satırda görünür
function renderQuota() {
  const session = state.session;
  if (!session) return;
  els.quota.hidden = !session.limits_enabled;
  els.quota.title = t("quota_head", { hours: session.window_hours });
  els.quota.innerHTML = [["quota_uploads", session.uploads], ["quota_questions", session.questions]].map(([label, quota]) => {
    const reset = quota.reset_in_seconds ? t("quota_reset", { wait: waitLabel(quota.reset_in_seconds) }) : "";
    return `<span class="quota-item${quota.remaining ? "" : " empty-quota"}"${reset ? ` title="${escapeHtml(reset)}"` : ""}>
      <b>${quota.remaining}</b>/${quota.limit} ${t(label)}${quota.remaining || !reset ? "" : ` · ${escapeHtml(reset)}`}</span>`;
  }).join("");
  renderLegalQuota();
}

// Hukuk başlangıç kartındaki "Analiz 4/5": kalan analiz hakkı (yenilenme zamanı üstüne gelince, hak bitince yanında)
function renderLegalQuota() {
  const node = els.thread.querySelector("#legalQuota");
  const quota = state.session && state.session.limits_enabled && state.session.analyses;
  if (!node) return;
  node.hidden = !quota;
  if (!quota) return;
  const reset = quota.reset_in_seconds ? t("quota_reset", { wait: waitLabel(quota.reset_in_seconds) }) : "";
  node.classList.toggle("empty-quota", !quota.remaining);
  node.title = reset;
  node.innerHTML = `${t("legal_quota")} <b>${quota.remaining}</b>/${quota.limit}${quota.remaining || !reset ? "" : ` · ${escapeHtml(reset)}`}`;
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
      loadSession();   // işlenemeyen belgenin yükleme hakkı geri verildi
    }
    state.statusById[doc.doc_id] = doc.status;
  }

  state.introDocs = docs.filter((d) => d.shared && d.status === "ready");
  state.documents = docs.filter((d) => !d.shared && (d.status === "ready" || d.status === "processing"));
  placeIntroDocs();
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
  return !state.documentsLoaded || Boolean(findDocument(docId));
}

// ---------- Kılavuz belgesi ----------
// Herkese açık, salt okunur kullanım kılavuzu: rehber açılana kadar listede görünmez, kullanıcı gizleyebilir
function introShown() {
  return storage.get(INTRO_KEY) === "shown";
}

// Arayüz dilindeki kılavuz (yoksa herhangi biri)
function currentIntroDoc() {
  return state.introDocs.find((d) => d.intro_language === uiLanguage) || state.introDocs[0] || null;
}

// Listenin başındaki kılavuz satırları: rehber açıldıysa arayüz dilindeki; seçili ya da açık sohbette kullanılan başka dildeki de kalır
function placeIntroDocs() {
  const current = currentIntroDoc();
  const intros = introShown()
    ? state.introDocs.filter((d) => d === current || state.selected.has(d.doc_id) || state.chatDocIds.includes(d.doc_id))
    : [];
  state.documents = [...intros, ...state.documents.filter((d) => !d.shared)];
}

// Kılavuzu listeye getirir (rehber açılınca). select: hiçbir belge seçili değilse kılavuzu seçer ve yazma kutusuna odaklanır
function revealIntro({ select = false } = {}) {
  storage.set(INTRO_KEY, "shown");
  const doc = currentIntroDoc();
  if (!doc) return;
  if (select && !isLegal() && state.selected.size === 0) state.selected.add(doc.doc_id);
  placeIntroDocs();
  if (select) setTab("docs");
  renderDocuments();
  if (select && canAsk()) els.input.focus();
}

function hideIntro(doc) {
  storage.set(INTRO_KEY, "hidden");
  state.introDocs.forEach((d) => state.selected.delete(d.doc_id));
  state.documents = state.documents.filter((d) => !d.shared);
  if (state.viewer.docId === doc.doc_id) closeViewer();
  renderDocuments();
}

// Seçimin sınıra sayılan kısmı: kılavuz sayılmaz
function ownSelectedCount() {
  return selectedDocuments().filter((d) => !d.shared).length;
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
      : documentDetail(doc, ocr);
    const ineligible = isLegal() && !legalEligible(doc);
    const intro = Boolean(doc.shared);
    const li = el("li", `doc${selected ? " selected" : ""}${processing ? " processing" : ""}${ineligible ? " ineligible" : ""}${intro ? " intro" : ""}`);
    li.innerHTML = `
      <span class="doc-check"><i data-lucide="${processing ? "loader-circle" : "check"}"></i></span>
      <div class="doc-meta">
        <div class="doc-title" title="${escapeHtml(doc.title)}">${escapeHtml(doc.title)}</div>
        <div class="doc-sub"${ocr ? ` title="${escapeHtml(t("ocr_note"))}"` : ""}>${processing ? "" : `<i data-lucide="${intro ? "book-open" : sourceIcon(doc.source_type)}"></i>`}<span>${escapeHtml(intro ? t("doc_intro_detail") : sub)}</span></div>
      </div>
      ${processing ? "" : `<span class="row-actions"><button class="doc-open" type="button" title="${t(video ? "doc_open_video" : web ? "doc_open_web" : "doc_open")}"><i data-lucide="eye"></i></button>
      ${intro ? `<button class="doc-open row-hide" type="button" title="${t("doc_intro_hide")}"><i data-lucide="eye-off"></i></button>`
        : `<button class="doc-open row-delete" type="button" title="${t("doc_delete")}"><i data-lucide="trash-2"></i></button>`}</span>`}`;
    if (!processing) {
      li.addEventListener("click", () => toggleDocument(doc.doc_id));
      li.querySelector(".doc-open").addEventListener("click", (event) => {
        event.stopPropagation();
        openViewer(doc.doc_id, doc.title, video ? 0 : 1);
      });
      li.querySelector(".row-delete, .row-hide").addEventListener("click", (event) => {
        event.stopPropagation();
        if (intro) hideIntro(doc); else deleteDocument(doc);
      });
    }
    els.docList.appendChild(li);
  }
  renderSelection();
  icons();
}

// Hazır belgenin alt satırı: PDF'te sayfa sayısı, videoda tür, web sayfasında sitenin adı
function documentDetail(doc, ocr) {
  if (doc.source_type === "youtube") return t("doc_kind_video");
  if (doc.source_type === "web") {
    const url = webSourceUrl(doc);
    return url ? new URL(url).hostname.replace(/^www\./, "") : t("doc_kind_web");
  }
  return [doc.page_count && plural("pages", doc.page_count), ocr && t("doc_ocr_badge")].filter(Boolean).join(" · ");
}

function toggleDocument(docId) {
  if (isLegal()) {
    toggleLegalDocument(docId);
    return;
  }
  if (state.selected.has(docId)) {
    state.selected.delete(docId);
  } else {
    if (!findDocument(docId)?.shared && ownSelectedCount() >= MAX_DOCS) {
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
  els.selCount.textContent = `${ownSelectedCount()}/${MAX_DOCS}`;
  els.railCount.textContent = docs.length;
  els.railCount.dataset.tip = docs.length ? docs.map((d) => d.title).join(", ") : t("no_selection");
  renderChips(docs);
  if (isLegal()) {
    els.input.placeholder = t(inLegalChat() ? "legal_placeholder" : "legal_placeholder_start");
  } else {
    els.input.placeholder = docs.length
      ? (docs.length === 1 ? t("placeholder_one") : t("placeholder_many", { count: docs.length }))
      : t(state.chatId ? "pick_to_continue" : "placeholder_none");
  }
  // Soru sorulamıyorsa kutu gerçekten kapalı: yazı yazılamaz, web düğmesi de değişmez. Boş ekranda (karşılama,
  // hukuk başlangıcı) kapalı kutu hiç gösterilmez: ne yapılacağını ortadaki ekran söyler
  const open = canAsk();
  els.composer.hidden = !open && !state.hasMessages;
  els.composerBox.classList.toggle("disabled", !open);
  els.input.disabled = !open;
  els.webToggle.disabled = !open;
  renderHeadTitle();
  if (!state.hasMessages) renderEmptyState();
  renderLegalNewChat();
  updateSendButton();
}

// Yazma kutusunun içindeki belge etiketleri: soru bu belgelere gider. Hukuk sohbetinin belgesi sabit, çıkarılamaz
function renderChips(docs) {
  if (isLegal() && !inLegalChat()) {
    els.chips.innerHTML = "";
    return;
  }
  const deleted = state.chatDocIds.filter((id) => !documentExists(id)).length;
  const removable = !isLegal();
  els.chips.innerHTML = `<span class="chip gone"><i data-lucide="file-x"></i><span>${t("doc_gone")}</span></span>`.repeat(deleted) +
    docs.map((d) => `<span class="chip" title="${escapeHtml(d.title)}"><i data-lucide="${d.shared ? "book-open" : sourceIcon(d.source_type)}"></i><span>${escapeHtml(d.title)}</span>${removable
      ? `<button class="chip-x" type="button" data-doc-id="${escapeHtml(d.doc_id)}" aria-label="${escapeHtml(t("chip_remove"))}" title="${escapeHtml(t("chip_remove"))}"><i data-lucide="x"></i></button>`
      : ""}</span>`).join("");
  els.chips.querySelectorAll(".chip-x").forEach((button) => button.addEventListener("click", () => toggleDocument(button.dataset.docId)));
}

// Üst çubukta açık sohbetin adı (ilk soru); yeni sohbette boş
function renderHeadTitle() {
  const chat = state.chatId && state.chats.find((c) => c.chat_id === state.chatId);
  const title = chat ? (chat.title || (chat.mode === "legal" ? legalChatTitle(chat) : t("chat_untitled"))) : "";
  els.chatTitle.textContent = title;
  els.chatTitle.title = title;
}

function sourceIcon(sourceType) {
  return { youtube: "circle-play", web: "globe" }[sourceType] || "file-text";
}

// ---------- Hukuk modu: seçim kuralları ----------
function isLegal() {
  return state.mode === "legal";
}

function legalEligible(doc) {
  return !doc.shared && LEGAL_SOURCE_TYPES.includes(doc.source_type);
}

// Soru sorulabilir mi: belge seçili olmalı; hukuk modunda ayrıca analizle açılmış sohbet olmalı
function canAsk() {
  return state.selected.size > 0 && (!isLegal() || inLegalChat());
}

// Hukuk sohbeti açık mı: analizle açılmış kayıtlı bir sohbet ya da aynı analizle açılmış, henüz ilk sorusu sorulmamış boş sohbet
function inLegalChat() {
  return Boolean(state.chatId || state.analysisEntry);
}

// Hazır olan yeni belgeyi seçer: genel modda sınıra kadar ekler; hukuk modunda yalnızca sohbet başlamadıysa ve tür uygunsa tek seçim
function autoSelect(doc) {
  if (!isLegal()) {
    // Yalnızca kılavuz seçiliyse kullanıcının kendi belgesi onun yerine geçer (sorular kılavuza karışmasın)
    if (state.selected.size && selectedDocuments().every((d) => d.shared)) state.selected = new Set([doc.doc_id]);
    else if (ownSelectedCount() < MAX_DOCS) state.selected.add(doc.doc_id);
  } else if (!inLegalChat() && legalEligible(doc)) {
    state.selected = new Set([doc.doc_id]);
  }
}

// Hukuk modunda tek belge seçilir; analiz başladıktan sonra belge değişmez
function toggleLegalDocument(docId, fromPicker = false) {
  const doc = findDocument(docId);
  if (inLegalChat()) {
    toast("info", t("legal_doc_fixed"));
    return;
  }
  if (!doc || !legalEligible(doc)) {
    toast("info", t("legal_source_only"));
    return;
  }
  state.selected = state.selected.has(docId) && !fromPicker ? new Set() : new Set([docId]);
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
  clearAddError();
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    reportAddError(t("pdf_only"), file.name);
    return;
  }
  if (file.size > MAX_FILE_MB * 1024 * 1024) {   // büyük dosya boşuna gönderilmesin
    reportAddError(t("file_too_large", { limit: MAX_FILE_MB }), file.name);
    els.fileInput.value = "";
    return;
  }
  const form = new FormData();
  form.append("uploaded_file", file);
  setUploading(true);
  try {
    const result = await api("/api/documents/upload-pdf", { method: "POST", body: form });
    if (result.already_added) {   // oturumda aynı PDF var: hata değil bilgi, yeni belge eklenmez
      toast("info", t("pdf_already"), result.title);
      if (result.status === "ready") autoSelect({ doc_id: result.doc_id, source_type: "pdf" });
    } else {
      state.statusById[result.doc_id] = "processing";
      // Taranmış belgede sayfaların önce okunacağı söylenir
      const detail = [plural("pages", result.total_pages), result.total_chunks === null && t("upload_scanned")].filter(Boolean).join(", ");
      toast("info", t("upload_started"), `${result.title} · ${detail}`);
    }
    closeAddDialog();
    await loadDocuments();
  } catch (error) {
    reportAddError(t("upload_failed"), error.message);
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

// Bağlantının türü: alan adı YouTube'unsa (alt alanları dahil) video, değilse web sayfası (sunucunun kuralıyla aynı);
// adres henüz okunamıyorsa null. Video olarak kabul edilmeyen YouTube adresini sunucu hak harcatmadan reddeder
function linkSource(text) {
  const value = text.trim();
  if (!value) return null;
  try {
    const host = new URL(value.includes("://") ? value : `https://${value}`).hostname.toLowerCase();
    const youtube = YOUTUBE_SITES.some((site) => host === site || host.endsWith(`.${site}`));
    return host.includes(".") ? LINK_SOURCES[youtube ? "youtube" : "web"] : null;
  } catch {
    return null;
  }
}

// Bağlantı kutusunun simgesi ve altındaki satır yazılan adrese göre değişir (sınırlar yalnızca o türde görünür)
function renderLinkKind() {
  const source = linkSource(els.linkInput.value);
  els.linkKind.classList.toggle("known", Boolean(source));
  els.linkKind.innerHTML = `<i data-lucide="${source ? source.icon : "link"}"></i>`;
  els.linkHint.textContent = source ? t(source.hintKey) : "";
  icons();
}

// Bağlantıyla kaynak ekler (YouTube ya da web): adres sunucuda kontrol edilir, metin arka planda getirilir
async function addLink(event) {
  event.preventDefault();
  const url = els.linkInput.value.trim();
  if (!url) return;
  const source = linkSource(url) || LINK_SOURCES.web;   // okunamayan adresi sunucu reddeder ve nedenini söyler
  clearAddError();
  setLinkBusy(true);
  try {
    const result = await api(source.endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    els.linkInput.value = "";
    renderLinkKind();
    if (result.already_added) {
      toast("info", t(source.alreadyKey), result.title);
      if (result.status === "ready") autoSelect({ doc_id: result.doc_id, source_type: source.type });
    } else {
      state.statusById[result.doc_id] = "processing";
      toast("info", t(source.startedKey), result.title);
    }
    closeAddDialog();
    await loadDocuments();
  } catch (error) {
    reportAddError(t("upload_failed"), error.message);
  } finally {
    loadSession();
    setLinkBusy(false);
  }
}

function setLinkBusy(busy) {
  const label = els.linkButton.querySelector("span");
  els.linkForm.classList.toggle("busy", busy);
  label.dataset.i18n = busy ? "link_adding" : "link_add";
  label.textContent = t(label.dataset.i18n);
}

// Kaynak ekleme penceresi (tarayıcının kendi kipli penceresi: Esc kapatır, odak içeride kalır)
function openAddDialog() {
  if (els.addDialog.open) return;
  els.app.classList.remove("menu-open");
  clearAddError();
  renderLinkKind();
  els.addDialog.showModal();
}

function closeAddDialog() {
  if (els.addDialog.open) els.addDialog.close();
}

// Ekleme hatası pencere açıksa pencerenin içinde gösterilir (bildirim kipli pencerenin arkasında kalırdı), değilse bildirim olur
function reportAddError(title, detail = "") {
  if (!els.addDialog.open) {
    toast("error", title, detail);
    return;
  }
  els.addError.innerHTML = `<i data-lucide="circle-alert"></i><span><b>${escapeHtml(title)}</b> ${escapeHtml(detail)}</span>`;
  els.addError.hidden = false;
  icons();
}

function clearAddError() {
  els.addError.hidden = true;
  els.addError.textContent = "";
}

// ---------- Sohbet ----------
function renderEmptyState() {
  if (isLegal()) {
    renderLegalStart();
    return;
  }
  // Üç hal: hiç belge yok (ekleme düğmesi), belge var ama seçilmedi, seçildi (örnek sorular)
  const hasSelection = state.selected.size > 0;
  const hasDocuments = state.documents.some((d) => d.status === "ready");
  const [title, text] = hasSelection ? ["empty_ready_title", "empty_ready_text"]
    : hasDocuments ? ["empty_pick_title", "empty_pick_text"]
    : ["empty_welcome_title", "empty_welcome_text"];
  const onlyIntro = hasSelection && selectedDocuments().every((d) => d.shared);
  els.thread.innerHTML = `
    <div class="empty">
      <h1>${t(title)}</h1>
      <p>${t(text)}</p>
      ${hasSelection ? `<div class="suggestions">${(onlyIntro ? INTRO_SUGGESTIONS : SUGGESTIONS).map((s) =>
        `<button class="suggestion" type="button" data-key="${s.key}"><i data-lucide="${s.icon}"></i>${escapeHtml(t(s.key))}</button>`).join("")}</div>`
      : hasDocuments ? `<button class="btn btn-ghost only-mobile-inline" type="button" data-open-menu><i data-lucide="panel-left"></i>${t("tab_documents")}</button>`
      : `<button class="btn btn-primary" type="button" data-add-source><i data-lucide="plus"></i>${t("add_source")}</button>`}
      ${hasSelection ? "" : `<div><button class="guide-link" type="button" data-guide-open><i data-lucide="circle-help"></i>${t("guide_link")}</button></div>`}
    </div>`;
  els.thread.querySelectorAll(".suggestion").forEach((b) =>
    b.addEventListener("click", () => sendMessage(t(b.dataset.key))));
  icons();
}

// ---------- Hukuk analizi ----------
// Hukuk modunun başlangıç kartı: ne çıkarılacağı, belge ve analiz dili seçimi, "Analizi başlat".
// Belge kartın içinden de seçilebilir (kenardaki seçimle aynı); uygun belge yoksa ekleme düğmesi
function renderLegalStart() {
  const doc = selectedDocuments()[0];
  const eligible = state.documents.filter((d) => d.status === "ready" && legalEligible(d));
  const previous = els.thread.querySelector("#legalLanguage");   // liste yenilenince seçilen dil kalsın
  const chosen = previous ? previous.value : uiLanguage;
  const languages = ["tr", "en"].map((code) =>
    `<option value="${code}"${code === chosen ? " selected" : ""}>${t(code === "tr" ? "language_name_tr" : "language_name_en")}</option>`).join("");
  const documents = (doc ? "" : `<option value="" selected disabled>${t("legal_doc_pick")}</option>`) + eligible.map((d) =>
    `<option value="${escapeHtml(d.doc_id)}"${doc && d.doc_id === doc.doc_id ? " selected" : ""}>${escapeHtml(d.title)}</option>`).join("");
  els.thread.innerHTML = `
    <div class="legal-card">
      <h2>${t("legal_empty_title")}</h2>
      <p class="legal-card-text">${t("legal_empty_text")}</p>
      ${eligible.length ? `<div class="legal-form">
        <label class="legal-field">${t("legal_document")}<select id="legalDocument">${documents}</select></label>
        <label class="legal-field">${t("legal_language")}<select id="legalLanguage">${languages}</select></label>
      </div>
      <button class="btn btn-primary btn-block" id="legalStart" type="button"${doc ? "" : " disabled"}><i data-lucide="scan-search"></i>${t("legal_start")}</button>
      <p class="legal-quota" id="legalQuota" hidden></p>`
      : `<button class="legal-drop" type="button" data-add-source>
        <span class="dz-icon"><i data-lucide="file-up"></i></span>
        <span class="dz-title">${t("legal_drop_title")}</span>
        <span class="dz-sub">${t("legal_drop_text")}</span>
        <span class="btn btn-primary"><i data-lucide="plus"></i>${t("add_source")}</span>
      </button>`}
      <p class="legal-foot">${t("legal_disclaimer")}</p>
    </div>`;
  // Belge yokken kartın içi de yükleme alanıdır: PDF buraya bırakılabilir, tıklamak ekleme penceresini açar
  const drop = els.thread.querySelector(".legal-drop");
  if (drop) acceptDrop(drop);
  const picker = els.thread.querySelector("#legalDocument");
  if (picker) picker.addEventListener("change", () => toggleLegalDocument(picker.value, true));
  const button = els.thread.querySelector("#legalStart");
  if (button) button.addEventListener("click", () => startAnalysis(doc.doc_id, els.thread.querySelector("#legalLanguage").value));
  renderLegalQuota();
  icons();
}

// Analizi başlatır: sunucu hukuk sohbetini açar ve analizi arka plana verir; balon hazır olana kadar durumu sorar
async function startAnalysis(docId, language) {
  if (state.sending) return;
  state.sending = true;
  const button = els.thread.querySelector("#legalStart");
  if (button) button.disabled = true;
  let existingChatId = null;
  try {
    const result = await api("/api/legal/analyses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_id: docId, language }),
    });
    if (result.already_exists) {   // belgenin analizi zaten var: yenisi başlamaz, mevcut olan açılır
      existingChatId = result.chat_id;
    } else {
      state.chatId = result.chat_id;
      state.chatDocIds = [docId];
      startThread();
      showAnalysis({ ...result, language, partial: false, error_message: null, analysis: null });
      loadChats();
    }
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
  if (existingChatId) {
    toast("info", t("legal_opened_existing"));
    await openChat(existingChatId);
  }
}

// "Yeni sohbet" (hukuk): aynı analizle boş bir sohbet açar. Sunucuda bir şey oluşmaz; sohbet ilk soruyla kaydedilir
function legalNewChatVisible() {
  const entry = state.analysisEntry;
  return isLegal() && Boolean(state.chatId) && Boolean(entry) && entry.view.status === "ready"
    && state.entries.some((e) => e.kind === "answer");
}

function renderLegalNewChat() {
  els.legalNewChat.hidden = !legalNewChatVisible();
}

function newLegalChat() {
  if (state.sending || !legalNewChatVisible()) return;
  const { view } = state.analysisEntry;
  stopAnalysisPolling();
  state.chatId = null;
  state.chatDocIds = [view.doc_id];
  state.hasMessages = false;
  state.entries = [];
  startThread();
  showAnalysis({ ...view });
  closeViewer();
  renderSelection();
  renderChats();
  scrollToBottom();
  els.input.focus();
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
    renderLegalNewChat();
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

// Balonu seçili dilde (yeniden) çizer; açılmış kaynak kutusu, kartlar ve seçili sayfa düğmesi olduğu gibi kalır
function renderEntry(entry) {
  const old = entry.node.querySelector(".bubble");
  const opened = [...old.querySelectorAll(".ev-card, .src-pill")].map((node) => node.className);
  let bubble;
  if (entry.kind === "pending") bubble = buildThinking(entry);
  else if (entry.kind === "error") bubble = buildError(entry.message);
  else if (entry.kind === "analysis") bubble = buildAnalysis(entry.view);
  else bubble = buildAnswer(entry, entry === state.entries.findLast((e) => e.kind === "answer"));
  bubble.querySelectorAll(".ev-card, .src-pill").forEach((node, index) => { if (opened[index]) node.className = opened[index]; });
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

// Kanıtlardan biri OCR ile okunan bir sayfadansa "rakamları kontrol edin" notu; değilse null
function ocrNote(evidence) {
  const fromScan = evidence.some((item) => findDocument(item.doc_id)?.ocr_pages?.includes(item.location));
  return fromScan ? el("p", "ocr-note", `<i data-lucide="scan-text"></i><span>${t("ocr_note")}</span>`) : null;
}

// match_text: alıntının belgedeki asıl yazımı (PDF içinde bu aranır)
function openEvidence(item) {
  openViewer(item.doc_id, item.source_title, item.location, item.match_text || item.quote);
}

// Kaynaklar kapalı gelir: tek satırda başlık ve her alıntı için sayfa düğmesi (doğrudan açar); satıra basınca alıntı
// kartları açılır. Açık hali balonun kaydında durur, dil değişince yeniden çizilen balon açık kalır
function buildSourceBox(entry, key, headHtml, tipKey, pills, cards) {
  entry.openSources = entry.openSources || {};
  const box = el("div", "evidence sources");
  const bar = el("div", "sources-bar");
  const toggle = el("button", "sources-toggle", headHtml);
  toggle.type = "button";
  const row = el("div", "sources-pills");
  pills.forEach((pill) => row.appendChild(pill));
  const more = el("button", "sources-more");
  more.type = "button";
  bar.append(toggle);
  if (tipKey) bar.insertAdjacentHTML("beforeend", infoTip(tipKey));
  bar.append(row, more);
  const list = el("div", "sources-cards");
  cards.forEach((node) => list.appendChild(node));
  box.append(bar, list);
  const render = () => {
    const open = Boolean(entry.openSources[key]);
    box.classList.toggle("open", open);
    list.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    more.setAttribute("aria-expanded", String(open));
    const label = t(open ? "sources_hide" : "sources_show");
    more.innerHTML = `<span>${label}</span><i data-lucide="chevron-down"></i>`;
    more.setAttribute("aria-label", label);   // dar ekranda yazı gizlenir, yalnızca ok kalır
  };
  // Satırın boş yeri, başlık ve "göster" açar/kapatır; sayfa düğmesi ve "i" kendi işini yapar
  bar.addEventListener("click", (event) => {
    if (event.target.closest(".src-pill, .info-tip")) return;
    entry.openSources[key] = !entry.openSources[key];
    render();
    icons();
  });
  render();
  return box;
}

// Kaynak satırındaki sayfa düğmesi: numara kartın numarasıyla aynı; birden çok belge varsa belgenin adı da yazar
function sourcePill(index, label, title, docName = "") {
  const name = docName ? `<span class="src-doc">${escapeHtml(docName)}</span>` : "";
  const pill = el("button", "src-pill", `<span class="src-num">${index + 1}</span>${name}<span>${escapeHtml(label)}</span>`);
  pill.type = "button";
  pill.title = title;
  return pill;
}

// Kart ya da sayfa düğmesi seçilince ikisi birlikte işaretlenir
function markActiveSource(card, pill) {
  document.querySelectorAll(".ev-card.active, .src-pill.active").forEach((node) => node.classList.remove("active"));
  card.classList.add("active", "expanded");
  pill.classList.add("active");
}

// Web araması cevabı: belge cevabından ayrı bölüm; kartlar sayfayı yeni sekmede, alıntıyı vurgulayan bağlantıyla açar
function buildWebSection(entry, data) {
  const section = el("div", "web-answer");
  section.appendChild(el("div", "web-answer-head",
    `<i data-lucide="globe"></i>${t("web_head")} <small>${t("web_head_note")}</small>${infoTip("tip_web")}`));
  section.appendChild(el("div", "prose", renderMarkdown(data.web_answer)));
  if (!data.web_evidence.length) return section;
  const pills = [], cards = [];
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
      </div>`;
    const pill = sourcePill(index, siteName(item), `“${item.quote}”`);
    const openPage = () => { if (url) window.open(url, "_blank", "noopener,noreferrer"); };   // yeni sekme: seçili işaret konmaz
    card.addEventListener("click", openPage);
    pill.addEventListener("click", openPage);
    pills.push(pill);
    cards.push(card);
    if (url) {
      const link = el("a", "ev-yt-link");
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = t("web_link");
      cards.push(link);
    }
  });
  section.appendChild(buildSourceBox(entry, "web", `<i data-lucide="quote"></i>${t("web_sources")}`, "", pills, cards));
  return section;
}

// Web kaynağının sayfa düğmesinde sitenin adı (adres okunamıyorsa sayfanın başlığı)
function siteName(item) {
  try {
    return new URL(item.url).hostname.replace(/^www\./, "");
  } catch {
    return item.source_title;
  }
}

function buildAnswer(entry, isLast) {
  const { data } = entry;
  const bubble = el("div", "bubble");
  const count = data.evidence.length;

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

  if (count) {
    // Kaynaklar birden çok belgedense sayfa düğmesinde belgenin adı da yazar
    const manyDocs = new Set(data.evidence.map((item) => item.doc_id)).size > 1;
    const pills = [], cards = [];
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
        </div>`;
      const pill = sourcePill(index, locationLabel(item), `${item.source_title}: “${item.quote}”`, manyDocs ? item.source_title : "");
      pill.dataset.docId = item.doc_id;
      // Seçili işaret yalnızca panelde açılan kaynakta: web sayfası yeni sekmede açılır, silinmiş belge açılmaz
      const open = () => {
        if (item.source_type !== "web" && documentExists(item.doc_id)) markActiveSource(card, pill);
        openEvidence(item);
      };
      card.addEventListener("click", () => {
        open();
        // Sohbet sütunu daralınca tıklanan kart ekranda kalsın
        requestAnimationFrame(() => card.scrollIntoView({ block: "nearest", behavior: "smooth" }));
      });
      pill.addEventListener("click", open);
      pills.push(pill);
      cards.push(card);
      const video = item.source_type === "youtube" ? findDocument(item.doc_id) : null;
      const page = item.source_type === "web" ? webSourceUrl(findDocument(item.doc_id)) : null;
      if (video && video.video_id) {   // gömülü oynatıcı açılmasa da çalışan bağlantı
        const link = el("a", "ev-yt-link");
        link.href = watchUrl(video.video_id, item.location);
        link.target = "_blank";
        link.rel = "noopener";
        link.dataset.docId = item.doc_id;
        link.textContent = t("youtube_link", { time: formatTime(item.location) });
        cards.push(link);
      } else if (page) {               // web sayfası panelde değil yeni sekmede açılır
        const link = el("a", "ev-yt-link");
        link.href = textFragmentUrl(page, item.match_text || item.quote);
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.dataset.docId = item.doc_id;
        link.textContent = t("web_link");
        cards.push(link);
      }
    });
    bubble.appendChild(buildSourceBox(entry, "doc", `<i data-lucide="quote"></i>${t("sources")}`, "tip_sources", pills, cards));
  }
  const note = ocrNote(data.evidence);
  if (note) bubble.appendChild(note);

  if (data.web_answer) bubble.appendChild(buildWebSection(entry, data));
  if (data.web_notice) {
    bubble.appendChild(el("div", "web-note", `<i data-lucide="info"></i><span>${escapeHtml(data.web_notice)}</span>`));
  }

  if (data.explanation) {
    const explain = el("div", "explain");
    explain.innerHTML = `
      <div class="explain-head"><i data-lucide="lightbulb"></i>${t("explanation_head")} <small>${t("explanation_note")}</small>${infoTip("tip_explain")}</div>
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
    finishThinking(pending, { kind: "answer", data: response });
    markDeletedEvidence();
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
    renderLegalNewChat();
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
  els.docsPanel.hidden = !docs;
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
      <span class="row-actions"><button class="doc-open row-delete" type="button" title="${t("chat_delete")}"><i data-lucide="trash-2"></i></button></span>`;
    li.addEventListener("click", () => openChat(chat.chat_id));
    li.querySelector(".row-delete").addEventListener("click", (event) => {
      event.stopPropagation();
      deleteChat(chat);
    });
    els.chatList.appendChild(li);
  }
  renderHeadTitle();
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
  // Sohbet kılavuzu (hangi dilde olursa olsun) kullanıyorsa kılavuz listede gizli olsa da seçilir (listeye geri gelir)
  state.chatDocIds = history.doc_ids;
  if (state.introDocs.some((d) => history.doc_ids.includes(d.doc_id))) revealIntro();
  const readyIds = new Set(state.documents.filter((d) => d.status === "ready").map((d) => d.doc_id));
  const available = history.doc_ids.filter((id) => readyIds.has(id));
  state.selected = new Set(available.slice(0, MAX_DOCS + 1));
  state.chatId = chatId;
  state.chatDocIds = history.doc_ids;
  state.hasMessages = false;
  closeViewer();
  renderDocuments();
  startThread();
  if (analysis) showAnalysis(analysis);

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
    });
  }
  // Her balon çizilirken o an sonuncuydu; düğme yalnızca gerçek son cevapta kalsın
  state.entries.slice(0, -1).forEach(renderEntry);
  markDeletedEvidence();

  renderChats();
  renderLegalNewChat();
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
els.webNotice.hidden = !els.webToggle.checked;
els.webToggle.addEventListener("change", () => {
  storage.set(WEB_KEY, els.webToggle.checked ? "on" : "off");
  els.webNotice.hidden = !els.webToggle.checked;
});
els.newChat.addEventListener("click", newChat);
els.legalNewChat.addEventListener("click", newLegalChat);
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
els.railUpload.addEventListener("click", openAddDialog);
els.addSource.addEventListener("click", openAddDialog);
els.addClose.addEventListener("click", closeAddDialog);
// Pencerenin dışına tıklama kapatır: iç boşluk da pencerenin kendisi sayıldığı için konuma bakılır; basış da dışarıda olmalı
// (alandaki yazıyı seçerken fare dışarıda bırakılırsa kapanmaz)
let addPressOutside = false;
function outsideAddDialog(event) {
  const r = els.addDialog.getBoundingClientRect();
  return event.target === els.addDialog
    && (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom);
}
els.addDialog.addEventListener("pointerdown", (event) => { addPressOutside = outsideAddDialog(event); });
els.addDialog.addEventListener("click", (event) => {
  if (addPressOutside && outsideAddDialog(event)) closeAddDialog();
  addPressOutside = false;
});
els.fileInput.addEventListener("change", () => uploadFile(els.fileInput.files[0]));
els.linkInput.addEventListener("input", () => {
  clearAddError();
  renderLinkKind();
});
els.linkForm.addEventListener("submit", addLink);
// Karşılama ekranı ve hukuk kartındaki düğmeler; telefonda açık kenarın dışına dokunmak kenarı kapatır
document.addEventListener("click", (event) => {
  if (event.target.closest("[data-add-source]")) openAddDialog();
  if (event.target.closest("[data-open-menu]")) {
    els.app.classList.add("menu-open");
    return;
  }
  if (event.target === els.app && els.app.classList.contains("menu-open")) els.app.classList.remove("menu-open");
});

// PDF sürükleyip bırakma: penceredeki alana ya da kenardaki belge listesine
function acceptDrop(zone) {
  ["dragenter", "dragover"].forEach((type) => zone.addEventListener(type, (event) => {
    if (![...(event.dataTransfer?.types || [])].includes("Files")) return;
    event.preventDefault();
    zone.classList.add("drag");
  }));
  zone.addEventListener("dragleave", (event) => {
    if (!zone.contains(event.relatedTarget)) zone.classList.remove("drag");
  });
  zone.addEventListener("drop", (event) => {
    event.preventDefault();
    zone.classList.remove("drag");
    uploadFile(event.dataTransfer.files[0]);
  });
}
acceptDrop(els.dropzone);
acceptDrop(els.docsPanel);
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
