"""
Kullanıcıya görünen sabit metinler, Türkçe ve İngilizce. Kod metni değil anahtarı taşır.
Süslü parantezli yer tutucular get_message'a verilen parametrelerle doldurulur.
Arayüzün kendi metinleri static/i18n.js içindedir; burada yalnızca sunucunun döndürdükleri durur.
"""
import json

DEFAULT_LANGUAGE: str = "tr"
LANGUAGES: tuple[str, ...] = ("tr", "en")

MESSAGES: dict[str, dict[str, str]] = {
    # Genel
    "unexpected": {
        "tr": "Beklenmeyen bir hata oluştu, lütfen tekrar deneyin.",
        "en": "An unexpected error occurred, please try again.",
    },
    "service_busy": {
        "tr": "Servis şu an yoğun, lütfen sonra tekrar deneyin.",
        "en": "The service is busy right now, please try again later.",
    },
    "upstream_failed": {
        "tr": "Yapay zeka servisi geçerli bir cevap üretemedi, lütfen tekrar deneyin.",
        "en": "The AI service could not produce a valid answer, please try again.",
    },
    "vector_store_failed": {
        "tr": "Arama servisine şu an ulaşılamıyor, lütfen tekrar deneyin.",
        "en": "The search service is unavailable right now, please try again.",
    },
    # Kullanım sınırları
    "limit_uploads": {
        "tr": "24 saatlik belge yükleme hakkınız doldu ({limit} belge). Yaklaşık {hours} saat sonra tekrar deneyin.",
        "en": "You have used your {limit} document uploads for 24 hours. Try again in about {hours} h.",
    },
    "cross_site_request": {
        "tr": "Bu istek başka bir siteden gönderildiği için kabul edilmedi.",
        "en": "This request was rejected because it was sent from another site.",
    },
    "limit_parts": {
        "tr": "Günlük belge işleme kapasitenize ulaştınız. Yeni belge ekleme hakkınız yaklaşık {hours} saat içinde yenilenecek.",
        "en": "You have reached your daily document processing capacity. You can add new documents again in about {hours} hours.",
    },
    "limit_parts_document": {
        "tr": "Bu belgenin uzunluğu bugün kalan işleme kapasitenizi aşıyor. Bu belgeyi yaklaşık {hours} saat sonra ekleyebilirsiniz.",
        "en": "This document is longer than your remaining processing capacity for today. You can add it in about {hours} hours.",
    },
    "limit_analyses": {
        "tr": "24 saatlik hukuk analizi hakkınız doldu ({limit} analiz). Yaklaşık {hours} saat sonra tekrar deneyin.",
        "en": "You have used your {limit} legal analyses for 24 hours. Try again in about {hours} h.",
    },
    "limit_analyses_global": {
        "tr": "Hukuk analizi servisi bugün çok yoğun kullanıldı. Yaklaşık {hours} saat sonra tekrar deneyin.",
        "en": "The legal analysis service has been heavily used today. Try again in about {hours} h.",
    },
    "upload_session_busy": {
        "tr": "Aynı anda en fazla {limit} belge işlenebilir. Biri bitince yenisini ekleyebilirsiniz.",
        "en": "At most {limit} documents can be processed at once. You can add another when one finishes.",
    },
    "limit_rejected_uploads": {
        "tr": "Son 24 saatte çok sayıda yükleme reddedildi ({limit}). Yaklaşık {hours} saat sonra tekrar deneyin.",
        "en": "Too many uploads were rejected in the last 24 hours ({limit}). Try again in about {hours} h.",
    },
    "limit_questions": {
        "tr": "24 saatlik soru hakkınız doldu ({limit} soru). Yaklaşık {hours} saat sonra tekrar deneyin.",
        "en": "You have used your {limit} questions for 24 hours. Try again in about {hours} h.",
    },
    # Sohbet
    "legal_chat_requires_analysis": {
        "tr": "Hukuk sohbeti bir belge analiziyle başlar; önce analizi başlatın.",
        "en": "A legal chat starts with a document analysis; start the analysis first.",
    },
    "chat_mode_mismatch": {
        "tr": "Bu sohbet başka bir modda açıldı; sohbetin modu değiştirilemez.",
        "en": "This chat was opened in another mode; a chat's mode cannot be changed.",
    },
    "legal_chat_document_fixed": {
        "tr": "Hukuk sohbeti yalnızca analiz edilen belgeyle sürer.",
        "en": "A legal chat continues only with the analysed document.",
    },
    "message_empty": {
        "tr": "Mesaj boş olamaz.",
        "en": "The message cannot be empty.",
    },
    "message_too_long": {
        "tr": "Mesaj çok uzun, en fazla {limit} karakter yazabilirsiniz.",
        "en": "The message is too long, you can write at most {limit} characters.",
    },
    "too_many_documents": {
        "tr": "Bir sohbette en fazla {limit} belge seçebilirsiniz.",
        "en": "You can select at most {limit} documents in one chat.",
    },
    "chat_not_found": {
        "tr": "Sohbet bulunamadı.",
        "en": "Chat not found.",
    },
    "sources_not_found": {
        "tr": "Seçilen kaynaklardan bazıları bulunamadı.",
        "en": "Some of the selected sources were not found.",
    },
    "documents_not_ready": {
        "tr": "Seçilen belgelerden bazıları henüz hazır değil veya işlenemedi.",
        "en": "Some of the selected documents are not ready yet or could not be processed.",
    },
    "nothing_to_simplify": {
        "tr": "Bu sohbette sadeleştirilecek bir cevap yok.",
        "en": "There is no answer to simplify in this chat.",
    },
    "answer_not_found": {
        "tr": "Belgede bu soruyu doğrudan cevaplayan bir bölüm bulamadım.",
        "en": "I could not find a passage in the document that answers this question directly.",
    },
    "web_search_failed": {
        "tr": "Web araması yapılamadı, lütfen tekrar deneyin.",
        "en": "The web search could not be completed, please try again.",
    },
    "web_search_unavailable": {
        "tr": "Web araması şu an yapılamadı; cevap yalnızca belgelere dayanıyor.",
        "en": "The web search could not be done right now; this answer is based on the documents only.",
    },
    "unknown_source": {
        "tr": "Bilinmeyen Kaynak",
        "en": "Unknown Source",
    },
    # Belge
    "document_not_found": {
        "tr": "Belge bulunamadı.",
        "en": "Document not found.",
    },
    "pdf_not_found": {
        "tr": "PDF dosyası bulunamadı.",
        "en": "PDF file not found.",
    },
    "pdf_only": {
        "tr": "Sadece PDF (.pdf) formatında dosya yükleyebilirsiniz.",
        "en": "You can only upload PDF (.pdf) files.",
    },
    "pdf_too_many_pages": {
        "tr": "PDF en fazla {limit} sayfa olabilir (yüklenen: {count}).",
        "en": "A PDF can have at most {limit} pages (uploaded: {count}).",
    },
    "pdf_no_text": {
        "tr": "PDF dosyasından okunabilir metin çıkarılamadı.",
        "en": "No readable text could be extracted from the PDF.",
    },
    "pdf_invalid": {
        "tr": "Dosya geçerli bir PDF değil.",
        "en": "The file is not a valid PDF.",
    },
    "pdf_unreadable": {
        "tr": "PDF dosyası açılamadı; dosya bozuk olabilir.",
        "en": "The PDF could not be opened; the file may be damaged.",
    },
    "pdf_encrypted": {
        "tr": "Şifreli PDF yüklenemiyor; şifresini kaldırıp tekrar yükleyin.",
        "en": "Password-protected PDFs cannot be uploaded; remove the password and try again.",
    },
    "file_too_large": {
        "tr": "Dosya en fazla {limit} MB olabilir. PDF'i sıkıştırıp küçültün ya da parçalara bölüp tekrar yükleyin.",
        "en": "The file can be at most {limit} MB. Compress the PDF or split it into parts and upload again.",
    },
    "pdf_too_much_text": {
        "tr": "PDF'teki metin çok uzun (en fazla {limit} karakter); belgeyi bölüp yükleyin.",
        "en": "The PDF contains too much text (at most {limit} characters); split the document.",
    },
    "document_too_many_chunks": {
        "tr": "Belge çok uzun: {count} parçaya bölündü, en fazla {limit} parça işlenebiliyor. Belgeyi bölüp ayrı ayrı yükleyin.",
        "en": "The document is too long: it was split into {count} parts, at most {limit} can be processed. Split it and upload the parts separately.",
    },
    "pdf_ocr_timeout": {
        "tr": "Taranmış sayfalar süre sınırı içinde okunamadı. Belgeyi bölüp ayrı ayrı yükleyin.",
        "en": "The scanned pages could not be read within the time limit. Split the document and upload the parts separately.",
    },
    "pdf_ocr_failed": {
        "tr": "Taranmış sayfalar okunamadı; dosya bozuk ya da görüntüleri çok büyük olabilir.",
        "en": "The scanned pages could not be read; the file may be damaged or its images too large.",
    },
    "ocr_queue_full": {
        "tr": "Şu an çok fazla taranmış belge okunuyor, lütfen birkaç dakika sonra tekrar deneyin.",
        "en": "Too many scanned documents are being read, please try again in a few minutes.",
    },
    "pdf_too_complex": {
        "tr": "PDF {seconds} saniyede okunamadı; dosya çok karmaşık ya da bozuk olabilir.",
        "en": "The PDF could not be read within {seconds} seconds; the file may be too complex or damaged.",
    },
    "request_too_large": {
        "tr": "İstek çok büyük.",
        "en": "The request is too large.",
    },
    "document_processing": {
        "tr": "Belge hâlâ işleniyor; işlem bitince silebilirsiniz.",
        "en": "The document is still being processed; you can delete it when it is done.",
    },
    "upload_queue_full": {
        "tr": "Şu an çok fazla belge işleniyor, lütfen birkaç dakika sonra tekrar deneyin.",
        "en": "Too many documents are being processed, please try again in a few minutes.",
    },
    # YouTube
    "youtube_url_invalid": {
        "tr": "Geçerli bir YouTube video adresi girin (youtube.com ya da youtu.be).",
        "en": "Enter a valid YouTube video link (youtube.com or youtu.be).",
    },
    "youtube_live": {
        "tr": "Canlı yayınlar ve yaklaşan yayınlar eklenemiyor; yayın bitince tekrar deneyin.",
        "en": "Live streams and upcoming streams cannot be added; try again after the stream ends.",
    },
    "youtube_unavailable": {
        "tr": "Bu video bulunamadı, silinmiş ya da özel olabilir.",
        "en": "This video was not found; it may be deleted or private.",
    },
    "youtube_not_public": {
        "tr": "Bu video herkese açık değil (üyelere özel ya da giriş gerektiriyor).",
        "en": "This video is not public (members-only or requires sign-in).",
    },
    "youtube_age_restricted": {
        "tr": "Yaş kısıtlamalı videolar eklenemiyor.",
        "en": "Age-restricted videos cannot be added.",
    },
    "youtube_too_long": {
        "tr": "Video en fazla {limit} dakika olabilir (bu video: {minutes} dk).",
        "en": "A video can be at most {limit} minutes long (this video: {minutes} min).",
    },
    "youtube_too_long_no_captions": {
        "tr": "Bu videonun altyazısı yok; altyazısız videolar en fazla {limit} dakika olabilir (bu video: {minutes} dk).",
        "en": "This video has no captions; videos without captions can be at most {limit} minutes long (this video: {minutes} min).",
    },
    "youtube_no_speech": {
        "tr": "Videoda konuşma bulunamadı.",
        "en": "No speech was found in the video.",
    },
    "youtube_too_much_text": {
        "tr": "Videonun metni çok uzun (en fazla {limit} karakter).",
        "en": "The video's text is too long (at most {limit} characters).",
    },
    "youtube_text_unavailable": {
        "tr": "Bu videonun metni alınamadı, lütfen daha sonra tekrar deneyin.",
        "en": "The text of this video could not be retrieved, please try again later.",
    },
    "youtube_blocked": {
        "tr": "YouTube şu an sunucumuzdan gelen istekleri kabul etmiyor. Birkaç dakika sonra tekrar deneyin ya da videonun yerine PDF veya web sayfası ekleyin.",
        "en": "YouTube is not accepting requests from our server right now. Try again in a few minutes, or add a PDF or web page instead of the video.",
    },
    # Web sayfası
    "web_url_invalid": {
        "tr": "Geçerli bir web adresi girin (http:// ya da https:// ile başlayan).",
        "en": "Enter a valid web address (starting with http:// or https://).",
    },
    "web_url_youtube": {
        "tr": "Bu bir YouTube adresi; web sayfası olarak değil, YouTube videosu olarak eklenir.",
        "en": "This is a YouTube address; it is added as a YouTube video, not as a web page.",
    },
    "web_url_blocked": {
        "tr": "Bu adrese erişilemez (yerel ve özel ağ adresleri desteklenmiyor).",
        "en": "This address cannot be accessed (local and private network addresses are not supported).",
    },
    "web_unreachable": {
        "tr": "Sayfa açılamadı; adres yanlış olabilir ya da site zamanında yanıt vermedi.",
        "en": "The page could not be opened; the address may be wrong or the site did not respond in time.",
    },
    "web_http_error": {
        "tr": "Site {status} hatası döndürdü, sayfa alınamadı.",
        "en": "The site returned error {status}; the page could not be retrieved.",
    },
    "web_blocked_by_site": {
        "tr": "Site otomatik erişimi engelledi; bu sayfa eklenemiyor.",
        "en": "The site blocks automated access; this page cannot be added.",
    },
    "web_not_html": {
        "tr": "Adres bir web sayfası değil; yalnızca HTML sayfaları eklenebilir.",
        "en": "The address is not a web page; only HTML pages can be added.",
    },
    "web_is_pdf": {
        "tr": "Bu adres bir PDF dosyası; dosyayı indirip PDF olarak yükleyin.",
        "en": "This address is a PDF file; download it and upload it as a PDF.",
    },
    "web_too_large": {
        "tr": "Sayfa çok büyük (en fazla {limit} MB).",
        "en": "The page is too large (at most {limit} MB).",
    },
    "web_too_many_redirects": {
        "tr": "Sayfa çok fazla yönlendirme yapıyor.",
        "en": "The page redirects too many times.",
    },
    "web_no_text": {
        "tr": "Sayfadan okunabilir metin çıkarılamadı; sayfa JavaScript ile oluşturuluyor olabilir.",
        "en": "No readable text could be extracted from the page; it may be built with JavaScript.",
    },
    "web_too_much_text": {
        "tr": "Sayfadaki metin çok uzun (en fazla {limit} karakter).",
        "en": "The page contains too much text (at most {limit} characters).",
    },
    "web_too_complex": {
        "tr": "Sayfa çok karmaşık (çok fazla HTML öğesi içeriyor); metni çıkarılamadı.",
        "en": "The page is too complex (it contains too many HTML elements); its text could not be extracted.",
    },
    # Hukuk analizi
    "legal_source_unsupported": {
        "tr": "Hukuk analizi yalnızca PDF ve web sayfası için yapılabilir.",
        "en": "Legal analysis is available only for PDFs and web pages.",
    },
    "legal_analysis_running": {
        "tr": "Bir analiziniz hâlâ hazırlanıyor; yenisini o bittikten sonra başlatabilirsiniz.",
        "en": "One of your analyses is still being prepared; you can start a new one when it finishes.",
    },
    "legal_queue_full": {
        "tr": "Şu an çok sayıda analiz sırada bekliyor, lütfen biraz sonra tekrar deneyin.",
        "en": "Too many analyses are waiting right now, please try again a little later.",
    },
    "legal_analysis_not_found": {
        "tr": "Bu sohbetin analizi bulunamadı.",
        "en": "No analysis was found for this chat.",
    },
    "legal_analysis_unavailable": {
        "tr": "Yapay zeka servisi şu an analizi yapamadı. Yeni bir hukuk sohbetiyle tekrar deneyebilirsiniz.",
        "en": "The AI service could not run the analysis right now. You can try again with a new legal chat.",
    },
    "legal_analysis_failed": {
        "tr": "Analiz sırasında beklenmeyen bir hata oluştu. Yeni bir hukuk sohbetiyle tekrar deneyebilirsiniz.",
        "en": "An unexpected error occurred during the analysis. You can try again with a new legal chat.",
    },
    "legal_analysis_interrupted": {
        "tr": "Sunucu yeniden başladığı için analiz tamamlanamadı. Yeni bir hukuk sohbetiyle tekrar deneyebilirsiniz.",
        "en": "The analysis could not finish because the server restarted. You can try again with a new legal chat.",
    },
    # Arka plan yüklemesi (belgenin hata mesajı)
    "embedding_quota_daily": {
        "tr": "Günlük belge işleme hakkı doldu, lütfen yarın tekrar deneyin.",
        "en": "The daily document processing quota is used up, please try again tomorrow.",
    },
    "processing_upstream_failed": {
        "tr": "Belge işleme servisi yanıt vermedi, lütfen tekrar deneyin.",
        "en": "The document processing service did not respond, please try again.",
    },
    "processing_unexpected": {
        "tr": "Belge işlenirken beklenmeyen bir hata oluştu, lütfen tekrar deneyin.",
        "en": "An unexpected error occurred while processing the document, please try again.",
    },
    "processing_interrupted": {
        "tr": "Sunucu yeniden başladığı için belge işlenemedi, lütfen tekrar yükleyin.",
        "en": "The document could not be processed because the server restarted, please upload it again.",
    },
}


def get_message(key: str, language: str = DEFAULT_LANGUAGE, **params: object) -> str:
    """Anahtarın verilen dildeki metnini, yer tutucuları params ile doldurulmuş olarak döndürür."""
    return MESSAGES[key][language].format(**params)


def normalize_language(value: str | None) -> str:
    """İstemcinin bildirdiği dili desteklenen bir dile indirir; boş ya da bilinmeyen değerde varsayılan."""
    return value if value in LANGUAGES else DEFAULT_LANGUAGE


def encode_message(key: str, **params: object) -> str:
    """
    Sonradan okunacak bir metni (belgenin hata mesajı) dilden bağımsız saklama biçimine çevirir:
    anahtar ve parametreler. decode_message okurken istenen dile çevirir.
    """
    return json.dumps({"key": key, "params": params})


def decode_message(stored: str, language: str) -> str:
    """encode_message ile saklanan metni verilen dilde döndürür."""
    data: dict = json.loads(stored)
    return get_message(data["key"], language, **data["params"])
