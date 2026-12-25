"""个人管理：笔记、联系人、收支、习惯打卡。"""
import re
from datetime import date, datetime, timedelta

from .db import ERPError
from .util import DATE_FMT, now_str, parse_date, parse_month, today, yuan_to_cents


# ---------- 笔记 ----------

def add_note(conn, title, content="", tags=""):
    if not title.strip():
        raise ERPError("笔记标题不能为空")
    cur = conn.execute("INSERT INTO notes(title, content, tags, created_at) VALUES (?,?,?,?)",
                       (title.strip(), content, tags, now_str()))
    conn.commit()
    return cur.lastrowid


def list_notes(conn, keyword=None, tag=None):
    sql, args = "SELECT * FROM notes WHERE 1=1", []
    if keyword:
        sql += " AND (title LIKE ? OR content LIKE ?)"
        args += [f"%{keyword}%"] * 2
    if tag:
        # 逗号分隔的标签精确匹配
        sql += " AND (',' || REPLACE(tags, ' ', '') || ',') LIKE ?"
        args.append(f"%,{tag},%")
    return conn.execute(sql + " ORDER BY id DESC", args).fetchall()


def get_note(conn, note_id):
    row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    if not row:
        raise ERPError(f"笔记不存在: #{note_id}")
    return row


def delete_note(conn, note_id):
    get_note(conn, note_id)
    conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    conn.commit()


# ---------- 联系人 ----------

def _parse_birthday(text):
    """接受 YYYY-MM-DD 或 MM-DD。"""
    if not text:
        return None
    if re.fullmatch(r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", text):
        try:
            datetime.strptime(f"2000-{text}", DATE_FMT)  # 2000 为闰年，允许 02-29
        except ValueError:
            raise ERPError(f"无效生日: {text}")
        return text
    return parse_date(text)


def add_contact(conn, name, phone="", email="", birthday=None, note=""):
    if not name.strip():
        raise ERPError("联系人姓名不能为空")
    cur = conn.execute(
        "INSERT INTO contacts(name, phone, email, birthday, note) VALUES (?,?,?,?,?)",
        (name.strip(), phone, email, _parse_birthday(birthday), note))
    conn.commit()
    return cur.lastrowid


def list_contacts(conn, keyword=None):
    if keyword:
        like = f"%{keyword}%"
        return conn.execute(
            """SELECT * FROM contacts
               WHERE name LIKE ? OR phone LIKE ? OR email LIKE ? OR note LIKE ?
               ORDER BY name""", (like,) * 4).fetchall()
    return conn.execute("SELECT * FROM contacts ORDER BY name").fetchall()


def delete_contact(conn, contact_id):
    cur = conn.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
    if cur.rowcount == 0:
        raise ERPError(f"联系人不存在: #{contact_id}")
    conn.commit()


def upcoming_birthdays(conn, days=30, ref=None):
    """返回 [(联系人, 剩余天数)]，按剩余天数升序。"""
    ref = ref or today()
    result = []
    for c in conn.execute("SELECT * FROM contacts WHERE birthday IS NOT NULL"):
        md = c["birthday"][-5:]
        month, day = int(md[:2]), int(md[3:])
        for year in (ref.year, ref.year + 1):
            try:
                nxt = date(year, month, day)
            except ValueError:  # 2 月 29 日在平年顺延到 3 月 1 日
                nxt = date(year, 3, 1)
            if nxt >= ref:
                break
        delta = (nxt - ref).days
        if delta <= days:
            result.append((c, delta))
    return sorted(result, key=lambda x: x[1])


# ---------- 收支 ----------

def add_transaction(conn, kind, amount, category="其他", note="", on=None):
    if kind not in ("income", "expense"):
        raise ERPError("类型必须是 income 或 expense")
    cur = conn.execute(
        "INSERT INTO transactions(date, kind, category, cents, note) VALUES (?,?,?,?,?)",
        (parse_date(on, default=today().strftime(DATE_FMT)), kind, category,
         yuan_to_cents(amount), note))
    conn.commit()
    return cur.lastrowid


def list_transactions(conn, month=None, limit=50):
    sql, args = "SELECT * FROM transactions", []
    if month:
        sql += " WHERE date LIKE ?"
        args.append(f"{parse_month(month)}%")
    return conn.execute(sql + " ORDER BY date DESC, id DESC LIMIT ?", (*args, limit)).fetchall()


def delete_transaction(conn, tx_id):
    cur = conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
    if cur.rowcount == 0:
        raise ERPError(f"账目不存在: #{tx_id}")
    conn.commit()


def finance_summary(conn, month=None):
    """返回 dict: income, expense, balance（单位：分）, by_category: [(分类, 分)]。"""
    month = parse_month(month)
    rows = conn.execute(
        """SELECT kind, category, SUM(cents) AS total FROM transactions
           WHERE date LIKE ? GROUP BY kind, category""", (f"{month}%",)).fetchall()
    income = sum(r["total"] for r in rows if r["kind"] == "income")
    expense = sum(r["total"] for r in rows if r["kind"] == "expense")
    by_cat = sorted(((r["category"], r["total"]) for r in rows if r["kind"] == "expense"),
                    key=lambda x: -x[1])
    return {"month": month, "income": income, "expense": expense,
            "balance": income - expense, "by_category": by_cat}


# ---------- 习惯打卡 ----------

def add_habit(conn, name):
    name = name.strip()
    if not name:
        raise ERPError("习惯名称不能为空")
    try:
        cur = conn.execute("INSERT INTO habits(name, created_at) VALUES (?,?)", (name, now_str()))
    except Exception as e:
        if "UNIQUE" in str(e):
            raise ERPError(f"习惯已存在: {name}")
        raise
    conn.commit()
    return cur.lastrowid


def _habit_id(conn, name):
    row = conn.execute("SELECT id FROM habits WHERE name = ?", (name,)).fetchone()
    if not row:
        raise ERPError(f"习惯不存在: {name}")
    return row["id"]


def check_habit(conn, name, on=None):
    """打卡，返回 True 表示新增打卡，False 表示当天已打过。"""
    day = parse_date(on, default=today().strftime(DATE_FMT))
    cur = conn.execute("INSERT OR IGNORE INTO habit_logs(habit_id, date) VALUES (?,?)",
                       (_habit_id(conn, name), day))
    conn.commit()
    return cur.rowcount == 1


def delete_habit(conn, name):
    conn.execute("DELETE FROM habits WHERE id = ?", (_habit_id(conn, name),))
    conn.commit()


def streak(conn, habit_id, ref=None):
    """当前连续打卡天数：今天未打卡时从昨天起算。"""
    ref = ref or today()
    days = {r["date"] for r in conn.execute(
        "SELECT date FROM habit_logs WHERE habit_id = ?", (habit_id,))}
    cur = ref if ref.strftime(DATE_FMT) in days else ref - timedelta(days=1)
    n = 0
    while cur.strftime(DATE_FMT) in days:
        n += 1
        cur -= timedelta(days=1)
    return n


def habit_status(conn, ref=None):
    """返回 [{id, name, checked_today, streak, total}]。"""
    ref = ref or today()
    day = ref.strftime(DATE_FMT)
    out = []
    for h in conn.execute("SELECT * FROM habits ORDER BY id").fetchall():
        logs = conn.execute("SELECT date FROM habit_logs WHERE habit_id = ?", (h["id"],)).fetchall()
        out.append({"id": h["id"], "name": h["name"],
                    "checked_today": any(r["date"] == day for r in logs),
                    "streak": streak(conn, h["id"], ref), "total": len(logs)})
    return out
