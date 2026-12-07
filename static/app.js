// CiteDesk arayüzü: belge listesi, yükleme + durum sorgulama, sohbet, silme, kalan haklar, kanıt kartları ve PDF paneli.
// Backend ile yalnızca göreli /api/... adresleri üzerinden konuşur.

const MAX_DOCS = 5;            // backend CHAT_MAX_DOCUMENTS
const MAX_CHARS = 2000;        // backend CHAT_MESSAGE_MAX_CHARS
const MAX_FILE_MB = 20;        // backend MAX_UPLOAD_BYTES
const POLL_MS = 3000;          // işlenen belge varken listenin yenilenme aralığı
const SIDEBAR_KEY = "citedesk.sidebar";  // sol kenar tercihi (localStorage)

const SUGGESTIONS = [
  { icon: "book-open", text: "Bu belge ne anlatıyor?" },
  { icon: "list-checks", text: "Ana bulgular ve sonuçlar neler?" },
  { icon: "flask-conical", text: "Hangi yöntem kullanılmış?" },
];
// "Örnek ver" düğmesi yok: prompt'ta örnek kuralı olmadığı için cevabı tekrar ediyordu
const FOLLOW_UPS = [
  { icon: "wand-sparkles", text: "Daha basit anlat" },
];

const state = {
  documents: [],          // GET /api/documents (ready + processing gösterilir)
  documentsLoaded: false, // liste bir kez geldiyse listede olmayan belge silinmiş demektir
  chatDocIds: [],         // açık sohbetin belgeleri; silinenler üstte "Belge silinmiş" görünür
  chats: [],              // GET /api/chat (geçmiş sohbetler, en yeni üstte)
  lastQuotes: null,       // bir önceki cevabın alıntıları (Set); aynı kanıt tekrar gelirse kartlar yerine küçük işaret
  statusById: {},         // önceki durumlar: hazır / hata geçişini yakalamak için
  selected: new Set(),
  chatId: null,
  sending: false,
  hasMessages: false,
  pollTimer: null,
  viewer: { docId: null, page: null },
  sidebarCollapsed: localStorage.getItem(SIDEBAR_KEY) === "collapsed",  // kullanıcının kalıcı tercihi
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
};

// ---------- Yardımcılar ----------
function icons() {
  if (window.lucide) window.lucide.createIcons();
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

function locationLabel(item) {
  if (item.source_type === "youtube") {
    const m = Math.floor(item.location / 60), s = String(item.location % 60).padStart(2, "0");
    return `${m}:${s}`;
  }
  if (item.source_type === "web") return `Bölüm ${item.location}`;
  return `s. ${item.location}`;
}

function toast(kind, title, body = "") {
  const icon = { success: "circle-check", error: "circle-alert", info: "info" }[kind] || "info";
  const node = el("div", `toast ${kind}`,
    `<i data-lucide="${icon}"></i><div><b>${escapeHtml(title)}</b>${body ? escapeHtml(body) : ""}</div>`);
  els.toasts.appendChild(node);
  icons();
  setTimeout(() => { node.classList.add("leaving"); setTimeout(() => node.remove(), 300); }, kind === "error" ? 7000 : 4000);
}

// fetch sarmalayıcı: hata olursa backend'in Türkçe "detail" mesajını taşıyan bir Error fırlatır
async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw Object.assign(new Error("Sunucuya ulaşılamadı. Bağlantınızı kontrol edin."), { status: 0 });
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = "İstek geçersiz.";
    if (!detail) {
      detail = response.status === 524 || response.status === 504
        ? "Sunucu zamanında cevap veremedi, lütfen tekrar deneyin."
        : `Beklenmeyen bir hata oluştu (HTTP ${response.status}).`;
    }
    throw Object.assign(new Error(detail), { status: response.status, code: data && data.code });
  }
  return data;
}

// ---------- Oturum ----------
function waitLabel(seconds) {
  return seconds >= 3600 ? `${Math.ceil(seconds / 3600)} sa` : `${Math.max(1, Math.ceil(seconds / 60))} dk`;
}

