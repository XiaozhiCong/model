"""本地 Web 上位机：基于标准库 http.server 的 JSON API + 单页界面。

仅监听 127.0.0.1；校验 Host / Origin，写操作要求 application/json，以防 DNS 重绑定与跨站请求。
"""
import json
import re
import threading
import webbrowser
from collections import Counter
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import gantt as gantt_mod, gitsync, personal, tasks
from .db import ERPError, connect
from .util import parse_date, today

STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 1 << 20
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class Download:
    """路由处理函数返回此对象时，以附件形式发送二进制内容。"""

    def __init__(self, data, ctype, filename):
        self.data, self.ctype, self.filename = data, ctype, filename


# ---------- 参数校验 ----------

def _str(b, key, default="", required=False):
    v = b.get(key, default)
    if v is None:
        v = default
    if not isinstance(v, str):
        raise ERPError(f"字段 {key} 必须是字符串")
    if required and not v.strip():
        raise ERPError(f"字段 {key} 不能为空")
    return v


def _int(b, key, default=None, required=False):
    v = b.get(key, default)
    if v is None:
        if required:
            raise ERPError(f"缺少字段 {key}")
        return None
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        raise ERPError(f"字段 {key} 必须是整数")
    try:
        return int(v)
    except ValueError:
        raise ERPError(f"字段 {key} 必须是整数")


def _rows(rs):
    return [dict(r) for r in rs]


def _task_dicts(rows):
    t = today().strftime("%Y-%m-%d")
    out = _rows(rows)
    for r in out:
        r["overdue"] = bool(r["due_date"] and r["status"] != "done" and r["due_date"] < t)
    return out


def _q(q, key, default=None):
    return q.get(key, [default])[0]


# ---------- 路由处理 ----------

def dashboard(conn, m, q, b):
    timer = tasks.running_timer(conn)
    return {
        "date": today().strftime("%Y-%m-%d"),
        "timer": dict(timer) if timer else None,
        "overdue": _task_dicts(tasks.list_tasks(conn, overdue=True)),
        "today": _task_dicts(tasks.list_tasks(conn, due_today=True)),
        "doing": _task_dicts(tasks.list_tasks(conn, status="doing")),
        "finance": personal.finance_summary(conn),
        "habits": personal.habit_status(conn),
        "birthdays": [{"name": c["name"], "birthday": c["birthday"], "days": d}
                      for c, d in personal.upcoming_birthdays(conn, 7)],
        "report": [{"id": i, "title": t, "seconds": s} for i, t, s in tasks.time_report(conn, 7)],
        "counts": {
            "open_tasks": _count(conn, "SELECT COUNT(*) FROM tasks WHERE status != 'done'"),
            "done_tasks": _count(conn, "SELECT COUNT(*) FROM tasks WHERE status = 'done'"),
            "projects": _count(conn, "SELECT COUNT(*) FROM projects"),
            "notes": _count(conn, "SELECT COUNT(*) FROM notes"),
            "contacts": _count(conn, "SELECT COUNT(*) FROM contacts"),
            "habits": _count(conn, "SELECT COUNT(*) FROM habits"),
        },
    }


def _count(conn, sql):
    return conn.execute(sql).fetchone()[0]


