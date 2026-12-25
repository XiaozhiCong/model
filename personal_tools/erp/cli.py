"""命令行入口：python erp.py <模块> <操作> [参数]。"""
import argparse
import sys
import time
from datetime import datetime

from . import personal, tasks
from .db import ERPError, connect
from .util import fmt_duration, fmt_money, parse_date, print_table, today

P = tasks.PRIORITY_LABEL
S = tasks.STATUS_LABEL


# ---------- 展示辅助 ----------

def _task_rows(rows):
    t = today().strftime("%Y-%m-%d")
    out = []
    for r in rows:
        due = r["due_date"] or ""
        if due and r["status"] != "done" and due < t:
            due += " (逾期)"
        out.append([r["id"], r["title"], r["project"] or "", P[r["priority"]], S[r["status"]], due])
    return out


TASK_HEADERS = ["ID", "标题", "项目", "优先级", "状态", "截止"]


# ---------- 项目 / 任务 ----------

def project_add(conn, a):
    print(f"已创建项目 #{tasks.add_project(conn, a.name, a.desc)}: {a.name}")


def project_list(conn, a):
    print_table(["ID", "名称", "进度", "描述"],
                [[r["id"], r["name"], f'{r["done"]}/{r["total"]}', r["description"]]
                 for r in tasks.list_projects(conn)])


def project_delete(conn, a):
    tasks.delete_project(conn, a.name)
    print(f"已删除项目: {a.name}（其任务保留，仅解除关联）")


def task_add(conn, a):
    tid = tasks.add_task(conn, a.title, a.project, a.priority, a.due, a.desc, a.start, a.parent)
    print(f"已创建任务 #{tid}: {a.title}")


def task_list(conn, a):
    rows = tasks.list_tasks(conn, a.status, a.project, a.overdue, a.all, a.today, a.search)
    print_table(TASK_HEADERS, _task_rows(rows))


def task_show(conn, a):
    t = tasks.get_task(conn, a.id)
    print(f"#{t['id']} {t['title']}")
    print(f"项目: {t['project'] or '-'}  优先级: {P[t['priority']]}  状态: {S[t['status']]}")
    if t["parent_id"]:
        print(f"父任务: #{t['parent_id']} {t['parent_title']}")
    kids = tasks.list_children(conn, a.id)
    if kids:
        print("子任务: " + "、".join(f"#{k['id']} {k['title']}[{S[k['status']]}]" for k in kids))
    print(f"开始: {t['start_date'] or '-'}  截止: {t['due_date'] or '-'}  创建: {t['created_at']}  完成: {t['completed_at'] or '-'}")
    if t["description"]:
        print(f"描述: {t['description']}")


def task_update(conn, a):
    tasks.update_task(conn, a.id, a.title, a.desc, a.project, a.priority, a.due, a.clear_due,
                      a.start, a.clear_start, a.parent, a.clear_parent)
    print(f"已更新任务 #{a.id}")


def task_status(status, text):
    def handler(conn, a):
        tasks.set_status(conn, a.id, status)
        print(f"任务 #{a.id} {text}")
    return handler


def task_delete(conn, a):
    tasks.delete_task(conn, a.id)
    print(f"已删除任务 #{a.id}")


def timer_start(conn, a):
    tasks.start_timer(conn, a.id)
    print(f"开始计时: 任务 #{a.id}")


def timer_stop(conn, a):
    tid, secs = tasks.stop_timer(conn)
    print(f"停止计时: 任务 #{tid}，本次 {fmt_duration(secs)}")


def timer_status(conn, a):
    r = tasks.running_timer(conn)
    print(f"计时中: #{r['task_id']} {r['title']}（自 {r['started_at']}）" if r else "当前没有计时")


def timer_report(conn, a):
    rows = tasks.time_report(conn, a.days)
    print_table(["任务ID", "标题", "用时"], [[i, t, fmt_duration(s)] for i, t, s in rows])
    if rows:
        print(f"合计: {fmt_duration(sum(s for _, _, s in rows))}")


# ---------- 个人管理 ----------

def note_add(conn, a):
    print(f"已记录笔记 #{personal.add_note(conn, a.title, a.content, a.tags)}")


