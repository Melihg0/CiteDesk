// Arayüzün Türkçe ve İngilizce metinleri, dil seçimi ve ui_lang cookie'si.
// Sunucunun döndürdüğü metinler (hatalar, "bulunamadı") burada değildir: sunucu cookie'ye bakarak çevirir.
// MESSAGES geçerli JSON olarak kalmalı (testler iki dilin anahtarlarını karşılaştırır).

const MESSAGES = {
  "tr": {
    "page_title": "CiteDesk · Kaynak gösteren belge asistanı",
    "brand_tag": "Kaynak gösteren asistan",
    "language_switch": "Arayüz dili",
    "expand_sidebar": "Kenarı aç",
    "collapse_sidebar": "Kenarı kapat",
    "new_chat": "Yeni sohbet",
    "upload_pdf": "PDF yükle",
    "upload_hint": "Tıkla ya da sürükle · en fazla 100 sayfa, 20 MB",
    "uploading": "Yükleniyor…",
    "data_notice": "Belgeleriniz yapay zeka ile işlenir ve 24 saat sonra silinir.",
    "data_notice_web": "Web araması açıkken soru metniniz arama sağlayıcısına da gönderilir.",
    "tab_documents": "Belgeler",
    "tab_chats": "Sohbetler",
    "verified_foot": "Alıntılar belgede birebir doğrulanır; doğrulanamayan alıntı gösterilmez.",
    "disclaimer_before": "Kaynak kartları belgeden birebir alıntıdır;",
    "disclaimer_bold": "açıklama",
    "disclaimer_after": "kutusu modelin genel bilgisidir.",
    "send_title": "Gönder (Enter)",
    "viewer_document": "Belge",
    "viewer_page": "Sayfa {page}",
    "viewer_new_tab": "Yeni sekmede aç",
    "viewer_close": "Kapat",

    "error_network": "Sunucuya ulaşılamadı. Bağlantınızı kontrol edin.",
    "error_invalid_request": "İstek geçersiz.",
    "error_timeout": "Sunucu zamanında cevap veremedi, lütfen tekrar deneyin.",
    "error_status": "Beklenmeyen bir hata oluştu (HTTP {status}).",

    "quota_head": "Kalan hak · {hours} saatte",
    "quota_uploads": "Belge yükleme",
    "quota_questions": "Soru",
    "quota_reset": "{wait} sonra +1",
    "wait_hours": "{count} sa",
    "wait_minutes": "{count} dk",

    "doc_ready": "Belge hazır",
    "doc_failed": "{title} işlenemedi",
    "doc_delete_confirm": "\"{title}\" silinsin mi? Belge ve dosyası kalıcı olarak silinir; sohbetleriniz kalır.",
    "doc_delete_failed": "Belge silinemedi",
    "doc_deleted_toast": "Belge silindi",
    "doc_empty": "Henüz belge yok. Yukarıdan bir PDF yükleyin ya da YouTube bağlantısı ekleyin.",
    "doc_processing": "İşleniyor… embedding ve özet hazırlanıyor",
    "pages_one": "{count} sayfa",
    "pages_many": "{count} sayfa",
    "chunks_one": "{count} parça",
    "chunks_many": "{count} parça",
    "doc_open": "PDF'i aç",
    "doc_delete": "Belgeyi sil",
    "doc_limit": "En fazla {limit} belge seçebilirsiniz",
    "no_selection": "Seçili belge yok",
    "doc_gone": "Belge silinmiş",
    "doc_gone_toast": "Bu belge silinmiş",
    "pick_to_continue": "Devam etmek için soldan en az bir belge seçin",
    "pick_to_ask": "Soru sormak için soldan en az bir belge seçin",
    "placeholder_one": "Belgeye bir soru sorun…",
    "placeholder_many": "{count} belgeye birlikte soru sorun…",
    "placeholder_none": "Önce soldan bir belge seçin",

    "youtube_placeholder": "YouTube bağlantısı yapıştırın",
    "link_add": "Ekle",
    "link_adding": "Ekleniyor…",
    "web_placeholder": "Web sayfası adresi yapıştırın",
    "web_hint": "Yalnızca HTML sayfaları · JavaScript ile oluşan sayfalar desteklenmez",
    "web_started": "Sayfa işleniyor",
    "web_already": "Bu sayfa zaten ekli",
    "doc_processing_web": "İşleniyor… sayfa getiriliyor",
    "doc_open_web": "Sayfayı yeni sekmede aç",
    "open_web_section": "Kaynak sayfada bu bölümü aç",
    "web_link": "Sayfada aç",
    "youtube_hint": "En fazla 180 dk · altyazısız videoda 30 dk",
    "youtube_started": "Video işleniyor",
    "youtube_already": "Bu video zaten ekli",
    "doc_processing_video": "İşleniyor… video metni getiriliyor",
    "doc_open_video": "Videoyu aç",
    "viewer_video": "Video",
    "viewer_time": "Video · {time}",
    "open_moment": "Videoda bu anı aç",
    "youtube_link": "YouTube'da aç ({time})",

    "pdf_only": "Yalnızca PDF yüklenebilir",
    "file_too_large": "Dosya en fazla {limit} MB olabilir",
    "upload_started": "Belge işleniyor",
    "upload_failed": "Yükleme başarısız",

    "empty_ready_title": "Belgelerinize sorun",
    "empty_welcome_title": "CiteDesk'e hoş geldiniz",
    "empty_ready_text": "Cevaplar yalnızca seçtiğiniz belgelere dayanır; her alıntı belgede doğrulanır ve sayfasıyla gösterilir.",
    "empty_welcome_text": "Soldan bir PDF yükleyin, YouTube bağlantısı ekleyin ya da mevcut belgelerden seçin. Sorularınızın cevabını kaynak göstererek verelim.",
    "suggestion_overview": "Bu belge ne anlatıyor?",
    "suggestion_findings": "Ana bulgular ve sonuçlar neler?",
    "suggestion_method": "Hangi yöntem kullanılmış?",
    "feature_quote_title": "Doğrulanmış alıntı",
    "feature_quote_text": "Model alıntıları belgede birebir kontrol edilir.",
    "feature_page_title": "Sayfaya git",
    "feature_page_text": "Kanıta tıklayın: PDF ilgili sayfada açılır ve alıntı işaretlenir; video o saniyeden başlar.",
    "feature_language_title": "Çok dilli",
    "feature_language_text": "Hangi dilde sorarsanız o dilde cevap.",

    "step_route": "Soru çözümleniyor",
    "step_search": "Belgelerde aranıyor",
    "step_write": "Cevap yazılıyor",
    "step_verify": "Alıntılar doğrulanıyor",
    "step_simplify": "Cevap sadeleştiriliyor",
    "step_web": "Web'de aranıyor",
    "web_toggle": "Web'de de ara",
    "web_toggle_title": "Açıkken, gerekli görülen sorularda web'de de arama yapılır",
    "web_head": "Web araması",
    "web_head_note": "· web sayfalarından, belgenizden değil",
    "web_sources": "Web kaynakları",
    "open_web_page": "Kaynak sayfayı yeni sekmede aç",

    "status_found": "Belgeye göre",
    "verified_count_one": "· {count} doğrulanmış alıntı",
    "verified_count_many": "· {count} doğrulanmış alıntı",
    "status_summary": "Otomatik ön özet",
    "status_not_found": "Belgede bulunamadı",
    "sources": "Kaynaklar",
    "open_page": "PDF'te bu sayfayı aç",
    "verified": "Doğrulandı",
    "explanation_head": "Açıklama",
    "explanation_note": "· genel bilgi, belgede geçmez",
    "simplify": "Daha basit anlat",
    "answer_failed": "Cevap alınamadı",
    "message_too_long": "Mesaj en fazla {limit} karakter olabilir",

    "location_page": "s. {location}",
    "location_section": "Bölüm {location}",

    "time_now": "az önce",
    "time_minutes": "{count} dk önce",
    "time_hours": "{count} sa önce",
    "time_yesterday": "dün",
    "chats_empty": "Henüz sohbet yok.",
    "chat_untitled": "Adsız sohbet",
    "questions_one": "{count} soru",
    "questions_many": "{count} soru",
    "documents_one": "{count} belge",
    "documents_many": "{count} belge",
    "chat_delete": "Sohbeti sil",
    "chat_delete_busy": "Cevap beklenirken bu sohbet silinemez",
    "chat_delete_confirm": "\"{title}\" sohbeti silinsin mi?",
    "chat_delete_failed": "Sohbet silinemedi",
    "chat_open_failed": "Sohbet açılamadı"
  },
  "en": {
    "page_title": "CiteDesk · Document assistant that cites its sources",
    "brand_tag": "Answers with sources",
    "language_switch": "Interface language",
    "expand_sidebar": "Open sidebar",
    "collapse_sidebar": "Close sidebar",
    "new_chat": "New chat",
    "upload_pdf": "Upload PDF",
    "upload_hint": "Click or drop · up to 100 pages, 20 MB",
    "uploading": "Uploading…",
    "data_notice": "Your documents are processed with AI and deleted after 24 hours.",
    "data_notice_web": "When web search is on, your question text is also sent to the search provider.",
    "tab_documents": "Documents",
    "tab_chats": "Chats",
    "verified_foot": "Quotes are checked word for word against the document; unverified quotes are not shown.",
    "disclaimer_before": "Source cards are quoted word for word from the document; the",
    "disclaimer_bold": "explanation",
    "disclaimer_after": "box is the model's general knowledge.",
    "send_title": "Send (Enter)",
    "viewer_document": "Document",
    "viewer_page": "Page {page}",
    "viewer_new_tab": "Open in new tab",
    "viewer_close": "Close",

    "error_network": "Could not reach the server. Check your connection.",
    "error_invalid_request": "Invalid request.",
    "error_timeout": "The server did not answer in time, please try again.",
    "error_status": "An unexpected error occurred (HTTP {status}).",

    "quota_head": "Remaining · per {hours} hours",
    "quota_uploads": "Uploads",
    "quota_questions": "Questions",
    "quota_reset": "+1 in {wait}",
    "wait_hours": "{count} h",
    "wait_minutes": "{count} min",

    "doc_ready": "Document ready",
    "doc_failed": "Could not process {title}",
    "doc_delete_confirm": "Delete \"{title}\"? The document and its file are deleted permanently; your chats stay.",
    "doc_delete_failed": "Could not delete the document",
    "doc_deleted_toast": "Document deleted",
    "doc_empty": "No documents yet. Upload a PDF or add a YouTube link above.",
    "doc_processing": "Processing… preparing embeddings and summary",
    "pages_one": "{count} page",
    "pages_many": "{count} pages",
    "chunks_one": "{count} chunk",
    "chunks_many": "{count} chunks",
    "doc_open": "Open PDF",
    "doc_delete": "Delete document",
    "doc_limit": "You can select at most {limit} documents",
    "no_selection": "No document selected",
    "doc_gone": "Document deleted",
    "doc_gone_toast": "This document was deleted",
    "pick_to_continue": "Select at least one document on the left to continue",
    "pick_to_ask": "Select at least one document on the left to ask a question",
    "placeholder_one": "Ask the document a question…",
    "placeholder_many": "Ask {count} documents together…",
    "placeholder_none": "Select a document on the left first",

    "youtube_placeholder": "Paste a YouTube link",
    "link_add": "Add",
    "link_adding": "Adding…",
    "web_placeholder": "Paste a web page link",
    "web_hint": "HTML pages only · pages built with JavaScript are not supported",
    "web_started": "Processing the page",
    "web_already": "This page is already added",
    "doc_processing_web": "Processing… fetching the page",
    "doc_open_web": "Open the page in a new tab",
    "open_web_section": "Open this passage on the source page",
    "web_link": "Open on the page",
    "youtube_hint": "Up to 180 min · 30 min without captions",
    "youtube_started": "Processing the video",
    "youtube_already": "This video is already added",
    "doc_processing_video": "Processing… fetching the video text",
    "doc_open_video": "Open video",
    "viewer_video": "Video",
    "viewer_time": "Video · {time}",
    "open_moment": "Open this moment in the video",
    "youtube_link": "Open on YouTube ({time})",

    "pdf_only": "Only PDF files can be uploaded",
    "file_too_large": "The file can be at most {limit} MB",
    "upload_started": "Processing the document",
    "upload_failed": "Upload failed",

    "empty_ready_title": "Ask your documents",
    "empty_welcome_title": "Welcome to CiteDesk",
    "empty_ready_text": "Answers rely only on the documents you selected; every quote is checked and shown with its page.",
    "empty_welcome_text": "Upload a PDF or add a YouTube link on the left, or pick one of your documents. Answers come with their sources.",
    "suggestion_overview": "What is this document about?",
    "suggestion_findings": "What are the main findings and results?",
    "suggestion_method": "Which method was used?",
    "feature_quote_title": "Verified quotes",
    "feature_quote_text": "The model's quotes are checked word for word against the document.",
    "feature_page_title": "Go to the page",
    "feature_page_text": "Click a quote: the PDF opens on that page with the quote highlighted, the video starts at that second.",
    "feature_language_title": "Multilingual",
    "feature_language_text": "Ask in any language and get the answer in it.",

    "step_route": "Reading the question",
    "step_search": "Searching the documents",
    "step_write": "Writing the answer",
    "step_verify": "Checking the quotes",
    "step_simplify": "Simplifying the answer",
    "step_web": "Searching the web",
    "web_toggle": "Search the web too",
    "web_toggle_title": "When on, questions that need it are also searched on the web",
    "web_head": "Web search",
    "web_head_note": "· from web pages, not from your documents",
    "web_sources": "Web sources",
    "open_web_page": "Open the source page in a new tab",

    "status_found": "From the document",
    "verified_count_one": "· {count} verified quote",
    "verified_count_many": "· {count} verified quotes",
    "status_summary": "Automatic overview",
    "status_not_found": "Not found in the document",
    "sources": "Sources",
    "open_page": "Open this page in the PDF",
    "verified": "Verified",
    "explanation_head": "Explanation",
    "explanation_note": "· general knowledge, not in the document",
    "simplify": "Explain more simply",
    "answer_failed": "No answer",
    "message_too_long": "A message can be at most {limit} characters",

    "location_page": "p. {location}",
    "location_section": "Section {location}",

    "time_now": "just now",
    "time_minutes": "{count} min ago",
    "time_hours": "{count} h ago",
    "time_yesterday": "yesterday",
    "chats_empty": "No chats yet.",
    "chat_untitled": "Untitled chat",
    "questions_one": "{count} question",
    "questions_many": "{count} questions",
    "documents_one": "{count} document",
    "documents_many": "{count} documents",
    "chat_delete": "Delete chat",
    "chat_delete_busy": "This chat cannot be deleted while an answer is pending",
    "chat_delete_confirm": "Delete the chat \"{title}\"?",
    "chat_delete_failed": "Could not delete the chat",
    "chat_open_failed": "Could not open the chat"
  }
};

