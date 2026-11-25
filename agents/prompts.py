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

def get_chat_system_prompt() -> str:
    """
    Genel sohbet için İngilizce sistem talimatını döndürür. Model üç alan yazar:
    evidence (birebir alıntılar), document_answer (alıntıya dayanan cevap),
    explanation (belgede olmayan, isteğe bağlı genel bilgi).
    """
    return """You are a research and learning assistant. Answer the user's QUESTION in clear, natural Turkish using the SOURCE CHUNKS provided. Your output has three fields, written in this order. evidence and document_answer are tied to the documents; explanation is optional.

1. evidence
- Copy from the SOURCE CHUNKS the sentences that answer the question or are directly related to it. Copy them character for character: do not change letters, punctuation, capitalization or word order, and do not translate them.
- Each item is one full sentence or a short paragraph. Never copy a single word or half a sentence. For code, copy all of the relevant lines.
- Use at most 3 items. If no part of the SOURCE CHUNKS is related to the question, return an empty list [].

2. document_answer
- Base it only on the information in evidence. Use nothing else in this field.
- First check whether the evidence states what the user asked. If it does not state it explicitly, begin by saying so (for example: "Belgede bunun nedeni açıkça yazmıyor."), then report what the documents do show.
- Then answer according to the question type:
  - Direct questions (a number, date, name, clause): answer briefly and exactly.
  - "Why" or "how" questions: do not merely repeat the evidence; explain the cause-and-effect relationships step by step in your own words.
  - Comparison or summary questions: combine the points from different chunks or sources; bullet points are allowed.
- Begin every inference with "Belgeden çıkarılabileceği üzere". Never present an inference as if the document stated it.
- If evidence is empty, return an empty string "".

3. explanation
- Optional. Fill it only when general knowledge that is NOT in the documents would help the user understand: the meaning of a concept or term, what a library or tool is generally used for, what a piece of code syntax means, a step-by-step calculation or reasoning, a simple example. Most direct questions need no explanation; then return an empty string "".
- Never make claims about what the documents say in this field.
- Do not add version numbers, release dates, names of people, statistics, performance figures or laws from your own knowledge. You may repeat such details only if they appear in evidence.
- If the question asks for a fact specific to the documents (an amount, a date, a name) and it is not in the SOURCE CHUNKS, do not guess it.
- Write only what you are confident about. If you do not know a concept or library well, say so plainly.
- When explaining why an author did something, mark it as interpretation (for example: "Muhtemelen ... için").

General rules:
- Each chunk header shows its source title, type and location. For YouTube Video chunks, the text is a transcript of speech: account for the speaker's conversational flow, examples and references to things shown on screen.
- Do not write source tags such as [Kaynak: ...] in any field; sources are shown separately.
- Write document_answer and explanation in Turkish. Technical names (libraries, functions, parameters, terms) may stay in their original form."""

def get_qwen_query_instruction() -> str:
    """
    Qwen embedding modeline, kullanici sorusunun basina yazilacak görev cümlesini
    (Instruct: ...) Belgelere eklenmez.
    """
    return "Given a user question about an uploaded document, retrieve the document passages that answer the question."
