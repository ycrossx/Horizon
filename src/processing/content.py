"""Select bounded source content for profile-driven AI stages."""

from dataclasses import dataclass
import html
from html.parser import HTMLParser
import re
from typing import TYPE_CHECKING, Literal, Sequence

if TYPE_CHECKING:
    from ..models import ContentItem

COMMENTS_MARKER = "--- Top Comments ---"

_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    }
)
_SKIP_TEXT_TAGS = frozenset({"script", "style"})
_HTML_TAG_PATTERN = re.compile(r"</?[a-zA-Z][^>]*>")
_HTML_ENTITY_PATTERN = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")

# 常见的反爬验证页与纯付费墙拦截文本特征（小写匹配）
_NOISE_CONTENT_PHRASES = (
    "performing security verification",
    "enable javascript and cookies to continue",
    "checking your browser before accessing",
    "attention required! | cloudflare",
    "verify you are human",
    "access options access nature",
    "subscribe to this journal",
    "already a subscriber? sign in",
)
_NOISE_MAX_CHARS = 1500


class _HTMLTextExtractor(HTMLParser):
    """将 HTML 片段转为保留段落换行的纯文本。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower in _SKIP_TEXT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth == 0 and tag_lower in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in _SKIP_TEXT_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth == 0 and tag_lower in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_depth == 0 and tag.lower() in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


def strip_html_tags(text: str, *, single_line: bool = False) -> str:
    """过滤文本中的 HTML 标签与实体，压缩多余空白以节省 token。"""
    if not text:
        return ""
    if not _HTML_TAG_PATTERN.search(text) and not _HTML_ENTITY_PATTERN.search(text):
        cleaned = text.strip()
        return re.sub(r"\s+", " ", cleaned) if single_line else cleaned

    parser = _HTMLTextExtractor()
    parser.feed(text)
    parser.close()
    extracted = html.unescape(parser.get_text())
    # 清理每行首尾空白，避免标签剥离后留下大量空行
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in extracted.splitlines()]
    if single_line:
        return " ".join(line for line in lines if line).strip()
    joined = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


def is_noise_content(text: str) -> bool:
    """判断抓取的正文是否为反爬验证页或纯付费墙拦截提示。"""
    stripped = text.strip()
    if not stripped or len(stripped) > _NOISE_MAX_CHARS:
        return False
    lowered = stripped.lower()
    return any(phrase in lowered for phrase in _NOISE_CONTENT_PHRASES)


def sanitize_items_html(items: Sequence["ContentItem"]) -> int:
    """在送入 AI 或导出前就地清理条目 HTML 标签及反爬/付费墙噪声正文。"""
    cleaned_count = 0
    for item in items:
        changed = False
        new_title = strip_html_tags(item.title, single_line=True)
        if new_title != item.title:
            item.title = new_title
            changed = True
        if item.content is not None:
            new_content = strip_html_tags(item.content, single_line=False)
            if is_noise_content(new_content):
                new_content = ""
            if new_content != item.content:
                item.content = new_content
                changed = True
        if changed:
            cleaned_count += 1
    return cleaned_count


@dataclass(frozen=True)
class ContentParts:
    main: str
    comments: str


def split_content(content: str | None) -> ContentParts:
    """Separate source content from appended community comments."""
    if not content:
        return ContentParts(main="", comments="")
    if COMMENTS_MARKER not in content:
        return ContentParts(main=content.strip(), comments="")
    main, comments = content.split(COMMENTS_MARKER, 1)
    return ContentParts(main=main.strip(), comments=comments.strip())


def select_content(
    content: str,
    max_chars: int,
    sampling: Literal["prefix", "head-middle-tail"],
) -> str:
    """Return a bounded excerpt while preserving a long article's conclusion."""
    text = content.strip()
    if len(text) <= max_chars:
        return text
    if sampling == "prefix":
        return text[:max_chars].rstrip()

    markers = (
        "[Opening excerpt]\n",
        "\n\n[Middle excerpt]\n",
        "\n\n[Closing excerpt]\n",
    )
    available = max_chars - sum(len(marker) for marker in markers)
    opening_size = int(available * 0.4)
    middle_size = int(available * 0.3)
    closing_size = available - opening_size - middle_size
    midpoint = len(text) // 2
    middle_start = max(0, midpoint - middle_size // 2)

    opening = text[:opening_size].rstrip()
    middle = text[middle_start : middle_start + middle_size].strip()
    closing = text[-closing_size:].lstrip()
    return (
        markers[0]
        + opening
        + markers[1]
        + middle
        + markers[2]
        + closing
    )