def note_list(conn, a):
    print_table(["ID", "标题", "标签", "创建时间"],
                [[r["id"], r["title"], r["tags"], r["created_at"]]
                 for r in personal.list_notes(conn, a.search, a.tag)])


def note_show(conn, a):
    n = personal.get_note(conn, a.id)
    print(f"#{n['id']} {n['title']}  [{n['tags']}]  {n['created_at']}\n\n{n['content']}")


def note_delete(conn, a):
    personal.delete_note(conn, a.id)
    print(f"已删除笔记 #{a.id}")


def contact_add(conn, a):
    print(f"已添加联系人 #{personal.add_contact(conn, a.name, a.phone, a.email, a.birthday, a.note)}")


def contact_list(conn, a):
    print_table(["ID", "姓名", "电话", "邮箱", "生日", "备注"],
                [[r["id"], r["name"], r["phone"], r["email"], r["birthday"] or "", r["note"]]
                 for r in personal.list_contacts(conn, a.search)])


def contact_delete(conn, a):
    personal.delete_contact(conn, a.id)
    print(f"已删除联系人 #{a.id}")


def contact_birthdays(conn, a):
    print_table(["姓名", "生日", "还有(天)"],
                [[c["name"], c["birthday"], d] for c, d in personal.upcoming_birthdays(conn, a.days)])


def fin_add(conn, a):
    tid = personal.add_transaction(conn, a.kind, a.amount, a.category, a.note, a.date)
    print(f"已记账 #{tid}")


def fin_list(conn, a):
    print_table(["ID", "日期", "类型", "分类", "金额", "备注"],
                [[r["id"], r["date"], "收入" if r["kind"] == "income" else "支出",
                  r["category"], fmt_money(r["cents"]), r["note"]]
                 for r in personal.list_transactions(conn, a.month, a.limit)])


def fin_delete(conn, a):
    personal.delete_transaction(conn, a.id)
    print(f"已删除账目 #{a.id}")


def fin_summary(conn, a):
    s = personal.finance_summary(conn, a.month)
    print(f"{s['month']}  收入 {fmt_money(s['income'])}  支出 {fmt_money(s['expense'])}"
          f"  结余 {fmt_money(s['balance'])}")
    if s["by_category"]:
        print_table(["支出分类", "金额", "占比"],
                    [[c, fmt_money(v), f"{v * 100 / s['expense']:.1f}%"] for c, v in s["by_category"]])


def habit_add(conn, a):
    print(f"已创建习惯 #{personal.add_habit(conn, a.name)}: {a.name}")


def habit_check(conn, a):
    new = personal.check_habit(conn, a.name, a.date)
    print(f"打卡成功: {a.name}" if new else f"已打过卡: {a.name}")


def habit_list(conn, a):
    print_table(["ID", "习惯", "今日", "连续(天)", "累计(天)"],
                [[h["id"], h["name"], "已打卡" if h["checked_today"] else "未打卡", h["streak"], h["total"]]
                 for h in personal.habit_status(conn)])


def habit_delete(conn, a):
    personal.delete_habit(conn, a.name)
    print(f"已删除习惯: {a.name}")


# ---------- 仪表盘 ----------

def dashboard(conn, a):
    print(f"===== 个人 ERP 仪表盘 · {today()} =====")
    timer = tasks.running_timer(conn)
    if timer:
        print(f"\n[计时中] #{timer['task_id']} {timer['title']}（自 {timer['started_at']}）")

    print("\n[逾期任务]")
    print_table(TASK_HEADERS, _task_rows(tasks.list_tasks(conn, overdue=True)), "（无）")
    print("\n[今日截止]")
    print_table(TASK_HEADERS, _task_rows(tasks.list_tasks(conn, due_today=True)), "（无）")
    print("\n[进行中]")
    print_table(TASK_HEADERS, _task_rows(tasks.list_tasks(conn, status="doing")), "（无）")

    print("\n[本月收支]")
    s = personal.finance_summary(conn)
    print(f"收入 {fmt_money(s['income'])}  支出 {fmt_money(s['expense'])}  结余 {fmt_money(s['balance'])}")

    print("\n[习惯打卡]")
    print_table(["习惯", "今日", "连续(天)"],
                [[h["name"], "已打卡" if h["checked_today"] else "未打卡", h["streak"]]
                 for h in personal.habit_status(conn)], "（无）")

    print("\n[7 天内生日]")
    print_table(["姓名", "生日", "还有(天)"],
                [[c["name"], c["birthday"], d] for c, d in personal.upcoming_birthdays(conn, 7)], "（无）")


