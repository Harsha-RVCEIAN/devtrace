"""
build_latex.py

Purpose:
    Render report/content.py into report/latex/report.tex, following the layout of
    "Report format.docx" (cover page, certificate, table of contents, Times 12pt,
    1.5 line spacing, page border, running header/footer, tables with a dimmed
    E8EEF5 header row), then compile it to report/DevTrace_Report.pdf.

Usage:
    python3 report/build_latex.py
"""

import re
import shutil
import subprocess
from pathlib import Path

from content import BLOCKS, PROJECT_TITLE

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "latex"
FIG = ROOT / "figures"

TEX_SPECIALS = {
    "\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
    "_": r"\_\allowbreak{}", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    "<": r"\textless{}", ">": r"\textgreater{}",
}


def esc(text: str) -> str:
    out = "".join(TEX_SPECIALS.get(ch, ch) for ch in text)
    out = out.replace(r"\textgreater{}=", r"$\geq$").replace(r"\textless{}=", r"$\leq$")
    out = out.replace("-" + r"\textgreater{}", r"$\rightarrow$")
    return out.replace('"', "''").replace("''", "''")


def esc_code(text: str) -> str:
    """Escape inline code and allow line breaks after _ / , . ( so long identifiers wrap."""
    out = []
    for ch in text:
        out.append(TEX_SPECIALS.get(ch, ch))
        if ch in "_/,.(":
            out.append(r"\allowbreak{}")
    return "".join(out).replace("-" + r"\textgreater{}", r"$\rightarrow$")


def inline(text: str) -> str:
    """Convert **bold**, *italic* and `code` markup to LaTeX (bold/italic may span code)."""
    parts = re.split(r"(`[^`]+`)", text)
    result = []
    for part in parts:
        if part.startswith("`") and part.endswith("`"):
            result.append(r"\code{" + esc_code(part[1:-1]) + "}")
        else:
            part = part.replace("**", "\x01").replace("*", "\x02")
            result.append(esc(part))
    out = "".join(result)
    for marker, cmd in (("\x01", r"\textbf{"), ("\x02", r"\textit{")):
        pieces = out.split(marker)
        out = pieces[0]
        for i, piece in enumerate(pieces[1:]):
            out += (cmd if i % 2 == 0 else "}") + piece
    out = re.sub(r"''(.+?)''", r"``\1''", out)
    return out


PREAMBLE = r"""
\documentclass[12pt,a4paper]{article}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{newtxtext}
\usepackage[varqu]{inconsolata}
\usepackage[a4paper,left=1.5in,right=1in,top=1in,bottom=1in,headheight=16pt,headsep=14pt,footskip=28pt,includehead,includefoot]{geometry}
\usepackage{graphicx,xcolor,colortbl,tabularx,array,setspace,enumitem,fancyhdr,eso-pic,refcount,caption,needspace,ragged2e,float,longtable}
\usepackage[hidelinks]{hyperref}
\definecolor{hdrfill}{HTML}{E8EEF5}
\definecolor{rule}{HTML}{94A3B8}
\newcommand{\code}[1]{{\ttfamily\small #1}}
\setstretch{1.5}
\setlength{\parindent}{0pt}\setlength{\JustifyingParindent}{0pt}
\setlength{\parskip}{6pt}
\sloppy
\setlist[itemize]{leftmargin=0.25in,itemsep=2pt,topsep=2pt,parsep=0pt,label=\textbullet}
\captionsetup{labelformat=empty,font={bf,it},skip=4pt}
% page border only on the front matter (cover, certificate, TOC): 1.5pt, 24pt in from the page edge
\newif\ifpageborder \pageborderfalse
\AddToShipoutPictureBG{\ifpageborder\AtPageLowerLeft{\setlength{\fboxrule}{1.5pt}\put(24pt,24pt){\framebox(\dimexpr\paperwidth-48pt\relax,\dimexpr\paperheight-48pt\relax){}}}\fi}
\pagestyle{fancy}
\fancyhf{}
\fancyhead[L]{\normalsize """ + PROJECT_TITLE + r"""}
\fancyhead[R]{\normalsize 2026-27}
\fancyfoot[L]{\normalsize Department of CSE(AIML), RVCE}
\fancyfoot[R]{\normalsize\thepage}
\renewcommand{\headrulewidth}{0.6pt}
\renewcommand{\footrulewidth}{0.6pt}
\newcommand{\chapterhead}[3]{\clearpage\phantomsection\label{#3}{\centering\fontsize{16}{24}\selectfont #1\\ #2\par}\vspace{10pt}}
\newcommand{\plainchapterhead}[2]{\clearpage\phantomsection\label{#2}{\centering\fontsize{16}{24}\selectfont #1\par}\vspace{10pt}}
\newcommand{\tablecaption}[1]{\Needspace{6\baselineskip}\vspace{4pt}{\centering\bfseries\itshape #1\par}}
\newcommand{\sectionhead}[1]{\Needspace{5\baselineskip}\vspace{6pt}{\fontsize{14}{18}\selectfont\bfseries #1\par}}
\newcommand{\modulehead}[1]{\Needspace{4\baselineskip}\vspace{3pt}{\bfseries #1\par}}
% page range "a-b" for the table of contents
\newcommand{\prange}[2]{\getpagerefnumber{#1}\ifnum\numexpr\getpagerefnumber{#2}-1\relax>\getpagerefnumber{#1}\relax-\the\numexpr\getpagerefnumber{#2}-1\relax\fi}
\begin{document}
\pagebordertrue
"""