// Kalan hakları kenarda gösterir; ilk çağrı oturum cookie'sini de oluşturur
async function loadSession() {
  let session;
  try {
    session = await api("/api/session");
  } catch {
    return;   // gösterge gelmezse uygulama yine çalışır
  }
  els.quota.hidden = !session.limits_enabled;
  els.quota.innerHTML = `<div class="quota-head">Kalan hak · ${session.window_hours} saatte</div>` +
    [["Belge yükleme", session.uploads], ["Soru", session.questions]].map(([label, quota]) => `
      <div class="quota-row${quota.remaining ? "" : " empty-quota"}">
        <span>${label}</span><b>${quota.remaining}/${quota.limit}</b>
        <small>${quota.reset_in_seconds ? `${waitLabel(quota.reset_in_seconds)} sonra +1` : ""}</small>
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
      toast("success", "Belge hazır", doc.title);
      if (state.selected.size < MAX_DOCS) state.selected.add(doc.doc_id);
    }
    if (notify && before === "processing" && doc.status === "failed") {
      toast("error", `${doc.title} işlenemedi`, doc.error_message || "");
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
  if (!window.confirm(`"${doc.title}" silinsin mi? Belge ve dosyası kalıcı olarak silinir; sohbetleriniz kalır.`)) return;
  try {
    await api(`/api/documents/${encodeURIComponent(doc.doc_id)}`, { method: "DELETE" });
  } catch (error) {
    if (error.status !== 404) {   // 404: başka sekmede silinmiş, liste yenilenir
      toast("error", "Belge silinemedi", error.message);
      return;
    }
  }
  state.selected.delete(doc.doc_id);
  delete state.statusById[doc.doc_id];
  if (state.viewer.docId === doc.doc_id) closeViewer();
  toast("success", "Belge silindi", doc.title);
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
    els.docList.innerHTML = `<li class="doc-empty">Henüz belge yok. Yukarıdan bir PDF yükleyin.</li>`;
  }
  for (const doc of state.documents) {
    const processing = doc.status === "processing";
    const selected = state.selected.has(doc.doc_id);
    const sub = processing
      ? "İşleniyor… embedding ve özet hazırlanıyor"
      : [doc.page_count && `${doc.page_count} sayfa`, doc.chunk_count && `${doc.chunk_count} parça`].filter(Boolean).join(" · ");
    const li = el("li", `doc${selected ? " selected" : ""}${processing ? " processing" : ""}`);
    li.innerHTML = `
      <span class="doc-check"><i data-lucide="${processing ? "loader-circle" : "check"}"></i></span>
      <div class="doc-meta">
        <div class="doc-title" title="${escapeHtml(doc.title)}">${escapeHtml(doc.title)}</div>
        <div class="doc-sub">${escapeHtml(sub)}</div>
      </div>
      ${processing ? "" : `<button class="doc-open" type="button" title="PDF'i aç"><i data-lucide="eye"></i></button>
      <button class="doc-open row-delete" type="button" title="Belgeyi sil"><i data-lucide="trash-2"></i></button>`}`;
    if (!processing) {
      li.addEventListener("click", () => toggleDocument(doc.doc_id));
      li.querySelector(".doc-open").addEventListener("click", (event) => {
        event.stopPropagation();
        openViewer(doc.doc_id, doc.title, 1);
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
  if (state.selected.has(docId)) {
    state.selected.delete(docId);
  } else {
    if (state.selected.size >= MAX_DOCS) {
      toast("info", `En fazla ${MAX_DOCS} belge seçebilirsiniz`);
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
  els.railCount.dataset.tip = docs.length ? docs.map((d) => d.title).join(", ") : "Seçili belge yok";
  const deleted = state.chatDocIds.filter((id) => !documentExists(id)).length;
  const deletedChips = `<span class="chip gone"><i data-lucide="file-x"></i><span>Belge silinmiş</span></span>`.repeat(deleted);
  els.chips.innerHTML = deletedChips + (docs.length
    ? docs.map((d) => `<span class="chip"><i data-lucide="file-text"></i><span>${escapeHtml(d.title)}</span></span>`).join("")
    : `<span class="chips-empty">${deleted ? "Devam etmek" : "Soru sormak"} için soldan en az bir belge seçin</span>`);
  els.input.placeholder = docs.length
    ? (docs.length === 1 ? "Belgeye bir soru sorun…" : `${docs.length} belgeye birlikte soru sorun…`)
    : "Önce soldan bir belge seçin";
  els.composerBox.classList.toggle("disabled", !docs.length);
  if (!state.hasMessages) renderEmptyState();
  updateSendButton();
}

// ---------- Yükleme ----------
async function uploadFile(file) {
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    toast("error", "Yalnızca PDF yüklenebilir", file.name);
    return;
  }
  if (file.size > MAX_FILE_MB * 1024 * 1024) {   // büyük dosya boşuna gönderilmesin
    toast("error", `Dosya en fazla ${MAX_FILE_MB} MB olabilir`, file.name);
    els.fileInput.value = "";
    return;
  }
  const form = new FormData();
  form.append("uploaded_file", file);
  els.dropzone.classList.add("busy");
  els.dropzone.querySelector(".dz-title").textContent = "Yükleniyor…";
  try {
    const result = await api("/api/documents/upload-pdf", { method: "POST", body: form });
    state.statusById[result.doc_id] = "processing";
    toast("info", "Belge işleniyor", `${result.title} · ${result.total_pages} sayfa, ${result.total_chunks} parça`);
    await loadDocuments();
  } catch (error) {
    toast("error", "Yükleme başarısız", error.message);
  } finally {
    loadSession();
    els.dropzone.classList.remove("busy");
    els.dropzone.querySelector(".dz-title").textContent = "PDF yükle";
    els.fileInput.value = "";
  }
}

// ---------- Sohbet ----------
function renderEmptyState() {
  const hasSelection = state.selected.size > 0;
  els.thread.innerHTML = `
    <div class="empty">
      <div class="empty-mark"><i data-lucide="${hasSelection ? "messages-square" : "library"}"></i></div>
      <h1>${hasSelection ? "Belgelerinize sorun" : "CiteDesk'e hoş geldiniz"}</h1>
      <p>${hasSelection
        ? "Cevaplar yalnızca seçtiğiniz belgelere dayanır; her alıntı belgede doğrulanır ve sayfasıyla gösterilir."
        : "Soldan bir PDF yükleyin ya da mevcut belgelerden seçin. Sorularınızın cevabını kaynak göstererek verelim."}</p>
      ${hasSelection ? `<div class="suggestions">${SUGGESTIONS.map((s) =>
        `<button class="suggestion" type="button" data-text="${escapeHtml(s.text)}"><i data-lucide="${s.icon}"></i>${escapeHtml(s.text)}</button>`).join("")}</div>`
      : `<div class="features">
          <div class="feature"><i data-lucide="badge-check"></i><b>Doğrulanmış alıntı</b><span>Model alıntıları belgede birebir kontrol edilir.</span></div>
          <div class="feature"><i data-lucide="file-search"></i><b>Sayfaya git</b><span>Kanıta tıklayın, PDF ilgili sayfada açılsın.</span></div>
          <div class="feature"><i data-lucide="languages"></i><b>Çok dilli</b><span>Hangi dilde sorarsanız o dilde cevap.</span></div>
        </div>`}
    </div>`;
  els.thread.querySelectorAll(".suggestion").forEach((b) =>
    b.addEventListener("click", () => sendMessage(b.dataset.text)));
  icons();
}

function startThread() {
  if (!state.hasMessages) {
    els.thread.innerHTML = "";
    state.hasMessages = true;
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

function appendThinking() {
  const row = el("div", "msg assistant");
  row.innerHTML = `
    <div class="avatar"><i data-lucide="quote"></i></div>
    <div class="bubble"><div class="thinking"><span class="dots"><i></i><i></i><i></i></span><span class="thinking-text">Soru çözümleniyor</span></div></div>`;
  els.thread.appendChild(row);
  icons();
  // Bekleme metni aşamaları (backend tek cevap döndürür; bu yalnızca görsel bilgi)
  const steps = ["Soru çözümleniyor", "Belgelerde aranıyor", "Cevap yazılıyor", "Alıntılar doğrulanıyor"];
  let i = 0;
  const timer = setInterval(() => {
    i = Math.min(i + 1, steps.length - 1);
    const t = row.querySelector(".thinking-text");
    if (t) t.textContent = steps[i];
  }, 2200);
  return { row, stop: () => clearInterval(timer) };
}

// Önceki cevabın kanıtları: alıntılar ve "belge|sayfa" anahtarları
function quoteSet(evidence) {
  return {
    quotes: new Set(evidence.map((item) => item.quote.trim())),
    pages: new Set(evidence.map((item) => `${item.doc_id}|${item.location}`)),
  };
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
    chip.addEventListener("click", () => openViewer(item.doc_id, item.source_title, item.location));
    row.appendChild(chip);
  }
  return row;
}

function buildAnswer(response, showActions = true, previousQuotes = null) {
  const bubble = el("div", "bubble");
  const count = response.evidence.length;
  // Tekrar sayılır: bütün kanıtlar önceki cevabın sayfalarından ve en az bir alıntı aynı
  // (devam sorusu aynı chunk'ları kullanır; model aynı sayfadan başka bir cümle de seçebilir)
  const repeated = count > 0 && previousQuotes !== null
    && response.evidence.every((item) => previousQuotes.pages.has(`${item.doc_id}|${item.location}`))
    && response.evidence.some((item) => previousQuotes.quotes.has(item.quote.trim()));

  if (response.status === "found") {
    bubble.appendChild(el("div", "label found",
      `<i data-lucide="badge-check"></i>Belgeye göre <small>· ${count} doğrulanmış alıntı</small>`));
  } else if (response.status === "summary") {
    bubble.appendChild(el("div", "label summary", `<i data-lucide="sparkles"></i>Otomatik ön özet`));
  } else {
    bubble.appendChild(el("div", "label not-found", `<i data-lucide="search-x"></i>Belgede bulunamadı`));
  }

  if (response.document_answer) {
    bubble.appendChild(el("div", "prose", renderMarkdown(response.document_answer)));
  }

  if (repeated) {
    bubble.appendChild(buildCompactEvidence(response.evidence));
  } else if (count) {
    const box = el("div", "evidence");
    box.appendChild(el("div", "evidence-head", `<i data-lucide="quote"></i>Kaynaklar`));
    response.evidence.forEach((item, index) => {
      const card = el("button", "ev-card");
      card.type = "button";
      card.dataset.docId = item.doc_id;
      card.title = "PDF'te bu sayfayı aç";
      card.innerHTML = `
        <span class="ev-num">${index + 1}</span>
        <div class="ev-quote">“${escapeHtml(item.quote)}”</div>
        <div class="ev-foot">
          <span class="ev-source"><i data-lucide="file-text"></i><span>${escapeHtml(item.source_title)}</span></span>
          <span class="ev-page"><i data-lucide="arrow-up-right"></i>${escapeHtml(locationLabel(item))}</span>
          <span class="ev-gone"><i data-lucide="file-x"></i>Belge silinmiş</span>
          <span class="ev-verified"><i data-lucide="check"></i>Doğrulandı</span>
        </div>`;
      card.addEventListener("click", () => {
        document.querySelectorAll(".ev-card.active").forEach((c) => c.classList.remove("active"));
        card.classList.add("active", "expanded");
        openViewer(item.doc_id, item.source_title, item.location);
        // Sohbet sütunu daralınca tıklanan kart ekranda kalsın
        requestAnimationFrame(() => card.scrollIntoView({ block: "nearest", behavior: "smooth" }));
      });
      box.appendChild(card);
    });
    bubble.appendChild(box);
  }

  if (response.explanation) {
    const explain = el("div", "explain");
    explain.innerHTML = `
      <div class="explain-head"><i data-lucide="lightbulb"></i>Açıklama <small>· genel bilgi, belgede geçmez</small></div>
      <div class="prose">${renderMarkdown(response.explanation)}</div>`;
    bubble.appendChild(explain);
  }

  // Yalnızca kanıtlı cevapta: özet ve "bulunamadı" cevabında devam sorusunun kullanacağı chunk yok
  if (showActions && response.status === "found") {
    const actions = el("div", "actions");
    for (const f of FOLLOW_UPS) {
      const b = el("button", "action", `<i data-lucide="${f.icon}"></i>${escapeHtml(f.text)}`);
      b.type = "button";
      b.addEventListener("click", () => sendMessage(f.text));
      actions.appendChild(b);
    }
    bubble.appendChild(actions);
  }
  return bubble;
}

function buildError(message) {
  const bubble = el("div", "bubble");
  bubble.appendChild(el("div", "label error", `<i data-lucide="circle-alert"></i>Cevap alınamadı`));
  bubble.appendChild(el("div", "prose", `<p>${escapeHtml(message)}</p>`));
  return bubble;
}

async function sendMessage(rawText) {
  const text = (rawText ?? els.input.value).trim();
  const docIds = [...state.selected];
  if (!text || state.sending || !docIds.length) return;
  if (text.length > MAX_CHARS) {
    toast("error", `Mesaj en fazla ${MAX_CHARS} karakter olabilir`);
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
  const thinking = appendThinking();
  scrollToBottom();

  try {
    const response = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_ids: docIds, message: text, chat_id: state.chatId }),
    });
    state.chatId = response.chat_id;
    state.chatDocIds = docIds;
    renderSelection();
    // Hızlı devam düğmeleri yalnızca son cevapta kalsın
    els.thread.querySelectorAll(".actions").forEach((node) => node.remove());
    thinking.row.querySelector(".bubble").replaceWith(buildAnswer(response, true, state.lastQuotes));
    markDeletedEvidence();
    state.lastQuotes = quoteSet(response.evidence);
    loadChats();
  } catch (error) {
    if (error.code === "chat_not_found") {   // sohbet silinmiş: sonraki soru yeni sohbet açar
      state.chatId = null;
      state.chatDocIds = [];
      loadChats();
    }
    thinking.row.querySelector(".bubble").replaceWith(buildError(error.message));
    if (error.code === "sources_not_found" || error.status === 409) loadDocuments();
  } finally {
    loadSession();
    thinking.stop();
    state.sending = false;
    updateSendButton();
    icons();
    scrollToBottom();
    els.input.focus();
  }
}

function newChat() {
  state.chatId = null;
  state.chatDocIds = [];
  state.lastQuotes = null;
  state.hasMessages = false;
  renderSelection();
  renderEmptyState();
  renderChats();
  closeViewer();
  els.input.focus();
}

// ---------- Geçmiş sohbetler ----------
// SQLite CURRENT_TIMESTAMP UTC'dir ("2026-11-29 10:09:45"); yerel saate göre kısa göreli zaman yazar
function timeAgo(utcText) {
  const date = new Date(utcText.replace(" ", "T") + "Z");
  const minutes = Math.floor((Date.now() - date.getTime()) / 60000);
  if (minutes < 1) return "az önce";
  if (minutes < 60) return `${minutes} dk önce`;
  if (minutes < 24 * 60) return `${Math.floor(minutes / 60)} sa önce`;
  if (minutes < 48 * 60) return "dün";
  return date.toLocaleDateString("tr-TR", { day: "numeric", month: "short" });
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
  els.chatList.innerHTML = state.chats.length ? "" : `<li class="doc-empty">Henüz sohbet yok.</li>`;
  for (const chat of state.chats) {
    const li = el("li", `chat-item${chat.chat_id === state.chatId ? " active" : ""}`);
    const questions = Math.ceil(chat.message_count / 2);
    li.title = chat.title;
    li.innerHTML = `
      <i data-lucide="message-square"></i>
      <div class="chat-meta">
        <div class="chat-title">${escapeHtml(chat.title || "Adsız sohbet")}</div>
        <div class="chat-sub">${escapeHtml(timeAgo(chat.updated_at))} · ${questions} soru · ${chat.doc_ids.length} belge</div>
      </div>
      <button class="doc-open row-delete" type="button" title="Sohbeti sil"><i data-lucide="trash-2"></i></button>`;
    li.addEventListener("click", () => openChat(chat.chat_id));
    li.querySelector(".row-delete").addEventListener("click", (event) => {
      event.stopPropagation();
      deleteChat(chat);
    });
    els.chatList.appendChild(li);
  }
  icons();
}

async function deleteChat(chat) {
  if (state.sending && chat.chat_id === state.chatId) {
    toast("info", "Cevap beklenirken bu sohbet silinemez");
    return;
  }
  if (!window.confirm(`"${(chat.title || "Adsız sohbet").slice(0, 80)}" sohbeti silinsin mi?`)) return;
  try {
    await api(`/api/chat/${encodeURIComponent(chat.chat_id)}`, { method: "DELETE" });
  } catch (error) {
    if (error.status !== 404) {
      toast("error", "Sohbet silinemedi", error.message);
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
    toast("error", "Sohbet açılamadı", error.message);
    return;
  }

  const readyIds = new Set(state.documents.filter((d) => d.status === "ready").map((d) => d.doc_id));
  const available = history.doc_ids.filter((id) => readyIds.has(id));
  state.selected = new Set(available.slice(0, MAX_DOCS));
  state.chatId = chatId;
  state.chatDocIds = history.doc_ids;
  state.hasMessages = false;
  closeViewer();
  renderDocuments();
  startThread();

  const lastAssistant = history.messages.map((m) => m.role).lastIndexOf("assistant");
  let previousQuotes = null;
  history.messages.forEach((message, index) => {
    if (message.role === "user") {
      appendUserMessage(message.content);
      return;
    }
    const row = el("div", "msg assistant");
    row.innerHTML = `<div class="avatar"><i data-lucide="quote"></i></div>`;
    row.appendChild(buildAnswer({
      status: message.status || "not_found",
      document_answer: message.content,
      explanation: message.explanation,
      evidence: message.evidence,
    }, index === lastAssistant, previousQuotes));
    previousQuotes = quoteSet(message.evidence);
    els.thread.appendChild(row);
  });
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
  els.send.disabled = state.sending || !els.input.value.trim() || !state.selected.size;
}

// ---------- Sol kenar ----------
function applySidebar() {
  els.app.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
}

// Kullanıcı düğmeyle açıp kapatır; PDF açık değilse tercih kalıcı olarak saklanır
function toggleSidebar() {
  state.sidebarCollapsed = !state.sidebarCollapsed;
  if (!els.app.classList.contains("viewer-open")) {
    localStorage.setItem(SIDEBAR_KEY, state.sidebarCollapsed ? "collapsed" : "open");
  } else {
    state.sidebarBeforeViewer = state.sidebarCollapsed;  // panel kapanınca kullanıcının son seçimi kalsın
  }
  applySidebar();
}

// ---------- PDF paneli ----------
// iframe her açılışta yeniden kurulur: aynı belgede yalnızca #page değişince tarayıcı sayfayı değiştirmeyebilir
function openViewer(docId, title, page) {
  if (!documentExists(docId)) {
    toast("info", "Bu belge silinmiş", title);
    return;
  }
  const url = `/api/documents/${encodeURIComponent(docId)}/pdf`;
  const frame = document.createElement("iframe");
  frame.title = title;
  frame.src = `${url}#page=${page}`;
  els.viewerBody.replaceChildren(frame);
  els.viewerTitle.textContent = title;
  els.viewerPage.textContent = page > 1 ? `Sayfa ${page}` : "Belge";
  els.viewerExternal.href = `${url}#page=${page}`;
  state.viewer = { docId, page };
  // PDF ilk açıldığında kenar kendiliğinden kapanır; önceki durum saklanır
  if (!els.app.classList.contains("viewer-open")) {
    state.sidebarBeforeViewer = state.sidebarCollapsed;
    state.sidebarCollapsed = true;
    applySidebar();
  }
  els.app.classList.add("viewer-open");
  els.app.classList.remove("menu-open");
  document.getElementById("viewer").setAttribute("aria-hidden", "false");
}

function closeViewer() {
  if (!els.app.classList.contains("viewer-open")) return;
  els.app.classList.remove("viewer-open");
  if (state.sidebarBeforeViewer !== null) {
    state.sidebarCollapsed = state.sidebarBeforeViewer;
    state.sidebarBeforeViewer = null;
    applySidebar();
  }
  els.viewerBody.replaceChildren();
  document.querySelectorAll(".ev-card.active").forEach((c) => c.classList.remove("active"));
  document.getElementById("viewer").setAttribute("aria-hidden", "true");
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
els.newChat.addEventListener("click", newChat);
els.viewerClose.addEventListener("click", closeViewer);
els.menuBtn.addEventListener("click", () => els.app.classList.toggle("menu-open"));
els.collapseBtn.addEventListener("click", toggleSidebar);
els.tabDocs.addEventListener("click", () => setTab("docs"));
els.tabChats.addEventListener("click", () => setTab("chats"));
els.railExpand.addEventListener("click", toggleSidebar);
els.railNewChat.addEventListener("click", newChat);
els.railUpload.addEventListener("click", () => els.fileInput.click());
els.fileInput.addEventListener("change", () => uploadFile(els.fileInput.files[0]));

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
renderEmptyState();
// Önce oturum: cookie'siz paralel istekler ayrı ayrı oturum açar
loadSession().then(() => {
  loadDocuments({ notify: false });
  loadChats();
});
autoGrow();
