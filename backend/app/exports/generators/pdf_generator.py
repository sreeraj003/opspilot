"""PDF documents: result tables, business answers, charts and combined reports (Module 16).

Built with ReportLab. Every document has a header (product and title), a
context block (question, generation date in the company timezone, who generated
it, when the query ran, execution id, row counts, conventions), notices for
partial results, and a footer with page numbers and an access notice. Content:

* **Answer**: direct answer, summary, key metrics, findings, comparisons,
  trends, rankings, distributions, caveats, limitations, confidence and
  validation, exactly as the stored, validated Module 13 answer says them.
* **Charts**: images drawn from validated configurations and the delivered rows.
* **Result table**: the delivered columns and rows with exact values in the
  company's conventions; long text wraps; the header repeats on every page. At
  most ``pdf_max_table_rows`` rows are printed and the document says how many
  were left out (CSV or XLSX contain all of them).

All text from data or answers is escaped before it reaches ReportLab's markup.
"""

import io
import os
from typing import Any
from xml.sax.saxutils import escape

import matplotlib
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    Image,
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.ai.answers.schemas.answer import BusinessAnswer
from app.exports.document import ExportContent
from app.exports.formatting import MISSING, display_text, generated_at_text, presentations
from app.exports.generators.base import BoundedBuffer, Deadline, GeneratedFile, GenerationError
from app.exports.generators.chart_renderer import render_chart_png

PDF_CONTENT_TYPE = "application/pdf"
_ACCENT = colors.HexColor("#1F3A5F")
_MUTED = colors.HexColor("#6B7280")
_LINE = colors.HexColor("#D1D5DB")
_ZEBRA = colors.HexColor("#F5F7FA")
_NOTICE = colors.HexColor("#FFF7E6")
_BATCH = 200
_MAX_CELL_CHARS = 2000  # longer text wraps over many lines; beyond this the cell says how much is left out


