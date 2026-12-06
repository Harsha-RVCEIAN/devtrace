"""
build_docx.py

Purpose:
    Produce report/DevTrace_Report.docx from "Report format.docx":
      - keeps the edited cover page, certificate and table of contents unchanged,
      - removes the sample (SIR) body and renders report/content.py in its place using
        the exact paragraph/run formatting of the format file (Times New Roman 12pt,
        1.5 spacing, Consolas inline code, bullet list numbering, dimmed E8EEF5 table
        header rows, bold-italic centred captions, page breaks before chapters),
      - fills the Page No. column of the table of contents from a LibreOffice render.

Usage:
    python3 report/build_docx.py
"""

import copy
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

import docx
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches

from content import BLOCKS

ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT.parent / "Report format.docx"
FIG = ROOT / "figures"
OUT = ROOT / "DevTrace_Report.docx"

TEXT_WIDTH_IN = 6.0      # 8.5in page - 1.5in left - 1in right margins
TABLE_WIDTH_TW = 8640    # same as the tables in the format file
W = nsdecls("w")

TNR = '<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:cs="Times New Roman"/>'
MONO = '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>'


# --------------------------------------------------------------------------- runs
def tokens(text: str):
    """Yield (text, bold, italic, code) from **bold** / *italic* / `code` markup."""
    bold = italic = False
    for part in re.split(r"(`[^`]+`)", text):
        if part.startswith("`") and part.endswith("`"):
            yield part[1:-1], bold, italic, True
            continue
        for piece in re.split(r"(\*\*|\*)", part):
            if piece == "**":
                bold = not bold
            elif piece == "*":
                italic = not italic
            elif piece:
                yield piece, bold, italic, False


def run_xml(text, bold=False, italic=False, code=False, size=24) -> str:
    props = MONO if code else TNR
    if bold:
        props += "<w:b/><w:bCs/>"
    if italic:
        props += "<w:i/><w:iCs/>"
    sz = max(size - 3, 16) if code else size
    props += f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
    return f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def runs(text, size=24, force_bold=False) -> str:
    return "".join(run_xml(t, b or force_bold, i, c, size) for t, b, i, c in tokens(text))


def para(ppr: str, content: str):
    return parse_xml(f"<w:p {W}><w:pPr>{ppr}</w:pPr>{content}</w:p>")


BODY_PPR = '<w:spacing w:line="360" w:lineRule="auto" w:before="0" w:after="120"/><w:jc w:val="both"/>'


# --------------------------------------------------------------------------- tables
def cell(text, width, header, first_col, last_col, last_row) -> str:
    dark, light = 'w:val="single" w:sz="6" w:space="0" w:color="334155"', \
                  'w:val="single" w:sz="4" w:space="0" w:color="94A3B8"'
    borders = (f'<w:top {dark if header else light}/>'
               f'<w:left {dark if first_col else light}/>'
               f'<w:bottom {dark if last_row else light}/>'
               f'<w:right {dark if last_col else light}/>')
    shd = '<w:shd w:val="clear" w:color="auto" w:fill="E8EEF5"/>' if header else ""
    return (f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:tcBorders>{borders}</w:tcBorders>{shd}'
            f'<w:vAlign w:val="center"/></w:tcPr><w:p><w:pPr><w:spacing w:line="259" w:lineRule="auto" '
            f'w:before="20" w:after="20"/></w:pPr>{runs(text, 21, header)}</w:p></w:tc>')


def table(widths, header, rows):
    total = sum(widths)
    tw = [round(TABLE_WIDTH_TW * w / total) for w in widths]
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in tw)
    xml = [f'<w:tbl {W}><w:tblPr><w:tblW w:w="{TABLE_WIDTH_TW}" w:type="dxa"/><w:jc w:val="center"/>'
           '<w:tblLayout w:type="fixed"/><w:tblCellMar><w:top w:w="70" w:type="dxa"/><w:left w:w="100" '
           'w:type="dxa"/><w:bottom w:w="70" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>'
           f'<w:tblLook w:val="04A0"/></w:tblPr><w:tblGrid>{grid}</w:tblGrid>']
    all_rows = [header] + rows
    for ri, row in enumerate(all_rows):
        is_header = ri == 0
        trpr = '<w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>' if is_header else '<w:trPr><w:cantSplit/></w:trPr>'
        cells = "".join(cell(c, tw[ci], is_header, ci == 0, ci == len(row) - 1, ri == len(all_rows) - 1)
                        for ci, c in enumerate(row))
        xml.append(f"<w:tr>{trpr}{cells}</w:tr>")
    xml.append("</w:tbl>")
    return parse_xml("".join(xml))


