import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta

from erp import personal, tasks
from erp.cli import main
from erp.db import ERPError, connect
from erp.gantt import render_text
from erp.util import format_table, fmt_money, parse_date


class GanttTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")

    def test_range_validation(self):
        with self.assertRaises(ERPError):
            tasks.add_task(self.conn, "x", start="2025-03-10", due="2025-03-01")
        tid = tasks.add_task(self.conn, "x", start="2025-03-01", due="2025-03-10")
        with self.assertRaises(ERPError):
            tasks.update_task(self.conn, tid, start="2025-03-20")
        tasks.update_task(self.conn, tid, start="2025-03-02", due="2025-03-03")
        tasks.update_task(self.conn, tid, clear_start=True)
        self.assertIsNone(tasks.get_task(self.conn, tid)["start_date"])

    def test_gantt_data(self):
        tasks.add_task(self.conn, "a", start="2025-03-05", due="2025-03-08")
        tasks.add_task(self.conn, "b", due="2025-03-01")      # 开始日期取创建日，不晚于截止
        tasks.add_task(self.conn, "c")                          # 未排期
        done = tasks.add_task(self.conn, "d", start="2025-03-02", due="2025-03-03")
        tasks.set_status(self.conn, done, "done")
        items, unscheduled = tasks.gantt(self.conn)
        self.assertEqual([i["title"] for i in items], ["b", "a"])
        self.assertTrue(all(i["start"] <= i["end"] for i in items))
        self.assertTrue(items[0]["overdue"])
        self.assertEqual([u["title"] for u in unscheduled], ["c"])
        self.assertEqual(len(tasks.gantt(self.conn, include_done=True)[0]), 3)

    def test_render_text(self):
        ref = date(2025, 3, 6)
        items = [
            {"id": 1, "title": "设计评审", "project": None, "priority": 2, "status": "doing",
             "start": "2025-03-04", "end": "2025-03-08", "overdue": False},
            {"id": 2, "title": "已过期", "project": None, "priority": 1, "status": "todo",
             "start": "2025-03-01", "end": "2025-03-02", "overdue": True},
        ]
        out = render_text(items, ref)
        self.assertIn("2025-03", out)
        self.assertIn("=====", out)
        self.assertIn("!!", out)
        self.assertIn("03-04~03-08", out)
        self.assertEqual(render_text([], ref), "（无可排期任务）")
        # 显式范围：范围外的任务被过滤
        out = render_text(items, ref, date(2025, 3, 7), date(2025, 3, 9))
        self.assertNotIn("已过期", out)
        with self.assertRaises(ERPError):
            render_text(items, ref, date(2025, 3, 9), date(2025, 3, 1))
        # 过长范围自动截断
        far = [dict(items[0], start="2024-01-01", end="2026-01-01")]
        lines = render_text(far, ref, max_days=30).splitlines()
        self.assertLessEqual(len(lines[3]), 80)

    def test_migration_from_old_schema(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            raw = sqlite3.connect(path)
            raw.execute("""CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '', project_id INTEGER, priority INTEGER NOT NULL DEFAULT 2,
                status TEXT NOT NULL DEFAULT 'todo', due_date TEXT, created_at TEXT NOT NULL, completed_at TEXT)""")
            raw.execute("INSERT INTO tasks(title, created_at) VALUES ('old', '2025-01-01 00:00:00')")
            raw.commit()
            raw.close()
            conn = connect(path)
            self.assertIsNone(tasks.get_task(conn, 1)["start_date"])
            tasks.update_task(conn, 1, start="2025-01-02")
            conn.close()

    def test_cli_gantt(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "g.db")
            for argv in (["task", "add", "T", "--start", "today", "-d", "+3d"], ["task", "add", "U"],
                         ["gantt"], ["gantt", "--from", "today", "--to", "+5d"],
                         ["task", "update", "1", "--clear-start"]):
                self.assertEqual(main(["--db", db, *argv]), 0, argv)
            self.assertEqual(main(["--db", db, "task", "add", "bad", "--start", "+5d", "-d", "+1d"]), 1)
            self.assertEqual(main(["--db", db, "gantt", "--from", "+5d", "--to", "today"]), 1)

    def test_export_xlsx(self):
        import io
        import zipfile
        from xml.dom import minidom
        from erp.gantt import export_xlsx
        p = tasks.add_task(self.conn, "父&<任务>", start="2025-03-01", due="2025-03-04")
        a = tasks.add_task(self.conn, "=子 A", start="2025-03-02", due="2025-03-03", parent=p)
        b = tasks.add_task(self.conn, "B", start="2025-03-05", due="2025-03-06")
        tasks.add_task(self.conn, "未排期")
        tasks.add_link(self.conn, a, b, color="#112233", label="先后")
        items, unscheduled = tasks.gantt(self.conn)
        links = tasks.list_links(self.conn)
        data = export_xlsx(items, unscheduled, links, date(2025, 3, 3))
        z = zipfile.ZipFile(io.BytesIO(data))
        self.assertIsNone(z.testzip())
        for name in z.namelist():          # 所有部件都必须是合法 XML
            minidom.parseString(z.read(name))
        sheet1 = z.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("父&amp;&lt;任务&gt;", sheet1)
        self.assertIn('t="inlineStr"', sheet1)          # 字符串不会被当作公式
        self.assertIn("2025-03", sheet1)
        self.assertIn(f"#{a}", z.read("xl/worksheets/sheet2.xml").decode())
        self.assertIn("未排期", z.read("xl/worksheets/sheet3.xml").decode())
        # 显式范围校验、空数据
        with self.assertRaises(ERPError):
            export_xlsx(items, unscheduled, links, date(2025, 3, 3), date(2025, 3, 9), date(2025, 3, 1))
        with self.assertRaises(ERPError):
            export_xlsx(items, unscheduled, links, date(2025, 3, 3), date(2020, 1, 1), date(2025, 3, 1))
        empty = zipfile.ZipFile(io.BytesIO(export_xlsx([], [], [], date(2025, 3, 3))))
        self.assertEqual(empty.namelist().count("xl/worksheets/sheet1.xml"), 1)

    def test_cli_gantt_xlsx(self):
        import zipfile
        with tempfile.TemporaryDirectory() as d:
            db, out = os.path.join(d, "g.db"), os.path.join(d, "g.xlsx")
            self.assertEqual(main(["--db", db, "task", "add", "T", "--start", "today", "-d", "+3d"]), 0)
            self.assertEqual(main(["--db", db, "gantt", "--xlsx", out]), 0)
            self.assertIn("xl/workbook.xml", zipfile.ZipFile(out).namelist())
            self.assertEqual(main(["--db", db, "gantt", "--xlsx", out, "--from", "+5d", "--to", "today"]), 1)


class SubtaskLinkTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")

    def test_parent_child(self):
        tasks.add_project(self.conn, "P")
        a = tasks.add_task(self.conn, "a", project="P")
        b = tasks.add_task(self.conn, "b", parent=a)          # 缺省继承父任务项目
        self.assertEqual(tasks.get_task(self.conn, b)["project"], "P")
        self.assertEqual(tasks.get_task(self.conn, b)["parent_title"], "a")
        c = tasks.add_task(self.conn, "c", parent=b)
        with self.assertRaises(ERPError):
            tasks.update_task(self.conn, a, parent=c)           # 成环
        with self.assertRaises(ERPError):
            tasks.update_task(self.conn, a, parent=a)
        with self.assertRaises(ERPError):
            tasks.add_task(self.conn, "x", parent=999)
        tasks.update_task(self.conn, c, clear_parent=True)
        self.assertIsNone(tasks.get_task(self.conn, c)["parent_id"])
        tasks.delete_task(self.conn, a)                         # 删除父任务，子任务保留
        self.assertIsNone(tasks.get_task(self.conn, b)["parent_id"])

    def test_gantt_tree(self):
        a = tasks.add_task(self.conn, "parent")                 # 自身无日期，取子任务汇总
        b = tasks.add_task(self.conn, "child1", start="2025-03-05", due="2025-03-08", parent=a)
        c = tasks.add_task(self.conn, "child2", start="2025-03-01", due="2025-03-03", parent=a)
        tasks.add_task(self.conn, "child3", parent=a)           # 子任务未排期
        d = tasks.add_task(self.conn, "other", start="2025-02-01", due="2025-02-02")
        tasks.set_status(self.conn, c, "done")
        items, unscheduled = tasks.gantt(self.conn, include_done=True)
        self.assertEqual([i["title"] for i in items], ["other", "parent", "child2", "child1"])
        p = items[1]
        self.assertEqual((p["start"], p["end"], p["rollup"], p["depth"]), ("2025-03-01", "2025-03-08", True, 0))
        self.assertEqual((p["sub_total"], p["sub_done"]), (3, 1))
        self.assertEqual([i["depth"] for i in items], [0, 0, 1, 1])
        self.assertEqual(items[2]["parent_id"], a)
        self.assertEqual([(u["title"], u["depth"]) for u in unscheduled], [("child3", 1)])
        # 父任务自带日期时不汇总
        tasks.update_task(self.conn, a, start="2025-03-02", due="2025-03-03")
        p = next(i for i in tasks.gantt(self.conn, include_done=True)[0] if i["id"] == a)
        self.assertEqual((p["start"], p["end"], p["rollup"]), ("2025-03-02", "2025-03-03", False))
        # 父任务被过滤掉（已完成且不含已完成）时，子任务作为根显示
        tasks.set_status(self.conn, a, "done")
        items, _ = tasks.gantt(self.conn)
        self.assertEqual({i["title"]: i["depth"] for i in items}, {"other": 0, "child1": 0})

    def test_links(self):
        a, b, c = (tasks.add_task(self.conn, n, start="2025-03-01", due="2025-03-02") for n in "abc")
        lid = tasks.add_link(self.conn, a, b, color="#FF0000", width="3", dash="dashed", label="切换")
        l = tasks.list_links(self.conn)[0]
        self.assertEqual((l["src_id"], l["dst_id"], l["color"], l["width"], l["dash"], l["shape"], l["arrow"]),
                         (a, b, "#ff0000", 3, "dashed", "curve", "end"))
        tasks.add_link(self.conn, b, c)
        for src, dst in ((a, a), (a, b), (c, a), (a, 999)):     # 自环 / 重复 / 循环 / 不存在
            with self.assertRaises(ERPError):
                tasks.add_link(self.conn, src, dst)
        for bad in ({"color": "red"}, {"width": 0}, {"width": 9}, {"width": "x"}, {"dash": "wavy"},
                    {"shape": "zigzag"}, {"arrow": "x"}, {"label": "x" * 41}):
            with self.assertRaises(ERPError, msg=bad):
                tasks.update_link(self.conn, lid, **bad)
        tasks.update_link(self.conn, lid, shape="curve", arrow="both", label="")
        l = tasks.list_links(self.conn)[0]
        self.assertEqual((l["shape"], l["arrow"], l["label"], l["color"]), ("curve", "both", "", "#ff0000"))
        with self.assertRaises(ERPError):
            tasks.update_link(self.conn, lid)
        self.assertEqual(len(tasks.list_links(self.conn, [a, b])), 1)
        tasks.delete_task(self.conn, b)                          # 删除任务时级联删除连线
        self.assertEqual(tasks.list_links(self.conn), [])
        with self.assertRaises(ERPError):
            tasks.delete_link(self.conn, lid)

    def test_cli_parent_link(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "l.db")
            for argv in (["task", "add", "A", "--start", "today", "-d", "+3d"],
                         ["task", "add", "B", "--start", "+4d", "-d", "+6d", "--parent", "1"],
                         ["task", "show", "1"], ["task", "show", "2"],
                         ["link", "add", "1", "2", "--color", "#00ff00", "--dash", "dotted", "--label", "切换"],
                         ["link", "update", "1", "--shape", "curve"], ["link", "list"], ["gantt"],
                         ["task", "update", "2", "--clear-parent"], ["link", "delete", "1"]):
                self.assertEqual(main(["--db", db, *argv]), 0, argv)
            for argv in (["link", "add", "1", "1"], ["link", "delete", "9"], ["task", "update", "1", "--parent", "1"]):
                self.assertEqual(main(["--db", db, *argv]), 1, argv)


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")

    def test_project_and_task_flow(self):
        tasks.add_project(self.conn, "工作")
        with self.assertRaises(ERPError):
            tasks.add_project(self.conn, "工作")
        tid = tasks.add_task(self.conn, "写报告", project="工作", priority=1, due="+1d")
        self.assertEqual(len(tasks.list_tasks(self.conn)), 1)
        tasks.set_status(self.conn, tid, "done")
        self.assertEqual(tasks.list_tasks(self.conn), [])
        self.assertEqual(len(tasks.list_tasks(self.conn, include_done=True)), 1)
        self.assertEqual(tasks.list_projects(self.conn)[0]["done"], 1)

    def test_unknown_project(self):
        with self.assertRaises(ERPError):
            tasks.add_task(self.conn, "x", project="不存在")

    def test_overdue(self):
        tasks.add_task(self.conn, "过期", due="-2d")
        tasks.add_task(self.conn, "未过期", due="+2d")
        self.assertEqual([r["title"] for r in tasks.list_tasks(self.conn, overdue=True)], ["过期"])

    def test_update(self):
        tid = tasks.add_task(self.conn, "a", due="+1d")
        tasks.update_task(self.conn, tid, title="b", clear_due=True)
        t = tasks.get_task(self.conn, tid)
        self.assertEqual((t["title"], t["due_date"]), ("b", None))
        with self.assertRaises(ERPError):
            tasks.update_task(self.conn, tid)

    def test_timer(self):
        a = tasks.add_task(self.conn, "a")
        b = tasks.add_task(self.conn, "b")
        tasks.start_timer(self.conn, a)
        self.assertEqual(tasks.get_task(self.conn, a)["status"], "doing")
        tasks.start_timer(self.conn, b)  # 自动停止 a
        self.assertEqual(tasks.running_timer(self.conn)["task_id"], b)
        tasks.set_status(self.conn, b, "done")
        self.assertIsNone(tasks.running_timer(self.conn))
        with self.assertRaises(ERPError):
            tasks.stop_timer(self.conn)
        self.assertEqual(len(tasks.time_report(self.conn)), 2)


class PersonalTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(":memory:")

    def test_notes(self):
        personal.add_note(self.conn, "读书", "三体", "阅读, 科幻")
        self.assertEqual(len(personal.list_notes(self.conn, keyword="三体")), 1)
        self.assertEqual(len(personal.list_notes(self.conn, tag="科幻")), 1)
        self.assertEqual(len(personal.list_notes(self.conn, tag="科")), 0)

    def test_birthdays(self):
        ref = date(2025, 12, 28)
        personal.add_contact(self.conn, "甲", birthday="01-02")
        personal.add_contact(self.conn, "乙", birthday="1990-06-01")
        personal.add_contact(self.conn, "丙", birthday="02-29")
        result = personal.upcoming_birthdays(self.conn, 10, ref)
        self.assertEqual([(c["name"], d) for c, d in result], [("甲", 5)])
        with self.assertRaises(ERPError):
            personal.add_contact(self.conn, "丁", birthday="02-30")

    def test_finance(self):
        personal.add_transaction(self.conn, "income", "5000", "工资", on="2025-03-01")
        personal.add_transaction(self.conn, "expense", "12.5", "餐饮", on="2025-03-02")
        personal.add_transaction(self.conn, "expense", "100", "交通", on="2025-04-02")
        s = personal.finance_summary(self.conn, "2025-03")
        self.assertEqual((s["income"], s["expense"], s["balance"]), (500000, 1250, 498750))
        with self.assertRaises(ERPError):
            personal.add_transaction(self.conn, "expense", "-1")

    def test_habit_streak(self):
        personal.add_habit(self.conn, "跑步")
        today = date.today()
        for i in (0, 1, 2, 4):
            personal.check_habit(self.conn, "跑步", (today - timedelta(days=i)).isoformat())
        self.assertFalse(personal.check_habit(self.conn, "跑步"))
        h = personal.habit_status(self.conn)[0]
        self.assertEqual((h["streak"], h["total"], h["checked_today"]), (3, 4, True))


class UtilCliTests(unittest.TestCase):
    def test_parse_date(self):
        self.assertEqual(parse_date("2025-01-31"), "2025-01-31")
        with self.assertRaises(ERPError):
            parse_date("abc")

    def test_money_and_table(self):
        self.assertEqual(fmt_money(123456), "1,234.56")
        lines = format_table(["名称", "n"], [["中文", 1], ["ab", 22]]).splitlines()
        self.assertEqual(len(lines), 4)

    def test_cli_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "t.db")
            for argv in (["project", "add", "P"], ["task", "add", "T", "-p", "P", "-d", "today"],
                         ["task", "list"], ["fin", "add", "expense", "9.9", "-c", "餐饮"],
                         ["habit", "add", "读书"], ["habit", "check", "读书"], ["dashboard"]):
                self.assertEqual(main(["--db", db, *argv]), 0, argv)
            self.assertEqual(main(["--db", db, "task", "done", "999"]), 1)


if __name__ == "__main__":
    unittest.main()
