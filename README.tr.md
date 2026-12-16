<h1 align="center">CiteDesk</h1>

<p align="center">
  <b>Belgelerinize sorun. Cevaplar doğrulanmış alıntılarla gelsin.</b><br>
  Ders notları, raporlar, sözleşmeler, videolar: kendi cümlelerinizle sorun, her cevabı kaynağında kontrol edin.
</p>

<p align="center">
  <a href="https://citedesk.dev">
    <img src="https://img.shields.io/badge/Dene-citedesk.dev-2563EB?style=for-the-badge" alt="Dene: citedesk.dev">
  </a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/RAG-4B5563?style=flat" alt="RAG">
  <img src="https://img.shields.io/badge/Google_Gemini-8E75B2?style=flat&logo=googlegemini&logoColor=white" alt="Google Gemini">
  <img src="https://img.shields.io/badge/Groq-F55036?style=flat" alt="Groq">
  <img src="https://img.shields.io/badge/Qdrant-DC244C?style=flat" alt="Qdrant">
  <img src="https://img.shields.io/badge/Azure-0078D4?style=flat&logo=microsoftazure&logoColor=white" alt="Azure">
  <img src="https://img.shields.io/badge/Cloudflare-F38020?style=flat&logo=cloudflare&logoColor=white" alt="Cloudflare">
</p>

<p align="center">
  <a href="README.md">English</a> | <b>Türkçe</b>
</p>

---

## Hakkında

CiteDesk, kendi kaynaklarınıza soru sormanızı sağlayan bir RAG (retrieval-augmented generation) web uygulamasıdır: PDF dosyaları, YouTube videoları ve web sayfaları. Her cevap, dayandığı cümleyle ve o cümlenin yeriyle birlikte gelir: sayfa, videodaki saniye ya da web sayfasındaki bölüm. Alıntılar size gösterilmeden önce kaynakta kontrol edilir. Sorunun cevabı belgede yoksa CiteDesk tahmin yürütmez, bunu açıkça söyler.

## Özellikler

- **Tıklanabilir kaynaklar:** Bir kaynağa tıkladığınızda PDF o sayfada açılır ve alıntılanan ifade vurgulanır.
- **Taranmış olanlar dahil PDF'ler:** Metin içeren PDF'ler doğrudan okunur. PDF içindeki taranmış ya da fotoğrafı çekilmiş sayfalar OCR ile metne çevrilir; bu sayfalarda da arama yapılabilir ve alıntı gösterilebilir.
- **YouTube videoları:** Varsa altyazı kullanılır, yoksa ses konuşmadan yazıya dökülür. Kaynaklar videodaki saniyeyi gösterir.
- **Web sayfaları:** Sayfanın asıl metni ayıklanır; kaynak, sayfayı alıntılanan ifadenin olduğu yerde açar.
- **Sohbet hafızası:** "İkinci maddeyi açıkla" gibi devam soruları anlaşılır. Eski mesajlar arka planda özetlenir, böylece uzun sohbetlerde bağlam kaybolmaz.
- **Birden çok belge:** Aynı sohbette en fazla 5 belgeye birlikte soru sorulabilir.
- **Belge özeti:** Belge eklendiğinde kısa bir özet yazılır; "Bu belge ne anlatıyor?" sorusu beklemeden cevaplanır.
- **Daha basit anlat:** Son cevabı daha sade bir dille yeniden yazar, kaynaklarını korur.
- **Ayrı tutulan genel bilgi:** Belgede geçmeyen ama konuyu anlamaya yardımcı olan bilgiler ayrı bir "Açıklama" kutusunda gösterilir; böylece belgenin söyledikleriyle karışmaz.
- **Web araması (isteğe bağlı):** CiteDesk internette arama yapar, öne çıkan sayfaları okur ve cevaba kendi doğrulanmış alıntıları ve bağlantılarıyla ayrı bir bölüm ekler.
- **Hukuk analizi:** Sözleşmelerde tarafları, temel hükümleri ve risk taşıyan maddeleri belgedeki ifadelerle listeler, genel bir risk düzeyi verir. Hukuk sohbetinde web araması açıkken Türkçe sorular önce resmi mevzuat sitelerinde aranır. Analiz hukuki danışmanlık yerine geçmez.
- **Cevap dili:** Cevap, belgenin dili ne olursa olsun sorunun dilinde yazılır; alıntılar özgün haliyle kalır. Arayüz Türkçe ve İngilizcedir.
- **Üyelik yok:** Her ziyaretçiye anonim bir oturum açılır.

## Nasıl çalışır

**Kaynak ekleme**
1. Metin çıkarılır: PDF'ten doğrudan, taranmış sayfalarda OCR ile, videolarda altyazıdan ya da konuşmanın yazıya dökülmesiyle, web sayfalarında sayfanın asıl metninden.
2. Metin kısa parçalara bölünür. Her parça bir anlam vektörüne çevrilip vektör veritabanına yazılır, ayrıca kelime dizinine eklenir.
3. Belgenin kısa özeti üretilir.