def _fonts() -> tuple[str, str]:
    """DejaVu Sans (ships with matplotlib; covers Latin, Greek and Cyrillic), else the built-in Helvetica."""
    try:
        registered = pdfmetrics.getRegisteredFontNames()
        if "OpsSans" not in registered:
            folder = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
            pdfmetrics.registerFont(TTFont("OpsSans", os.path.join(folder, "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("OpsSans-Bold", os.path.join(folder, "DejaVuSans-Bold.ttf")))
        return "OpsSans", "OpsSans-Bold"
    except Exception:  # noqa: BLE001  (a missing font file must not break exports)
        return "Helvetica", "Helvetica-Bold"


class _Styles:
    def __init__(self) -> None:
        regular, bold = _fonts()
        self.regular, self.bold = regular, bold
        self.title = ParagraphStyle("title", fontName=bold, fontSize=17, leading=21, textColor=_ACCENT, spaceAfter=4)
        self.h2 = ParagraphStyle("h2", fontName=bold, fontSize=12.5, leading=16, textColor=_ACCENT, spaceBefore=10,
                                 spaceAfter=4)
        self.h3 = ParagraphStyle("h3", fontName=bold, fontSize=10, leading=13, spaceBefore=6, spaceAfter=2)
        self.body = ParagraphStyle("body", fontName=regular, fontSize=9.5, leading=13, spaceAfter=3)
        self.small = ParagraphStyle("small", fontName=regular, fontSize=8, leading=10, textColor=_MUTED)
        self.cell = ParagraphStyle("cell", fontName=regular, fontSize=7.5, leading=9.2, alignment=TA_LEFT)
        self.cell_num = ParagraphStyle("cell_num", parent=self.cell, alignment=TA_RIGHT)
        self.head = ParagraphStyle("head", fontName=bold, fontSize=7.5, leading=9.2, textColor=colors.white)
        self.label = ParagraphStyle("label", fontName=bold, fontSize=8.5, leading=11, textColor=_MUTED)
        self.value = ParagraphStyle("value", fontName=regular, fontSize=8.5, leading=11)


def _p(text: object, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)


def _numbered_canvas(footer: str, header: str, regular: str) -> type[Canvas]:
    class NumberedCanvas(Canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802  (ReportLab API)
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self._decorate(total)
                super().showPage()
            super().save()

        def _decorate(self, total: int) -> None:
            width, height = self._pagesize
            self.setFont(regular, 7.5)
            self.setFillColor(_MUTED)
            self.drawString(15 * mm, height - 10 * mm, header)
            line_one, _, line_two = footer.partition("\n")
            self.drawString(15 * mm, 9.5 * mm, line_one)
            self.drawString(15 * mm, 6 * mm, line_two)
            self.drawRightString(width - 15 * mm, 8 * mm, f"Page {self._pageNumber} of {total}")
            self.setStrokeColor(_LINE)
            self.line(15 * mm, height - 11.5 * mm, width - 15 * mm, height - 11.5 * mm)

    return NumberedCanvas


def generate_pdf(content: ExportContent, *, max_bytes: int, deadline: Deadline, max_table_rows: int) -> GeneratedFile:
    styles = _Styles()
    wide = content.table is not None and len(content.table.columns) > 6
    pagesize = landscape(A4) if wide else A4
    story: list[Any] = []
    story.append(_p(content.title, styles.title))
    story.append(_context(content, styles))
    for notice in content.notices:
        story.append(Spacer(1, 4))
        story.append(_notice(notice, styles, pagesize))
    if content.answer is not None:
        story.extend(_answer(content.answer, styles, pagesize))
    deadline.check()
    if content.charts:
        rows = content.chart_rows or (content.table.rows if content.table is not None else [])
        for index, config in enumerate(content.charts):
            # In a report the chart title is document text (searchable, readable by assistive tools).
            in_report = content.source_type == "report"
            png = render_chart_png(config, rows, content.prefs, deadline=deadline, with_title=not in_report)
            usable = min(pagesize[0] - 30 * mm, (pagesize[1] - 60 * mm) / 0.56)
            block: list[Any] = [Image(io.BytesIO(png), width=usable, height=usable * 0.56)]
            if in_report:
                block.insert(0, _p(config.title, styles.h3))
                if index == 0:
                    block.insert(0, _p("Charts" if len(content.charts) > 1 else "Chart", styles.h2))
            story.append(KeepTogether(block))
            if config.description:
                story.append(_p(config.description, styles.small))
            story.append(Spacer(1, 6))
    if content.table is not None and (content.source_type in ("query_result", "report")):
        story.extend(_table(content, styles, pagesize, deadline, max_table_rows))

    out = BoundedBuffer(max_bytes)
    generated = generated_at_text(content.generated_at, content.prefs)
    footer = (f"Generated {generated} for {content.generated_by[:60]}, with their data permissions.\n"
              "Confidential: share only with people who are allowed to see this data.")
    document = SimpleDocTemplate(out, pagesize=pagesize, leftMargin=15 * mm, rightMargin=15 * mm,
                                 topMargin=16 * mm, bottomMargin=15 * mm, title=content.title, author="OpsPilot AI",
                                 creator="OpsPilot AI", subject="OpsPilot export")
    try:
        document.build(story, canvasmaker=_numbered_canvas(footer, f"OpsPilot AI · {content.title}"[:120],
                                                           styles.regular))
    except GenerationError:
        raise
    except Exception as exc:  # ReportLab layout errors (for example a cell taller than a page)
        if exc.__class__.__name__ == "LayoutError":
            raise GenerationError("EXPORT_LAYOUT_FAILED", "The result could not be laid out as a PDF. Export it as "
                                                          "XLSX or CSV instead.") from None
        raise
    return GeneratedFile(out.getvalue(), PDF_CONTENT_TYPE, "pdf")


def _context(content: ExportContent, styles: _Styles) -> Table:
    prefs = content.prefs
    rows: list[tuple[str, str]] = [("Question", content.question or "Not recorded")]
    rows.append(("Generated", generated_at_text(content.generated_at, prefs)))
    rows.append(("Generated by", content.generated_by))
    if content.executed_at is not None:
        rows.append(("Query run", generated_at_text(content.executed_at, prefs)))
    rows.append(("Execution", str(content.execution_id)))
    if content.table is not None:
        rows.append(("Result", f"{content.table.row_count} rows, {len(content.table.columns)} columns"
                               + ("" if content.table.complete else " (partial)")))
    rows.append(("Conventions", f"Locale {prefs.locale}, currency {prefs.currency or 'not configured'}, "
                                f"timezone {prefs.timezone}"))
    table = Table([[_p(k, styles.label), _p(v, styles.value)] for k, v in rows], colWidths=[32 * mm, None], hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                               ("TOPPADDING", (0, 0), (-1, -1), 1), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return table


def _notice(text: str, styles: _Styles, pagesize: tuple[float, float]) -> Table:
    box = Table([[_p(text, styles.body)]], colWidths=[pagesize[0] - 30 * mm])
    box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), _NOTICE), ("BOX", (0, 0), (-1, -1), 0.5, _LINE),
                             ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
    return box


def _grid(header: list[str], rows: list[list[str]], styles: _Styles, widths: list[float | None] | None = None,
          numeric: set[int] | None = None) -> Table:
    numeric = numeric or set()
    data = [[_p(h, styles.head) for h in header]]
    for row in rows:
        data.append([_p(v, styles.cell_num if i in numeric else styles.cell) for i, v in enumerate(row)])
    table = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(_grid_style(len(data)))
    return table


def _grid_style(count: int) -> TableStyle:
    commands: list[Any] = [
        ("BACKGROUND", (0, 0), (-1, 0), _ACCENT), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, _LINE), ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5), ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    commands.extend(("BACKGROUND", (0, i), (-1, i), _ZEBRA) for i in range(2, count, 2))
    return TableStyle(commands)


def _answer(answer: BusinessAnswer, styles: _Styles, pagesize: tuple[float, float]) -> list[Any]:
    out: list[Any] = [_p("Answer", styles.h2), _p(answer.direct_answer, styles.body)]
    if answer.summary and answer.summary != answer.direct_answer:
        out.append(_p(answer.summary, styles.body))
    out.append(_p(f"Confidence: {answer.confidence.value}. Validation: {answer.validation.status.value} "
                  f"({answer.validation.validated_findings} findings checked against the data).", styles.small))
    if answer.metrics:
        out.append(_p("Key metrics", styles.h3))
        out.append(_grid(["Metric", "Value", "Source column"],
                         [[m.name, m.display_value, m.source_column] for m in answer.metrics], styles, numeric={1}))
    if answer.key_findings:
        out.append(_p("Key findings", styles.h3))
        for finding in answer.key_findings:
            out.append(_p(f"• {finding.title}: {finding.explanation}", styles.body))
    if answer.comparisons:
        out.append(_p("Comparisons", styles.h3))
        out.append(_grid(["Metric", "Current", "Previous", "Change", "Change %"],
                         [[f"{c.metric} ({c.current_label} vs {c.previous_label})", c.current_display,
                           c.previous_display, c.absolute_change_display, c.percentage_change_display]
                          for c in answer.comparisons], styles, numeric={1, 2, 3, 4}))
    for trend in answer.trends:
        out.append(_p(f"Trend: {trend.metric} ({trend.direction.value})", styles.h3))
        for observation in trend.observations:
            out.append(_p(f"• {observation}", styles.body))
    for ranking in answer.rankings:
        out.append(_p(f"Ranking: {ranking.metric} by {ranking.dimension}"
                      + ("" if ranking.complete else " (returned rows only)"), styles.h3))
        out.append(_grid(["Rank", ranking.dimension, ranking.metric],
                         [[str(item.rank), item.label, item.display] for item in ranking.top], styles,
                         widths=[14 * mm, None, None], numeric={0, 2}))
    for distribution in answer.distributions:
        out.append(_p(f"Distribution: {distribution.metric} by {distribution.dimension} "
                      f"(total {distribution.total_display})", styles.h3))
        out.append(_grid([distribution.dimension, distribution.metric, "Share"],
                         [[i.label, i.display, i.share_display] for i in distribution.items], styles, numeric={1, 2}))
    if answer.caveats or answer.data_limitations:
        out.append(_p("Caveats and limitations", styles.h3))
        for caveat in answer.caveats:
            out.append(_p(f"• {caveat}", styles.body))
        for limitation in answer.data_limitations:
            out.append(_p(f"• {limitation.message}", styles.body))
    return out


def _table(content: ExportContent, styles: _Styles, pagesize: tuple[float, float], deadline: Deadline,
           max_rows: int) -> list[Any]:
    table = content.table
    assert table is not None
    out: list[Any] = [_p("Result data", styles.h2)]
    if table.row_count == 0:
        out.append(_p("The query ran successfully and returned no rows. That is not the same as zero.", styles.body))
        return out
    if not table.columns:
        out.append(_p("The result has no columns.", styles.body))
        return out
    columns = presentations(table.columns, table.rows, content.prefs)
    shown = table.rows[:max_rows]
    if table.row_count > max_rows:
        out.append(_notice(f"This PDF shows the first {max_rows} of {table.row_count} result rows. Export the result "
                           "as XLSX or CSV for every row.", styles, pagesize))
        out.append(Spacer(1, 4))
    usable = pagesize[0] - 30 * mm
    weights = [min(max(len(c.name), 6), 30) for c in columns]
    for row in shown[:100]:
        for i, column in enumerate(columns):
            value = row.get(column.name)
            if value is not None:
                weights[i] = max(weights[i], min(len(str(value)), 40))
    total = sum(weights)
    widths = [usable * w / total for w in weights]
    header = [_p(c.name + (f" ({content.prefs.timezone})" if c.data_type == "datetime" else ""), styles.head)
              for c in columns]
    data: list[list[Any]] = [header]
    for index, row in enumerate(shown):
        if index % _BATCH == 0:
            deadline.check()
        cells = []
        for column in columns:
            text = display_text(row.get(column.name), column, content.prefs)
            if len(text) > _MAX_CELL_CHARS:
                text = text[:_MAX_CELL_CHARS] + f" … ({len(text) - _MAX_CELL_CHARS} more characters in XLSX/CSV)"
            cells.append(_p(text, styles.cell_num if column.numeric else styles.cell))
        data.append(cells)
    grid = LongTable(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    grid.setStyle(_grid_style(len(data)))
    out.append(grid)
    out.append(Spacer(1, 4))
    out.append(_p(f"{MISSING} means the value was missing in the result (not zero).", styles.small))
    return out