def activity(conn, m, q, b):
    """个人主页的活动图与动态：按天统计创建/完成任务、笔记、习惯打卡、记账、工时。"""
    days = max(1, min(int(_q(q, "days", "365")), 800))
    since = (today() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    ev = []  # (时间, 类型, 文本, 关联任务/笔记 id)

    def collect(kind, sql, fmt):
        for r in conn.execute(sql, (since,)):
            ev.append((r["t"], kind, fmt(r), r["id"]))

    collect("task_new", "SELECT id, title, created_at AS t FROM tasks WHERE substr(created_at, 1, 10) >= ?",
            lambda r: f"创建了任务 #{r['id']} {r['title']}")
    collect("task_done", "SELECT id, title, completed_at AS t FROM tasks "
            "WHERE completed_at IS NOT NULL AND substr(completed_at, 1, 10) >= ?",
            lambda r: f"完成了任务 #{r['id']} {r['title']}")
    collect("note", "SELECT id, title, created_at AS t FROM notes WHERE substr(created_at, 1, 10) >= ?",
            lambda r: f"写了笔记《{r['title']}》")
    collect("habit", "SELECT h.id, h.name, l.date || ' 00:00:00' AS t FROM habit_logs l "
            "JOIN habits h ON h.id = l.habit_id WHERE l.date >= ?",
            lambda r: f"完成习惯打卡「{r['name']}」")
    collect("finance", "SELECT id, kind, category, date || ' 00:00:00' AS t FROM transactions WHERE date >= ?",
            lambda r: f"记录了一笔{'收入' if r['kind'] == 'income' else '支出'}（{r['category']}）")
    collect("time", "SELECT l.task_id AS id, k.title, l.started_at AS t FROM time_logs l "
            "JOIN tasks k ON k.id = l.task_id WHERE l.ended_at IS NOT NULL AND substr(l.started_at, 1, 10) >= ?",
            lambda r: f"为任务 #{r['id']} {r['title']} 记录了工时")
    ev.sort(key=lambda e: e[0], reverse=True)
    return {"days": dict(Counter(e[0][:10] for e in ev)), "total": len(ev),
            "events": [{"time": t, "kind": k, "text": s, "ref": i} for t, k, s, i in ev[:60]]}


def search(conn, m, q, b):
    """全局搜索：任务 / 笔记 / 联系人 / 项目。"""
    kw = (_q(q, "q") or "").strip()
    if not kw:
        return {"tasks": [], "notes": [], "contacts": [], "projects": []}
    return {
        "tasks": _task_dicts(tasks.list_tasks(conn, include_done=True, keyword=kw)[:6]),
        "notes": [{"id": n["id"], "title": n["title"], "tags": n["tags"]}
                  for n in personal.list_notes(conn, kw, None)[:5]],
        "contacts": [{"id": c["id"], "name": c["name"]} for c in personal.list_contacts(conn, kw)[:5]],
        "projects": [{"name": p["name"], "description": p["description"]}
                     for p in tasks.list_projects(conn) if kw.lower() in p["name"].lower()][:5],
    }


def projects_list(conn, m, q, b):
    return _rows(tasks.list_projects(conn))


def projects_add(conn, m, q, b):
    return {"id": tasks.add_project(conn, _str(b, "name", required=True), _str(b, "description"))}


def projects_delete(conn, m, q, b):
    tasks.delete_project(conn, _q(q, "name", ""))
    return {}


def tasks_list(conn, m, q, b):
    rows = tasks.list_tasks(conn, _q(q, "status") or None, _q(q, "project") or None,
                            include_done=_q(q, "all") == "1", keyword=_q(q, "search") or None)
    return _task_dicts(rows)


def tasks_add(conn, m, q, b):
    tid = tasks.add_task(conn, _str(b, "title", required=True), _str(b, "project") or None,
                         _int(b, "priority", 2), _str(b, "due") or None, _str(b, "description"),
                         _str(b, "start") or None, _int(b, "parent"))
    return {"id": tid}


def tasks_patch(conn, m, q, b):
    tid = int(m.group(1))
    status = b.get("status")
    if status is not None:
        if status not in tasks.STATUS_LABEL:
            raise ERPError("无效状态")
        tasks.set_status(conn, tid, status)
    fields = {"title", "description", "project", "priority", "due", "start", "parent"} & b.keys()
    if fields:
        due, start, pv = b.get("due"), b.get("start"), b.get("parent")
        tasks.update_task(
            conn, tid,
            title=_str(b, "title", required=True) if "title" in b else None,
            description=_str(b, "description") if "description" in b else None,
            project=_str(b, "project") or None if "project" in b else None,
            priority=_int(b, "priority") if "priority" in b else None,
            due=due if isinstance(due, str) and due else None,
            clear_due="due" in b and not due,
            start=start if isinstance(start, str) and start else None,
            clear_start="start" in b and not start,
            parent=_int(b, "parent") if pv not in (None, "") else None,
            clear_parent="parent" in b and pv in (None, ""),
        )
    elif status is None:
        raise ERPError("没有需要更新的字段")
    return {}


def tasks_delete(conn, m, q, b):
    tasks.delete_task(conn, int(m.group(1)))
    return {}


def _gantt_data(conn, q):
    status = _q(q, "status") or None
    if status is not None and status not in tasks.STATUS_LABEL:
        raise ERPError("无效状态")
    items, unscheduled = tasks.gantt(conn, _q(q, "project") or None, _q(q, "all") == "1",
                                     status, _q(q, "search") or None)
    return items, unscheduled, tasks.list_links(conn, [i["id"] for i in items])


def gantt_api(conn, m, q, b):
    items, unscheduled, links = _gantt_data(conn, q)
    return {"today": today().strftime("%Y-%m-%d"), "items": items, "unscheduled": unscheduled,
            "links": links, "link_defaults": tasks.LINK_DEFAULTS}


def _opt_date(q, key):
    s = parse_date(_q(q, key) or None)
    return datetime.strptime(s, "%Y-%m-%d").date() if s else None


def gantt_export(conn, m, q, b):
    items, unscheduled, links = _gantt_data(conn, q)
    ref = today()
    data = gantt_mod.export_xlsx(items, unscheduled, links, ref, _opt_date(q, "from"), _opt_date(q, "to"))
    return Download(data, XLSX_TYPE, f"gantt_{ref:%Y%m%d}.xlsx")


def _link_style(b):
    return {k: b.get(k) for k in ("color", "width", "dash", "shape", "arrow", "label") if k in b}


def links_add(conn, m, q, b):
    return {"id": tasks.add_link(conn, _int(b, "src", required=True), _int(b, "dst", required=True),
                                 **_link_style(b))}


def links_patch(conn, m, q, b):
    tasks.update_link(conn, int(m.group(1)), **_link_style(b))
    return {}


def links_delete(conn, m, q, b):
    tasks.delete_link(conn, int(m.group(1)))
    return {}


def timer_get(conn, m, q, b):
    t = tasks.running_timer(conn)
    return {"timer": dict(t) if t else None}


def timer_start(conn, m, q, b):
    tasks.start_timer(conn, _int(b, "id", required=True))
    return {}


def timer_stop(conn, m, q, b):
    tid, secs = tasks.stop_timer(conn)
    return {"task_id": tid, "seconds": secs}


def timer_report(conn, m, q, b):
    days = int(_q(q, "days", "7"))
    return [{"id": i, "title": t, "seconds": s} for i, t, s in tasks.time_report(conn, days)]


def notes_list(conn, m, q, b):
    return _rows(personal.list_notes(conn, _q(q, "search") or None, _q(q, "tag") or None))


def notes_add(conn, m, q, b):
    return {"id": personal.add_note(conn, _str(b, "title", required=True),
                                    _str(b, "content"), _str(b, "tags"))}


def notes_delete(conn, m, q, b):
    personal.delete_note(conn, int(m.group(1)))
    return {}


def contacts_list(conn, m, q, b):
    return _rows(personal.list_contacts(conn, _q(q, "search") or None))


def contacts_add(conn, m, q, b):
    return {"id": personal.add_contact(conn, _str(b, "name", required=True), _str(b, "phone"),
                                       _str(b, "email"), _str(b, "birthday") or None, _str(b, "note"))}


def contacts_delete(conn, m, q, b):
    personal.delete_contact(conn, int(m.group(1)))
    return {}


def birthdays(conn, m, q, b):
    days = int(_q(q, "days", "30"))
    return [{"name": c["name"], "birthday": c["birthday"], "days": d}
            for c, d in personal.upcoming_birthdays(conn, days)]


def fin_list(conn, m, q, b):
    return _rows(personal.list_transactions(conn, _q(q, "month") or None, limit=1000))


def fin_add(conn, m, q, b):
    amount = b.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float, str)):
        raise ERPError("无效金额")
    tid = personal.add_transaction(conn, _str(b, "kind"), amount, _str(b, "category") or "其他",
                                   _str(b, "note"), _str(b, "date") or None)
    return {"id": tid}