def _link_style(a):
    return {k: getattr(a, k) for k in ("color", "width", "dash", "shape", "arrow", "label")}


def link_add(conn, a):
    lid = tasks.add_link(conn, a.src, a.dst, **_link_style(a))
    print(f"已创建连线 #{lid}: #{a.src} -> #{a.dst}")


def link_update(conn, a):
    tasks.update_link(conn, a.id, **_link_style(a))
    print(f"已更新连线 #{a.id}")


def link_delete(conn, a):
    tasks.delete_link(conn, a.id)
    print(f"已删除连线 #{a.id}")


def link_list(conn, a):
    print_table(["ID", "先", "后", "颜色", "线宽", "线型", "形状", "箭头", "标注"],
                [[r["id"], f"#{r['src_id']}", f"#{r['dst_id']}", r["color"], r["width"], r["dash"],
                  r["shape"], r["arrow"], r["label"]] for r in tasks.list_links(conn)])


def gantt_cmd(conn, a):
    from .gantt import XLSX_MAX_DAYS, export_xlsx, render_text
    items, unscheduled = tasks.gantt(conn, a.project, a.all)
    if a.xlsx:
        links = tasks.list_links(conn, [i["id"] for i in items])
        data = export_xlsx(items, unscheduled, links, today(), _opt_date(a.date_from), _opt_date(a.date_to),
                           max(a.max_days, XLSX_MAX_DAYS))
        with open(a.xlsx, "wb") as f:
            f.write(data)
        print(f"已导出甘特图: {a.xlsx}（{len(items)} 个任务）")
        return
    print(render_text(items, today(), _opt_date(a.date_from), _opt_date(a.date_to), a.max_days))
    links = tasks.list_links(conn, [i["id"] for i in items])
    if links:
        print("先后关系: " + "，".join(f"#{r['src_id']}→#{r['dst_id']}" for r in links))
    if unscheduled:
        print("\n未排期（无开始/截止日期）: " + "、".join(f"#{u['id']} {u['title']}" for u in unscheduled))


def _opt_date(text):
    s = parse_date(text)
    return datetime.strptime(s, "%Y-%m-%d").date() if s else None


def web_cmd(conn, a):
    from .web import serve
    serve(a.db, a.port, a.open)


def git_status(conn, a):
    from .gitsync import status
    s = status(a.path)
    print(f"仓库: {s['repo']}\n提交范围: {s['path']}\n本地分支: {s['branch'] or '分离 HEAD'}  远端: {s['remote'] or '未配置'}")
    if s['sync_branch']:
        print(f"拉取: {s['sync_branch']} -> {s['branch']}\n上传: {s['branch']} -> {s['sync_branch']}")
    else:
        print("拉取和上传不可用")
    if s["ahead"] is not None:
        print(f"领先 {s['ahead']} / 落后 {s['behind']}（以上次拉取为准）")
    print("\n".join(s["changes"]) or "没有未提交的改动")


def git_run(conn, a):
    from .gitsync import summary, sync
    if a.every is None:
        print(summary(sync(a.path, a.action, a.message)))
        return
    if a.every < 1:
        raise ERPError("间隔至少 1 分钟")
    print(f"每 {a.every} 分钟自动执行一次（Ctrl+C 退出）")
    try:
        while True:
            try:
                text = summary(sync(a.path, a.action, a.message))
            except ERPError as e:
                text = f"错误: {e}"
            print(f"[{datetime.now():%H:%M:%S}] {text}", flush=True)
            time.sleep(a.every * 60)
    except KeyboardInterrupt:
        print("\n已退出")


# ---------- 解析器 ----------

