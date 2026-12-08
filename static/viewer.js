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
  const request = ++viewerRequest;
  const fileUrl = `/api/documents/${encodeURIComponent(docId)}/pdf`;
  let frame = els.viewerBody.querySelector("iframe");
  // Aynı belge aynı dilde açıksa görüntüleyici yeniden yüklenmez
  if (!frame || state.viewer.docId !== docId || state.viewer.language !== uiLanguage) {
    frame = document.createElement("iframe");
    frame.src = `${PDFJS_VIEWER}&file=${encodeURIComponent(fileUrl)}#page=${page}&zoom=page-width`;
    els.viewerBody.replaceChildren(frame);
  }
  frame.title = title;
  state.viewer = { docId, title, page, searchText, language: uiLanguage };
  els.viewerTitle.textContent = title;
  els.viewerExternal.href = `${fileUrl}#page=${page}`;   // tarayıcının kendi görüntüleyicisi
  renderViewerPage();
  // PDF ilk açıldığında kenar kendiliğinden kapanır; önceki durum saklanır
  if (!els.app.classList.contains("viewer-open")) {
    state.sidebarBeforeViewer = state.sidebarCollapsed;
    state.sidebarCollapsed = true;
    applySidebar();
  }
  els.app.classList.add("viewer-open");
  els.app.classList.remove("menu-open");
  $("viewer").setAttribute("aria-hidden", "false");
  showQuote(frame, page, searchText, request);
}

function renderViewerPage() {
  const { page } = state.viewer;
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
  state.viewer = { docId: null, title: "", page: null, searchText: "", language: null };
  document.querySelectorAll(".ev-card.active").forEach((c) => c.classList.remove("active"));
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

// Aranacak metinler: önce eşleşen metnin tamamı, sonra baştan, ortadan ve sondan kısa parçalar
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
  return [...new Set(candidates)];
}

// Tek bir metni arar; yalnızca istenen sayfada bulunduysa true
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
      caseSensitive: false, entireWord: false, highlightAll: true, findPrevious: false, matchDiacritics: false,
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