def set_page_borders(front_sect, body_sect) -> None:
    """Border only on the front matter (cover, certificate, TOC).

    The chapter section keeps its header/footer rules and drops the box.
    The front border is measured from the page edge (24 pt in) and drawn at
    1.5 pt, so it is larger and heavier than the template's text-hugging 1 pt box.
    """
    old = body_sect.find(qn("w:pgBorders"))
    if old is not None:
        body_sect.remove(old)
    old = front_sect.find(qn("w:pgBorders"))
    side = '<w:{0} w:val="single" w:sz="12" w:space="24" w:color="000000"/>'
    new = parse_xml(f'<w:pgBorders {W} w:display="allPages" w:offsetFrom="page">'
                    + "".join(side.format(s) for s in ("top", "left", "bottom", "right"))
                    + '</w:pgBorders>')
    old.addprevious(new)
    front_sect.remove(old)


# --------------------------------------------------------------------------- build
def split_chapter(heading: str) -> tuple[str, str]:
    """"Chapter 6 – Results" -> ("Chapter 6", "Results"); unnumbered headings -> ("", heading)."""
    if " – " in heading:
        num, title = heading.split(" – ", 1)
        return num, title
    return "", heading


def set_cell_text(cell, text: str) -> None:
    """Put `text` in the first run of a table cell and blank the others (keeps the cell's formatting)."""
    runs_text = [t for t in cell.iter(qn("w:t")) if t.text.strip()]
    runs_text[0].text = text
    for t in runs_text[1:]:
        t.text = ""


def update_toc_rows(toc) -> None:
    """Make the template's table of contents match the chapters in content.py.

    The format file lists chapters 1-5, Conclusion, References and Appendix. We add the
    Results and Discussion chapter as 6 (Conclusion moves to 7), and References and the
    Appendix lose their numbers.
    """
    rows = toc.findall(qn("w:tr"))
    by_title = {"".join(t.text for t in r.findall(qn("w:tc"))[1].iter(qn("w:t"))).strip(): r for r in rows}
    conclusion = by_title["Conclusion"]
    results = copy.deepcopy(conclusion)
    conclusion.addprevious(results)
    set_cell_text(results.findall(qn("w:tc"))[1], "Results and Discussion")
    set_cell_text(conclusion.findall(qn("w:tc"))[0], "7.")
    for title, row in by_title.items():
        if title.startswith("References") or title.startswith("Appendix"):
            set_cell_text(row.findall(qn("w:tc"))[0], " ")


