import http.client
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from erp.web import make_server


class WebApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.server = make_server(os.path.join(cls.tmp.name, "w.db"), port=0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def call(self, method, path, body=None, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def json(self, method, path, body=None):
        status, raw = self.call(method, path, body)
        return status, json.loads(raw)

    def test_index(self):
        status, raw = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("个人 ERP".encode(), raw)
        self.assertEqual(self.call("GET", "/favicon.ico"), (204, b""))
        with urllib.request.urlopen(self.base + "/") as r:  # 头像为 data URL，CSP 需放行
            self.assertIn("img-src 'self' data:;", r.headers["Content-Security-Policy"])

    def test_finance_list_returns_whole_month(self):
        for i in range(60):
            self.json("POST", "/api/finance", {"kind": "expense", "amount": "1", "date": "2024-02-01"})
        self.assertEqual(len(self.json("GET", "/api/finance?month=2024-02")[1]), 60)

    def test_task_flow(self):
        self.assertEqual(self.json("POST", "/api/projects", {"name": "W"})[0], 200)
        s, d = self.json("POST", "/api/tasks", {"title": "t1", "project": "W", "priority": 1, "due": "-1d"})
        self.assertEqual(s, 200)
        tid = d["id"]
        s, tasks = self.json("GET", "/api/tasks")
        self.assertTrue(any(t["id"] == tid and t["overdue"] for t in tasks))
        self.assertEqual(self.json("POST", "/api/timer/start", {"id": tid})[0], 200)
        self.assertEqual(self.json("GET", "/api/timer")[1]["timer"]["task_id"], tid)
        self.assertEqual(self.json("PATCH", f"/api/tasks/{tid}", {"status": "done"})[0], 200)
        self.assertIsNone(self.json("GET", "/api/timer")[1]["timer"])
        self.assertEqual(self.json("DELETE", f"/api/tasks/{tid}")[0], 200)
        self.assertEqual(self.json("GET", "/api/dashboard")[0], 200)

    def test_gantt_api(self):
        s, d = self.json("POST", "/api/tasks", {"title": "g1", "start": "2025-03-01", "due": "2025-03-05"})
        self.assertEqual(s, 200)
        tid = d["id"]
        self.json("POST", "/api/tasks", {"title": "g-unscheduled"})
        s, g = self.json("GET", "/api/gantt")
        self.assertEqual(s, 200)
        item = next(i for i in g["items"] if i["id"] == tid)
        self.assertEqual((item["start"], item["end"]), ("2025-03-01", "2025-03-05"))
        self.assertTrue(any(u["title"] == "g-unscheduled" for u in g["unscheduled"]))
        # 拖动排期：同时更新开始和截止
        self.assertEqual(self.json("PATCH", f"/api/tasks/{tid}", {"start": "2025-04-10", "due": "2025-04-12"})[0], 200)
        item = next(i for i in self.json("GET", "/api/gantt")[1]["items"] if i["id"] == tid)
        self.assertEqual((item["start"], item["end"]), ("2025-04-10", "2025-04-12"))
        self.assertEqual(self.json("PATCH", f"/api/tasks/{tid}", {"start": "2025-05-01"})[0], 400)
        self.assertEqual(self.json("PATCH", f"/api/tasks/{tid}", {"start": ""})[0], 200)

    def test_gantt_filters_match_task_list(self):
        a = self.json("POST", "/api/tasks", {"title": "F-alpha", "start": "2025-07-01", "due": "2025-07-02"})[1]["id"]
        b = self.json("POST", "/api/tasks", {"title": "F-beta", "start": "2025-07-03", "due": "2025-07-04"})[1]["id"]
        self.json("PATCH", f"/api/tasks/{b}", {"status": "doing"})
        ids = lambda g: {i["id"] for i in g["items"]}
        self.assertEqual(ids(self.json("GET", "/api/gantt?search=F-alpha")[1]) & {a, b}, {a})
        self.assertEqual(ids(self.json("GET", "/api/gantt?status=doing")[1]) & {a, b}, {b})
        self.assertEqual(self.json("GET", "/api/gantt?status=bogus")[0], 400)

    def test_gantt_export_xlsx(self):
        import io
        import zipfile
        self.json("POST", "/api/tasks", {"title": "X-export", "start": "2025-08-01", "due": "2025-08-03"})
        req = urllib.request.Request(self.base + "/api/gantt/export?search=X-export")
        with urllib.request.urlopen(req) as r:
            self.assertEqual(r.status, 200)
            self.assertIn("spreadsheetml.sheet", r.headers["Content-Type"])
            self.assertRegex(r.headers["Content-Disposition"], r'attachment; filename="gantt_\d{8}\.xlsx"')
            data = r.read()
        z = zipfile.ZipFile(io.BytesIO(data))
        self.assertIn("X-export", z.read("xl/worksheets/sheet1.xml").decode())
        self.assertEqual(self.json("GET", "/api/gantt/export?status=bogus")[0], 400)
        self.assertEqual(self.json("GET", "/api/gantt/export?from=2025-09-01&to=2025-08-01")[0], 400)
        self.assertEqual(self.json("GET", "/api/gantt/export?from=2020-01-01&to=2025-01-01")[0], 400)
        s, _ = self.call("GET", "/api/gantt/export", headers={"Origin": "http://evil.com"})
        self.assertEqual(s, 403)

    def test_subtask_and_links_api(self):
        s, d = self.json("POST", "/api/tasks", {"title": "L-parent"})
        pid = d["id"]
        s, d = self.json("POST", "/api/tasks", {"title": "L-a", "start": "2025-06-01", "due": "2025-06-03", "parent": pid})
        self.assertEqual(s, 200)
        a = d["id"]
        b = self.json("POST", "/api/tasks", {"title": "L-b", "start": "2025-06-05", "due": "2025-06-06", "parent": None})[1]["id"]
        s, lk = self.json("POST", "/api/links", {"src": a, "dst": b, "color": "#112233", "width": 3, "dash": "dotted"})
        self.assertEqual(s, 200)
        g = self.json("GET", "/api/gantt")[1]
        self.assertEqual(next(i for i in g["items"] if i["id"] == pid)["rollup"], True)
        self.assertEqual(next(i for i in g["items"] if i["id"] == a)["parent_id"], pid)
        link = next(l for l in g["links"] if l["id"] == lk["id"])
        self.assertEqual((link["src_id"], link["dst_id"], link["color"], link["width"], link["dash"]), (a, b, "#112233", 3, "dotted"))
        self.assertIn("color", g["link_defaults"])
        self.assertEqual(self.json("PATCH", f"/api/links/{lk['id']}", {"shape": "curve", "arrow": "both"})[0], 200)
        self.assertEqual(self.json("PATCH", f"/api/links/{lk['id']}", {"color": "bad"})[0], 400)
        self.assertEqual(self.json("POST", "/api/links", {"src": b, "dst": a})[0], 400)   # 循环
        self.assertEqual(self.json("POST", "/api/links", {"src": a})[0], 400)
        # 改父任务 / 取消父任务 / 成环
        self.assertEqual(self.json("PATCH", f"/api/tasks/{pid}", {"parent": a})[0], 400)
        self.assertEqual(self.json("PATCH", f"/api/tasks/{a}", {"parent": None})[0], 200)
        self.assertEqual(self.json("PATCH", f"/api/tasks/{a}", {"parent": pid})[0], 200)
        self.assertEqual(self.json("DELETE", f"/api/links/{lk['id']}")[0], 200)
        self.assertEqual(self.json("DELETE", f"/api/links/{lk['id']}")[0], 400)

    def test_personal_endpoints(self):
        self.assertEqual(self.json("POST", "/api/notes", {"title": "n", "tags": "a,b"})[0], 200)
        self.assertEqual(len(self.json("GET", "/api/notes?tag=a")[1]), 1)
        self.assertEqual(self.json("POST", "/api/contacts", {"name": "甲", "birthday": "01-02"})[0], 200)
        self.assertEqual(self.json("POST", "/api/finance", {"kind": "expense", "amount": "12.5"})[0], 200)
        self.assertEqual(self.json("GET", "/api/finance/summary")[1]["expense"], 1250)
        self.assertEqual(self.json("POST", "/api/habits", {"name": "跑步"})[0], 200)
        self.assertTrue(self.json("POST", "/api/habits/check", {"name": "跑步"})[1]["new"])
        self.assertEqual(self.json("DELETE", "/api/habits?name=%E8%B7%91%E6%AD%A5")[0], 200)

    def test_profile_activity_search_counts(self):
        self.json("POST", "/api/projects", {"name": "ActP"})
        tid = self.json("POST", "/api/tasks", {"title": "活动任务zz", "project": "ActP"})[1]["id"]
        self.json("PATCH", f"/api/tasks/{tid}", {"status": "done"})
        self.json("POST", "/api/notes", {"title": "活动笔记zz"})
        self.json("POST", "/api/contacts", {"name": "联系人zz"})
        self.json("POST", "/api/habits", {"name": "习惯zz"})
        self.json("POST", "/api/habits/check", {"name": "习惯zz"})
        s, act = self.json("GET", "/api/activity?days=30")
        self.assertEqual(s, 200)
        kinds = {e["kind"] for e in act["events"]}
        self.assertTrue({"task_new", "task_done", "note", "habit"} <= kinds)
        self.assertEqual(sum(act["days"].values()), act["total"])
        self.assertGreaterEqual(act["total"], 4)
        s, res = self.json("GET", "/api/search?q=zz")
        self.assertEqual(s, 200)
        self.assertEqual([t["title"] for t in res["tasks"]], ["活动任务zz"])
        self.assertEqual(len(res["notes"]), 1)
        self.assertEqual(len(res["contacts"]), 1)
        self.assertEqual([p["name"] for p in self.json("GET", "/api/search?q=actp")[1]["projects"]], ["ActP"])
        self.assertEqual(self.json("GET", "/api/search?q=")[1]["tasks"], [])
        c = self.json("GET", "/api/dashboard")[1]["counts"]
        self.assertGreaterEqual(c["done_tasks"], 1)
        self.assertGreaterEqual(c["projects"], 1)
        self.assertGreaterEqual(c["notes"], 1)

    def test_errors(self):
        self.assertEqual(self.json("POST", "/api/tasks", {"title": ""})[0], 400)
        self.assertEqual(self.json("POST", "/api/tasks", {"title": 123})[0], 400)
        self.assertEqual(self.json("POST", "/api/finance", {"kind": "expense", "amount": "-1"})[0], 400)
        self.assertEqual(self.json("DELETE", "/api/tasks/99999")[0], 400)
        self.assertEqual(self.json("GET", "/api/nope")[0], 404)

    def test_security(self):
        # 非 JSON 的写请求被拒绝（阻止跨站表单提交）
        status, _ = self.call("POST", "/api/notes", {"title": "x"}, {"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        # 非本地 Host（DNS 重绑定）与外部 Origin 被拒绝
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1])
        conn.putrequest("GET", "/api/tasks", skip_host=True)
        conn.putheader("Host", "evil.com")
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()
        self.assertEqual(self.call("GET", "/api/tasks", headers={"Origin": "http://evil.com"})[0], 403)


if __name__ == "__main__":
    unittest.main()
