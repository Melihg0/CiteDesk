"""
Kelime araması (SQLite FTS5, BM25): chunk metinlerinin yazılması ve kullanıcı sorusundan güvenli FTS sorgusu kurulması.
Vektör araması uzun bir chunk'ta tek cümlede geçen terimi kaçırabildiği için sonuçlar vektör aramasıyla birleştirilir.
"""
import re
import unicodedata

from core.config import settings
from db.chunk_search import save_search_chunks, search_chunks

# Arama terimi sayılmayan sık kelimeler (Türkçe ve İngilizce soru ve bağlaç kelimeleri). Normalleştirilmiş halleriyle
# karşılaştırılır
_STOPWORDS_RAW: str = """
ve veya ile bu şu o bir için gibi da de mi mı mu mü ne neden niçin nasıl nedir nelerdir hangi hangisi kaç kaçı kadar
olarak olan olur oldu var yok daha en çok her hem ise ki ya ama fakat göre ait üzerine içinde arasında sonra önce
belge belgede belgeye belgenin belgedeki metin metinde peki acaba lütfen bana bunu şunu onu bunun şunun onun bunlar
anlat anlatır anlatıyor anlatılıyor açıkla açıklar açıklıyor söyle say mısın misin musun müsün mısınız misiniz
musunuz müsünüz midir mıdır mudur müdür hepsi hepsini tümü tümünü bütün adı geçen geçiyor
the a an and or of to in on for with is are was were be been being what which how why who whom when where does do did
this that these those it its document according about from by as at into than then there their please tell me
"""
_TOKEN_PATTERN = re.compile(r"[^\W_]+")
_APOSTROPHE_SUFFIX = re.compile(r"(?<=\w)['’]\w*")  # Türkçe özel ad eki: "COCO'da", "Fransa'nın"; açılış tırnağı dokunulmaz


def normalize_search_text(text: str) -> str:
    """
    Metni hem yazarken hem ararken aynı biçime getirir: Türkçe İ/ı → i (Python'da "İ".lower() noktalı i üretir),
    küçük harf, aksanlar atılır (ş→s, ç→c, ö→o, ü→u, ğ→g).
    """
    lowered: str = text.replace("İ", "i").replace("ı", "i").lower()
    decomposed: str = unicodedata.normalize("NFKD", lowered)
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


STOPWORDS: frozenset[str] = frozenset(normalize_search_text(_STOPWORDS_RAW).split())


def build_match_query(text: str) -> str | None:
    """
    Kullanıcı metninden FTS5 sorgusu kurar; kullanılacak kelime yoksa None. Metin kelimelere ayrılır (FTS5 sözdizimi
    olan karakterler ve AND/OR/NOT/NEAR kelime olarak tırnak içinde kalır), sık kelimeler atılır, her kelime tırnaklı
    terim olur ve terimler OR ile bağlanır. Kesme işaretinden sonraki ek atılır ("COCO'da" → "coco"). Türkçe ekler için rakamsız uzun kelimeler ilk KEYWORD_PREFIX_CHARS harfiyle
    önek araması yapar ("katsayılarının" → "katsa"*); kısa kelimeler ve rakam içerenler ("yolov1", "map50") tam aranır.
    """
    terms: list[str] = []
    words: str = _APOSTROPHE_SUFFIX.sub("", normalize_search_text(text))
    for token in dict.fromkeys(_TOKEN_PATTERN.findall(words)):
        if len(token) < 2 or token in STOPWORDS:
            continue
        if len(token) >= settings.KEYWORD_PREFIX_MIN_WORD_CHARS and not any(char.isdigit() for char in token):
            terms.append(f'"{token[:settings.KEYWORD_PREFIX_CHARS]}"*')
        else:
            terms.append(f'"{token}"')
    terms = list(dict.fromkeys(terms))[:settings.KEYWORD_MAX_TERMS]
    return " OR ".join(terms) if terms else None


def index_document_chunks(doc_id: str, chunks: list[dict]) -> None:
    """Belgenin chunk'larını kelime araması tablosuna yazar (yüklemede, Qdrant kaydından sonra)."""
    save_search_chunks(doc_id, chunks, [normalize_search_text(chunk["text"]) for chunk in chunks])


def keyword_search(query_text: str, doc_ids: list[str], limit: int) -> list[dict]:
    """doc_ids belgelerinde query_text'in kelimelerini arar; BM25 sırasıyla en fazla limit chunk döndürür."""
    match_query: str | None = build_match_query(query_text)
    if match_query is None or not doc_ids:
        return []
    return search_chunks(match_query, doc_ids, limit)
