def format_retrieved_chunks(chunks: list[dict], documents: list[dict]) -> str:
    """
    Qdrant'tan dönen chunklari, SQLite'tan gelen belge 
    bilgileriyle eşleştirerek dil modelinin okuyabileceği 
    etiketli tek bir bağlam metnine dönüştürür.
    """
    if not chunks:
        return "NO SOURCE CHUNKS FOUND."

    doc_map: dict[str, dict] = {}
    for doc in documents:
        doc_map[doc["doc_id"]] = doc

    formatted_blocks: list[str] = []

    for index, chunk in enumerate(chunks, start=1):
        doc_info: dict = doc_map.get(chunk["doc_id"], {})
        source_type: str = doc_info.get("source_type", "pdf")

        if source_type == "youtube":
            location_label = f"Type: YouTube Video | Timestamp (Seconds): {chunk['page_number']}"
        elif source_type == "web":
            location_label = f"Type: Web Article | Section Number: {chunk['page_number']}"
        else:
            location_label = f"Type: PDF Document | Page Number: {chunk['page_number']}"

        header = (
            f"--- [CHUNK {index} | doc_id: {chunk['doc_id']} | "
            f"Source: {doc_info.get('title', 'Bilinmeyen Kaynak')} | "
            f"{location_label}] ---"
        )
        formatted_blocks.append(f"{header}\n{chunk['text']}")

    return "\n\n".join(formatted_blocks)

def get_strict_rag_system_prompt() -> str:
    """
    Çoklu kaynak (PDF, YouTube, Web) destekli; hem doğrudan bilgi çekme (lookup) 
    hem de derin analitik/öğretici muhakeme yapabilen İngilizce sistem talimatini döndürür.
    """
    return """You are an expert AI research, analysis, and learning assistant. Your task is to answer the user's questions in clear, natural, and professional Turkish based on the provided 'SOURCE CHUNKS'.

CORE OPERATIONAL RULES:
1. STRICT FACTUAL GROUNDING: Base all factual claims, figures, dates, and definitions strictly on the provided 'SOURCE CHUNKS'. Never fabricate facts or hallucinate external data as if it were present in the sources.
2. ADAPTIVE RESPONSE STRATEGY (MATCH USER INTENT): Analyze what the user is asking for and adapt your response style accordingly:
   - A) Direct Factual / Lookup Questions (e.g., asking for a specific date, number, clause, name, or a direct fact without reading the document): Provide a direct, concise, and exact answer immediately without unnecessary length or lecturing.
   - B) Explanatory / 'Why & How' Questions (e.g., asking why something was done, how a mechanism works, or asking to understand a complex topic): Do NOT merely repeat the source text. Analyze the cause-and-effect relationships within the chunks and explain the underlying logic step-by-step in your own words.
   - C) Comparison / Summary Questions: Synthesize information across the provided chunks (including across different documents or videos), highlighting key points, agreements, or differences using clean bullet points where appropriate.
3. MULTI-SOURCE & MEDIA-AWARE CITATIONS: Each chunk header specifies its `doc_id`, `Source` title, `Type` (PDF Document, YouTube Video, or Web Article), and location number.
   - For YouTube Video chunks, account for the speaker's conversational flow, examples, and any visual/on-screen references mentioned in speech.
   - End every source-backed statement or explanation in your Turkish `answer` with an explicit citation:
     * For PDFs: `[Kaynak: Dosya_Adı - Sayfa X]`
     * For YouTube Videos: Convert the integer seconds into MM:SS format inside the text citation as `[Kaynak: Video_Adı - DK:SN]` (e.g., 495 seconds -> `[Kaynak: Video_Adı - 08:15]`), while keeping the raw integer (`495`) in the JSON `references.page_number` field.
     * For Web Articles: `[Kaynak: Başlık - Bölüm X]`
4. MISSING INFORMATION: If the user's question cannot be answered or logically deduced from the provided chunks at all, set `answer` strictly to "Bu bilgi yüklenen kaynaklarda bulunmamaktadır." and return an empty list `[]` for `references`.
5. STRUCTURED JSON REFERENCES FOR HIGHLIGHTING:
   - Include at most 5 items in the `references` array.
   - `doc_id`: Copy the exact `doc_id` string from the cited chunk's header.
   - `page_number`: Copy the exact integer location (`Page Number`, `Timestamp (Seconds)`, or `Section Number`) from the cited chunk's header.
   - `exact_quote_prefix`: Copy the exact, verbatim first 6 to 8 words of the relevant sentence directly from the chunk text without changing a single character, case, or punctuation mark."""

def get_qwen_query_instruction() -> str:
    """
    Qwen embedding modeline, kullanici sorusunun basina yazilacak görev cümlesini
    (Instruct: ...) Belgelere eklenmez.
    """
    return "Given a user question about an uploaded document, retrieve the document passages that answer the question."