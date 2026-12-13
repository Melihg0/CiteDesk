import os
from dotenv import load_dotenv
load_dotenv()
class Settings:
    PROJECT_NAME = "CiteDesk API"
    VERSION = "1.0.0"

    # Ortam: yalnızca "development" yazılırsa geliştirme sayılır; boş ya da başka her değer canlıdır
    IS_DEVELOPMENT: bool = os.getenv("APP_ENV", "").strip().lower() == "development"
    API_DOCS_ENABLED: bool = IS_DEVELOPMENT          # /docs, /redoc, /openapi.json
    SESSION_COOKIE_SECURE: bool = not IS_DEVELOPMENT  # canlıda cookie yalnızca HTTPS ile gider
    CLEANUP_ENABLED: bool = not IS_DEVELOPMENT        # süresi dolan oturumların verisini silme

    # Her cevaba eklenen güvenlik başlıkları. CSP: arayüz satır içi betik/stil kullanmaz; PDF.js 'wasm-unsafe-eval' ve blob:
    # işçisi ister; Lucide unpkg'den (SRI'lı), yazı tipleri Google Fonts'tan, video YouTube'dan. Swagger sayfaları CSP almaz
    SECURITY_HEADERS: dict[str, str] = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "X-Frame-Options": "SAMEORIGIN",
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' https://unpkg.com; "
            "style-src 'self' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; "
            "img-src 'self' data: blob:; connect-src 'self' blob: data:; worker-src 'self' blob:; media-src 'self' blob:; "
            "frame-src 'self' https://www.youtube.com; object-src 'none'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'self'"
        ),
    }
    CSP_EXEMPT_PATH_PREFIXES: tuple[str, ...] = ("/docs", "/redoc")

    # Arayüzün yazdığı dil cookie'si ("tr" / "en"); yoksa Türkçe. Cevabın dilini etkilemez
    UI_LANGUAGE_COOKIE_NAME: str = "ui_lang"

    # Anonim oturum
    SESSION_COOKIE_NAME: str = "session_id"
    SESSION_TTL_SECONDS: int = 24 * 60 * 60        # son etkinlikten bu kadar sonra oturum ve verisi silinir
    SESSION_TOUCH_INTERVAL_SECONDS: int = 5 * 60   # son etkinlik veritabanına en sık bu aralıkla yazılır
    CLEANUP_INTERVAL_SECONDS: int = 30 * 60        # süresi dolan oturumların temizlenme aralığı
    DEV_TEST_SESSION_ID: str = "citedesk-dev-test-session"  # yalnızca geliştirmede geçerli, süresi dolmaz

    # Tanıtım belgesi (kullanım kılavuzu): her dilde bir PDF, bütün oturumlara salt okunur görünür. Sahibi aşağıdaki sistem
    # oturumudur: cookie'den gelen kimlik bu değeri alamaz (':' rastgele kimlikte olmaz ve ayrıca reddedilir), temizlik atlar.
    # Açılışta ayrı iş parçacığında hazırlanır; dosya değişince belge kimliği de değişir ve yeniden hazırlanır
    INTRO_DOCS_ENABLED: bool = True
    INTRO_SESSION_ID: str = "system:intro"
    INTRO_DOCS_DIR: str = os.path.join("assets", "intro")
    INTRO_DOCS: dict[str, dict[str, str]] = {
        "tr": {"file": "citedesk-guide-tr.pdf", "title": "CiteDesk Kullanım Kılavuzu"},
        "en": {"file": "citedesk-guide-en.pdf", "title": "CiteDesk User Guide"},
    }

    # Kullanım sınırları: oturum ve IP için ayrı ayrı aynı sayılar, kayan pencere, bellek içi
    LIMITS_ENABLED: bool = True
    LIMIT_WINDOW_SECONDS: int = 24 * 60 * 60
    LIMIT_UPLOADS: int = 15
    LIMIT_PARTS: int = 400  # 24 saatte işlenen toplam belge parçası (PDF sayfası, YouTube süre dilimi, web chunk'ı); ekranda görünmez
    LIMIT_QUESTIONS: int = 30
    LIMIT_ANALYSES: int = 5  # oturum ve IP başına 24 saatte hukuk analizi (soru hakkından ayrı)
    LIMIT_ANALYSES_GLOBAL: int = 75  # bütün ziyaretçiler için 24 saatte hukuk analizi (en pahalı çağrı)
    LIMIT_REJECTED_UPLOADS: int = 20  # dosyası/adresi reddedilen yükleme; dolunca yükleme 429 (hak geri verilse de sayılır)
    LIMIT_IPV6_PREFIX: int = 64  # aynı ön ekteki IPv6 adresleri tek istemci sayılır
    LIMIT_SWEEP_INTERVAL_SECONDS: int = 10 * 60  # süresi geçen sayaç kayıtlarının bütün anahtarlarda atılma aralığı

    GROQ_API_KEY = os.getenv("GROQ_API_KEY")
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
    QDRANT_URL = os.getenv("QDRANT_URL")
    QDRANT_API_KEY = os.getenv("QDRANT_API_KEY")
    CF_ACCOUNT_ID = os.getenv("CF_ACCOUNT_ID")
    CF_API_TOKEN = os.getenv("CF_API_TOKEN")
    # Embedding modelleri: model adı -> sağlayıcı, Qdrant koleksiyonu, vektör boyutu
    EMBEDDING_MODELS: dict[str, dict] = {
        "gemini-embedding-2": {
            "provider": "gemini",
            "collection": "prod_citedesk_gemini_2",
            "dimension": 1536,
            "task_format": "prefix",     # görev bilgisi metnin başına yazılır
            "tokens_per_minute": 22500,  # Gemini 30.000 TPM; birimi estimate_embedding_tokens (tahmin payı dahil)
            "texts_per_minute": 90,      # Gemini 100 metin/dk sınırının güvenlik payıyla hali
            "texts_per_day": 1000,       # Gemini günlük metin hakkı (sayaç SQLite'ta tutulur)
        },
        "gemini-embedding-001": {
            "provider": "gemini",
            "collection": "prod_citedesk_gemini_001",
            "dimension": 1536,
            "task_format": "task_type",  # görev bilgisi EmbedContentConfig.task_type ile gider
            "tokens_per_minute": 22500,
            "texts_per_minute": 90,
            "texts_per_day": 1000,
        },
        "@cf/qwen/qwen3-embedding-0.6b": {
            "provider": "cloudflare",
            "collection": "prod_citedesk_qwen3_06b",
            "dimension": 1024,
            "task_format": "instruction",  # sorguya görev cümlesi eklenir, belgeye hiçbir şey eklenmez
        },
    }
    # Cloudflare Workers AI istek ayarları (Cloudflare günlük sayaç ve dakikalık sınırlayıcı kullanmaz)
    CLOUDFLARE_MAX_TEXTS_PER_REQUEST: int = 100  # İstek başına en fazla metin (150 kısa metin denendi, geçti)
    CLOUDFLARE_MAX_CHARS_PER_REQUEST: int = 75000  # İstek başına toplam karakter: 108.000 geçti, 120.000 "input too big" (%70 payla)
    CLOUDFLARE_TIMEOUT_SECONDS: int = 60         # Belge paketi isteğinin en fazla bekleme süresi
    CLOUDFLARE_QUERY_TIMEOUT_SECONDS: int = 10   # Kullanıcının beklediği sorgu isteğinin en fazla bekleme süresi
    CLOUDFLARE_RETRY_ATTEMPTS: int = 2           # Kapasite dolu (3040) hatasında yeniden deneme sayısı
    CLOUDFLARE_RETRY_WAIT_SECONDS: int = 5       # Yeniden denemeler arası bekleme
    CLOUDFLARE_DAILY_LIMIT_CODE: int = 3036      # Günlük ücretsiz hak bitti
    CLOUDFLARE_CAPACITY_CODE: int = 3040         # Cloudflare ortak kapasitesi o an dolu
    # Gemini günlük kotası bu saat diliminin gece yarısında sıfırlanır (Google dokümanı + Google çalışanı, 2024)
    GEMINI_QUOTA_TIMEZONE: str = "America/Los_Angeles"
    # Belge yüklenirken modellerin deneneceği sıra (Cloudflare son katman)
    EMBEDDING_MODEL_ORDER: list[str] = [
        "gemini-embedding-2",
        "gemini-embedding-001",
        "@cf/qwen/qwen3-embedding-0.6b",
    ]

    MODEL_WHISPER: str = "whisper-large-v3"          # YouTube Ses Transkripsiyonu

    # LLM modelleri: model adı -> sağlayıcı. Günlük ve dakikalık sınırı yazılan modellerde istekler yerelde
    # sayılır ve sınırdaki modele istek gönderilmez (değerler AI Studio'dan)
    LLM_MODELS: dict[str, dict] = {
        "gemini-3.5-flash-lite": {
            "provider": "gemini",
            "requests_per_minute": 15,
            "tokens_per_minute": 250_000,
            "requests_per_day": 500,
        },
        "gemini-3.1-flash-lite": {
            "provider": "gemini",
            "requests_per_minute": 15,
            "tokens_per_minute": 250_000,
            "requests_per_day": 500,
        },
        "openai/gpt-oss-120b": {"provider": "groq"},
        "openai/gpt-oss-20b": {"provider": "groq"},
    }
    # Model zincirleri: sırayla denenen (model, düşünme düzeyi) çiftleri. Kullanıcının soru hakkından düşen iş
    # "answer" zincirine, gerisi "helper" zincirine gider
    LLM_CHAINS: dict[str, list[tuple[str, str]]] = {
        "answer": [
            ("gemini-3.5-flash-lite", "medium"),
            ("openai/gpt-oss-120b", "low"),
            ("gemini-3.1-flash-lite", "low"),
        ],
        "helper": [
            ("openai/gpt-oss-20b", "low"),
            ("gemini-3.1-flash-lite", "minimal"),
        ],
        # Hukuk analizi (arka plan): 3.5-flash-lite en yüksek düşünmeyle 3 denemeye kadar (aralarında kısa bekleme,
        # yalnızca LLM_SAME_MODEL_RETRY_WINDOW_SECONDS içinde), sonra Groq'ta belgenin bir kısmıyla. 3.1-flash-lite deneme betiğinde
        # 6 denemenin 6'sında 503 verdi, zincire alınmadı
        "legal": [
            ("gemini-3.5-flash-lite", "high"),
            ("gemini-3.5-flash-lite", "high"),
            ("gemini-3.5-flash-lite", "high"),
            ("openai/gpt-oss-120b", "low"),
        ],
    }
    LLM_TIMEOUT_SECONDS: int = 20              # Kullanıcının beklediği işte tek model denemesi
    LLM_BACKGROUND_TIMEOUT_SECONDS: int = 10   # Arka plan işinde tek deneme (Gemini 10 sn'den kısasını kabul etmiyor)
    LLM_COOLDOWN_SECONDS: int = 60             # Hata veren model (ya da bağlanılamayan sağlayıcı) bu kadar atlanır
    # Zincirde aynı model birden çok kez yazılıysa (hukuk analizi): yoğunluk ya da bozuk cevap hatasından sonra bu kadar
    # beklenip yeniden denenir, ama yalnızca modelin bu çağrıdaki ilk denemesinden beri pencere dolmadıysa. Gemini'nin
    # yoğunluk hatası 1–3 sn'de gelir; takılan deneme pencereyi doldurur ve beklemeden sonraki modele geçilir.
    # Uzun soğumadaki (günlük hak, art arda yoğunluk) model yeniden denenmez
    LLM_SAME_MODEL_RETRY_WAIT_SECONDS: int = 5
    LLM_SAME_MODEL_RETRY_WINDOW_SECONDS: int = 40
    LLM_LONG_COOLDOWN_SECONDS: int = 60 * 60   # Günlük hakkı bitmiş sayılan model bu kadar atlanır
    # Model arada hiç cevap vermeden art arda bu kadar yoğunluk hatası verirse LLM_OVERLOAD_COOLDOWN_SECONDS atlanır
    LLM_OVERLOAD_STREAK_LIMIT: int = 3
    LLM_OVERLOAD_COOLDOWN_SECONDS: int = 30 * 60
    LLM_TOKEN_ESTIMATE_MARGIN: float = 1.1     # tiktoken (o200k) sayımına eklenen pay
    # Gemini'de düşünme tokenları cevap sınırının içinden düşer; görevin cevap sınırına bu pay eklenir
    # (gemini-3.5-flash-lite "medium" ile en çok ~4.700 harcadı; 20 sn'lik denemede ~6.500'den fazlası zaten
    # zaman aşımına uğrar). Groq'a giden istekler ve bütçeleri değişmez
    LLM_GEMINI_THINKING_ALLOWANCE_TOKENS: int = 8000
    # YouTube kaynağı (services/sources/youtube*.py): yt-dlp ayrı süreçte çalışır ve süre aşımında sonlandırılır
    YOUTUBE_ALLOWED_HOSTS: tuple[str, ...] = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be")
    YOUTUBE_MAX_CAPTION_SECONDS: int = 180 * 60   # altyazısı olan videoda en uzun süre (~65 chunk)
    YOUTUBE_MAX_WHISPER_SECONDS: int = 30 * 60    # sesi Whisper'a gidecek videoda en uzun süre
    YOUTUBE_SECONDS_PER_PART: int = 168           # belge parçası sınırında bir parça = ~2,8 dk video
    YOUTUBE_MIN_TEXT_CHARS: int = 40              # temizlenince bundan az metin kalan video reddedilir
    YOUTUBE_MAX_TEXT_CHARS: int = 1_000_000       # altyazı/transkript metni üst sınırı (PDF'tekiyle aynı)
    YOUTUBE_INFO_TIMEOUT_SECONDS: int = 45        # yt-dlp video bilgisi (JS çalıştırıcısı kapalı)
    YOUTUBE_AUDIO_INFO_TIMEOUT_SECONDS: int = 90  # ses yolunun video bilgisi (deno çözücü betiği ilk seferde indirilir)
    YOUTUBE_CAPTION_TIMEOUT_SECONDS: int = 60     # yt-dlp altyazı indirme
    YOUTUBE_DOWNLOAD_TIMEOUT_SECONDS: int = 240   # yt-dlp ses indirme (süreç ağacıyla birlikte sonlandırılır)
    YOUTUBE_SOCKET_TIMEOUT_SECONDS: int = 15      # yt-dlp tek ağ isteği
    # Engel aşmak için kullanılmayan bir Google hesabının çerez dosyası (Netscape biçimi, proje dışında, git'e girmez).
    # Dosya yoksa çerezsiz çalışılır (yerelde normal)
    YOUTUBE_COOKIES_FILE: str = os.path.join(os.path.expanduser("~"), "youtube_cookies.txt")
    # Yalnızca ses yolunda: yt-dlp'nin n-challenge çözücü betiğini GitHub'dan indirmesine izin verilen bileşen
    YOUTUBE_REMOTE_COMPONENTS: str = "ejs:github"
    YOUTUBE_BLOCK_COOLDOWN_SECONDS: int = 30 * 60  # IP engeli görülünce YouTube'a hiç istek atılmayan süre
    YOUTUBE_AUDIO_MAX_KBPS: int = 70              # ses biçimi seçiminde üst bit hızı (30 dk ≈ 15 MB)
    YOUTUBE_AUDIO_MAX_BYTES: int = 24 * 1024 * 1024  # Groq ücretsiz dosya sınırı 25 MB
    YOUTUBE_AUDIO_EXTENSIONS: tuple[str, ...] = ("m4a", "webm")  # HLS "mp4" ses Whisper'a kabul edilmiyor
    YOUTUBE_AUDIO_DIR: str = "tmp_audio"          # geçici ses dosyaları (uploads/ dışında; açılışta boşaltılır)
    # Satır satır chunk'lamada (YouTube, web) chunk sonundaki satırlar sonraki chunk'ın başında tekrarlanır
    LINE_CHUNK_OVERLAP_CHARS: int = 150
    WHISPER_TIMEOUT_SECONDS: int = 120            # tek Whisper isteği (30 dk'lık ses için ölçülerek belirlendi)
    # Whisper çıktısında uydurma ayıklama. Segment: kelime içermeyenler (yalnız simge), konuşma yok olasılığı yüksek
    # VE güveni düşük olanlar (ikisi birlikte), sıkıştırma oranı yüksek olanlar (tekrar döngüsü) atılır.
    # Video: süresinin bu oranı kadarı "şüpheli" (konuşma yok olasılığı yüksek ve güven < DOUBTFUL) ise video
    # sessiz/müzik sayılır. Ölçüm: sessizlikte " you" (olasılık 0,70, güven -0,71); müzikte 8/9 segment uydurma
    # (0,70–0,75, güven -0,43…-1,29); gerçek konuşmada olasılık 0,90'a, güven -0,29'a kadar çıktı
    WHISPER_MAX_NO_SPEECH_PROB: float = 0.6
    WHISPER_MIN_AVG_LOGPROB: float = -1.0
    WHISPER_DOUBTFUL_AVG_LOGPROB: float = -0.4
    WHISPER_NO_SPEECH_VIDEO_RATIO: float = 0.8
    WHISPER_MAX_COMPRESSION_RATIO: float = 2.4
    # Web kaynağı (services/sources/web*.py): sayfa güvenli getiriciyle açılır, iç ağ adreslerine bağlanılmaz
    WEB_ALLOWED_PORTS: tuple[int, ...] = (80, 443)
    WEB_FETCH_TIMEOUT_SECONDS: int = 15           # bir sayfanın yönlendirmeler ve tekrar dahil toplam getirme süresi
    WEB_READ_TIMEOUT_SECONDS: int = 8             # sunucudan tek okumada beklenen en uzun süre
    WEB_DEADLINE_MARGIN_SECONDS: float = 0.05     # toplam süreden bu kadar az kaldıysa yeni ağ işlemi başlatılmaz
    WEB_MAX_BYTES: int = 5 * 1024 * 1024          # açılan HTML'in en büyük boyutu (açılmış hali sayılır)
    WEB_DECODE_BLOCK_BYTES: int = 64 * 1024       # gzip/deflate gövdede tek adımda açılan en fazla bayt (sıkıştırma bombası)
    WEB_MAX_REDIRECTS: int = 5
    WEB_RETRY_STATUSES: tuple[int, ...] = (429, 500, 502, 503, 504)  # bir kez yeniden denenen durum kodları
    WEB_RETRY_WAIT_SECONDS: int = 2
    WEB_MAX_URL_CHARS: int = 2000
    WEB_MAX_TEXT_CHARS: int = 300_000             # çıkarılan metin üst sınırı (~110 chunk, 100 sayfalık PDF'e denk)
    WEB_MIN_TEXT_CHARS: int = 200                 # bundan az metin çıkarsa sayfa JavaScript ile oluşuyor sayılır
    # HTML'deki en fazla '<' (öğe). Metin çıkarma süresi buna doğrusal (~60 µs/öğe, en kötü ~3,7 sn); ölçülen gerçek
    # sayfalar ≤ 40.000 (Wikipedia "Turkey" 38.001, Python belgesi 39.614, TBK 11.520). Yükleme reddedilir, aramada sayfa kesilir
    WEB_MAX_HTML_TAGS: int = 60_000
    # Kimlikte "Bot" geçmez: mevzuat.gov.tr "Bot" geçen isteğe cevap vermiyor; ad ve adres görünür kalır
    WEB_USER_AGENT: str = "Mozilla/5.0 (compatible; CiteDesk/1.0; +https://citedesk.dev)"
    # is_global'in yanlışlıkla genel saydığı ama sunucudan erişilebilen aralıklar: Azure sanal ağ servisi, NAT64
    WEB_BLOCKED_NETWORKS: tuple[str, ...] = ("168.63.129.16/32", "64:ff9b::/96", "64:ff9b:1::/48")
    # IPv6'da yalnızca küresel tek-yayın aralığı; IPv4 uyumlu (::a.b.c.d), SIIT (::ffff:0:a.b.c.d), site-local (fec0::/10) dışarıda
    WEB_IPV6_GLOBAL_UNICAST: str = "2000::/3"
    WEB_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (".localhost", ".local", ".internal", ".localdomain", ".home.arpa")
    # Web araması (services/web_search/): ddgs birincil, TAVILY_API_KEY varsa Tavily yedek. Sayfalar Faz 8'in güvenli
    # getiricisiyle açılır; modele sayfa başına soruyla en çok örtüşen bir parça gider, alıntılar tam sayfa metninde doğrulanır
    TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
    WEB_SEARCH_MAX_RESULTS: int = 5                 # sağlayıcıdan istenen sonuç; temizlenen sonuçların hepsi açılır, okunabilen ilk WEB_PAGES_TO_USE sayfa kullanılır
    WEB_SEARCH_TIMEOUT_SECONDS: int = 8             # tek sağlayıcının arama süresi
    WEB_SEARCH_BACKEND: str = "yahoo"               # ddgs motoru: brave göreli yönlendirme adresi, duckduckgo/mojeek sonuçsuz dönüyor, çoklu listede biri hata verirse hepsi düşüyor
    WEB_SEARCH_DDGS_ATTEMPTS: int = 2               # ddgs aralıklı hata verir (ölçüm: 8 denemenin 3'ü); hata olursa kaç kez denensin
    WEB_SEARCH_REGION: str = "wt-wt"                # ddgs: bölgesiz
    WEB_PAGES_TO_USE: int = 3                       # modele giden sayfa sayısı (arama sırasına göre okunabilen ilk sayfalar)
    WEB_PAGE_FETCH_TIMEOUT_SECONDS: int = 8         # bir sayfanın getirme süresi (sayfalar paralel açılır)
    WEB_PAGES_WAIT_SECONDS: int = 10                # sayfaların açılmasını beklemenin üst sınırı; takılan sayfa bırakılır
    WEB_EXCERPT_CHARS: dict[str, int] = {"gemini": 3500, "groq": 1200}   # sayfa başına modele giden parça (sağlayıcıya göre)
    WEB_EXCERPT_ENOUGH_CHARS: int = 600             # parça seçiminde puanı eşit pencerelerden daha uzunu tercih edilir; bu uzunluktan sonrası eşit sayılır
    WEB_EXCERPT_MIN_WORD_CHARS: int = 4             # soru kelimelerinde en kısa kelime (örtüşme puanı için)
    WEB_QUOTE_MAX_COUNT: int = 2                    # kullanıcıya gösterilen en fazla doğrulanmış web alıntısı
    WEB_DOC_CHUNKS: dict[str, int] = {"gemini": 4, "groq": 3}   # web araması varken cevaba giren belge chunk'ı (sağlayıcıya göre)
    # Web araması varken de belgelerin metninin tamamı (RAG_CHAT_FULL_TEXT_MAX_TOKENS'a sığıyorsa) gitsin mi; kapalıysa WEB_DOC_CHUNKS
    WEB_DOC_FULL_TEXT: dict[str, bool] = {"gemini": False, "groq": False}
    # Database and file paths
    SQLITE_DB_PATH: str = os.path.join("db", "citedesk.db")
    UPLOAD_DIR: str = "uploads"
    STATIC_DIR: str = "static"  # Arayüz dosyaları (index.html, style.css, app.js); main.py /static'e bağlar
    MAX_PDF_PAGES: int = 100  # PDF başına en fazla sayfa; embedding'den önce kontrol edilir
    MAX_DOCUMENT_CHUNKS: int = 300  # her kaynak türünde belge başına en fazla chunk; aşan belge reddedilir
    MAX_UPLOAD_BYTES: int = 20 * 1024 * 1024  # Yüklenen dosya üst sınırı (20 MB); aşan dosya 413 alır
    # İstek gövdesi okunurken sayılır; aşınca okuma durur (sunucu belleği ~1 GB, Cloudflare 100 MB'a izin verir)
    UPLOAD_BODY_OVERHEAD_BYTES: int = 64 * 1024  # Yükleme isteğinde dosyaya ek form başlıkları payı
    MAX_REQUEST_BODY_BYTES: int = 64 * 1024      # Yükleme dışındaki isteklerin gövde sınırı
    # PDF'ten çıkan toplam metin sınırı: 100 sayfalık yoğun bir belgenin yaklaşık iki katı. Sayfa sınırına uyan
    # ama aşırı metinli bir dosya bellek ve paylaşılan embedding kotasını tüketmesin
    MAX_PDF_TEXT_CHARS: int = 1_000_000
    UPLOAD_COPY_BLOCK_BYTES: int = 1024 * 1024  # Dosya diske bu boyuttaki bloklarla kopyalanır
    PDF_SIGNATURE_WINDOW_BYTES: int = 1024  # "%PDF-" imzası dosyanın bu kadarlık başında aranır
    PDF_CHECK_TIMEOUT_SECONDS: int = 20  # PDF kontrolü (ayrı süreç) en fazla bu kadar sürer; aşan dosya reddedilir, hak geri verilmez
    PDF_CHECK_MAX_PARALLEL: int = 1      # aynı anda çalışan PDF kontrol süreci (sunucu 1 vCPU, ~1 GB RAM)
    PDF_CHECK_WAIT_SECONDS: int = 30     # boş kontrol yeri için en fazla bekleme; açılmazsa 429
    # Yatay sayfa (slayt) metni sütun sırasıyla okunur: sol kenarları bu kadar yakın bloklar aynı sütun sayılır (pt)
    PDF_COLUMN_GAP_POINTS: float = 40.0
    # Art arda en az bu kadar tek karakterli satır dikey yazı sayılır ve tek satıra birleştirilir
    PDF_VERTICAL_TEXT_MIN_LINES: int = 3
    # Taranmış sayfaların okunması (services/sources/ocr.py): PyMuPDF'in içindeki Tesseract. Dil dosyaları
    # (tessdata_fast) depoya girmez; dosya yoksa OCR kapalıdır ve metinsiz PDF yüklemede reddedilir
    OCR_TESSDATA_DIR: str = os.getenv("OCR_TESSDATA_DIR", "tessdata")  # göreli yol proje köküne göre
    OCR_LANGUAGE: str = "tur"
    OCR_FALLBACK_LANGUAGE: str = "eng"
    OCR_TURKISH_LETTERS: str = "ğışĞİŞ"
    OCR_MIN_TURKISH_RATIO: float = 0.02     # ölçüm: Türkçe sayfada %6–9, İngilizce sayfada %0–0,4
    OCR_LANGUAGE_MIN_LETTERS: int = 200     # dil kararı en az bu kadar harfli sayfada verilir
    OCR_DPI: int = 200                      # 300'de doğruluk artmadı, bellek ~1,5 kat
    OCR_MAX_PAGE_PIXELS: int = 8_000_000    # A4 200 dpi ~3,9 milyon; daha büyük sayfa düşük çözünürlükle okunur
    # Sayfadaki tek görüntü bundan büyükse belge reddedilir: 33 MP renkli sayfada süreç 273 MB. 600 dpi A4 (~35 MP) geçer
    OCR_MAX_IMAGE_PIXELS: int = 45_000_000
    # Sayfa taranmış sayılır: kenar payları dışında bundan az metin VE görüntüler sayfanın en az bu oranını kaplıyor
    OCR_MIN_BODY_CHARS: int = 30
    OCR_MARGIN_RATIO: float = 0.12
    OCR_MIN_IMAGE_COVERAGE: float = 0.5
    OCR_MIN_WORDS: int = 3                  # daha az okunabilir kelime çıkan sayfa (fotoğraf, leke) metinsiz sayılır
    # Süre: ölçüm yerelde 0,6–1,2 sn/sayfa; sunucu işlemcisi yavaş ve kısıtlanabilir
    OCR_BASE_TIMEOUT_SECONDS: int = 60
    OCR_SECONDS_PER_PAGE: int = 15          # toplam süre sınırı = taban + bu × sayfa sayısı
    OCR_PAGE_TIMEOUT_SECONDS: int = 60      # tek sayfa (yalnızca Linux)
    OCR_PROCESS_NICENESS: int = 10
    OCR_MAX_PENDING_DOCUMENTS: int = 5      # OCR bekleyen/çalışan en fazla belge; dolunca taranmış PDF 429
    TITLE_MAX_CHARS: int = 200  # Belge başlığı (dosya adı) üst sınırı; modellere de bu başlık gider
    # Aynı anda tek yükleme işlenir, diğerleri sırada "processing" bekler: iki iş aynı günlük hakkı "yeter" göremez
    UPLOAD_MAX_PARALLEL_JOBS: int = 1
    UPLOAD_MAX_PENDING_PER_SESSION: int = 3  # bir oturumun aynı anda 'processing' belgesi; aşarsa yükleme 429
    UPLOAD_MAX_PENDING_DOCUMENTS: int = 15  # "processing" durumundaki (çalışan + sırada bekleyen) en fazla belge; dolunca yükleme 429
    # Belge durumları (SQLite documents.status)
    DOC_STATUS_PROCESSING: str = "processing"  # yükleme arka planda sürüyor
    DOC_STATUS_READY: str = "ready"            # embedding + Qdrant tamam, sohbete hazır
    DOC_STATUS_FAILED: str = "failed"          # işlem hata verdi (documents.error_message dolu)