COVER = r"""
\pagestyle{empty}
\begin{center}
\setstretch{1.0}\setlength{\parskip}{0pt}
{\fontsize{18}{22}\selectfont\bfseries RV COLLEGE OF ENGINEERING\textsuperscript{\textregistered}\\ BENGALURU-560059\par}
{\fontsize{14}{17}\selectfont (Autonomous Institution Affiliated to VTU, Belagavi)\par}
\vspace{12pt}
{\fontsize{14}{17}\selectfont\bfseries DEPARTMENT OF COMPUTER SCIENCE (ARTIFICIAL\\ INTELLIGENCE AND MACHINE LEARNING)\par}
\vspace{8pt}
\includegraphics[width=0.96in]{rvce_logo_cover.png}\par
\vspace{8pt}
{\fontsize{18}{22}\selectfont\bfseries """ + PROJECT_TITLE + r"""\par}
\vspace{6pt}
{\fontsize{14}{17}\selectfont\bfseries\itshape Project Report\par}
\vspace{10pt}
{\fontsize{14}{17}\selectfont\bfseries\itshape Submitted by\par}
\vspace{10pt}
{\fontsize{14}{17}\selectfont\bfseries
\begin{tabular}{@{}l@{\hspace{0.9in}}l@{}}
ADITHYA PARAMESWARAN & USN 1RV24CI012\\
ARYAN HEGDE & USN 1RV24CI024\\
HARSHA K S & USN 1RV24CI038\\
\end{tabular}\par}
\vspace{12pt}
{\fontsize{14}{17}\selectfont\bfseries\itshape in partial fulfillment for the requirement of 5\textsuperscript{th} Semester\par}
\vspace{12pt}
{\fontsize{14}{17}\selectfont\bfseries\itshape DBMS Laboratory (CD252IA)\par}
\vspace{12pt}
{\fontsize{14}{17}\selectfont\bfseries Under the Guidance of\par}
\vspace{12pt}
{\fontsize{14}{17}\selectfont\bfseries Prof. Harshitha V\\ Assistant Professor\\ Department of CSE(AIML)\\ RV College of Engineering\\ Bengaluru-59\par}
\vfill
{\fontsize{14}{17}\selectfont\bfseries Academic Year\\[4pt] 2026 - 2027\par}
\end{center}
\clearpage
\begin{center}
\setstretch{1.0}\setlength{\parskip}{0pt}
{\fontsize{14}{17}\selectfont\bfseries RV COLLEGE OF ENGINEERING\textsuperscript{\textregistered}, BENGALURU -- 560059\\ (Autonomous Institution Affiliated to VTU, Belagavi)\par}
\vspace{14pt}
{\fontsize{16}{19}\selectfont\bfseries DEPARTMENT OF ARTIFICIAL INTELLIGENCE AND\\ MACHINE LEARNING\par}
\vspace{10pt}
\includegraphics[width=1.06in]{rvce_logo_cert.png}\par
\vspace{10pt}
{\fontsize{16}{19}\selectfont\bfseries CERTIFICATE\par}
\end{center}
{\fontsize{13}{17}\selectfont\justifying
Certified that the project work titled \textbf{`""" + PROJECT_TITLE + r"""'} is carried out by \textbf{ADITHYA PARAMESWARAN (1RV24CI012), ARYAN HEGDE (1RV24CI024), HARSHA K S(1RV24CI038)} who are bonafide students of RV College of Engineering, Bengaluru, in partial fulfillment of the curriculum requirement of 5\textsuperscript{th} Semester Database Management Systems Laboratory Mini Project during the academic year \textbf{2026-2027}. It is certified that all corrections/suggestions indicated for the Internal Assessment have been incorporated in the report. The report has been approved as it satisfies the academic requirements in all respect laboratory mini-project work prescribed by the institution.\par}
\vspace{18pt}
{\setstretch{1.0}\setlength{\parskip}{2pt}\bfseries
\begin{tabular*}{\textwidth}{@{}l@{\extracolsep{\fill}}r@{}}
Signature of Faculty In-charge & Head of the Department\\
 & Dept. of CSE, RVCE\\
\end{tabular*}\par
\vspace{12pt}
\underline{External Examination}\par
\vspace{6pt}
\begin{tabular*}{\textwidth}{@{}l@{\extracolsep{\fill}}r@{}}
Name of Examiners & Signature with date\\[6pt]
1 & \\[6pt]
2 & \\
\end{tabular*}\par}
\clearpage
"""


