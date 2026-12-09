import re
import tiktoken
from langchain_text_splitters import RecursiveCharacterTextSplitter
from core.config import settings


# =====================================================================
# 1. ADIM: HAM METİN TEMİZLEME
# =====================================================================
def clean_text(raw_text: str) -> str:
    """
    Metindeki bozuk satir sonlarini ve gereksiz boşluklari temizler.
    """
    if not raw_text:
        return "" # ("") boş string döndürür.
    cleaned = re.sub(r"-\s*\n\s*", "", raw_text)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


# =====================================================================
# 2. ADIM: METNİ CHUNKLARA BÖLME
# =====================================================================
def chunk_extracted_pages(pages_data: list[dict]) -> list[dict]:
    """
    Sayfa sayfa ayrilmis metinleri alir, temizler ve sayfa numaralarini
    kaybetmeden CHUNK_SIZE karakteri aşmayan chunklara böler.
    """
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.CHUNK_SIZE,
        chunk_overlap=settings.CHUNK_OVERLAP,
        separators=["\n\n", "\n", ". ", " ", ""]
    )
    
    chunks: list[dict] = []
    chunk_counter: int = 0
    for page in pages_data:
        page_num: int = page["page_number"]
        raw_page_text: str = page["text"]

        cleaned_page_text: str = clean_text(raw_page_text)

        if not cleaned_page_text:
            continue

        split_texts: list[str] = text_splitter.split_text(cleaned_page_text)

        for chunk_text in split_texts:
            chunks.append({
                "chunk_index": chunk_counter,
                "page_number": page_num,
                "text": chunk_text
            })
            chunk_counter += 1

    return chunks


def _split_long_line(line: dict) -> list[dict]:
    """CHUNK_SIZE'ı aşan tek bir satırı kelime sınırında parçalar; parçalar aynı saniyeyi taşır."""
    words: list[str] = line["text"].split()
    pieces: list[dict] = []
    current: list[str] = []
    length: int = 0
    for word in words:
        if current and length + 1 + len(word) > settings.CHUNK_SIZE:
            pieces.append({"page_number": line["page_number"], "text": " ".join(current)})
            current, length = [], 0
        current.append(word)
        length += len(word) + (1 if length else 0)
    if current:
        pieces.append({"page_number": line["page_number"], "text": " ".join(current)})
    return pieces


def _build_timed_chunk(chunk_index: int, lines: list[dict]) -> dict:
    """
    Satırları tek chunk'a birleştirir. page_number ilk satırın saniyesidir; timeline her satırın
    ilk kelimesinin chunk içindeki sırasını ve saniyesini [kelime sırası, saniye] olarak tutar.
    """
    timeline: list[list[int]] = []
    word_index: int = 0
    for line in lines:
        if not timeline or timeline[-1][1] != line["page_number"]:
            timeline.append([word_index, line["page_number"]])
        word_index += len(line["text"].split())
    return {
        "chunk_index": chunk_index,
        "page_number": lines[0]["page_number"],
        "text": " ".join(line["text"] for line in lines),
        "timeline": timeline,
    }


def chunk_timed_lines(lines: list[dict]) -> list[dict]:
    """
    Zaman damgalı satırları ({"page_number": saniye, "text": satır}) satır sınırında chunk'lar:
    chunk CHUNK_SIZE karakteri aşmaz, sonraki chunk önceki chunk'ın son satırlarından (en fazla
    YOUTUBE_CHUNK_OVERLAP_CHARS karakter) başlar. Chunk'ın konumu ilk satırının saniyesidir.
    """
    prepared: list[dict] = []
    for line in lines:
        text: str = " ".join(line["text"].split())
        if text:
            prepared.extend(_split_long_line({"page_number": line["page_number"], "text": text}))

    chunks: list[dict] = []
    current: list[dict] = []
    length: int = 0
    for line in prepared:
        added: int = len(line["text"]) + (1 if current else 0)
        if current and length + added > settings.CHUNK_SIZE:
            chunks.append(_build_timed_chunk(len(chunks), current))
            # Örtüşme: önceki chunk'ın son satırları; en az bir yeni satıra yer ve ilerleme kalmalı
            overlap: list[dict] = []
            overlap_length: int = 0
            for previous in reversed(current[1:]):
                next_length: int = overlap_length + len(previous["text"]) + (1 if overlap else 0)
                if next_length > settings.YOUTUBE_CHUNK_OVERLAP_CHARS or next_length + 1 + len(line["text"]) > settings.CHUNK_SIZE:
                    break
                overlap.insert(0, previous)
                overlap_length = next_length
            current = overlap
            length = overlap_length
            added = len(line["text"]) + (1 if current else 0)
        current.append(line)
        length += added
    if current:
        chunks.append(_build_timed_chunk(len(chunks), current))
    return chunks


# =====================================================================
# 3. ADIM: API KOTALARI İÇİN TOKEN SAYMA
# =====================================================================
# tiktoken ile token sayısını hesaplarız.
TOKEN_ENCODER = tiktoken.get_encoding("cl100k_base")

def count_tokens(text: str) -> int:
    """
    Verilen bir metnin yaklaşik kaç token 
    tuttuğunu matematiksel olarak hesaplar.
    """
    if not text:
        return 0

    tokens: list[int] = TOKEN_ENCODER.encode(text)
    return len(tokens)