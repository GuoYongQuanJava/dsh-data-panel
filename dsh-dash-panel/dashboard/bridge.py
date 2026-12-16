"""One Dash worker per Harness session. File actions use host paths, never upload names."""
import json
import logging
import math
import os
from pathlib import Path
import secrets
import stat
import sys
import threading
from statistics import mean

import history_store as store

from reader import LIMIT

critical = threading.Lock()


def watch_parent():
    # Start before importing Dash or restoring a potentially large previous report.
    sys.stdin.buffer.read(1)
    with critical:
        os._exit(0)


if __name__ == "__main__":
    config = json.loads(sys.stdin.buffer.readline())
    threading.Thread(target=watch_parent,daemon=True).start()
    os.environ["ACMI_HISTORY_DB"] = config["db"]
    os.environ["PANEL_PREFIX"] = "/" + secrets.token_urlsafe(32) + "/"

import app
from flask import request, abort


def snapshot(path):
    path = Path(path)
    if (not path.is_absolute() or path.suffix.lower() != ".acmi" or path.drive.startswith("\\")
            or ":" in str(path)[2:] or path.resolve() != path):
        raise ValueError("请选择本地 ACMI 原文件，不能使用链接或网络路径。")
    with path.open("rb") as f:
        return read_file(f)


def read_file(f):
    info = os.fstat(f.fileno())
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= LIMIT:
        raise ValueError("需要有效的 ACMI 文件，大小上限 32 MiB。")
    raw = f.read(LIMIT + 1)
    if len(raw) != info.st_size:
        raise ValueError("文件正在变化，请稍后重试。")
    return raw


def describe(result):
    points = result["points"]
    stats = {}
    for key in result["metrics"][:24]:
        values = [p["values"][key] for p in points if p["values"][key] is not None]
        if values:
            stats[key] = dict(min=min(values), max=max(values), mean=mean(values))
    events = [p for p in points if p["reasons"] or p["gap"]]
    return dict(filename=result["filename"], history_id=result["history_id"], points=len(points),
                groups=list(result["periods"])[:100], metrics=result["metrics"][:100],
                anomalies=sum(bool(p["reasons"]) for p in points),
                gaps=sum(bool(p["gap"]) for p in points),
                first_events=[{k:p[k] for k in ("group","time","reasons","gap")} for p in events[:30]],
                statistics=stats, warnings=result["warnings"][:20])


def existing(ident):
    row = store.read(ident)
    if row is None:
        raise ValueError("找不到该历史记录。")
    return row


class Panel:
    def __init__(self, root, session):
        self.root = Path(root).resolve() if root else None
        self.session = session
        self.key = self.ident = self.pending = None
        self.chart = {}
        self.revision = 0
        self.lock = threading.RLock()
        last = store.previous(session)
        if last and (row := store.read(last)):
            self.restore(row)

    def activate(self, key, ident):
        with self.lock:
            if not store.remember(self.session, ident):
                with app.LOCK:
                    app.CACHE.pop(key, None)
                raise ValueError("记录已删除，无法继续加载。")
            self.key, self.ident = key, ident
            self.chart = {}
            self.revision += 1

    def restore(self, row):
        return self.consume(app.analyze_stream(row["filename"], row["content"], row, on_ready=self.activate))

    def consume(self, response):
        for line in response.response:
            event = json.loads(line)
            if "error" in event:
                raise ValueError(event["error"])
        return describe(self.report())

    def state(self):
        with self.lock:
            if self.ident and store.previous(self.session) != self.ident:
                with app.LOCK:
                    app.CACHE.clear()
                self.ident = self.key = None
                self.chart = {}
                self.revision += 1
            return dict(key=self.key, history_id=self.ident, chart=self.chart,
                        revision=self.revision, pending=self.pending)

    def report(self):
        result = app.current(self.state())
        if not result:
            raise ValueError("请先加载实验数据。")
        return result

    def command(self, data):
        action = data["action"]
        if action == "open":
            return {"opened": True}
        if action == "history":
            return store.entries()[:100]
        if action == "load":
            if not self.root or not data.get("path"):
                raise ValueError("请指定当前工作区内的 ACMI 文件。")
            path = Path(os.path.abspath(self.root / data["path"]))
            if not path.is_relative_to(self.root):
                raise ValueError("不能读取工作区以外的文件。")
            raw = snapshot(path)
            return self.consume(app.analyze_stream(path.name, raw, on_ready=self.activate))
        if action == "restore":
            return self.restore(existing(data.get("id")))
        if action == "summary":
            return describe(self.report())
        if action == "compare":
            ids = data.get("ids", [])
            if len(ids) != 2:
                raise ValueError("比较需要两个历史 ID。")
            out = []
            for ident in ids:
                row = existing(ident)
                rows, _ = app.read_acmi(row["content"])
                out.append(describe(dict(app.analyze(rows), filename=row["filename"], history_id=ident)))
            return out
        if action == "chart":
            with self.lock:
                report = self.report()
                chart = {k:data[k] for k in ("metric", "view", "group") if k in data}
                if (chart.get("view","line") not in app.VIEWS or
                    chart.get("metric",report["metrics"][0]) not in report["metrics"] or
                    (chart.get("group") and chart["group"] not in report["periods"])):
                    raise ValueError("图表、对象或指标无效，请先读取 summary。")
                if "start" in data or "end" in data:
                    a,b = data.get("start"), data.get("end")
                    if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (a,b)) or a >= b:
                        raise ValueError("需指定递增的开始和结束秒数。")
                    chart["interval"] = [a,b]
                self.chart = chart
                self.revision += 1
                return chart
        if action == "request_delete":
            row = existing(data.get("id"))
            self.pending = dict(id=row["id"],filename=row["filename"],uploaded_at=row["uploaded_at"])
            return {"pending": "请在分析页面确认删除历史副本，原文件保留。"}
        raise ValueError("未知操作。")

    def remove(self, ident):
        with critical:
            if not store.delete(ident):
                return False
        with app.LOCK:
            for key, item in list(app.CACHE.items()):
                if item.get("history_id") == ident:
                    app.CACHE.pop(key)
        self.state()
        return True