def split_chapter(heading: str) -> tuple[str, str]:
    """"Chapter 6 – Results" -> ("Chapter 6", "Results"); unnumbered headings -> ("", heading)."""
    if " – " in heading:
        num, title = heading.split(" – ", 1)
        return num, title
    return "", heading


def toc() -> str:
    chapters = [b[1] for b in BLOCKS if b[0] == "chapter"]
    sections: dict[int, list[str]] = {}
    ci = -1
    for b in BLOCKS:
        if b[0] == "chapter":
            ci += 1
        elif b[0] == "section" and split_chapter(chapters[ci])[0] in ("Chapter 1", "Chapter 2", "Chapter 4"):
            sections.setdefault(ci, []).append(b[1])
    rows = []
    for i, ch in enumerate(chapters):
        num, title = split_chapter(ch)
        num = num.split()[1] + "." if num else ""
        lines = [esc(title)] + [esc(s) for s in sections.get(i, [])]
        rng = rf"\prange{{ch{i}}}{{ch{i + 1}}}"
        rows.append(rf"{num} & \begin{{tabular}}[t]{{@{{}}l@{{}}}}{' \\\\ '.join(lines)}\end{{tabular}} & {rng} \\[8pt]")
    return (r"""
\begin{center}{\fontsize{20}{24}\selectfont\bfseries Table of contents\par}\end{center}
\vspace{16pt}
{\setstretch{1.2}
\begin{tabularx}{\textwidth}{@{}p{0.6in}X>{\centering\arraybackslash}p{0.8in}@{}}
\textbf{Sl.No} & \centering\textbf{Particulars} & \textbf{Page No.}\\[10pt]
""" + "\n".join(rows) + r"""
\end{tabularx}\par}
\clearpage
\pageborderfalse
\pagestyle{fancy}
\setcounter{page}{1}
""")