def fin_delete(conn, m, q, b):
    personal.delete_transaction(conn, int(m.group(1)))
    return {}


def fin_summary(conn, m, q, b):
    return personal.finance_summary(conn, _q(q, "month") or None)


def habits_list(conn, m, q, b):
    return personal.habit_status(conn)


def habits_add(conn, m, q, b):
    return {"id": personal.add_habit(conn, _str(b, "name", required=True))}


def habits_check(conn, m, q, b):
    return {"new": personal.check_habit(conn, _str(b, "name", required=True), _str(b, "date") or None)}


def habits_delete(conn, m, q, b):
    personal.delete_habit(conn, _q(q, "name", ""))
    return {}


# 仓库路径固定为服务端配置，不接受请求传入
def git_status(conn, m, q, b):
    return gitsync.status()


def git_sync(conn, m, q, b):
    return gitsync.sync(action=_str(b, "action", "sync"))


def git_code(conn, m, q, b):
    key = _q(q, "project")
    path = gitsync.pull_project_path(key) if key else gitsync.default_path()
    offset = _q(q, "offset", "0")
    if not re.fullmatch(r"[0-9]{1,9}", offset):
        raise ERPError("无效的目录偏移量")
    return gitsync.browse(path, _q(q, "branch", ""), _q(q, "path", ""), int(offset))


def git_projects(conn, m, q, b):
    return [{"id": key, "name": path.name, "path": str(path)}
            for key, path in gitsync.pull_projects().items()]


def git_project_status(conn, m, q, b):
    return gitsync.status(gitsync.pull_project_path(m.group(1)))


