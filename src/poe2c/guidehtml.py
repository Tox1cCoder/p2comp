"""Convert a saved guide page to editable plain text without loading web resources."""

import re
from html.parser import HTMLParser

# Section headings of a Mobalytics build page, in page order, with the label shown in a note.
# Sections labelled None hold data the app already reads from the .build files, or site widgets.
MOBALYTICS_SECTIONS = {
    "Build Overview": "Tổng quan",
    "Build Variants": "Giới thiệu giai đoạn",  # the selected stage's intro, below the stage tabs
    "Equipment": None,
    "Equipment Priority": "Trang bị",
    "Skill Gems": None,
    "Gem Priority": "Gem",
    "Passive Tree": "Cây passive",
    "Quest Rewards": "Phần thưởng quest guide chọn",
    "How it Plays": "Cách chơi",
    "Comments": None,  # everything after it is comments, featured builds and ads
}
_SITE_LINES = {
    "Check which quests you’ve completed on your character", "Choices", "Skill Points", "Character Upgrades",
    "All", "ChoicesSkill PointsCharacter UpgradesAll", "To pick up a draggable item, press the space bar.",
    "While dragging, use the arrow keys to move the item.",
    "Press space again to drop the item in its new position, or press escape to cancel.",
}
_TREE_COUNTER = re.compile(r"(main|set \d+):|\d+")


class _GuideText(HTMLParser):
    skip = {"head", "script", "style", "noscript", "template", "svg", "iframe", "nav", "footer", "button"}
    blocks = {"p", "div", "br", "li", "article", "section", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "hr"}
    void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.ignored: list[str] = []
        self.variant: str | None = None
        self.tabs: set[str] = set()  # text of every role="tab" element: site widgets, never guide text
        self._tab_depth = 0
        self._tab_text: list[str] = []
        self._tab_selected = False

    def _track_tab(self, tag: str, a: dict) -> None:
        if tag in self.void:
            return
        if self._tab_depth:
            self._tab_depth += 1
        elif a.get("role") == "tab":
            self._tab_depth, self._tab_text, self._tab_selected = 1, [], a.get("aria-selected") == "true"

    def _close_tab(self) -> None:
        self._tab_depth -= 1
        if self._tab_depth:
            return
        name = " ".join("".join(self._tab_text).split())
        if name:
            self.tabs.add(name)
            if self._tab_selected and self.variant is None:
                self.variant = name

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self._track_tab(tag, a)
        if tag in self.skip:
            self.ignored.append(tag)
        elif not self.ignored:
            if tag in self.blocks:
                self.parts.append("\n")
            elif tag == "img":
                alt = a.get("alt")
                if alt and alt.lower() not in ("item", "image", "icon"):
                    self.parts.append(f" {alt} ")

    def handle_endtag(self, tag):
        if self._tab_depth and tag not in self.void:
            self._close_tab()
        if self.ignored:
            if self.ignored[-1] == tag:
                self.ignored.pop()
        elif tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.ignored:
            if self._tab_depth:
                self._tab_text.append(data)
            self.parts.append(data)


def _sections(lines: list[str]) -> list[tuple[str, list[str]]] | None:
    """Split a Mobalytics page by its section headings, or None for any other page."""
    names = list(MOBALYTICS_SECTIONS)
    out: list[tuple[str, list[str]]] = []
    for line in lines:
        # Headings come in a fixed order: a later prose line equal to an earlier heading stays prose.
        later = names[names.index(out[-1][0]) + 1:] if out else names
        if line in later:
            out.append((line, []))
        elif out:
            out[-1][1].append(line)
    return out if out and out[0][0] == "Build Overview" else None


def _quest_rewards(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        if " — " in line:
            out.append(f"- {line}:")
        elif out:
            out[-1] += ("" if out[-1].endswith(":") else ";") + f" {line}"
        else:
            out.append(line)
    return out


def guide_sections(html: str) -> dict:
    """The guide's text as labelled sections, and the build variant tab the page was saved on."""
    if not isinstance(html, str) or len(html) > 8_000_000:
        raise ValueError("File HTML tối đa 8 MB.")
    parser = _GuideText()
    parser.feed(html)
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines() if line.strip()]
    found = _sections(lines)
    if found is None:
        sections = [("", lines)] if lines else []
    else:
        sections = []
        for name, body in found:
            label = MOBALYTICS_SECTIONS[name]
            body = [l for l in body if l not in parser.tabs and l not in _SITE_LINES]
            if name == "Passive Tree":
                body = [l for l in body if not _TREE_COUNTER.fullmatch(l)]
            elif name == "Quest Rewards":
                body = _quest_rewards(body)
            if label and body:
                sections.append((label, body))
    if not sections:
        raise ValueError("Không thấy nội dung trong HTML. Hãy dán phần chữ đã chọn trên trang guide.")
    return {"variant": parser.variant if found is not None else None, "sections": sections}


def format_sections(sections: list[tuple[str, list[str]]]) -> str:
    return "\n\n".join("\n".join(([f"■ {label}"] if label else []) + body) for label, body in sections if body)


def extract(html: str) -> str:
    return format_sections(guide_sections(html)["sections"])