def table(widths, header, rows, caption) -> str:
    total = sum(widths)
    cols = "|".join(rf">{{\raggedright\arraybackslash}}p{{{w / total:.3f}\dimexpr\textwidth-{2 * len(widths)}\tabcolsep-{len(widths) + 1}\arrayrulewidth\relax}}" for w in widths)
    lines = [rf"\tablecaption{{{inline(caption)}}}", r"{\small\setstretch{1.05}\arrayrulecolor{rule}\setlength{\tabcolsep}{4pt}",
             r"\setlength{\LTpre}{2pt}\setlength{\LTpost}{2pt}\begin{longtable}{|" + cols + "|}", r"\hline",
             r"\rowcolor{hdrfill}" + " & ".join(r"\textbf{" + inline(h) + "}" for h in header) + r" \\ \hline\endhead"]
    for r in rows:
        lines.append(" & ".join(inline(c) for c in r) + r" \\ \hline")
    lines.append(r"\end{longtable}\par}\vspace{4pt}")
    return "\n".join(lines)


def figure(name, caption, width) -> str:
    return (r"\begin{figure}[H]\centering"
            rf"\includegraphics[width={width}\textwidth,height=0.62\textheight,keepaspectratio]{{{name}}}"
            rf"\caption{{{inline(caption)}}}\end{{figure}}")


def body() -> str:
    out, ci = [], -1
    for b in BLOCKS:
        kind = b[0]
        if kind == "chapter":
            ci += 1
            num, title = split_chapter(b[1])
            if num:
                out.append(rf"\chapterhead{{{inline(num.upper())}}}{{{inline(title.upper())}}}{{ch{ci}}}")
            else:
                out.append(rf"\plainchapterhead{{{inline(title.upper())}}}{{ch{ci}}}")
        elif kind == "intro":
            out.append(r"{\justifying " + inline(b[1]) + r"\par}")
        elif kind == "section":
            if len(b) > 2 and b[2]:
                out.append(r"\clearpage")
            out.append(rf"\sectionhead{{{inline(b[1])}}}")
        elif kind == "module":
            out.append(rf"\modulehead{{{inline(b[1])}}}")
        elif kind == "para":
            out.append(r"{\justifying " + inline(b[1]) + r"\par}")
        elif kind == "bullets":
            items = "\n".join(r"\item " + inline(t) for t in b[1])
            out.append(r"{\justifying\begin{itemize}" + items + r"\end{itemize}\par}")
        elif kind == "figure":
            out.append(figure(b[1], b[2], b[3]))
        elif kind == "table":
            out.append(table(b[1], b[2], b[3], b[4]))
        elif kind == "ref":
            out.append(r"{\justifying\hangindent=0.45in\hangafter=1\textbf{[" + str(b[1]) + r"]} "
                       + inline(b[2]) + r"\par}")
    out.append(rf"\clearpage\phantomsection\label{{ch{ci + 1}}}")
    return "\n\n".join(out)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for f in FIG.iterdir():
        shutil.copy(f, OUT / f.name)
    tex = PREAMBLE + COVER + toc() + body() + "\n\\end{document}\n"
    # The sentinel label after the last page must not produce an empty page.
    tex = tex.replace(rf"\clearpage\phantomsection\label{{ch{sum(1 for b in BLOCKS if b[0] == 'chapter')}}}",
                      r"\label{chend}\renewcommand{\thepage}{\arabic{page}}")
    n = sum(1 for b in BLOCKS if b[0] == "chapter")
    tex = tex.replace(rf"\prange{{ch{n - 1}}}{{ch{n}}}", rf"\getpagerefnumber{{ch{n - 1}}}-\getpagerefnumber{{chend}}")
    (OUT / "report.tex").write_text(tex, encoding="utf-8")
    for _ in range(3):
        r = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "report.tex"],
                           cwd=OUT, capture_output=True, text=True, errors="replace")
        if r.returncode != 0:
            print(r.stdout[-3000:])
            raise SystemExit("pdflatex failed")
    shutil.copy(OUT / "report.pdf", ROOT / "DevTrace_Report.pdf")
    print("wrote", ROOT / "DevTrace_Report.pdf")


if __name__ == "__main__":
    main()