**Soru sorma**
1. Küçük bir model mesajı son konuşmayla birlikte okur; yeni soru mu, devam sorusu mu, yoksa özet isteği mi olduğuna karar verir ve mesajı tek başına anlaşılır bir arama sorusuna çevirir.
2. Hibrit arama: anlama göre vektör araması ve kelime araması birlikte çalışır, sonuçlar tek bir sıralı listede birleştirilir.
3. Cevap modeli yalnızca bu parçaları görür ve üç bölümlü yapılandırılmış bir çıktı döndürür: dayandığı alıntılar, belgeden gelen cevap ve isteğe bağlı genel açıklama.
4. Her alıntı parçalarda doğrulanır. Sayfa ya da saniye bilgisi modelden değil, eşleşen parçadan gelir.

## Teknik ayrıntılar

- **Model yedek zincirleri:** Dil modeli çağrıları iki zincirden geçer: biri cevaplar için, diğeri soru çözümleme, özet ve çeviri gibi yardımcı işler için. Bir model yoğunsa, zaman aşımına uğrarsa ya da beklenen biçime uymayan bir çıktı verirse zincirdeki sıradaki model devreye girer. Sürekli hata veren model bir süre devre dışı bırakılır.
- **Embedding yedekleri:** İki sağlayıcıdan üç embedding modeli kullanılır. Model belge işlenmeden önce seçilir; böylece her belge baştan sona tek bir modelle işlenir, sorular da belgenin modeliyle aranır.
- **Token bütçesi:** Her istek, gönderilmeden önce seçilen modelin giriş sınırına sığdırılır.
- **Güvenlik:**
  - Anonim oturumlar HttpOnly çerezle tutulur; oturum ve IP adresi başına kullanım sınırları vardır.
  - Yüklenen PDF'ler ayrı bir süreçte, süre sınırıyla açılır.
  - Web sayfası getirici özel ve iç ağ adreslerini reddeder.
  - İçerik güvenliği politikası (CSP) uygulanır; veri değiştiren isteklerde isteğin aynı siteden gelip gelmediği kontrol edilir.

## Yayın altyapısı

- **Microsoft Azure** üzerinde bir Linux sanal makinede, systemd ile yönetilen tek bir Uvicorn süreci olarak çalışır.
- Trafik sunucuya **Cloudflare Tunnel** üzerinden ulaşır. Sanal makinenin herkese açık bir IP adresi ve dışarıya açık bir portu yoktur.
- citedesk.dev alan adı Cloudflare üzerinden sunulur. Vektörler Qdrant Cloud'da, uygulama verileri sunucudaki SQLite'ta tutulur.
- Uzun süren işler (belge işleme, OCR, hukuk analizi) arka plandaki sıralarda yürür; böylece web istekleri kısa kalır.

## Kullanılan teknolojiler

| Alan | Teknolojiler |
| --- | --- |
| Backend | Python 3.14, FastAPI, Uvicorn, Pydantic |
| Dil modelleri | Google Gemini, Groq |
| Konuşmayı yazıya dökme | Whisper |
| Embedding | Gemini embedding modelleri, Cloudflare Workers AI |
| Arama | Qdrant Cloud (vektör araması), SQLite FTS5 (kelime araması) |
| Belge işleme | PyMuPDF, Tesseract OCR, yt-dlp |
| Web araması | ddgs, Tavily |
| Arayüz | HTML, CSS, JavaScript, PDF.js |
| Altyapı | Microsoft Azure (Linux sanal makine), Cloudflare Tunnel, systemd |

## Kullanım sınırları

Her ziyaretçi için 24 saatte: 15 yükleme, 30 soru ve 5 hukuk analizi. PDF en fazla 20 MB ve 100 sayfa olabilir.

## Gizlilik

Belgeler üçüncü taraf yapay zekâ servisleriyle (Google Gemini, Groq, Cloudflare) işlenir. CiteDesk kendi kopyalarını (dosyalar, arama verisi ve sohbetler) son etkinlikten 24 saat sonra siler. Bu servislerin sakladığı veriler kendi koşullarına bağlıdır; bazıları gönderilen içeriği kendi ürünlerini geliştirmek için kullanabilir. Bu nedenle gizli ya da kişisel bilgi içeren belgeler yüklemeyin. Web araması açıkken sorunuz arama sağlayıcısına da gönderilir.

## Proje yapısı

```
core/       ayarlar, hata sınıfları, Türkçe/İngilizce metinler
db/         veritabanı ve arama dizini erişimi
services/   uygulama mantığı: kaynaklar, arama, sohbet, dil modelleri, hukuk analizi, web araması, oturumlar
routers/    HTTP endpoint'leri
agents/     prompt'lar
static/     arayüz
main.py     uygulamanın giriş noktası
```

## Lisans

© 2026 Melihg0. Tüm hakları saklıdır. Kaynak kod okunabilsin diye herkese açıktır. GitHub kullanım koşulları gereği GitHub üzerinde görüntülenebilir ve fork'lanabilir; bunun dışında değiştirme, dağıtma ya da başka bir yerde yayınlama gibi her kullanım izne bağlıdır. Üçüncü taraf bileşenler (ör. `static/pdfjs/` içindeki PDF.js) kendi lisanslarına tabidir.
