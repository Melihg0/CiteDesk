<h1 align="center">CiteDesk</h1>

<p align="center">
  <b>Ask your documents. Get answers backed by verified quotes.</b><br>
  <b>Belgelerinize sorun. Cevaplar doğrulanmış alıntılarla gelsin.</b>
</p>

<p align="center">
  <a href="https://citedesk.dev">
    <img src="https://img.shields.io/badge/Try_it-citedesk.dev-2563EB?style=for-the-badge" alt="Try it: citedesk.dev">
  </a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Google_Gemini-8E75B2?style=flat&logo=googlegemini&logoColor=white" alt="Google Gemini">
  <img src="https://img.shields.io/badge/Groq-F55036?style=flat" alt="Groq">
  <img src="https://img.shields.io/badge/Qdrant-DC244C?style=flat" alt="Qdrant">
  <img src="https://img.shields.io/badge/Azure-0078D4?style=flat&logo=microsoftazure&logoColor=white" alt="Azure">
  <img src="https://img.shields.io/badge/Cloudflare-F38020?style=flat&logo=cloudflare&logoColor=white" alt="Cloudflare">
</p>

<details open>
<summary><b>English</b></summary>

## About

CiteDesk is a retrieval-augmented generation (RAG) web app for asking questions about your own sources: PDF files, YouTube videos and web pages. Every answer comes with the exact sentence it is based on and where to find it: the page, the second in the video, or the section of the web page. Quotes are checked against the source before you see them, and if the answer is not in the document, CiteDesk says so instead of guessing.

## Features

- **Clickable sources:** Click a source and the PDF opens at that page with the quoted passage highlighted.
- **PDFs, including scanned ones:** Text PDFs are read directly. Scanned or photographed pages inside a PDF are converted to text with OCR, so they can be searched and quoted too.
- **YouTube videos:** Subtitles are used when available. Otherwise the audio is transcribed with speech-to-text. Sources point to the second in the video.
- **Web pages:** The main text of the page is extracted, and each source opens the page at the quoted text.
- **Conversation memory:** Follow-up questions such as "explain the second point" are understood. Older messages are summarized in the background, so long chats keep their context.
- **Several documents at once:** Ask about up to 5 documents in the same chat.
- **Document overview:** A short summary is written when a document is added, so "What is this document about?" is answered instantly.
- **Explain more simply:** Rewrites the last answer in plainer words and keeps its sources.
- **General explanation, kept apart:** Background information that is not in the document appears in a separate "Explanation" box, so it is never mixed up with what the document says.
- **Web search (optional):** CiteDesk searches the web, reads the top pages and adds a separate section with its own verified quotes and links.
- **Legal analysis:** For contracts, CiteDesk lists the parties, the key terms and the clauses that carry risk, each with the wording from the document, and gives an overall risk level. In legal chats with web search on, Turkish questions are searched on official legislation sites first. The analysis is not legal advice.
- **Answer language:** Answers are written in the language of the question, whatever the language of the document, and quotes stay in their original wording. The interface is in Turkish and English.
- **No sign-up:** Each visitor gets an anonymous session.

## How it works

**Adding a source**
1. The text is extracted: directly from the PDF, with OCR for scanned pages, from subtitles or speech-to-text for videos, and from the page body for web pages.
2. The text is split into short passages. Each passage is turned into an embedding and stored in a vector database, and also added to a keyword index.
3. A short summary of the document is generated.

**Asking a question**
1. A small model reads the message together with the recent conversation, decides whether it is a new question, a follow-up or a request for an overview, and rewrites it as a standalone search query.
2. Hybrid search runs a vector search by meaning and a keyword search, then merges the results into one ranked list.
3. The answer model receives only these passages and returns structured output in three parts: the quotes it relies on, the answer from the document and an optional general explanation.
4. Every quote is verified against the passages. The page or timestamp is taken from the matching passage, not from the model.

## Technical details

- **Model fallback chains:** Language model calls go through two chains, one for answers and one for helper tasks such as question routing, summaries and translation. If a model is busy, times out or returns output that does not match the expected format, the next model in the chain takes over. A model that keeps failing is paused for a while.
- **Embedding fallback:** Three embedding models from two providers. The model is chosen before a document is processed, so each document is embedded with a single model from start to finish, and questions use the same model as their document.
- **Token budgets:** Every request is fitted to the selected model's input limit before it is sent.
- **Security:**
  - Anonymous sessions use an HttpOnly cookie, with usage limits per session and per IP address.
  - Uploaded PDFs are opened in a separate process with a time limit.
  - The web page fetcher refuses private and internal network addresses.
  - A Content Security Policy and same-site checks protect requests that change data.

## Deployment

- Runs on a Linux virtual machine on **Microsoft Azure**, as a single Uvicorn process managed by systemd.
- Traffic reaches the server through a **Cloudflare Tunnel**. The VM has no public IP address and no open inbound ports.
- The domain citedesk.dev is served through Cloudflare. Vectors are stored in Qdrant Cloud, and application data in SQLite on the server.
- Long-running work (document processing, OCR, legal analysis) runs in background queues so web requests stay short.

## Tech stack

| Area | Technologies |
| --- | --- |
| Backend | Python 3.14, FastAPI, Uvicorn, Pydantic |
| Language models | Google Gemini, Groq |
| Speech-to-text | Whisper |
| Embeddings | Gemini embedding models, Cloudflare Workers AI |
| Search | Qdrant Cloud (vector search), SQLite FTS5 (keyword search) |
| Document processing | PyMuPDF, Tesseract OCR, yt-dlp |
| Web search | ddgs, Tavily |
| Frontend | HTML, CSS, JavaScript, PDF.js |
| Infrastructure | Microsoft Azure (Linux VM), Cloudflare Tunnel, systemd |

## Usage limits

Per visitor, every 24 hours: 15 uploads, 30 questions and 5 legal analyses. A PDF can be up to 20 MB and 100 pages long.

## Privacy

Documents are processed by third-party AI services (Google Gemini, Groq, Cloudflare). CiteDesk deletes its own copies (files, search data and chats) 24 hours after your last activity; what these services keep is governed by their own terms, and some of them may use submitted content to improve their products. Please do not upload confidential or personal documents. When web search is on, your question is also sent to the search provider.

## Project structure

```
core/       settings, error types, Turkish/English messages
db/         database and search index access
services/   application logic: sources, search, chat, language models, legal analysis, web search, sessions
routers/    HTTP endpoints
agents/     prompts
static/     frontend
main.py     application entry point
```

## License

© 2026 Melihg0. All rights reserved. The source code is public so it can be read. GitHub's Terms of Service allow viewing and forking it on GitHub; any other use, such as modifying, distributing or hosting it elsewhere, requires permission. Third-party components (such as PDF.js in `static/pdfjs/`) keep their own licenses.

</details>

<details>
<summary><b>Türkçe</b></summary>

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

</details>
