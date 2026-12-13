// PDF paneli: belge, uygulamayla birlikte sunulan PDF.js görüntüleyicisinde (static/pdfjs) iframe içinde açılır;
// alıntı, görüntüleyicinin kendi aramasıyla işaretlenir. app.js'teki state, els ve yardımcıları kullanır.

const PDFJS_VIEWER = "/static/pdfjs/web/viewer.html?v=6.5.438";
const FRAGMENT_WORDS = 5;          // alıntının tamamı bulunamazsa aranan parçanın kelime sayısı
const VIEWER_WAIT_MS = 20000;      // görüntüleyicinin belgeyi açması için beklenen en uzun süre
const FIND_WAIT_MS = 10000;
const FIND_STATE = { notFound: 1, pending: 3 };   // PDF.js FindState

let viewerRequest = 0;   // her açma isteği artırır: eski isteğin araması yenisine karışmasın

// Görüntüleyici başlamadan önce ayarları verilir (PDF.js bu olayı gömen sayfaya gönderir)
document.addEventListener("webviewerloaded", (event) => {
  const options = event.detail.source.PDFViewerApplicationOptions;
  options.set("disablePreferences", true);   // tarayıcıda saklı eski tercihler bunları ezmesin
  options.set("localeProperties", { lang: uiLanguage === "tr" ? "tr" : "en-US" });
  options.set("enableScripting", false);     // yüklenen PDF'in içindeki JavaScript çalışmasın
  options.set("externalLinkTarget", 2);      // PDF'teki bağlantı yeni sekmede açılır (BLANK); uygulamanın sekmesini yönlendiremez
  options.set("annotationEditorMode", -1);   // düzenleme araçları kapalı
  options.set("sidebarViewOnLoad", 0);
  options.set("viewOnLoad", 1);              // son bakılan yere değil, istenen sayfaya
  options.set("defaultUrl", "");
});

function openViewer(docId, title, page, searchText = "") {
  if (!documentExists(docId)) {
    toast("info", t("doc_gone_toast"), title);
    return;
  }
  const doc = findDocument(docId);
  if (doc && doc.source_type === "web") {   // çoğu site çerçeveye alınmayı reddeder: sayfa yeni sekmede açılır
    const url = webSourceUrl(doc);
    if (url) window.open(textFragmentUrl(url, searchText), "_blank", "noopener,noreferrer");
    return;
  }
  if (doc && doc.source_type === "youtube" && doc.video_id) {
    openVideo(doc, title, page);
    return;
  }
  const request = ++viewerRequest;
  els.viewerBody.classList.remove("video");
  setViewerIcon("file-text");
  els.viewerExternal.title = t("viewer_new_tab");
  const fileUrl = `/api/documents/${encodeURIComponent(docId)}/pdf`;
  let frame = els.viewerBody.querySelector("iframe");
  // Aynı belge aynı dilde açıksa görüntüleyici yeniden yüklenmez
  if (!frame || state.viewer.docId !== docId || state.viewer.language !== uiLanguage) {
    frame = document.createElement("iframe");
    frame.src = `${PDFJS_VIEWER}&file=${encodeURIComponent(fileUrl)}#page=${page}&zoom=page-width`;
    els.viewerBody.replaceChildren(frame);
  }
  frame.title = title;
  state.viewer = { docId, title, page, searchText, language: uiLanguage, kind: "pdf" };
  els.viewerTitle.textContent = title;
  els.viewerExternal.href = `${fileUrl}#page=${page}`;   // tarayıcının kendi görüntüleyicisi
  renderViewerPage();
  showPanel();
  showQuote(frame, page, searchText, request);
}

// Panel ilk açıldığında kenar kendiliğinden kapanır; önceki durum saklanır
function showPanel() {
  if (!els.app.classList.contains("viewer-open")) {
    state.sidebarBeforeViewer = state.sidebarCollapsed;
    state.sidebarCollapsed = true;
    applySidebar();
  }
  els.app.classList.add("viewer-open");
  els.app.classList.remove("menu-open");
  $("viewer").setAttribute("aria-hidden", "false");
}

function setViewerIcon(name) {
  els.viewerIcon.innerHTML = `<i data-lucide="${name}"></i>`;
  icons();
}

// YouTube: gömülü oynatıcı verilen saniyeden başlar. Gömme kapalı videoda oynatıcı kendi hata ekranını
// gösterir; bunu sayfa algılayamaz, bu yüzden "YouTube'da aç" bağlantısı her zaman görünür
function openVideo(doc, title, seconds) {
  viewerRequest += 1;   // bekleyen PDF araması bitsin
  const start = Math.max(0, Math.floor(seconds || 0));
  const frame = document.createElement("iframe");
  frame.src = `https://www.youtube.com/embed/${encodeURIComponent(doc.video_id)}?start=${start}&autoplay=1&rel=0&hl=${uiLanguage}`;
  frame.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
  frame.allowFullscreen = true;
  frame.referrerPolicy = "strict-origin-when-cross-origin";
  frame.title = title;
  const link = el("a", "yt-open");
  link.target = "_blank";
  link.rel = "noopener";
  els.viewerBody.classList.add("video");
  els.viewerBody.replaceChildren(frame, link);
  state.viewer = { docId: doc.doc_id, title, page: start, searchText: "", language: uiLanguage, kind: "video" };
  els.viewerTitle.textContent = title;
  setViewerIcon("circle-play");
  renderViewerPage();
  showPanel();
}