const LANGUAGE_COOKIE = "ui_lang";   // sunucunun UI_LANGUAGE_COOKIE_NAME ayarı
const DATE_LOCALES = { tr: "tr-TR", en: "en-GB" };

let uiLanguage = initialLanguage();

// Cookie'deki seçim; ilk açılışta tarayıcı dili Türkçeyse "tr", değilse "en"
function initialLanguage() {
  const saved = (document.cookie.match(new RegExp(`(?:^|; )${LANGUAGE_COOKIE}=([^;]*)`)) || [])[1];
  if (Object.hasOwn(MESSAGES, saved)) return saved;
  return (navigator.language || "").toLowerCase().startsWith("tr") ? "tr" : "en";
}

function t(key, params = {}) {
  return MESSAGES[uiLanguage][key].replace(/\{(\w+)\}/g, (match, name) => String(params[name] ?? match));
}

// Sayılı metin: "1 page" / "2 pages"
function plural(key, count) {
  return t(`${key}_${count === 1 ? "one" : "many"}`, { count });
}

// index.html'deki sabit metinleri seçili dile çevirir
function applyStaticTexts() {
  document.documentElement.lang = uiLanguage;
  document.title = t("page_title");
  const targets = [
    ["data-i18n", (node, text) => { node.textContent = text; }],
    ["data-i18n-placeholder", (node, text) => { node.placeholder = text; }],
    ["data-i18n-title", (node, text) => { node.title = text; }],
    ["data-i18n-tip", (node, text) => { node.dataset.tip = text; }],
    ["data-i18n-label", (node, text) => { node.setAttribute("aria-label", text); }],
  ];
  for (const [attribute, apply] of targets) {
    document.querySelectorAll(`[${attribute}]`).forEach((node) => apply(node, t(node.getAttribute(attribute))));
  }
  document.querySelectorAll("[data-lang]").forEach((button) =>
    button.setAttribute("aria-pressed", String(button.dataset.lang === uiLanguage)));
}

// Dil cookie'si her istekle (PDF görüntüleyicisi dahil) sunucuya gider
function setLanguage(language) {
  uiLanguage = language;
  document.cookie = `${LANGUAGE_COOKIE}=${language}; path=/; max-age=31536000; SameSite=Lax`;
  applyStaticTexts();
}

// İlk istekten önce: cookie yazılır ve sayfa seçili dile çevrilir
setLanguage(uiLanguage);
