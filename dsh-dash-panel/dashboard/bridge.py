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
import native
from reader import LIMIT

if __name__ == "__main__":
    config = json.loads(sys.stdin.buffer.readline())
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
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= LIMIT or not info.st_ino:
            raise ValueError("需要有效的 ACMI 文件，大小上限 32 MiB。")
        raw = f.read(LIMIT + 1)
        identity = [info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size]
        if len(raw) != info.st_size:
            raise ValueError("文件正在变化，请稍后重试。")
        return raw, dict(path=str(path), identity=identity)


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
        self.key = self.ident = self.pending = self.selection = None
        self.chart = {}
        self.revision = 0
        self.lock = threading.RLock()
        last = store.previous(session)
        if last and (row := store.read(last)):
            self.restore(row)

    def activate(self, key, ident):
        with self.lock:
            store.remember(self.session, ident)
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
            raw, source = snapshot(path)
            return self.consume(app.analyze_stream(path.name, raw, source=source, on_ready=self.activate))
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
            self.pending = row["id"]
            return {"pending": "请在 Windows 确认框中核对路径，尚未删除。"}
        raise ValueError("未知操作。")

    def remove(self, ident):
        row = existing(ident)
        source = json.loads(row["source"])
        path = Path(source["path"]) if source else None
        def matches():
            try:
                return path and snapshot(path) == (row["content"], source)
            except (OSError, ValueError):
                return False
        target = matches()
        detail = (f"同时将以下原文件移入回收站？\n\n{path}" if target else
                  f"原文件位置未知、已变化或不可用，仅删除本机副本。\n{path or ''}")
        if not native.confirm(f"删除历史记录和保存的副本？\n{row['filename']} · {row['uploaded_at']}\n\n{detail}"):
            return False
        if target:
            if not matches():
                raise ValueError("文件已经变化，取消删除。")
            native.recycle(path)
        store.delete(ident)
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

    @server.post("/pick")
    def pick():
        path = native.choose()
        if not path:
            return {}
        raw, source = snapshot(path)
        ticket = secrets.token_urlsafe(24)
        panel.selection = (ticket, raw, source)
        return dict(ticket=ticket, name=path.name, size=len(raw))

    @server.post("/selected")
    def selected():
        ticket = request.get_json().get("ticket")
        with panel.lock:
            if not panel.selection or panel.selection[0] != ticket:
                raise ValueError("文件选择已过期，请重新选择。")
            _, raw, source = panel.selection
            panel.selection = None
        return app.analyze_stream(Path(source["path"]).name, raw, source=source, on_ready=panel.activate)

    @server.post("/analysis")
    def upload():
        name = Path(app.unquote(request.headers.get("X-Filename", ""))).name
        if not name.lower().endswith(".acmi") or not 0 < (request.content_length or 0) <= LIMIT:
            raise ValueError("请选择 32 MiB 以内的 ACMI 文件。")
        raw = request.get_data(cache=False)
        # Browser drops do not reveal a reliable path. Only associate a separately
        # selected original if both the filename and the entire content match.
        source = None
        if request.headers.get("X-Link-Original") == "yes":
            path = native.choose()
            if path:
                content, source = snapshot(path)
                if path.name != name or content != raw:
                    raise ValueError("所选原文件与拖入文件不一致。")
        return app.analyze_stream(name, raw, source=source, on_ready=panel.activate)

    @server.get("/history")
    def history():
        return store.entries()

    @server.route("/history/<ident>", methods=["POST","DELETE"])
    def item(ident):
        if request.method == "DELETE":
            if panel.pending == ident:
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
        # The pipe closes even if Harness crashes. No detached background server.
        def watch_parent():
            sys.stdin.buffer.read(1)
            http.shutdown()
        threading.Thread(target=watch_parent,daemon=True).start()
        http.serve_forever(poll_interval=.2)


if __name__ == "__main__":
    serve()