def git_project_pull(conn, m, q, b):
    return gitsync.sync(gitsync.pull_project_path(m.group(1)), action="pull")


ROUTES = [(method, re.compile(f"^/api{path}$"), fn) for method, path, fn in [
    ("GET", "/git/code", git_code),
    ("GET", "/git/projects", git_projects),
    ("GET", r"/git/projects/([a-f0-9]{64})", git_project_status),
    ("POST", r"/git/projects/([a-f0-9]{64})/pull", git_project_pull),
    ("GET", "/git", git_status),
    ("POST", "/git/sync", git_sync),
    ("GET", "/dashboard", dashboard),
    ("GET", "/activity", activity),
    ("GET", "/search", search),
    ("GET", "/projects", projects_list),
    ("POST", "/projects", projects_add),
    ("DELETE", "/projects", projects_delete),
    ("GET", "/tasks", tasks_list),
    ("POST", "/tasks", tasks_add),
    ("PATCH", r"/tasks/(\d+)", tasks_patch),
    ("DELETE", r"/tasks/(\d+)", tasks_delete),
    ("GET", "/gantt", gantt_api),
    ("GET", "/gantt/export", gantt_export),
    ("POST", "/links", links_add),
    ("PATCH", r"/links/(\d+)", links_patch),
    ("DELETE", r"/links/(\d+)", links_delete),
    ("GET", "/timer", timer_get),
    ("POST", "/timer/start", timer_start),
    ("POST", "/timer/stop", timer_stop),
    ("GET", "/timer/report", timer_report),
    ("GET", "/notes", notes_list),
    ("POST", "/notes", notes_add),
    ("DELETE", r"/notes/(\d+)", notes_delete),
    ("GET", "/contacts", contacts_list),
    ("POST", "/contacts", contacts_add),
    ("DELETE", r"/contacts/(\d+)", contacts_delete),
    ("GET", "/birthdays", birthdays),
    ("GET", "/finance", fin_list),
    ("POST", "/finance", fin_add),
    ("DELETE", r"/finance/(\d+)", fin_delete),
    ("GET", "/finance/summary", fin_summary),
    ("GET", "/habits", habits_list),
    ("POST", "/habits", habits_add),
    ("POST", "/habits/check", habits_check),
    ("DELETE", "/habits", habits_delete),
]]


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    db_path = None
    server_version = "PersonalERP"

    def log_message(self, fmt, *args):  # 静默访问日志
        pass

    def _send(self, status, payload, ctype="application/json; charset=utf-8", filename=None):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                    "img-src 'self' data:; "  # 头像以 data URL 显示
                                                    "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in ALLOWED_HOSTS:
            return False
        origin = self.headers.get("Origin")
        return origin is None or urlparse(origin).hostname in ALLOWED_HOSTS

    def _handle(self, method):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        url = urlparse(self.path)
        if method == "GET" and url.path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if method == "GET" and url.path == "/favicon.ico":  # 无图标，避免浏览器控制台报 404
            return self._send(204, b"", "image/x-icon")
        for rm, regex, fn in ROUTES:
            m = regex.match(url.path)
            if rm == method and m:
                break
        else:
            return self._send(404, {"error": "not found"})

        body = {}
        if method in ("POST", "PATCH", "DELETE"):
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._send(415, {"error": "需要 Content-Type: application/json"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._send(413, {"error": "请求体过大"})
            if length:
                try:
                    body = json.loads(self.rfile.read(length))
                except ValueError:
                    return self._send(400, {"error": "JSON 格式错误"})
                if not isinstance(body, dict):
                    return self._send(400, {"error": "请求体必须是 JSON 对象"})

        conn = connect(self.db_path)
        try:
            result = fn(conn, m, parse_qs(url.query), body)
            if isinstance(result, Download):
                self._send(200, result.data, result.ctype, result.filename)
            else:
                self._send(200, result)
        except ERPError as e:
            self._send(400, {"error": str(e)})
        except (ValueError, TypeError) as e:
            self._send(400, {"error": f"参数错误: {e}"})
        except Exception:
            self._send(500, {"error": "服务器内部错误"})
        finally:
            conn.close()

    def do_GET(self): self._handle("GET")
    def do_POST(self): self._handle("POST")
    def do_PATCH(self): self._handle("PATCH")
    def do_DELETE(self): self._handle("DELETE")


def make_server(db_path=None, port=8765):
    handler = type("BoundHandler", (Handler,), {"db_path": db_path})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)


def serve(db_path=None, port=8765, open_browser=False):
    connect(db_path).close()  # 确保数据库已初始化
    server = make_server(db_path, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"个人 ERP 上位机已启动: {url}  （Ctrl+C 退出）")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        server.server_close()