# Parçalama (Chunking) ve Kota Koruma (Throttling) Ayarları
    CHUNK_SIZE: int = 2700          # Max characters per chunk for embedding
    CHUNK_OVERLAP: int = 150        # Overlap between chunks to maintain context
    # Embedding token tahmini: o200k sayımına rakam başına bu kadar eklenir (Gemini her rakamı ayrı token sayar).
    # Ölçüm (count_tokens): Gemini / tahmin belge metinlerinde ve tablolarda en çok ~1,1, denenen en kötüsü (Arapça)
    # 1,32; bu yüzden tokens_per_minute 30.000 / 1,33 = 22.500
    EMBED_EXTRA_TOKENS_PER_DIGIT: float = 2 / 3
    # Belge yüklemesi dakikalık bütçenin tamamını kullanmaz; bu pay sohbet sorgularına kalır
    EMBED_QUERY_RESERVE_TOKENS: int = 1300
    EMBED_QUERY_RESERVE_TEXTS: int = 10
    EMBED_QUERY_MAX_WAIT_SECONDS: int = 20  # Sorgu bütçe bulamazsa en fazla bu kadar bekler, sonra hata
    EMBED_QUERY_DAILY_RESERVE: int = 150    # Her Gemini modelinin günlük hakkından sohbet sorgularına ayrılan metin sayısı
    TOP_K_CHUNKS: int = 4          # Soru sorulduğunda Qdrant'tan çekilecek en alakalı parça sayısı
    QDRANT_UPSERT_BATCH_SIZE: int = 64  # Tek upsert isteğinde gönderilen en fazla nokta
    QDRANT_SCROLL_PAGE_SIZE: int = 128  # Belgenin bütün chunk'ları okunurken tek istekte gelen en fazla nokta

    # Sohbet isteğinin süre bütçesi (Cloudflare 100 saniyede cevap gelmezse 524 döndürür). Her dış çağrı,
    # kendi zaman aşımı kadar süre kalmadıysa başlatılmaz ve istek 429 alır
    CHAT_TIME_BUDGET_SECONDS: int = 80
    CHAT_OPTIONAL_STEP_CUTOFF_SECONDS: int = 50  # Bu süre geçtiyse yedek arama ve özet çevirisi atlanır

    # Dış servis zaman aşımları
    EMBED_QUERY_TIMEOUT_SECONDS: int = 10        # Sorgu embedding'i (Gemini 10 sn'den kısasını kabul etmiyor)
    EMBED_DOCUMENT_TIMEOUT_SECONDS: int = 60     # Belge embedding paketi (arka plan)
    QDRANT_TIMEOUT_SECONDS: int = 15             # Qdrant arama, yazma ve silme
    # Ücretsiz Qdrant kümesi 1 hafta kullanılmazsa askıya alınır; her koleksiyondan en geç bu aralıkla okunur
    QDRANT_KEEPALIVE_INTERVAL_SECONDS: int = 3 * 24 * 60 * 60

    # Log'a yazılan metinlerin üst sınırları (belge metni hiç yazılmaz)
    LOG_QUESTION_MAX_CHARS: int = 300            # Kullanıcı sorusu ve arama sorusu
    LOG_ERROR_MAX_CHARS: int = 300               # Dış servis hata ayrıntısı (cevap metni içerebilir)
    LOG_URL_MAX_CHARS: int = 200                 # Kullanıcının verdiği web adresi

    # İstek bütçeleri: Groq'a giden her istek dakikada 8.000 token sınırına sığacak boyutta kurulur (giriş + cevap
    # payı en fazla 7.000). Sağlayıcıya göre ayrı kurulan isteklerde ("gemini" / "groq") Gemini bütçesi daha büyük
    # olabilir. Sıcaklık yalnızca Groq modellerine gönderilir
    # Genel sohbet: belge chunk'ları önce sağlayıcının chunk sınırına indirilir, sonra giriş bütçesine sığdırılır.
    # Belge araması sağlayıcıların en büyük RAG_CHAT_MAX_CHUNKS'ı kadar getirir
    RAG_CHAT_TEMPERATURE: float = 0.3           # Alıntı doğruluğu için düşük
    # Gemini: belgenin tamamı (RAG_CHAT_FULL_TEXT_MAX_TOKENS) + dolu hafıza + özet + hukuk analizinin kısa hali kırpılmadan sığar
    RAG_CHAT_MAX_INPUT_TOKENS: dict[str, int] = {"gemini": 25000, "groq": 5200}
    RAG_CHAT_MAX_CHUNKS: dict[str, int] = {"gemini": 4, "groq": 4}
    RAG_CHAT_MEMORY_MESSAGE_MAX_CHARS: dict[str, int] = {"gemini": 900, "groq": 900}  # hafızadaki her mesaj
    # Arama sonucundaki her chunk'ın belgedeki önceki ve sonraki chunk'ı da gider (bölünmüş cümle, tablo, slayt)
    RAG_CHAT_NEIGHBOR_CHUNKS: dict[str, bool] = {"gemini": False, "groq": False}
    # Seçili belgelerin metninin tamamı bu sınırın (token) altındaysa arama sonucu yerine hepsi gider; 0: kapalı
    RAG_CHAT_FULL_TEXT_MAX_TOKENS: dict[str, int] = {"gemini": 20000, "groq": 0}
    RAG_CHAT_MAX_COMPLETION_TOKENS: int = 1800  # Cevap üst sınırı (düşünme dahil)

    # Hukuk analizi (services/legal/): Gemini'ye belgenin tamamı (bütçeyi aşmazsa), Groq yedeğine belgenin bir kısmı gider. Arka planda,
    # kendi tek işlik sırasında; her analiz bir soru hakkı harcar
    LEGAL_SOURCE_TYPES: tuple[str, ...] = ("pdf", "web")
    # Hukuk sohbetinde Türkçe sorunun web araması önce bu resmi sitelerde yapılır; okunabilir sonuç yoksa genel arama
    LEGAL_OFFICIAL_SITES: tuple[str, ...] = ("mevzuat.gov.tr", "resmigazete.gov.tr")
    LEGAL_MAX_PENDING_ANALYSES: int = 10           # sırada bekleyen + çalışan analiz; dolunca yeni analiz 429
    LEGAL_MAX_PENDING_PER_SESSION: int = 1         # bir oturumun aynı anda sıradaki analizi; aşarsa 429
    LEGAL_TEMPERATURE: float = 0.2                 # yalnızca Groq'a gönderilir
    # Deneme betiği (5 sözleşme + 1 web sayfası, gemini-3.5-flash-lite "high"): 12,6–22,6 sn, düşünme 3.765–8.162,
    # cevap en çok ~1.200 token. Deneme süresi en uzun ölçümün ~2 katı, düşünme payı en yüksek ölçümün ~1,5 katı
    LEGAL_TIMEOUT_SECONDS: int = 45
    LEGAL_GEMINI_MAX_COMPLETION_TOKENS: int = 4000
    LEGAL_GEMINI_THINKING_ALLOWANCE_TOKENS: int = 12000
    LEGAL_MAX_PARTIES: int = 3
    LEGAL_MAX_KEY_CLAUSES: int = 5
    LEGAL_MAX_RED_FLAGS: int = 4
    LEGAL_MAX_NEGOTIABLE_TERMS: int = 3
    LEGAL_RISK_MEDIUM_FROM: int = 40               # risk skoru renkleri: 0–39 yeşil, 40–69 turuncu, 70+ kırmızı
    LEGAL_RISK_HIGH_FROM: int = 70
    # Hukuk sohbetine giden analizin kısa hali (taraflar, bayraklar, kilit madde başlıkları); kırpılmaz, sabit kısım
    LEGAL_BRIEF_MAX_TOKENS: int = 300
    LEGAL_BRIEF_LINE_MAX_CHARS: int = 160
    # Groq yedeği: belge parçaları + prompt + şema + cevap 7.000'i aşmaz. Ölçüm: Groq girişi tahminimizden ~440 fazla
    # sayıyor (şema); 3.500 tokenlık parçayla giriş 4.812, cevaplar 1.495–1.808
    # Modele giden belge parçalarının sağlayıcıya göre üst sınırı; belge sığmazsa baş, son ve risk araması seçilir ve
    # analiz kısmi olur. Gemini: dakikada 250K giriş (gemini-3.5-flash-lite), 120K'dan fazlası o dakikadaki sohbetlerin
    # payını yer; deneme belgelerinin en uzunu 45,6K. Groq: 8K TPM'e sığmak için
    LEGAL_CHUNK_TOKENS: dict[str, int] = {"gemini": 120_000, "groq": 3400}
    LEGAL_GROQ_MAX_COMPLETION_TOKENS: int = 2100   # Groq'ta analiz cevabı (düşünme dahil)
    # Groq yedeğinde ilk/son chunk'tan sonra eklenen parçaları bulan arama; belgenin diline göre (summary_language)
    LEGAL_RISK_QUERIES: dict[str, str] = {
        "Turkish": "cezai şart, fesih, tazminat, sorumluluk, yükümlülük, yetkili mahkeme, süre, ödeme, gecikme",
        "English": "penalty, termination, indemnification, liability, obligations, governing law, jurisdiction, term, payment",
    }

    # "Daha basit anlat" (services/chat/simplify.py): önceki cevap ve kanıt chunk'ları
    SIMPLIFY_TEMPERATURE: float = 0.3
    SIMPLIFY_MAX_INPUT_TOKENS: int = 4000        # Aşılırsa kanıt chunk'ları sondan atılır
    SIMPLIFY_MAX_COMPLETION_TOKENS: int = 1800

    # Sohbet retrieval ayarları
    RRF_K: int = 60  # Reciprocal Rank Fusion sabiti: puan = 1 / (RRF_K + sıra)
    # Kelime araması (SQLite FTS5): rakamsız ve en az KEYWORD_PREFIX_MIN_WORD_CHARS harfli kelimeler ilk
    # KEYWORD_PREFIX_CHARS harfiyle önek olarak aranır (Türkçe ekler); sorguya en fazla KEYWORD_MAX_TERMS kelime girer
    KEYWORD_PREFIX_CHARS: int = 5
    KEYWORD_PREFIX_MIN_WORD_CHARS: int = 4
    KEYWORD_MAX_TERMS: int = 40
    # Çok belgeli aramada (aynı embedding modelindeki belgeler) en iyi skora bu kadar yakın her belgenin en iyi
    # chunk'ı önce alınır
    CHUNK_SHARE_SCORE_MARGIN: float = 0.10

    # Alıntı kontrolü (services/chat/quote_check.py)
    QUOTE_MAX_COUNT: int = 3           # Kullanıcıya gösterilen en fazla doğrulanmış alıntı
    QUOTE_FUZZY_RATIO: float = 0.85    # Bulanık eşleşmede en uzun ortak parça, alıntı uzunluğunun en az bu oranı olmalı
    QUOTE_MIN_CHARS: int = 10          # Birebir bulunan alıntı için en kısa uzunluk (daha kısası reddedilir)
    QUOTE_FUZZY_MIN_CHARS: int = 20    # Bulanık eşleşme yalnızca bu uzunluk ve üstündeki alıntılara uygulanır
    QUOTE_FUZZY_MAX_SPOTS: int = 50    # Bulanık eşleşmede alıntının ortası bir chunk'ta en çok bu kadar yerde denenir (tekrarlı metin)

    # Sohbet hafızası
    CHAT_MEMORY_KEEP_MESSAGES: int = 2         # Soru çözümlemenin gördüğü ve özetlemeden sonra ham kalan son mesajlar
    CHAT_MEMORY_MAX_MESSAGES: int = 6          # Sohbet modeline giden en fazla özetlenmemiş mesaj (özet henüz yoksa)
    CHAT_MEMORY_MESSAGE_MAX_CHARS: int = 900   # Hafızadaki her mesajın en fazla karakter sayısı
    CHAT_MEMORY_MIN_MESSAGES: int = 2          # İstek bütçesi aşılınca hafızada en az bu kadar son mesaj kalır
    CHAT_MEMORY_SHORT_MESSAGE_CHARS: int = 450  # Bütçe hâlâ aşılıyorsa mesajlar bu uzunluğa kısaltılır
    CHAT_MESSAGE_MAX_CHARS: int = 2000         # Kullanıcı mesajının en fazla karakter sayısı (~300 kelime)
    CHAT_MAX_DOCUMENTS: int = 5                # Bir sohbette birlikte seçilebilecek en fazla belge
    CHAT_LIST_LIMIT: int = 30                  # Geçmiş sohbetler listesinde gösterilen en fazla sohbet
    CHAT_HISTORY_MAX_MESSAGES: int = 200       # Eski sohbet açılınca döndürülen en fazla mesaj

    # Sohbet özeti (yardımcı zincir, services/chat/conversation_summary.py)
    CHAT_SUMMARY_TRIGGER_MESSAGES: int = 6     # Özetlenmemiş mesaj bu sayıya ulaşınca eskiler özete katılır
    CHAT_SUMMARY_TEMPERATURE: float = 0.2
    CHAT_SUMMARY_MAX_INPUT_TOKENS: int = 2000
    CHAT_SUMMARY_MAX_COMPLETION_TOKENS: int = 600  # Özet cevabı üst sınırı (reasoning dahil; özet ~220 token)
    CHAT_SUMMARY_MAX_CHARS: int = 2000         # Model uzun yazarsa kaydedilen özet burada kesilir

    # Soru çözümleme (küçük model, services/chat/question_rewrite.py)
    ROUTER_MAX_INPUT_TOKENS: int = 1400
    ROUTER_SUMMARY_EXTRA_TOKENS: int = 500     # Sohbet özeti varsa giriş bütçesine eklenir (özet ~220 token + kural)
    ROUTER_MAX_COMPLETION_TOKENS: int = 800    # Soru çözümleme cevabı üst sınırı (reasoning dahil)
    ROUTER_TEMPERATURE: float = 0.0            # Aynı mesaja hep aynı sonucu versin
    ROUTER_MESSAGE_MAX_CHARS: int = 600        # Küçük modele giden her önceki mesajın en fazla karakter sayısı
    ROUTER_SHORT_MESSAGE_MAX_CHARS: int = 300  # İstek bütçesi aşılınca önceki mesajlar bu uzunluğa kısaltılır
    ROUTER_LANGUAGE_MAX_CHARS: int = 30        # Modelin yazdığı dil adı cevap prompt'una girer; uzun ya da harf dışı ad boş sayılır
    ROUTER_WEB_QUERY_MAX_CHARS: int = 200      # Modelin yazdığı web sorgusu arama sağlayıcısına bu uzunlukta gider

    # Belge ön özeti (küçük model, services/chat/document_summary.py)
    SUMMARY_MAX_INPUT_CHARS: int = 12000       # Özete giren seçki metninin en fazla karakteri
    SUMMARY_MAX_INPUT_TOKENS: int = 4400       # İstek bu bütçeyi aşarsa (rakam yoğun metin) seçki küçültülür
    SUMMARY_TEMPERATURE: float = 0.2           # Özet için düşük; yaratıcılık istenmiyor
    SUMMARY_MAX_COMPLETION_TOKENS: int = 600   # Özet cevabı üst sınırı (reasoning dahil; özet ~200 token)
    TRANSLATE_TEMPERATURE: float = 0.0         # Çeviride yaratıcılık istenmiyor
    TRANSLATE_MAX_INPUT_TOKENS: int = 1600
    TRANSLATE_MAX_COMPLETION_TOKENS: int = 2000  # CHAT_MAX_DOCUMENTS özetin tek çağrıda çevirisi (reasoning dahil)
settings = Settings()