function renderViewerPage() {
  const { page, kind, docId } = state.viewer;
  if (kind === "video") {
    const doc = findDocument(docId);
    const time = formatTime(page);
    els.viewerPage.textContent = page > 0 ? t("viewer_time", { time }) : t("viewer_video");
    if (doc) {
      const href = watchUrl(doc.video_id, page);
      els.viewerExternal.href = href;
      els.viewerExternal.title = t("youtube_link", { time });
      const link = els.viewerBody.querySelector(".yt-open");
      if (link) {
        link.href = href;
        link.textContent = t("youtube_link", { time });
      }
    }
    return;
  }
  els.viewerPage.textContent = page > 1 ? t("viewer_page", { page }) : t("viewer_document");
}

function closeViewer() {
  if (!els.app.classList.contains("viewer-open")) return;
  viewerRequest += 1;
  els.app.classList.remove("viewer-open");
  if (state.sidebarBeforeViewer !== null) {
    state.sidebarCollapsed = state.sidebarBeforeViewer;
    state.sidebarBeforeViewer = null;
    applySidebar();
  }
  els.viewerBody.replaceChildren();
  els.viewerBody.classList.remove("video");
  state.viewer = { docId: null, title: "", page: null, searchText: "", language: null, kind: null };
  document.querySelectorAll(".ev-card.active, .src-pill.active").forEach((c) => c.classList.remove("active"));
  $("viewer").setAttribute("aria-hidden", "true");
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Belge açılıp ilk görünümü kurulunca PDF.js uygulamasını döndürür; açılamazsa ya da istek eskidiyse null
async function readyViewer(frame, request) {
  const deadline = Date.now() + VIEWER_WAIT_MS;
  while (Date.now() < deadline && request === viewerRequest) {
    const app = frame.contentWindow && frame.contentWindow.PDFViewerApplication;
    if (app && app.isInitialViewSet && app.pdfViewer && app.pdfViewer.pagesCount) return app;
    await wait(100);
  }
  return null;
}

// Aranacak metinler: önce eşleşen metnin tamamı, sonra baştan, ortadan ve sondan kısa parçalar. Kısa alıntıda son aday
// anlamlı kelimelerin dizisidir (PDF.js herhangi birini arar): slaytta etiket ile sayı ayrı yerlere çizilince tam ifade bulunmaz
function searchCandidates(text) {
  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  const candidates = [words.join(" ")];
  if (words.length > FRAGMENT_WORDS) {
    const last = words.length - FRAGMENT_WORDS;
    for (const start of [0, Math.floor(last / 2), last]) {
      candidates.push(words.slice(start, start + FRAGMENT_WORDS).join(" "));
    }
  }
  const unique = [...new Set(candidates)];
  const terms = [...new Set(words.map((word) => word.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ""))
    .filter((word) => word.length >= 3 || /\d/.test(word)))];
  if (words.length <= FRAGMENT_WORDS && terms.length > 1) unique.push(terms);
  return unique;
}

// Tek bir metni (ya da kelime dizisini) arar; yalnızca istenen sayfada bulunduysa true. Kelime dizisinde yalnızca seçilen
// eşleşme işaretlenir: sık geçen kelime başka sayfalarda da işaretlenip asıl yeri gölgelemesin
function findOnPage(app, query, page) {
  return new Promise((resolve) => {
    const finish = (found) => {
      clearTimeout(timer);
      app.eventBus.off("updatefindcontrolstate", onState);
      resolve(found);
    };
    const onState = ({ state: findState, rawQuery }) => {
      if (rawQuery !== query || findState === FIND_STATE.pending) return;
      finish(findState !== FIND_STATE.notFound && app.findController.selected.pageIdx === page - 1);
    };
    const timer = setTimeout(() => finish(false), FIND_WAIT_MS);
    app.eventBus.on("updatefindcontrolstate", onState);
    app.eventBus.dispatch("find", {
      source: window, type: "", query,
      caseSensitive: false, entireWord: false, highlightAll: typeof query === "string", findPrevious: false,
      matchDiacritics: false,
    });
  });
}

// İstenen sayfaya gider ve alıntıyı işaretler; bulunamazsa (ya da başka sayfadaysa) sayfa işaretsiz kalır.
// "findbarclose" aramadan hemen önce gönderilmez: PDF.js onu gecikmeli işler ve yeni aramayı "bulundu" bildirir.
// Yeni arama önceki alıntının işaretini kendisi kaldırır
async function showQuote(frame, page, searchText, request) {
  const app = await readyViewer(frame, request);
  if (!app) return;
  for (const query of searchCandidates(searchText)) {
    app.page = page;   // arama gösterilen sayfadan başlar
    const found = await findOnPage(app, query, page);
    if (request !== viewerRequest) return;
    if (found) return;
  }
  app.eventBus.dispatch("findbarclose", { source: window });   // kalan işaretler kalkar
  app.page = page;
}