def routes(panel, secret):
    server = app.app.server

    @server.errorhandler(ValueError)
    @server.errorhandler(OSError)
    @server.errorhandler(app.sqlite3.Error)
    def error(exc):
        return {"error":str(exc)}, 400

    @server.after_request
    def private(response):
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @server.post("/control")
    def control():
        if not secrets.compare_digest(request.headers.get("X-Panel-Host",""), secret):
            abort(403)
        return panel.command(request.get_json())

    @server.get("/state")
    def state():
        return panel.state()

    @server.post("/dismiss")
    def dismiss():
        if panel.pending and panel.pending["id"] == request.get_json().get("id"):
            panel.pending = None
        return {}

    @server.post("/analysis")
    def upload():
        name = Path(app.unquote(request.headers.get("X-Filename", ""))).name
        if not name.lower().endswith(".acmi") or not 0 < (request.content_length or 0) <= LIMIT:
            raise ValueError("请选择 32 MiB 以内的 ACMI 文件。")
        raw = request.get_data(cache=False)
        return app.analyze_stream(name, raw, on_ready=panel.activate)

    @server.get("/history")
    def history():
        return store.entries()

    @server.route("/history/<ident>", methods=["POST","DELETE"])
    def item(ident):
        if request.method == "DELETE":
            if request.headers.get("X-Confirm-History") != ident:
                abort(403)
            if panel.pending and panel.pending["id"] == ident:
                panel.pending = None
            return {"deleted":panel.remove(ident)}
        row = existing(ident)
        return app.analyze_stream(row["filename"],row["content"],row,on_ready=panel.activate)

    return server


def serve():
    from werkzeug.serving import make_server
    from werkzeug.exceptions import NotFound
    prefix = os.environ["PANEL_PREFIX"]
    panel = Panel(config.get("root"), config["session"])
    flask = routes(panel, config["secret"])
    logging.getLogger("werkzeug").setLevel(logging.ERROR)

    def protected(env, respond):
        path = env.get("PATH_INFO", "")
        if (env.get("HTTP_HOST") != host or not path.startswith(prefix)
                or (env.get("HTTP_ORIGIN") and env["HTTP_ORIGIN"] != "http://" + host)):
            return NotFound()(env, respond)
        env["PATH_INFO"] = path[len(prefix)-1:]
        return flask(env, respond)

    with make_server("127.0.0.1", 0, protected, threaded=True) as http:
        host = f"127.0.0.1:{http.server_port}"
        print("http://" + host + prefix, flush=True)
        http.serve_forever(poll_interval=.2)


if __name__ == "__main__":
    serve()
