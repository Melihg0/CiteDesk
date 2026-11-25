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