def build(toc_pages=None) -> Path:
    d = docx.Document(TEMPLATE)
    body = d.element.body
    children = list(body.iterchildren())
    # The first section (cover, certificate, TOC) ends with a paragraph carrying <w:sectPr>.
    split = next(i for i, el in enumerate(children)
                 if el.tag == qn("w:p") and el.find(qn("w:pPr")) is not None
                 and el.find(qn("w:pPr")).find(qn("w:sectPr")) is not None)
    for el in children[split + 1:-1]:   # keep the final body <w:sectPr>
        body.remove(el)
    set_page_borders(children[split].find(qn("w:pPr")).find(qn("w:sectPr")), children[-1])

    def add(el):
        body.insert(len(body) - 1, el)

    first_chapter = True
    for b in BLOCKS:
        kind = b[0]
        if kind == "chapter":
            if not first_chapter:
                add(para("", '<w:r><w:br w:type="page"/></w:r>'))
            first_chapter = False
            num, title = split_chapter(b[1])
            if num:
                add(para('<w:keepNext/><w:spacing w:line="360" w:lineRule="auto" w:before="0" w:after="0"/>'
                         '<w:jc w:val="center"/>', run_xml(num.upper(), size=32)))
            add(para('<w:keepNext/><w:spacing w:line="360" w:lineRule="auto" w:before="0" w:after="200"/>'
                     '<w:jc w:val="center"/>', run_xml(title.upper(), size=32)))
        elif kind == "intro":
            add(para(BODY_PPR, runs(b[1])))
        elif kind == "section":
            if len(b) > 2 and b[2]:
                add(para("", '<w:r><w:br w:type="page"/></w:r>'))
            add(para('<w:keepNext/><w:spacing w:line="360" w:lineRule="auto" w:before="200" w:after="100"/>',
                     runs(b[1], 28, True)))
        elif kind == "module":
            add(para('<w:keepNext/><w:spacing w:line="360" w:lineRule="auto" w:before="140" w:after="60"/>',
                     runs(b[1], 24, True)))
        elif kind == "para":
            add(para(BODY_PPR, runs(b[1])))
        elif kind == "bullets":
            for item in b[1]:
                add(para('<w:pStyle w:val="ListParagraph"/><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/>'
                         '</w:numPr><w:spacing w:line="360" w:lineRule="auto" w:before="0" w:after="80"/>'
                         '<w:contextualSpacing/><w:jc w:val="both"/>', runs(item)))
        elif kind == "figure":
            p = d.add_paragraph()          # python-docx inserts before the final sectPr
            p.add_run().add_picture(str(FIG / b[1]), width=Inches(TEXT_WIDTH_IN * b[3]))
            p._p.insert(0, parse_xml(f'<w:pPr {W}><w:keepNext/><w:spacing w:line="240" w:lineRule="auto" '
                                     'w:before="120" w:after="60"/><w:jc w:val="center"/></w:pPr>'))
            add(para('<w:spacing w:line="276" w:lineRule="auto" w:before="40" w:after="140"/><w:jc w:val="center"/>',
                     "".join(run_xml(t, True, True, c, 24) for t, _, _, c in tokens(b[2]))))
        elif kind == "table":
            add(para('<w:keepNext/><w:spacing w:line="276" w:lineRule="auto" w:before="120" w:after="80"/>'
                     '<w:jc w:val="center"/>', "".join(run_xml(t, True, True, c, 24) for t, _, _, c in tokens(b[4]))))
            add(table(b[1], b[2], b[3]))
            add(para('<w:spacing w:before="0" w:after="60"/>', ""))
        elif kind == "ref":
            add(para(BODY_PPR, run_xml(f"[{b[1]}]", bold=True) + run_xml(" ") + runs(b[2])))

    update_toc_rows(body.find(qn("w:tbl")))
    if toc_pages:
        toc = body.find(qn("w:tbl"))
        for row, pages in zip(toc.findall(qn("w:tr"))[1:], toc_pages):
            last_cell = row.findall(qn("w:tc"))[-1]
            texts = last_cell.iter(qn("w:t"))
            first = next(texts)
            first.text = pages
            for t in texts:
                t.text = ""
    d.save(OUT)
    return OUT


def page_ranges(docx_path: Path) -> list[str]:
    """Render with LibreOffice and compute the body page range of every chapter."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", tmp, str(docx_path)],
                       check=True, capture_output=True)
        pdf = Path(tmp) / (docx_path.stem + ".pdf")
        n = int(re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(pdf)], capture_output=True,
                                                             text=True).stdout).group(1))
        pages = [subprocess.run(["pdftotext", "-layout", "-f", str(i), "-l", str(i), str(pdf), "-"],
                                capture_output=True, text=True).stdout for i in range(1, n + 1)]
    chapters = [b[1] for b in BLOCKS if b[0] == "chapter"]
    starts = []
    for title in chapters:
        idx = next(i for i, txt in enumerate(pages)
                   if any(line.strip() == (split_chapter(title)[0] or title).upper() for line in txt.splitlines())
                   and "Table of contents" not in txt)
        starts.append(idx)
    offset = starts[0]   # body numbering restarts at 1 on "1. Introduction"
    ends = [s - 1 for s in starts[1:]] + [n - 1]
    return [f"{s - offset + 1}" if e <= s else f"{s - offset + 1}-{e - offset + 1}"
            for s, e in zip(starts, ends)]


def main() -> None:
    build()
    toc = page_ranges(OUT)
    build(toc)
    print("TOC pages:", toc)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
