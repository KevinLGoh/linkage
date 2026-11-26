"""Other parsers' trees for the benchmark and the differential test (design section 11). lxml and BeautifulSoup do not
expose text positions, so theirs stay None rather than being estimated, and they are never imported by the product."""

from __future__ import annotations

from ...documents.blocks.tree import Element, Text, build_tree, decode

build_stdlib = build_tree


def build_lxml(raw: bytes) -> Element:
    import lxml.html
    _, encoding = decode(raw)
    parser = lxml.html.HTMLParser(encoding=encoding, huge_tree=True, recover=True)
    root = lxml.html.document_fromstring(raw, parser=parser)

    def convert(node) -> Element:
        element = Element(node.tag.lower(), {str(k).lower(): v for k, v in node.attrib.items()})
        if node.text:
            element.children.append(Text(node.text))
        for child in node:
            if isinstance(child.tag, str):
                element.children.append(convert(child))
            if child.tail:
                element.children.append(Text(child.tail))
        return element

    return Element("#root", children=[convert(root)])


def build_bs4(raw: bytes) -> Element:
    from bs4 import BeautifulSoup
    from bs4.element import CData, NavigableString, PreformattedString, Tag
    text, _ = decode(raw)
    soup = BeautifulSoup(text, "html.parser")

    def convert(node) -> Element:
        element = Element(getattr(node, "name", "#root").lower(),
                          {k: " ".join(v) if isinstance(v, list) else (v or "") for k, v in node.attrs.items()})
        for child in node.children:
            if isinstance(child, Tag):
                element.children.append(convert(child))
            elif isinstance(child, NavigableString) and (not isinstance(child, PreformattedString)
                                                         or isinstance(child, CData)):
                element.children.append(Text(str(child)))
        return element

    root = convert(soup)
    root.tag = "#root"
    return root


BUILDERS = {"stdlib": build_tree, "lxml": build_lxml, "bs4": build_bs4}