def build_parser():
    p = argparse.ArgumentParser(prog="erp", description="个人 ERP 工具：任务管理 + 个人管理")
    p.add_argument("--db", help="数据库路径（默认 data/erp.db，或环境变量 ERP_DB）")
    mod = p.add_subparsers(dest="module", required=True, metavar="模块")

    def group(name, help_):
        g = mod.add_parser(name, help=help_)
        return g.add_subparsers(dest="action", required=True, metavar="操作")

    def cmd(sub, name, func, help_):
        c = sub.add_parser(name, help=help_)
        c.set_defaults(func=func)
        return c

    d = mod.add_parser("dashboard", help="今日总览")
    d.set_defaults(func=dashboard)

    w = mod.add_parser("web", help="启动本地 Web 上位机界面")
    w.add_argument("--port", type=int, default=8765)
    w.add_argument("--open", action="store_true", help="自动打开浏览器")
    w.set_defaults(func=web_cmd)

    gt = mod.add_parser("gantt", help="终端甘特图")
    gt.add_argument("-p", "--project")
    gt.add_argument("-a", "--all", action="store_true", help="包含已完成")
    gt.add_argument("--from", dest="date_from", help="起始日期")
    gt.add_argument("--to", dest="date_to", help="结束日期")
    gt.add_argument("--max-days", type=int, default=90, help="自动范围的最大天数")
    gt.add_argument("--xlsx", metavar="文件", help="导出为 Excel 文件（.xlsx）而不是打印到终端")
    gt.set_defaults(func=gantt_cmd)

    # git
    g = group("git", "Git 自动上传 / 下拉")
    path_help = "只提交该目录内的改动（默认本项目目录，或环境变量 ERP_GIT_PATH）"
    c = cmd(g, "status", git_status, "查看仓库状态"); c.add_argument("--path", help=path_help)
    for name, h in [("sync", "提交 + 下拉 + 上传"), ("pull", "仅下拉"), ("push", "提交 + 上传")]:
        c = cmd(g, name, git_run, h)
        c.add_argument("--path", help=path_help)
        c.add_argument("-m", "--message", help="提交说明")
        c.add_argument("--every", type=int, metavar="分钟", help="按间隔持续自动执行")

    # project
    g = group("project", "项目管理")
    c = cmd(g, "add", project_add, "新建项目"); c.add_argument("name"); c.add_argument("--desc", default="")
    cmd(g, "list", project_list, "项目列表")
    c = cmd(g, "delete", project_delete, "删除项目"); c.add_argument("name")

    # task
    g = group("task", "任务管理")
    c = cmd(g, "add", task_add, "新建任务")
    c.add_argument("title")
    c.add_argument("-p", "--project")
    c.add_argument("-P", "--priority", type=int, default=2, choices=[1, 2, 3], help="1高 2中 3低")
    c.add_argument("-d", "--due", help="截止日期: YYYY-MM-DD / today / +3d")
    c.add_argument("--desc", default="")
    c.add_argument("--start", help="开始日期（甘特图用）")
    c.add_argument("--parent", type=int, help="父任务 ID（创建为子任务）")
    c = cmd(g, "list", task_list, "任务列表（默认不含已完成）")
    c.add_argument("-s", "--status", choices=["todo", "doing", "done"])
    c.add_argument("-p", "--project")
    c.add_argument("--overdue", action="store_true", help="仅逾期")
    c.add_argument("--today", action="store_true", help="仅今日截止")
    c.add_argument("-a", "--all", action="store_true", help="包含已完成")
    c.add_argument("--search", help="按关键字过滤")
    c = cmd(g, "show", task_show, "任务详情"); c.add_argument("id", type=int)
    c = cmd(g, "update", task_update, "修改任务")
    c.add_argument("id", type=int)
    c.add_argument("--title"); c.add_argument("--desc"); c.add_argument("-p", "--project")
    c.add_argument("-P", "--priority", type=int, choices=[1, 2, 3])
    c.add_argument("-d", "--due"); c.add_argument("--clear-due", action="store_true")
    c.add_argument("--start"); c.add_argument("--clear-start", action="store_true")
    c.add_argument("--parent", type=int); c.add_argument("--clear-parent", action="store_true")
    for name, status, text, h in [("start", "doing", "已开始", "开始任务"),
                                  ("done", "done", "已完成", "完成任务"),
                                  ("reopen", "todo", "已重新打开", "重新打开任务")]:
        c = cmd(g, name, task_status(status, text), h); c.add_argument("id", type=int)
    c = cmd(g, "delete", task_delete, "删除任务"); c.add_argument("id", type=int)

    # link
    def style_args(c, defaults):
        d = tasks.LINK_DEFAULTS if defaults else {}
        c.add_argument("--color", default=d.get("color"), help="颜色 #rrggbb")
        c.add_argument("--width", type=int, default=d.get("width"), help="线宽 1~8")
        c.add_argument("--dash", default=d.get("dash"), choices=tasks.LINK_DASH, help="线型")
        c.add_argument("--shape", default=d.get("shape"), choices=tasks.LINK_SHAPE, help="走线形状")
        c.add_argument("--arrow", default=d.get("arrow"), choices=tasks.LINK_ARROW, help="箭头")
        c.add_argument("--label", default=d.get("label"), help="线上标注")

    g = group("link", "任务先后连线（甘特图绘图）")
    c = cmd(g, "add", link_add, "新建连线：src 先于 dst")
    c.add_argument("src", type=int); c.add_argument("dst", type=int); style_args(c, True)
    c = cmd(g, "update", link_update, "修改连线样式")
    c.add_argument("id", type=int); style_args(c, False)
    cmd(g, "list", link_list, "连线列表")
    c = cmd(g, "delete", link_delete, "删除连线"); c.add_argument("id", type=int)

    # timer
    g = group("timer", "任务计时")
    c = cmd(g, "start", timer_start, "开始计时"); c.add_argument("id", type=int)
    cmd(g, "stop", timer_stop, "停止计时")
    cmd(g, "status", timer_status, "当前计时")
    c = cmd(g, "report", timer_report, "用时报表"); c.add_argument("--days", type=int, default=7)

    # note
    g = group("note", "笔记")
    c = cmd(g, "add", note_add, "新建笔记")
    c.add_argument("title"); c.add_argument("-c", "--content", default=""); c.add_argument("-t", "--tags", default="")
    c = cmd(g, "list", note_list, "笔记列表")
    c.add_argument("--search"); c.add_argument("--tag")
    c = cmd(g, "show", note_show, "查看笔记"); c.add_argument("id", type=int)
    c = cmd(g, "delete", note_delete, "删除笔记"); c.add_argument("id", type=int)

    # contact
    g = group("contact", "联系人")
    c = cmd(g, "add", contact_add, "添加联系人")
    c.add_argument("name"); c.add_argument("--phone", default=""); c.add_argument("--email", default="")
    c.add_argument("--birthday", help="YYYY-MM-DD 或 MM-DD"); c.add_argument("--note", default="")
    c = cmd(g, "list", contact_list, "联系人列表"); c.add_argument("--search")
    c = cmd(g, "delete", contact_delete, "删除联系人"); c.add_argument("id", type=int)
    c = cmd(g, "birthdays", contact_birthdays, "即将到来的生日"); c.add_argument("--days", type=int, default=30)

    # finance
    g = group("fin", "收支记账")
    c = cmd(g, "add", fin_add, "记一笔")
    c.add_argument("kind", choices=["income", "expense"])
    c.add_argument("amount", help="金额（元）")
    c.add_argument("-c", "--category", default="其他"); c.add_argument("-n", "--note", default="")
    c.add_argument("-d", "--date")
    c = cmd(g, "list", fin_list, "账目列表")
    c.add_argument("-m", "--month", help="YYYY-MM"); c.add_argument("--limit", type=int, default=50)
    c = cmd(g, "delete", fin_delete, "删除账目"); c.add_argument("id", type=int)
    c = cmd(g, "summary", fin_summary, "月度汇总"); c.add_argument("-m", "--month", help="YYYY-MM")

    # habit
    g = group("habit", "习惯打卡")
    c = cmd(g, "add", habit_add, "新建习惯"); c.add_argument("name")
    c = cmd(g, "check", habit_check, "打卡"); c.add_argument("name"); c.add_argument("-d", "--date")
    cmd(g, "list", habit_list, "习惯列表与连续天数")
    c = cmd(g, "delete", habit_delete, "删除习惯"); c.add_argument("name")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    conn = connect(args.db)
    try:
        args.func(conn, args)
    except ERPError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0
