"""纯标准库生成排版规范的 .docx（无需第三方依赖，绿色版可用）。"""
from __future__ import annotations

import os
import re
import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _x(s) -> str:
    return escape(str(s or "").replace("\r\n", "\n").replace("\r", "\n"))


def _run(text: str, bold: bool = False, size: int = 22, color: str = "1F2937") -> str:
    rpr = (
        '<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/>'
        f'<w:b w:val="{1 if bold else 0}"/><w:color w:val="{color}"/>'
        f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr>'
    )
    parts = []
    for i, line in enumerate(str(text or "").split("\n")):
        if i:
            parts.append("<w:br/>")
        parts.append(f"<w:t xml:space=\"preserve\">{_x(line)}</w:t>")
    return f"<w:r>{rpr}{''.join(parts)}</w:r>"


def _p(text: str, *, bold: bool = False, size: int = 22, color: str = "1F2937",
       before: int = 0, after: int = 120, line: int = 360, align: str = "left",
       shading: str = "", border: bool = False, keep_next: bool = False, indent: int = 0) -> str:
    ppr = ["<w:pPr>"]
    if keep_next:
        ppr.append("<w:keepNext/>")
    ppr.append(f'<w:spacing w:before="{before}" w:after="{after}" w:line="{line}" w:lineRule="auto"/>')
    if indent:
        ppr.append(f'<w:ind w:left="{indent}"/>')
    if align != "left":
        ppr.append(f'<w:jc w:val="{align}"/>')
    if shading:
        ppr.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{shading}"/>')
    if border:
        ppr.append('<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="4" w:color="D6E4FF"/></w:pBdr>')
    ppr.append("</w:pPr>")
    return f"<w:p>{''.join(ppr)}{_run(text, bold=bold, size=size, color=color)}</w:p>"


def parse_draft(text: str) -> list[dict]:
    """把二创文案解析为结构化块，供 Word 与前端精排预览共用同一语义。"""
    raw = str(text or "").replace("\r\n", "\n").strip()
    if not raw:
        return []
    blocks: list[dict] = []
    sec_re = re.compile(r"^【([^】]{1,24})】\s*(.*)$")
    buf: list[str] = []

    def flush_body():
        if not buf:
            return
        joined = "\n".join(buf).strip()
        buf.clear()
        if not joined:
            return
        # 按空行或较长段落拆成自然口播段，避免整篇糊成一坨
        for chunk in re.split(r"\n\s*\n", joined):
            chunk = chunk.strip()
            if not chunk:
                continue
            lines = [l.strip() for l in chunk.split("\n") if l.strip()]
            if len(lines) >= 2 and all(re.match(r"^\d+[.、]\s*", l) for l in lines):
                for l in lines:
                    blocks.append({"type": "item", "text": re.sub(r"^\d+[.、]\s*", "", l)})
                continue
            for line in lines:
                if re.match(r"^\d+[.、]\s*", line):
                    blocks.append({"type": "item", "text": re.sub(r"^\d+[.、]\s*", "", line)})
                elif line.startswith("• "):
                    blocks.append({"type": "item", "text": line[2:].strip()})
                else:
                    blocks.append({"type": "p", "text": line})

    for line in raw.split("\n"):
        m = sec_re.match(line.strip())
        if m:
            flush_body()
            title, rest = m.group(1).strip(), m.group(2).strip()
            blocks.append({"type": "section", "title": title, "text": rest})
        else:
            buf.append(line)
    flush_body()
    return blocks


def _blocks_xml(blocks: list[dict], title: str = "") -> str:
    out = []
    if title:
        out.append(_p(title, bold=True, size=32, color="0F3B75", after=80, line=400))
        out.append(_p("拾影 · 集流 ｜ 二次创作稿", size=18, color="64748B", after=220, line=280))
    for b in blocks:
        t = b.get("type")
        text = str(b.get("text") or "")
        if t == "section":
            label = str(b.get("title") or "")
            full = f"【{label}】{text}" if label and text else (f"【{label}】" if label else text)
            out.append(_p(full, bold=True, size=24, color="1D4ED8", before=200, after=90,
                          line=320, shading="EEF4FF", border=True, keep_next=True))
        elif t == "item":
            out.append(_p("• " + text, size=22, after=90, line=340, indent=260))
        else:
            out.append(_p(text, size=22, after=110, line=360))
    return "".join(out)


def write_docx(path: str | Path, text: str = "", title: str = "二次创作稿",
               blocks: list[dict] | None = None) -> dict:
    """生成标准 OOXML .docx，返回文件路径与块数。"""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    blocks = blocks if blocks is not None else parse_draft(text)
    body = _blocks_xml(blocks, title)
    if not body:
        raise ValueError("文案内容为空，无法导出 Word")

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{_W_NS}">'
        '<w:docDefaults><w:rPrDefault><w:rPr>'
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/>'
        '<w:sz w:val="22"/><w:szCs w:val="22"/>'
        '</w:rPr></w:rPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/><w:qFormat/></w:style>'
        '</w:styles>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W_NS}"><w:body>{body}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1247" w:bottom="1134" w:left="1247" '
        'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
        '</w:body></w:document>'
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/document.xml", document)
    return {"file": str(out), "blocks": len(blocks), "size": out.stat().st_size}
