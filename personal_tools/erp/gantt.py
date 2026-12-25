"""甘特图渲染：终端 ASCII 条形（按天一列）与 Excel(.xlsx) 导出。"""
import re
from datetime import datetime, timedelta

from .db import ERPError
from .tasks import PRIORITY_LABEL, STATUS_LABEL
from .util import _pad, _width
from .xlsx import Workbook

MAX_EXPLICIT_DAYS = 366
XLSX_MAX_DAYS = 730
LEGEND = "图例: - 待办  = 进行中  # 已完成  ! 逾期  | 今天"


def _d(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def _trunc(s, w):
    if _width(s) <= w:
        return s
    out, cur = "", 0
    for c in s:
        cw = _width(c)
        if cur + cw > w - 1:
            break
        out, cur = out + c, cur + cw
    return out + "…"


def _label(item):
    return "  " * item.get("depth", 0) + item["title"]


def _bar_char(item):
    if item["status"] == "done":
        return "#"
    if item["overdue"]:
        return "!"
    return "=" if item["status"] == "doing" else "-"


def _calc_range(spans, ref, frm, to, max_days, limit=MAX_EXPLICIT_DAYS):
    """显式范围超过 limit 天报错；自动范围超过 max_days 天时以今天为中心截取。"""
    if frm or to:
        lo = frm or min((s for s, _ in spans), default=ref)
        hi = to or max((e for _, e in spans), default=ref)
        if hi < lo:
            raise ERPError("结束日期不能早于起始日期")
        if (hi - lo).days + 1 > limit:
            raise ERPError(f"时间范围过大，最多 {limit} 天")
        return lo, hi
    lo = min([ref] + [s for s, _ in spans])
    hi = max([ref] + [e for _, e in spans])
    if (hi - lo).days + 1 > max_days:
        lo = max(lo, ref - timedelta(days=max_days // 4))
        hi = lo + timedelta(days=max_days - 1)
    return lo, hi


def render_text(items, ref, frm=None, to=None, max_days=90, title_width=24):
    """items 为 tasks.gantt() 的结果；ref 为今天；frm/to 为 date 或 None。"""
    if not items:
        return "（无可排期任务）"
    spans = [(_d(i["start"]), _d(i["end"])) for i in items]
    lo, hi = _calc_range(spans, ref, frm, to, max_days)
    n = (hi - lo).days + 1
    days = [lo + timedelta(days=i) for i in range(n)]

    visible = [(it, s, e) for it, (s, e) in zip(items, spans) if e >= lo and s <= hi]
    if not visible:
        return "（所选时间范围内无任务）"

    # 表头：月份行 / 十位行 / 个位行
    month = [" "] * n
    bounds = [i for i, d in enumerate(days) if i == 0 or d.day == 1]
    for k, b in enumerate(bounds):
        nxt = bounds[k + 1] if k + 1 < len(bounds) else n
        for off, ch in enumerate(days[b].strftime("%Y-%m")[: nxt - b]):
            month[b + off] = ch
    tens = "".join(str(d.day // 10) for d in days)
    units = "".join(str(d.day % 10) for d in days)

    id_w = max(len(f"#{it['id']}") for it, _, _ in visible)
    title_w = min(title_width, max(_width(_label(it)) for it, _, _ in visible))
    span_w = 11
    sep = " | "
    blank = " " * (id_w + title_w + span_w + 2 * len(sep))
    head = sep.join([_pad("ID", id_w), _pad("标题", title_w), _pad("起止", span_w)])
    lines = [f"{blank}{sep}{''.join(month)}",
             f"{blank}{sep}{tens}",
             f"{head}{sep}{units}",
             "-" * (len(blank) + len(sep) + n)]

    for it, s, e in visible:
        ch = _bar_char(it)
        bar = "".join(ch if s <= d <= e else ("|" if d == ref else " ") for d in days)
        span = f"{s:%m-%d}~{e:%m-%d}"
        lines.append(sep.join([_pad(f"#{it['id']}", id_w), _pad(_trunc(_label(it), title_w), title_w),
                               _pad(span, span_w), bar]))
    lines.append("")
    lines.append(LEGEND)
    return "\n".join(lines)


# ---------- Excel 导出 ----------

_BAR_COLORS = {  # (状态/逾期) -> (普通任务, 子任务汇总区间)
    "todo": ("94a3b8", "cbd5e1"), "doing": ("3b82f6", "bfdbfe"),
    "done": ("22c55e", "bbf7d0"), "overdue": ("ef4444", "fecaca"),
}
_BAR_NAMES = {"todo": "待办", "doing": "进行中", "done": "已完成", "overdue": "逾期"}
_FIXED = ["ID", "标题", "项目", "优先级", "状态", "开始", "截止", "天数", "子任务", "前置任务"]
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def _bar_kind(item):
    if item["status"] == "done":
        return "done"
    return "overdue" if item["overdue"] else item["status"]


def export_xlsx(items, unscheduled, links, ref, frm=None, to=None, max_days=XLSX_MAX_DAYS):
    """生成甘特图 Excel（bytes）：甘特图 / 先后关系 / 未排期 三个工作表。

    items、unscheduled、links 取自 tasks.gantt() 与 tasks.list_links()；ref 为今天。
    """
    spans = [(_d(i["start"]), _d(i["end"])) for i in items]
    lo, hi = _calc_range(spans, ref, frm, to, max_days, limit=max_days)
    days = [lo + timedelta(days=k) for k in range((hi - lo).days + 1)]
    visible = [(it, s, e) for it, (s, e) in zip(items, spans) if e >= lo and s <= hi]

    wb = Workbook()
    st = wb.style
    head, head_we, head_today = (st(bold=True, color="FFFFFF", fill=f, border=True, align="center")
                                 for f in ("334155", "64748b", "f59e0b"))
    cell, center = st(border=True), st(border=True, align="center")
    bold, date_c = st(bold=True, border=True), st(border=True, align="center", date=True)
    grid = {"": cell, "we": st(fill="f1f5f9", border=True), "today": st(fill="fef3c7", border=True)}
    bar = {(k, r): st(fill=c[r], border=True) for k, c in _BAR_COLORS.items() for r in (0, 1)}

    ws = wb.sheet("甘特图")
    nf = len(_FIXED)
    ws.freeze = (2, 2)
    for c, text in enumerate(_FIXED):
        ws.set(0, c, text, head)
        ws.set(1, c, None, head)
        ws.merge(0, c, 1, c)

    def day_kind(d):
        return "today" if d == ref else ("we" if d.weekday() >= 5 else "")

    bounds = [k for k, d in enumerate(days) if k == 0 or d.day == 1]
    for b, start in enumerate(bounds):
        end = bounds[b + 1] if b + 1 < len(bounds) else len(days)
        ws.set(0, nf + start, days[start].strftime("%Y-%m"), head)
        for k in range(start + 1, end):
            ws.set(0, nf + k, None, head)
        if end - start > 1:
            ws.merge(0, nf + start, 0, nf + end - 1)
    for k, d in enumerate(days):
        kind = day_kind(d)
        ws.set(1, nf + k, d.day, {"": head, "we": head_we, "today": head_today}[kind])
        ws.widths[nf + k] = 3.3

    preds = {}
    for l in links:
        preds.setdefault(l["dst_id"], []).append(f"#{l['src_id']}")
    labels = ["  " * it.get("depth", 0) + it["title"] for it, _, _ in visible]
    widths = [6, min(40, max([12] + [_width(t) + 2 for t in labels])), 12, 8, 9, 11, 11, 6, 8, 12]
    ws.widths.update(enumerate(widths))

    for r, ((it, s, e), label) in enumerate(zip(visible, labels), start=2):
        rollup = bool(it.get("rollup"))
        sub = f"{it['sub_done']}/{it['sub_total']}" if it.get("sub_total") else ""
        row = [(it["id"], center), (label, bold if rollup or it.get("sub_total") else cell),
               (it["project"] or "", cell), (PRIORITY_LABEL.get(it["priority"], ""), center),
               (STATUS_LABEL.get(it["status"], it["status"]), center), (s, date_c), (e, date_c),
               ((e - s).days + 1, center), (sub, center), (", ".join(preds.get(it["id"], [])), center)]
        for c, (v, sty) in enumerate(row):
            ws.set(r, c, v, sty)
        kind = _bar_kind(it)
        for k, d in enumerate(days):
            ws.set(r, nf + k, None, bar[(kind, int(rollup))] if s <= d <= e else grid[day_kind(d)])

    r = len(visible) + 3
    ws.set(r, 1, "图例", st(bold=True))
    for i, (kind, name) in enumerate(_BAR_NAMES.items(), start=1):
        ws.set(r + i, 0, None, bar[(kind, 0)])
        ws.set(r + i, 1, name)
    ws.set(r + 5, 0, None, bar[("doing", 1)])
    ws.set(r + 5, 1, "浅色条：父任务按子任务汇总的区间")
    ws.set(r + 6, 0, None, grid["today"])
    ws.set(r + 6, 1, "今天")
    ws.set(r + 7, 0, None, grid["we"])
    ws.set(r + 7, 1, "周末")

    title = {i["id"]: i["title"] for i in [*items, *unscheduled]}
    name = lambda i: f"#{i} {title[i]}" if i in title else f"#{i}"
    if links:
        wl = wb.sheet("先后关系")
        wl.freeze = (1, 0)
        for c, text in enumerate(["ID", "先（前置）", "后", "颜色", "线宽", "线型", "形状", "箭头", "标注"]):
            wl.set(0, c, text, head)
        for r, l in enumerate(links, start=1):
            color = l["color"] if isinstance(l["color"], str) and _HEX.fullmatch(l["color"]) else None
            vals = [l["id"], name(l["src_id"]), name(l["dst_id"]), l["color"], l["width"], l["dash"],
                    l["shape"], l["arrow"], l["label"]]
            for c, v in enumerate(vals):
                wl.set(r, c, v, st(border=True, fill=color) if c == 3 and color else cell)
        wl.widths.update({0: 6, 1: 30, 2: 30, 3: 10, 4: 6, 5: 10, 6: 10, 7: 8, 8: 20})
    if unscheduled:
        wu = wb.sheet("未排期")
        wu.freeze = (1, 0)
        for c, text in enumerate(["ID", "标题", "项目", "优先级", "状态"]):
            wu.set(0, c, text, head)
        for r, u in enumerate(unscheduled, start=1):
            vals = [u["id"], "  " * u.get("depth", 0) + u["title"], u["project"] or "",
                    PRIORITY_LABEL.get(u["priority"], ""), STATUS_LABEL.get(u["status"], u["status"])]
            for c, v in enumerate(vals):
                wu.set(r, c, v, center if c in (0, 3, 4) else cell)
        wu.widths.update({0: 6, 1: 36, 2: 14, 3: 8, 4: 9})
    return wb.to_bytes()
