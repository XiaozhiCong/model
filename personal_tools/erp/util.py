"""通用工具：日期解析、时间格式化、支持中文宽度的表格输出。"""
import re
import unicodedata
from datetime import date, datetime, timedelta

from .db import ERPError

DATE_FMT = "%Y-%m-%d"
DATETIME_FMT = "%Y-%m-%d %H:%M:%S"


def today() -> date:
    return date.today()


def now_str() -> str:
    return datetime.now().strftime(DATETIME_FMT)


def parse_date(text, default=None) -> str | None:
    """支持 YYYY-MM-DD / today / tomorrow / +3d / -2d / 今天 / 明天。"""
    if text is None or text == "":
        return default
    t = str(text).strip().lower()
    if t in ("today", "今天"):
        return today().strftime(DATE_FMT)
    if t in ("tomorrow", "明天"):
        return (today() + timedelta(days=1)).strftime(DATE_FMT)
    m = re.fullmatch(r"([+-]\d+)d", t)
    if m:
        return (today() + timedelta(days=int(m.group(1)))).strftime(DATE_FMT)
    try:
        return datetime.strptime(t, DATE_FMT).strftime(DATE_FMT)
    except ValueError:
        raise ERPError(f"无法识别的日期: {text!r}（示例: 2025-01-31, today, +3d）")


def parse_month(text) -> str:
    """返回 YYYY-MM，默认当前月份。"""
    if not text:
        return today().strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", text):
        raise ERPError(f"无法识别的月份: {text!r}（示例: 2025-01）")
    return text


def yuan_to_cents(amount) -> int:
    try:
        cents = round(float(amount) * 100)
    except (TypeError, ValueError, OverflowError):
        raise ERPError(f"无效金额: {amount!r}")
    if cents <= 0:
        raise ERPError("金额必须大于 0")
    return cents


def fmt_money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100:,}.{cents % 100:02d}"


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m{s:02d}s"


def _width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s: str, w: int) -> str:
    return s + " " * (w - _width(s))


def format_table(headers, rows) -> str:
    rows = [["" if c is None else str(c) for c in r] for r in rows]
    widths = [_width(h) for h in headers]
    for r in rows:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], max((_width(x) for x in c.split("\n")), default=0))
    line = "-+-".join("-" * w for w in widths)
    out = [" | ".join(_pad(h, widths[i]) for i, h in enumerate(headers)), line]
    for r in rows:
        out.append(" | ".join(_pad(c, widths[i]) for i, c in enumerate(r)))
    return "\n".join(out)


def print_table(headers, rows, empty="（无数据）"):
    if not rows:
        print(empty)
    else:
        print(format_table(headers, rows))
