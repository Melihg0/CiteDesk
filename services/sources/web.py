"""
Web sayfası kaynağı: adres kontrolü, sayfadan metin çıkarma ve bölümlere ayırma. Metin trafilatura ile çıkarılır;
konum "bölüm no"dur: sayfada başlıklar varsa başlık sırası, yoksa chunk boyutunda ardışık bloklar.
Ağdan getirme services/sources/web_fetch.py'dedir.
"""
import logging
from typing import NamedTuple
from urllib.parse import urlsplit

import trafilatura
from lxml.etree import _Element

from core.config import settings
from core.errors import InvalidInputError
from services.sources.chunking import chunk_timed_lines
from services.sources.source_types import ExtractedSource
from services.sources.web_fetch import fetch_page, parse_web_url
from services.sources.youtube import is_youtube_host

logger = logging.getLogger(__name__)


class WebPage(NamedTuple):
    """
    Çıkarılmış sayfa. parts: {"page_number": bölüm no, "text": paragraf} satırları, sayfa sırasıyla;
    başlıklar da bir satır olarak içinde durur. Başlık yoksa bütün satırlar aynı bölümdedir (1).
    """

    url: str
    title: str | None
    parts: list[dict]

    @property
    def text(self) -> str:
        """Sayfanın çıkarılan tam metni; alıntılar bunda doğrulanır."""
        return "\n".join(part["text"] for part in self.parts)


def parse_web_upload_url(url: str) -> str:
    """parse_web_url + YouTube adresleri bu yoldan eklenmez (kendi alanları var); normalleştirilmiş adresi döndürür."""
    normalized: str = parse_web_url(url)
    if is_youtube_host(urlsplit(normalized).hostname or ""):
        raise InvalidInputError("web_url_youtube")
    return normalized


def check_web(location: str) -> tuple[None, None]:
    """İstek içindeki hızlı kontrol: yalnızca adres. Sayfa arka planda getirildiği için sayfa sayısı ve parça yoktur."""
    parse_web_upload_url(location)
    return None, None


def _element_text(element: _Element) -> str:
    """Elementin düz metni (boşluklar tek boşluk); <lb/> satır sonları kelimeleri birbirine yapıştırmasın."""
    for line_break in element.iter("lb"):
        line_break.tail = " " + (line_break.tail or "")
    return " ".join("".join(element.itertext()).split())


def _body_lines(body: _Element) -> list[tuple[bool, str]]:
    """
    Trafilatura gövdesini (is_heading, metin) satırlarına çevirir: her paragraf, liste maddesi ve tablo satırı
    bir satırdır. Biçim işaretleri (madde tireleri, tablo çizgileri) yazılmaz; sayfada görünen metin korunur.
    """
    lines: list[tuple[bool, str]] = []
    for element in body:
        if element.tag == "head":
            parts = [(True, _element_text(element))]
        elif element.tag == "list":
            parts = [(False, _element_text(item)) for item in element.iterfind("./item")]
        elif element.tag == "table":
            parts = [(False, " ".join(_element_text(cell) for cell in row)) for row in element.iterfind("./row")]
        else:
            parts = [(False, _element_text(element))]
        lines.extend((is_heading, text) for is_heading, text in parts if text)
    return lines


def _number_sections(lines: list[tuple[bool, str]]) -> list[dict]:
    """
    Satırlara bölüm no verir: gövdeli bir bölümden sonra gelen başlık yeni bölüm açar; art arda başlıklar
    ve başlıktan önceki giriş metni ayrı küçük bölümler olmaz (başlık ardındaki metinle aynı bölümdedir).
    """
    section: int = 1
    has_body: bool = False
    parts: list[dict] = []
    for is_heading, text in lines:
        if is_heading and has_body:
            section += 1
            has_body = False
        elif not is_heading:
            has_body = True
        parts.append({"page_number": section, "text": text})
    return parts


def extract_page_text(html: bytes, url: str, precise: bool = False) -> WebPage:
    """
    HTML'den ana metni ve başlığı çıkarır (menü, reklam, yorum atılır). precise kapalıysa trafilatura'nın
    "recall" kipi (daha çok metin, yükleme için), açıksa "precision" kipi (daha az gürültü, web araması için) kullanılır.
    Metin yoksa parts boş döner; alt sınırları ve uzunluk sınırını çağıran uygular.
    """
    document = trafilatura.bare_extraction(
        html, url=url, output_format="python", with_metadata=True, include_comments=False,
        include_links=False, include_images=False, include_tables=True,
        favor_precision=precise, favor_recall=not precise,
    )
    if document is None or document.body is None:
        return WebPage(url, None, [])
    title: str | None = " ".join((document.title or "").split()) or None
    return WebPage(url, title, _number_sections(_body_lines(document.body)))


def cut_at_element_limit(html: bytes) -> bytes:
    """
    trafilatura'nın süresi HTML'deki öğe sayısıyla doğrusal artar (~60 µs/öğe; 1,3 milyon <br> 80 sn). HTML'i
    WEB_MAX_HTML_TAGS'ıncı '<'dan sonraki '<'dan önce keser; sınırı aşmıyorsa olduğu gibi döndürür.
    """
    if html.count(b"<") <= settings.WEB_MAX_HTML_TAGS:
        return html
    position: int = -1
    for _ in range(settings.WEB_MAX_HTML_TAGS + 1):
        position = html.find(b"<", position + 1)
    return html[:position]


def chunk_web_parts(parts: list[dict]) -> list[dict]:
    """
    Satırları chunk'lar (chunk_timed_lines: satır sınırında, örtüşmeli, her chunk'a bölüm çizelgesi yazar).
    Sayfada başlık yoksa (tek bölüm) konum chunk sırasıdır: 1, 2, 3...
    """
    chunks: list[dict] = chunk_timed_lines(parts)
    if len({part["page_number"] for part in parts}) < 2:
        for chunk in chunks:
            chunk["page_number"] = chunk["chunk_index"] + 1
            chunk.pop("timeline", None)
    return chunks


def extract_web(location: str) -> ExtractedSource:
    """
    Arka plan işi: adresteki sayfayı getirir ve metnini çıkarır. Metin WEB_MIN_TEXT_CHARS'tan kısaysa
    (JavaScript sayfası, boş sayfa) "web_no_text", WEB_MAX_TEXT_CHARS'tan uzunsa "web_too_much_text", HTML'de
    WEB_MAX_HTML_TAGS'tan çok öğe varsa "web_too_complex" olur.
    """
    page = fetch_page(location)
    if page.html.count(b"<") > settings.WEB_MAX_HTML_TAGS:  # yüklenen sayfa kesilmez, reddedilir
        raise InvalidInputError("web_too_complex")
    web_page: WebPage = extract_page_text(page.html, page.final_url)
    length: int = sum(len(part["text"]) for part in web_page.parts)
    if length < settings.WEB_MIN_TEXT_CHARS:
        raise InvalidInputError("web_no_text")
    if length > settings.WEB_MAX_TEXT_CHARS:
        raise InvalidInputError("web_too_much_text", limit=settings.WEB_MAX_TEXT_CHARS)
    return ExtractedSource(web_page.parts, web_page.title)
