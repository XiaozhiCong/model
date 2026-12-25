"""极简 .xlsx 写入器（仅标准库：zipfile + XML），支持样式、合并单元格、列宽、冻结窗格。

字符串一律以 inlineStr 写入，不会被 Excel 当作公式执行。
"""
import io
import re
import zipfile
from datetime import date
from xml.sax.saxutils import escape, quoteattr

_XML_BAD = re.compile("[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_SHEET_BAD = re.compile(r"[\[\]:*?/\\]")
_EPOCH = date(1899, 12, 30)
MAX_CELL_CHARS = 32767
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DATE_FMT_ID = 164


def col_letter(i):
    """0 基列号 -> A, B, ..., AA。"""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _clean(text):
    return _XML_BAD.sub("", str(text))[:MAX_CELL_CHARS]


def _rgb(c):
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", c):
        raise ValueError(f"无效颜色: {c!r}")
    return "FF" + c.lstrip("#").upper()


class Sheet:
    def __init__(self, name):
        name = _SHEET_BAD.sub("_", name).strip("'")[:31] or "Sheet"
        self.name = name
        self.cells = {}      # (row, col) -> (value, style)
        self.widths = {}     # col -> width
        self.merges = []
        self.freeze = None   # (行数, 列数)

    def set(self, row, col, value=None, style=0):
        self.cells[(row, col)] = (value, style)

    def merge(self, r1, c1, r2, c2):
        self.merges.append((r1, c1, r2, c2))

    def _xml(self):
        out = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{NS}">']
        if self.freeze and (self.freeze[0] or self.freeze[1]):
            fr, fc = self.freeze
            top_left = f"{col_letter(fc)}{fr + 1}"
            pane = "bottomRight" if fr and fc else ("bottomLeft" if fr else "topRight")
            attrs = (f' xSplit="{fc}"' if fc else "") + (f' ySplit="{fr}"' if fr else "")
            out.append(f'<sheetViews><sheetView workbookViewId="0"><pane{attrs} topLeftCell="{top_left}" '
                       f'activePane="{pane}" state="frozen"/></sheetView></sheetViews>')
        else:
            out.append('<sheetViews><sheetView workbookViewId="0"/></sheetViews>')
        out.append('<sheetFormatPr defaultRowHeight="15"/>')
        if self.widths:
            out.append("<cols>" + "".join(
                f'<col min="{c + 1}" max="{c + 1}" width="{w}" customWidth="1"/>'
                for c, w in sorted(self.widths.items())) + "</cols>")
        out.append("<sheetData>")
        rows = {}
        for (r, c), cell in self.cells.items():
            rows.setdefault(r, {})[c] = cell
        for r in sorted(rows):
            out.append(f'<row r="{r + 1}">')
            for c in sorted(rows[r]):
                value, style = rows[r][c]
                ref = f"{col_letter(c)}{r + 1}"
                s = f' s="{style}"' if style else ""
                if value is None or value == "":
                    out.append(f'<c r="{ref}"{s}/>')
                elif isinstance(value, bool):
                    out.append(f'<c r="{ref}"{s} t="b"><v>{int(value)}</v></c>')
                elif isinstance(value, (int, float)):
                    out.append(f'<c r="{ref}"{s}><v>{value}</v></c>')
                elif isinstance(value, date):
                    out.append(f'<c r="{ref}"{s}><v>{(value - _EPOCH).days}</v></c>')
                else:
                    out.append(f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">'
                               f"{escape(_clean(value))}</t></is></c>")
            out.append("</row>")
        out.append("</sheetData>")
        if self.merges:
            out.append(f'<mergeCells count="{len(self.merges)}">' + "".join(
                f'<mergeCell ref="{col_letter(c1)}{r1 + 1}:{col_letter(c2)}{r2 + 1}"/>'
                for r1, c1, r2, c2 in self.merges) + "</mergeCells>")
        out.append("</worksheet>")
        return "".join(out)


class Workbook:
    def __init__(self):
        self.sheets = []
        self._styles = [(False, None, None, False, None, False)]   # 0 号为默认样式

    def sheet(self, name):
        names = {s.name.lower() for s in self.sheets}
        ws = Sheet(name)
        base, n = ws.name, 2
        while ws.name.lower() in names:      # Excel 要求工作表名不重复
            ws.name = f"{base[:28]}_{n}"
            n += 1
        self.sheets.append(ws)
        return ws

    def style(self, bold=False, color=None, fill=None, border=False, align=None, date=False):
        key = (bold, color, fill, border, align, date)
        if key not in self._styles:
            self._styles.append(key)
        return self._styles.index(key)

    def _styles_xml(self):
        fonts, fills = [(False, None)], [None]
        for bold, color, fill, *_ in self._styles:
            if (bold, color) not in fonts:
                fonts.append((bold, color))
            if fill not in fills:
                fills.append(fill)
        font_xml = "".join(
            "<font>" + ("<b/>" if b else "") + "<sz val=\"11\"/>"
            + (f'<color rgb="{_rgb(c)}"/>' if c else "") + "<name val=\"Calibri\"/></font>" for b, c in fonts)
        fill_xml = '<fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
        fill_xml += "".join(
            f'<fill><patternFill patternType="solid"><fgColor rgb="{_rgb(f)}"/><bgColor indexed="64"/></patternFill></fill>'
            for f in fills[1:])
        edge = '<{0} style="thin"><color rgb="FFCBD5E1"/></{0}>'
        border_xml = ("<border><left/><right/><top/><bottom/><diagonal/></border><border>"
                      + "".join(edge.format(e) for e in ("left", "right", "top", "bottom")) + "<diagonal/></border>")
        xfs = []
        for bold, color, fill, border, align, is_date in self._styles:
            fid = fonts.index((bold, color))
            fl = fills.index(fill) + 1 if fill else 0   # 0/1 号为内置的 none / gray125
            attrs = (f'numFmtId="{DATE_FMT_ID if is_date else 0}" fontId="{fid}" fillId="{fl}" '
                     f'borderId="{1 if border else 0}" xfId="0"')
            attrs += ' applyNumberFormat="1"' if is_date else ""
            attrs += ' applyFont="1"' if fid else ""
            attrs += ' applyFill="1"' if fl else ""
            attrs += ' applyBorder="1"' if border else ""
            if align:
                xfs.append(f'<xf {attrs} applyAlignment="1"><alignment horizontal="{align}" vertical="center"/></xf>')
            else:
                xfs.append(f"<xf {attrs}/>")
        return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="{NS}">'
                f'<numFmts count="1"><numFmt numFmtId="{DATE_FMT_ID}" formatCode="yyyy\\-mm\\-dd"/></numFmts>'
                f'<fonts count="{len(fonts)}">{font_xml}</fonts><fills count="{len(fills) + 1}">{fill_xml}</fills>'
                f'<borders count="2">{border_xml}</borders>'
                '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
                '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')

    def to_bytes(self):
        if not self.sheets:
            self.sheet("Sheet1")
        n = len(self.sheets)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                       '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                       '<Default Extension="xml" ContentType="application/xml"/>'
                       '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                       '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                       + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                                 for i in range(1, n + 1)) + "</Types>")
            z.writestr("_rels/.rels",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                       "</Relationships>")
            z.writestr("xl/workbook.xml",
                       f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="{NS}" xmlns:r="{REL_NS}"><sheets>'
                       + "".join(f"<sheet name={quoteattr(s.name)} sheetId=\"{i}\" r:id=\"rId{i}\"/>"
                                 for i, s in enumerate(self.sheets, 1)) + "</sheets></workbook>")
            z.writestr("xl/_rels/workbook.xml.rels",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                                 for i in range(1, n + 1))
                       + f'<Relationship Id="rId{n + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                       "</Relationships>")
            z.writestr("xl/styles.xml", self._styles_xml())
            for i, s in enumerate(self.sheets, 1):
                z.writestr(f"xl/worksheets/sheet{i}.xml", s._xml())
        return buf.getvalue()
