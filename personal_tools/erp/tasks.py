"""任务管理：项目、任务（含子任务）、先后连线、计时。"""
import re
from datetime import datetime

from .db import ERPError
from .util import DATETIME_FMT, now_str, parse_date, today

PRIORITY_LABEL = {1: "高", 2: "中", 3: "低"}
STATUS_LABEL = {"todo": "待办", "doing": "进行中", "done": "已完成"}


# ---------- 项目 ----------

def add_project(conn, name, description=""):
    name = name.strip()
    if not name:
        raise ERPError("项目名称不能为空")
    try:
        cur = conn.execute(
            "INSERT INTO projects(name, description, created_at) VALUES (?,?,?)",
            (name, description, now_str()),
        )
    except Exception as e:
        if "UNIQUE" in str(e):
            raise ERPError(f"项目已存在: {name}")
        raise
    conn.commit()
    return cur.lastrowid


def list_projects(conn):
    return conn.execute(
        """SELECT p.id, p.name, p.description,
                  COUNT(t.id) AS total,
                  COALESCE(SUM(t.status = 'done'), 0) AS done
           FROM projects p LEFT JOIN tasks t ON t.project_id = p.id
           GROUP BY p.id ORDER BY p.id"""
    ).fetchall()


def delete_project(conn, name):
    cur = conn.execute("DELETE FROM projects WHERE name = ?", (name,))
    if cur.rowcount == 0:
        raise ERPError(f"项目不存在: {name}")
    conn.commit()


def _project_id(conn, name):
    if name is None:
        return None
    row = conn.execute("SELECT id FROM projects WHERE name = ?", (name,)).fetchone()
    if not row:
        raise ERPError(f"项目不存在: {name}（先用 `project add` 创建）")
    return row["id"]


# ---------- 任务 ----------

def _check_priority(p):
    if p not in (1, 2, 3):
        raise ERPError("优先级必须是 1(高) / 2(中) / 3(低)")
    return p


def _check_range(start, due):
    if start and due and start > due:
        raise ERPError(f"开始日期 {start} 不能晚于截止日期 {due}")


