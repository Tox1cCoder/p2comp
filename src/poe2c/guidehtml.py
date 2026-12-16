"""Convert a saved guide page to editable plain text without loading web resources."""

from html.parser import HTMLParser


class _GuideText(HTMLParser):
    skip = {"head", "script", "style", "noscript", "template", "svg", "iframe", "nav", "footer", "button"}
    blocks = {"p", "div", "br", "li", "article", "section", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "hr"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.ignored: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.skip:
            self.ignored.append(tag)
        elif not self.ignored:
            if tag in self.blocks:
                self.parts.append("\n")
            elif tag == "img":
                alt = dict(attrs).get("alt")
                if alt and alt.lower() not in ("item", "image", "icon"):
                    self.parts.append(f" {alt} ")

    def handle_endtag(self, tag):
        if self.ignored:
            if self.ignored[-1] == tag:
                self.ignored.pop()
        elif tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def extract(html: str) -> str:
    if not isinstance(html, str) or len(html) > 8_000_000:
        raise ValueError("File HTML tối đa 8 MB.")
    parser = _GuideText()
    parser.feed(html)
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines() if line.strip()]
    # A saved Mobalytics page can contain the site menu before the actual guide.
    if "Build Overview" in lines:
        lines = lines[lines.index("Build Overview"):]
    text = "\n".join(lines)
    if not text:
        raise ValueError("Không thấy nội dung trong HTML. Hãy dán phần chữ đã chọn trên trang guide.")
    return text
