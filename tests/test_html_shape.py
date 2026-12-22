"""The shape of the HTML page: sound markup, nothing that loads or runs."""

import re
from datetime import timedelta
from html.parser import HTMLParser

import pytest

from test_html import START, page, record, write

VOID = {"meta", "link", "br"}
POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"


class Shape(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.stack, self.ids, self.links, self.headings = [], [], [], []
        self.tables, self.bad, self.policy, self.src_text = [], [], None, ""
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "form", "button", "img", "iframe") or "src" in a:
            self.bad.append(tag)
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "a":
            self.links.append(a["href"])
        if tag == "link" and not a["href"].startswith("data:image/svg+xml,"):
            self.bad.append(a["href"])
        if a.get("http-equiv") == "Content-Security-Policy":
            self.policy = a["content"]
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append(int(tag[1]))
        if tag == "table":
            self.tables.append({"caption": False, "scopes": []})
        if tag == "caption":
            self.tables[-1]["caption"] = True
        if tag == "th":
            self.tables[-1]["scopes"].append(a.get("scope"))
        if tag not in VOID:
            self.stack.append((tag, a.get("class")))

    def handle_endtag(self, tag):
        assert self.stack and self.stack[-1][0] == tag, (tag, self.stack[-3:])
        self.stack.pop()


def pages(tmp_path):
    write(tmp_path / "empty", [])
    yield page(tmp_path / "empty")
    write(tmp_path / "out", [record(1)])
    yield page(tmp_path / "out", "--since", "2026-12-01")
    records = [
        record(n, START + timedelta(days=n), agent=f"a{n}",
               model="m-new" if n % 4 == 0 else "m-split",
               cache_write_tokens=100, call_id=None if n == 1 else f"c{n}")
        for n in range(12)
    ]
    write(tmp_path / "full", records, {("agent", "a1"): "1", ("agent", "a4"): "1"})
    yield page(tmp_path / "full", as_of="2027-01-01T00:00:00Z")


def test_shape(tmp_path):
    for text in pages(tmp_path):
        assert text.startswith('<!doctype html>\n<html lang="en">')
        shape = Shape(text)
        assert shape.stack == [] and shape.bad == []
        assert len(shape.ids) == len(set(shape.ids))
        assert all(h.startswith("#") and h[1:] in shape.ids for h in shape.links)
        assert shape.headings.count(1) == 1 and shape.headings[0] == 1
        assert all(b - a <= 1 for a, b in zip(shape.headings, shape.headings[1:]))
        for table in shape.tables:
            assert table["caption"]
            assert table["scopes"] and set(table["scopes"]) <= {"col", "row"}
        assert shape.policy == POLICY
        for box in re.findall(r'<div class="x(?: [a-z ]+)?"[^>]*>', text):
            assert 'tabindex="0"' in box and 'role="region"' in box
            name = re.search(r'aria-label="([^"]*)"', box).group(1)
            assert name.endswith(", table")
            assert f">{name}</h2>" not in text


def test_web_addresses_are_only_the_icon_and_price_sources(tmp_path):
    for text in pages(tmp_path):
        rest = re.sub(r'<span class="src"><bdi>.*?</bdi></span>', "", text)
        rest = rest.replace("xmlns='http://www.w3.org/2000/svg'", "")
        assert "http://" not in rest and "https://" not in rest
        assert "@import" not in text and "url(" not in text


def test_every_colour_comes_from_a_property(tmp_path):
    text = next(iter(pages(tmp_path)))
    style = text.split("<style>")[1].split("</style>")[0]
    rules = re.sub(r"--[a-z]+:#[0-9a-f]{6}", "", style)
    assert not re.search(r"#[0-9a-fA-F]{3}|rgb|hsl", rules)
    named = r"(?<![-\w])(white|black|red|green|blue|gr[ae]y|orange|transparent|currentcolor)(?![-\w(])"
    for value in re.findall(r"(?:color|background|border[-a-z]*):([^;}]*)", rules):
        assert not re.search(named, value.replace("var(--grey)", ""), re.I), value


@pytest.mark.parametrize("name", [
    "--ground", "--card", "--text", "--muted", "--bar", "--link", "--stop",
    "--warn", "--grey", "--line",
])
def test_each_property_has_a_light_and_a_dark_value(tmp_path, name):
    write(tmp_path, [])
    text = page(tmp_path)
    assert len(re.findall(name + r":#[0-9a-f]{6}", text)) == 3  # light, dark, print


def test_no_text_is_smaller_than_14_px(tmp_path):
    for text in pages(tmp_path):
        style = text.split("<style>")[1].split("</style>")[0]
        given = re.findall(r"font-size:([^;}]*)", style)
        assert given and all(re.fullmatch(r"[0-9]+px", size) for size in given)
        short = re.findall(r"font:([0-9]+)px", style)
        assert min(int(s.removesuffix("px")) for s in given + short) == 14
        assert ".note{display:block;font-size:14px" in style
        assert style.count(".note{") == 1
        # A small tag is only used in a card figure, which has its own size.
        assert ".fig small{font-size:16px}" in style
        assert text.count("<small>") == len(re.findall(r'class="fig">[^<]*<small>', text))
        assert "<sub>" not in text and "<sup>" not in text