def add_task(conn, title, project=None, priority=2, due=None, description="", start=None, parent=None):
    title = title.strip()
    if not title:
        raise ERPError("任务标题不能为空")
    start, due = parse_date(start), parse_date(due)
    _check_range(start, due)
    parent = _check_parent(conn, None, parent)
    if project is not None:
        project_id = _project_id(conn, project)
    else:  # 子任务缺省继承父任务的项目
        project_id = get_task(conn, parent)["project_id"] if parent else None
    cur = conn.execute(
        """INSERT INTO tasks(title, description, project_id, priority, due_date, start_date, parent_id, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (title, description, project_id, _check_priority(priority), due, start, parent, now_str()),
    )
    conn.commit()
    return cur.lastrowid


def _check_parent(conn, task_id, parent_id):
    """校验父任务存在，且不会形成环（不能挂到自己或自己的子孙下）。"""
    if parent_id is None:
        return None
    get_task(conn, parent_id)
    cur = parent_id
    while cur is not None and task_id is not None:
        if cur == task_id:
            raise ERPError("不能把任务设为自己或其子孙任务的子项")
        row = conn.execute("SELECT parent_id FROM tasks WHERE id = ?", (cur,)).fetchone()
        cur = row["parent_id"] if row else None
    return parent_id


def get_task(conn, task_id):
    row = conn.execute(
        """SELECT t.*, p.name AS project, pt.title AS parent_title FROM tasks t
           LEFT JOIN projects p ON p.id = t.project_id
           LEFT JOIN tasks pt ON pt.id = t.parent_id WHERE t.id = ?""",
        (task_id,),
    ).fetchone()
    if not row:
        raise ERPError(f"任务不存在: #{task_id}")
    return row


def list_children(conn, task_id):
    return conn.execute("SELECT id, title, status FROM tasks WHERE parent_id = ? ORDER BY id",
                        (task_id,)).fetchall()


def list_tasks(conn, status=None, project=None, overdue=False, include_done=False,
               due_today=False, keyword=None):
    sql = ["""SELECT t.*, p.name AS project, pt.title AS parent_title FROM tasks t
              LEFT JOIN projects p ON p.id = t.project_id
              LEFT JOIN tasks pt ON pt.id = t.parent_id WHERE 1=1"""]
    args = []
    if status:
        sql.append("AND t.status = ?")
        args.append(status)
    elif not include_done:
        sql.append("AND t.status != 'done'")
    if project:
        sql.append("AND p.name = ?")
        args.append(project)
    if overdue:
        sql.append("AND t.status != 'done' AND t.due_date < ?")
        args.append(today().strftime("%Y-%m-%d"))
    if due_today:
        sql.append("AND t.due_date = ?")
        args.append(today().strftime("%Y-%m-%d"))
    if keyword:
        sql.append("AND (t.title LIKE ? OR t.description LIKE ?)")
        args += [f"%{keyword}%"] * 2
    sql.append("ORDER BY t.status = 'done', t.due_date IS NULL, t.due_date, t.priority, t.id")
    return conn.execute(" ".join(sql), args).fetchall()


def update_task(conn, task_id, title=None, description=None, project=None,
                priority=None, due=None, clear_due=False, start=None, clear_start=False,
                parent=None, clear_parent=False):
    task = get_task(conn, task_id)
    new_due = None if clear_due else (parse_date(due) if due is not None else task["due_date"])
    new_start = None if clear_start else (parse_date(start) if start is not None else task["start_date"])
    _check_range(new_start, new_due)
    sets, args = [], []
    if parent is not None and not clear_parent:
        sets.append("parent_id = ?"); args.append(_check_parent(conn, task_id, parent))
    elif clear_parent:
        sets.append("parent_id = NULL")
    if title is not None:
        sets.append("title = ?"); args.append(title.strip())
    if description is not None:
        sets.append("description = ?"); args.append(description)
    if project is not None:
        sets.append("project_id = ?"); args.append(_project_id(conn, project))
    if priority is not None:
        sets.append("priority = ?"); args.append(_check_priority(priority))
    if clear_due:
        sets.append("due_date = NULL")
    elif due is not None:
        sets.append("due_date = ?"); args.append(new_due)
    if clear_start:
        sets.append("start_date = NULL")
    elif start is not None:
        sets.append("start_date = ?"); args.append(new_start)
    if not sets:
        raise ERPError("没有需要更新的字段")
    conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", (*args, task_id))
    conn.commit()


def gantt(conn, project=None, include_done=False, status=None, keyword=None):
    """甘特图数据。返回 (items, unscheduled)。

    开始日期缺省取创建日期；仅有开始日期时按单日处理；开始、截止都没有的任务归入未排期。
    子任务按树形顺序紧跟在父任务之后（depth 为层级）；父任务自身没有日期时，
    取其子任务的最早开始/最晚截止作为汇总区间（rollup=True）。
    """
    t = today().strftime("%Y-%m-%d")
    rows = list_tasks(conn, status=status, project=project, include_done=include_done, keyword=keyword)
    by_id = {r["id"]: r for r in rows}
    kids = {}
    for r in rows:
        if r["parent_id"] in by_id:
            kids.setdefault(r["parent_id"], []).append(r["id"])
    subs = {r["parent_id"]: (r["n"], r["d"]) for r in conn.execute(
        """SELECT parent_id, COUNT(*) AS n, COALESCE(SUM(status = 'done'), 0) AS d
           FROM tasks WHERE parent_id IS NOT NULL GROUP BY parent_id""")}

    span = {}

    def resolve(i):
        if i in span:
            return span[i]
        r = by_id[i]
        own = None
        if r["due_date"] or r["start_date"]:
            start = r["start_date"] or r["created_at"][:10]
            end = r["due_date"] or start
            own = (min(start, end), end, False)
        child = [x for x in map(resolve, kids.get(i, [])) if x]
        if own is None and child:
            own = (min(x[0] for x in child), max(x[1] for x in child), True)
        span[i] = own
        return own

    for i in by_id:
        resolve(i)

    def order(i):
        return (span[i][0], span[i][1], i) if span[i] else ("", "", i)

    items, unscheduled = [], []

    def walk(i, depth):
        r, sp = by_id[i], span[i]
        parent = r["parent_id"] if r["parent_id"] in by_id else None
        base = {"id": i, "title": r["title"], "project": r["project"], "priority": r["priority"],
                "status": r["status"], "parent_id": parent, "depth": depth}
        if sp is None:
            unscheduled.append(base)
        else:
            n, d = subs.get(i, (0, 0))
            items.append({**base, "start": sp[0], "end": sp[1], "rollup": sp[2],
                          "overdue": r["status"] != "done" and sp[1] < t,
                          "sub_total": n, "sub_done": d})
        for c in sorted(kids.get(i, []), key=order):
            walk(c, depth + 1)

    for i in sorted((i for i, r in by_id.items() if r["parent_id"] not in by_id), key=order):
        walk(i, 0)
    return items, unscheduled


# ---------- 先后连线（甘特图绘图） ----------

LINK_DEFAULTS = {"color": "#4a5568", "width": 2, "dash": "solid", "shape": "curve", "arrow": "end", "label": ""}
LINK_DASH = ("solid", "dashed", "dotted", "dashdot")
LINK_SHAPE = ("elbow", "straight", "curve")
LINK_ARROW = ("end", "both", "none")
_LINK_COLS = ("color", "width", "dash", "shape", "arrow", "label")


def _check_style(style):
    out = {}
    for k, v in style.items():
        if k == "color":
            if not isinstance(v, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
                raise ERPError("颜色必须形如 #rrggbb")
            v = v.lower()
        elif k == "width":
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ERPError("线宽必须是 1~8 的整数")
            if not 1 <= v <= 8:
                raise ERPError("线宽必须是 1~8 的整数")
        elif k in ("dash", "shape", "arrow"):
            allowed = {"dash": LINK_DASH, "shape": LINK_SHAPE, "arrow": LINK_ARROW}[k]
            if v not in allowed:
                raise ERPError(f"{k} 必须是 {' / '.join(allowed)} 之一")
        elif k == "label":
            if not isinstance(v, str) or len(v) > 40:
                raise ERPError("标注最多 40 个字符")
        else:
            continue
        out[k] = v
    return out


def _reachable(conn, start, goal):
    seen, stack = set(), [start]
    while stack:
        cur = stack.pop()
        if cur == goal:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack += [r["dst_id"] for r in conn.execute("SELECT dst_id FROM task_links WHERE src_id = ?", (cur,))]
    return False


def add_link(conn, src, dst, **style):
    """新增「src 先于 dst」的连线；样式缺省取 LINK_DEFAULTS。"""
    if src == dst:
        raise ERPError("连线的起点和终点不能是同一个任务")
    get_task(conn, src)
    get_task(conn, dst)
    if conn.execute("SELECT 1 FROM task_links WHERE src_id = ? AND dst_id = ?", (src, dst)).fetchone():
        raise ERPError(f"连线已存在: #{src} -> #{dst}")
    if _reachable(conn, dst, src):
        raise ERPError(f"会形成循环的先后关系: #{dst} 已排在 #{src} 之前")
    s = {**LINK_DEFAULTS, **_check_style({k: v for k, v in style.items() if v is not None})}
    cur = conn.execute(
        """INSERT INTO task_links(src_id, dst_id, color, width, dash, shape, arrow, label, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (src, dst, *(s[c] for c in _LINK_COLS), now_str()))
    conn.commit()
    return cur.lastrowid


def update_link(conn, link_id, **style):
    s = _check_style({k: v for k, v in style.items() if v is not None})
    if not s:
        raise ERPError("没有需要更新的字段")
    cur = conn.execute(f"UPDATE task_links SET {', '.join(f'{k} = ?' for k in s)} WHERE id = ?",
                       (*s.values(), link_id))
    if cur.rowcount == 0:
        raise ERPError(f"连线不存在: #{link_id}")
    conn.commit()


def delete_link(conn, link_id):
    if conn.execute("DELETE FROM task_links WHERE id = ?", (link_id,)).rowcount == 0:
        raise ERPError(f"连线不存在: #{link_id}")
    conn.commit()


def list_links(conn, task_ids=None):
    """全部连线；task_ids 给定时仅保留两端都在其中的连线。"""
    rows = [dict(r) for r in conn.execute(
        "SELECT id, src_id, dst_id, color, width, dash, shape, arrow, label FROM task_links ORDER BY id")]
    if task_ids is not None:
        ids = set(task_ids)
        rows = [r for r in rows if r["src_id"] in ids and r["dst_id"] in ids]
    return rows


def set_status(conn, task_id, status):
    get_task(conn, task_id)
    completed = now_str() if status == "done" else None
    conn.execute("UPDATE tasks SET status = ?, completed_at = ? WHERE id = ?",
                 (status, completed, task_id))
    if status == "done":
        stop_timer(conn, task_id=task_id, quiet=True)
    conn.commit()


def delete_task(conn, task_id):
    get_task(conn, task_id)
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.commit()


# ---------- 计时 ----------

def running_timer(conn):
    return conn.execute(
        """SELECT l.id, l.task_id, l.started_at, t.title FROM time_logs l
           JOIN tasks t ON t.id = l.task_id WHERE l.ended_at IS NULL"""
    ).fetchone()


def start_timer(conn, task_id):
    task = get_task(conn, task_id)
    if task["status"] == "done":
        raise ERPError("任务已完成，无法计时")
    stop_timer(conn, quiet=True)
    conn.execute("INSERT INTO time_logs(task_id, started_at) VALUES (?,?)", (task_id, now_str()))
    if task["status"] == "todo":
        conn.execute("UPDATE tasks SET status = 'doing' WHERE id = ?", (task_id,))
    conn.commit()


def stop_timer(conn, task_id=None, quiet=False):
    """停止正在进行的计时，返回 (task_id, 秒数)；无计时则返回 None。"""
    row = running_timer(conn)
    if not row or (task_id is not None and row["task_id"] != task_id):
        if quiet:
            return None
        raise ERPError("当前没有正在进行的计时")
    end = now_str()
    conn.execute("UPDATE time_logs SET ended_at = ? WHERE id = ?", (end, row["id"]))
    conn.commit()
    return row["task_id"], _seconds(row["started_at"], end)


def _seconds(start, end):
    return (datetime.strptime(end, DATETIME_FMT) - datetime.strptime(start, DATETIME_FMT)).total_seconds()


def time_report(conn, days=7):
    """最近 days 天内各任务累计用时，返回 [(task_id, title, seconds)]。"""
    from datetime import timedelta
    since = (datetime.now() - timedelta(days=days)).strftime(DATETIME_FMT)
    now = now_str()
    totals = {}
    for r in conn.execute(
        """SELECT l.task_id, t.title, l.started_at, l.ended_at FROM time_logs l
           JOIN tasks t ON t.id = l.task_id WHERE l.started_at >= ?""", (since,)
    ):
        totals.setdefault((r["task_id"], r["title"]), 0)
        totals[(r["task_id"], r["title"])] += _seconds(r["started_at"], r["ended_at"] or now)
    return sorted(((k[0], k[1], v) for k, v in totals.items()), key=lambda x: -x[2])
