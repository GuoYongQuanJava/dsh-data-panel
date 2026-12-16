"""Local Dash dashboard for Tacview ACMI. Run with python app.py."""
import argparse
import os
import base64
import json
import sqlite3
import history_store
import dashboard_extensions
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime
from html import escape
from math import ceil, floor
from pathlib import Path
from statistics import mean, correlation, StatisticsError
from threading import Lock
from urllib.parse import quote, unquote
from uuid import uuid4

import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dcc, html

from flask import Response, request
from analysis import analyze, analysis_stages, coordinate_key
from reader import LIMIT, read_acmi

APP_NAME = dashboard_extensions.APP_NAME
app = Dash(__name__, requests_pathname_prefix=os.environ.get("PANEL_PREFIX","/"), title=APP_NAME, update_title="正在分析…")
SAMPLE = Path(__file__).with_name("example.acmi")
STARTUP_FILE = None
CACHE = OrderedDict()
LOCK = Lock()
COLORS = ["#2764ef", "#00b69b", "#9063ee", "#358fc5", "#bb5194", "#50668a",
          "#a46b19", "#098096", "#ba55de", "#548535", "#ca6247", "#4454a4"]
CHART_PAGE = 12
RED, ORANGE = "#f0445c", "#ed9416"
ICONS = {
    "logo": "M2 13h4l3-9 5 16 3-10 2 3h3",
    "upload": "M12 16V3m-5 5 5-5 5 5M4 14v5q0 2 2 2h12q2 0 2-2v-5",
    "file": "M6 2h8l5 5v14H5V2h1m8 0v6h5M9 12h6m-6 4h5",
    "data": "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
    "target": "M4 12a8 8 0 1 0 16 0 8 8 0 1 0-16 0M12 2v4m0 12v4M2 12h4m12 0h4M10 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
    "alert": "M10 4Q12 1 14 4l8 14q1 3-2 3H4q-3 0-2-3ZM12 9v5m0 3v.2",
    "gap": "M2 12h4l3-7 2 7m3 0 2 7 3-7h3M12 3v2m0 14v2",
    "reload": "M4 5v6h6m-6 0a8 8 0 1 1 1 6",
    "chart": "M3 3v18h18M6 15l5-6 4 4 6-8",
}


def icon(name, color="#55637a", size=18):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="{color}" '
           f'fill="none" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">'
           f'<path d="{ICONS[name]}"/></svg>')
    return html.Img(src="data:image/svg+xml," + quote(svg), width=size, height=size, alt="")


def initial_report(path):
    selected = Path(path) if path is not None else SAMPLE
    try:
        if selected.suffix.lower() != ".acmi":
            raise ValueError("请选择 .acmi 文件。")
        if selected.stat().st_size > LIMIT:
            raise ValueError("文件超过 32 MiB，请拆分后再上传。")
        raw = selected.read_bytes()
        rows, steps = read_acmi(raw)
        return dict(analyze(rows), demo=path is None, filename=selected.name, size=len(raw), steps=steps)
    except (ValueError, OSError, OverflowError) as err:
        return {"error": str(err)}


def load_file(contents, filename):
    if contents is None:
        return initial_report(None)
    try:
        if not (filename or "").lower().endswith(".acmi"):
            raise ValueError("请选择 .acmi 文件。")
        if len(contents) > 4 * LIMIT / 3 + 200:
            raise ValueError("文件超过 32 MiB，请拆分后再上传。")
        _, encoded = contents.split(",", 1)
        raw = base64.b64decode(encoded, validate=True)
        rows, steps = read_acmi(raw)
        return dict(analyze(rows), demo=False, filename=filename, size=len(raw), steps=steps)
    except (ValueError, OSError, OverflowError) as err:
        return {"error": str(err)}


def publish(result):
    key = uuid4().hex
    with LOCK:
        CACHE[key] = result
        while len(CACHE) > 6:
            CACHE.popitem(last=False)
    return key


def analyze_stream(filename, raw, history=None, source=None, on_ready=None):

    def event(**data):
        return json.dumps(data, ensure_ascii=False) + "\n"

    def stream():
        try:
            yield event(percent=10, stage="识别文件格式，按需解码")
            rows, steps = read_acmi(raw)
            for percent, label, result in analysis_stages(rows):
                yield event(percent=percent, stage=label)
            if history is None:
                yield event(percent=98, stage="保存到本机历史数据")
                try:
                    entry = history_store.save(filename, raw, source)
                except (sqlite3.Error, OSError):
                    yield event(error="历史保存失败，请检查本机存储空间和写入权限后重试。")
                    return
            else:
                entry = history
            result.update(demo=False, filename=filename, size=len(raw), steps=steps,
                          history_id=entry["id"], uploaded_at=entry["uploaded_at"])
            key = publish(result)
            if on_ready:
                on_ready(key, entry["id"])
            yield event(percent=100, stage="分析完成", key=key, history_id=entry["id"])
        except (ValueError, OSError, OverflowError) as exc:
            yield event(error=str(exc))

    return Response(stream(), mimetype="application/x-ndjson", headers={"Cache-Control": "no-store"})


def select_points(result, group):
    pts = result["points"]
    return [p for p in pts if p["group"] == group] if group else pts


def fmt(n):
    return "—" if n is None else f"{n:,.6f}".rstrip("0").rstrip(".")


def empty_view(message):
    fig = go.Figure()
    fig.add_annotation(text=message, x=.5, y=.5, xref="paper", yref="paper", showarrow=False)
    fig.update_layout(template="plotly_white", margin=dict(l=0,r=0,t=0,b=0))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return fig


def heatmap(points, metrics):
    keys = metrics[:12]
    if len(keys) < 2:
        return empty_view("相关性热力图需要至少两个数值指标")
    matrix = [[None] * len(keys) for _ in keys]
    for i, a in enumerate(keys):
        for j, b in enumerate(keys[:i+1]):
            xs, ys = [], []
            for p in points:
                x, y = p["values"][a], p["values"][b]
                if x is not None and y is not None:
                    xs.append(x)
                    ys.append(y)
            try:
                matrix[i][j] = matrix[j][i] = correlation(xs, ys)
            except StatisticsError:
                continue  # Insufficient pairs or constant column
    if not any(v is not None for row in matrix for v in row):
        return empty_view("有效数据不足或指标均为常量，无法计算相关性")
    fig = go.Figure(go.Heatmap(x=keys, y=keys, z=matrix, zmin=-1, zmax=1,
        colorscale=[[0,"#ef7469"],[.5,"#f3f6fc"],[1,COLORS[0]]], xgap=2, ygap=2,
        colorbar=dict(thickness=10), hoverongaps=False,
        hovertemplate="%{x} × %{y}<br>相关系数 %{z:.3f}<extra></extra>",
        texttemplate="%{z:.2f}" if len(keys) <= 6 else None))
    fig.update_layout(template="plotly_white", margin=dict(l=15,r=5,t=5,b=5))
    fig.update_xaxes(automargin=True, type="category")
    fig.update_yaxes(automargin=True, autorange="reversed", type="category")
    return fig


def object_label(result, group):
    info = result.get("objects", {}).get(group)
    return f'{info["name"]} · {group}' if info else group


def object_heatmap(groups, metric, result, x_key):
    # Use a shared time grid so that observations from different objects align.
    stamps = sorted({p[x_key] for rows in groups.values() for p in rows})
    start = stamps[0]
    span = stamps[-1] - start
    cycles = [result["periods"][g] for g in groups if result["periods"][g] and x_key == "time"]
    step = min(cycles) if cycles else min((b-a for a,b in zip(stamps, stamps[1:])), default=1)
    step *= max(1, ceil(span / 499 / step))

    def cell(stamp):
        # Put halfway samples in the cell to the right, including for decimal periods.
        return floor(round((stamp - start) / step, 9) + .5)

    size = cell(stamps[-1]) + 1
    grid, labels, ticks = [], [], []
    for group, rows in groups.items():
        name = object_label(result, group)
        labels.append(escape(name))
        if len(name) > 18:
            short = result.get("objects", {}).get(group, {}).get("name", "")
            if len(short) > 14:
                short = short[:13] + "…"
            ticks.append(f'{escape(short)}<br><span style="color:#697c99">{escape(group)}</span>')
        else:
            ticks.append(escape(name))
        bins = defaultdict(list)
        for p in rows:
            value = p["values"][metric]
            if value is not None:
                bins[cell(p[x_key])].append(value)
        grid.append([mean(bins[i]) if i in bins else None for i in range(size)])
    axis = {"time":"相对时间 (s)", "seq":"帧号", "index":"记录序号"}[x_key]
    fig = go.Figure(go.Heatmap(
        x=[start + i*step for i in range(size)], y=labels, z=grid, ygap=3,
        colorscale=[[0,"#dceeff"],[.35,"#69c7cf"],[.7,"#2774d9"],[1,"#363687"]],
        colorbar=dict(thickness=10, len=.95, tickformat=".4~s"), hoverongaps=False,
        meta=[axis, escape(metric)],
        hovertemplate="%{y}<br>%{meta[0]} ≈ %{x:.6~f}<br>%{meta[1]} 均值 %{z:.6~f}<extra></extra>"))
    width = f"{fmt(step)} 秒" if x_key == "time" else f"{fmt(step)} 个单位"
    interval = f"每格宽 {width}" if span else f"{axis} = {fmt(start)}"
    hint = f"每行一个对象 · {interval} · 颜色表示格内均值，空白表示无有效值"
    fig.update_layout(template="plotly_white", margin=dict(l=8,r=5,t=8,b=5),
                      font=dict(size=11, color="#455976"), plot_bgcolor="#f5f7fb", meta=hint)
    fig.update_xaxes(title=axis, automargin=True, showgrid=False, nticks=7, zeroline=False)
    if not span:
        fig.update_xaxes(tickmode="array", tickvals=[start])
    fig.update_yaxes(type="category", autorange="reversed", automargin=True, showgrid=False,
                     tickmode="array", tickvals=labels, ticktext=ticks, ticklabelstandoff=6)
    return fig


def trajectory(groups, colors, result):
    metrics = result["metrics"]
    keys = {coordinate_key(k): k for k in metrics}
    lon, lat = keys.get("lon"), keys.get("lat")
    geo = bool(lon and lat)
    if not geo:
        lon, lat = keys.get("x"), keys.get("y")
    if not (lon and lat):
        return empty_view("缺少坐标，请提供经度和纬度或 X、Y 字段")
    fig = go.Figure()
    flags = {"异常点":[], "断点":[]}
    for name, group in groups.items():
        label = escape(object_label(result, name))
        xs, ys, labels = [], [], []
        for p in group:
            x,y = p["values"][lon],p["values"][lat]
            valid = x is not None and y is not None and (not geo or (abs(x)<=180 and abs(y)<=90))
            if p["gap"] or not valid:
                xs.append(None)
                ys.append(None)
                labels.append("")
            if not valid:
                continue
            xs.append(x)
            ys.append(y)
            labels.append(p["label"])
            info = f'{label} · {p["label"]}'
            if p["reasons"]:
                flags["异常点"].append((x,y,info+"<br>"+"、".join(p["reasons"])))
            if p["gap"]:
                flags["断点"].append((x,y,info+"<br>"+p["gap"]["reason"]))
        if any(x is not None for x in xs):
            fig.add_trace(go.Scattergl(name=label, showlegend=False, x=xs, y=ys, mode="lines+markers",
                line=dict(color=colors[name]),marker=dict(size=4),customdata=labels,
                hovertemplate="%{customdata}<br>(%{x}, %{y})<extra>%{fullData.name}</extra>"))
    if not fig.data:
        return empty_view("当前目标没有有效坐标")
    for name, markers in flags.items():
        if markers:
            xs,ys,info = zip(*markers)
            fig.add_trace(go.Scatter(name=name,x=xs,y=ys,mode="markers",customdata=info,
                marker=dict(size=10, color=RED if name=="异常点" else ORANGE,
                            symbol="circle" if name=="异常点" else "diamond-open"),
                hovertemplate="%{customdata}<extra></extra>"))
    fig.update_layout(template="plotly_white",margin=dict(l=12,r=18,t=8,b=8),
                      legend=dict(orientation="h",y=1.04,yanchor="bottom"),showlegend=True)
    fig.update_xaxes(title=lon,automargin=True)
    fig.update_yaxes(title=lat,automargin=True)
    return fig


def trend(points, metric, result, kind="line"):
    if kind == "heatmap":
        return heatmap(points, result["metrics"])
    fig = go.Figure()
    groups = defaultdict(list)
    for p in points:
        groups[p["group"]].append(p)
    use_clock = result["clock"] and all(p["time"] is not None for p in points)
    x_key = "time" if use_clock else "seq" if result["seq"] and all(
        p["seq"] is not None for p in points) else "index"
    ticks = {}
    marks, bands = [], []
    colors = {g: COLORS[i % len(COLORS)] for i, g in enumerate(result["periods"])}
    if kind == "objects":
        return object_heatmap(groups, metric, result, x_key)
    if kind == "track":
        return trajectory(groups, colors, result)
    if kind in ("box","histogram"):
        for name, group in groups.items():
            label = escape(object_label(result, name))
            values = [p["values"][metric] for p in group if p["values"][metric] is not None]
            if not values:
                continue
            if kind == "box":
                fig.add_trace(go.Box(y=values, name=label, showlegend=False, marker_color=colors[name], boxmean=True))
            else:
                fig.add_trace(go.Histogram(x=values, name=label, showlegend=False, marker_color=colors[name],
                                           opacity=.72, bingroup="values"))
        if not fig.data:
            return empty_view("当前指标没有有效数值")
        fig.update_layout(template="plotly_white", margin=dict(l=10,r=20,t=8,b=8),
                          legend=dict(orientation="h",y=1.04,yanchor="bottom"),
                          barmode="overlay", bargap=.05)
        fig.update_yaxes(title=metric if kind=="box" else "记录数",automargin=True)
        fig.update_xaxes(title=metric if kind=="histogram" else None,automargin=True)
        return fig
    for name, group in groups.items():
        label = escape(object_label(result, name))
        xs, ys, labels = [], [], []
        bar_colors = []
        if not any(p["values"][metric] is not None for p in group):
            continue
        stride = max(1, len(group) // 4000)
        for i, p in enumerate(group):
            x, y = p[x_key], p["values"][metric]
            tick = p["label"] if use_clock else fmt(x)
            if p["gap"]:
                left = group[i - 1][x_key]
                bands.append((left, x))
                if kind != "bar":
                    xs.append(None)
                    ys.append(None)
                    labels.append("")
            if kind != "bar" and p["reasons"] and y is not None:
                marks.append((x, y, f"{label} · {tick}<br>" + "、".join(p["reasons"])))
            if (i % stride and not p["gap"] and not p["reasons"] and i+1 < len(group)
                    and not group[i+1]["gap"]):
                continue
            ticks[x] = tick
            xs.append(x)
            ys.append(y)
            if kind == "bar":
                bar_colors.append(RED if p["reasons"] else colors[name])
                if p["reasons"]:
                    tick += "<br>" + "、".join(p["reasons"])
            labels.append(tick)
        args = dict(x=xs, y=ys, name=label, showlegend=False, customdata=labels,
                    hovertemplate="%{customdata}<br>%{y}<extra>%{fullData.name}</extra>")
        if kind == "bar":
            fig.add_trace(go.Bar(**args, marker_color=bar_colors))
        else:
            mode = "markers" if kind == "scatter" else "lines+markers" if len(group)<35 else "lines"
            fig.add_trace(go.Scatter(**args, mode=mode, line=dict(color=colors[name], width=2.1),
                                     fill="tozeroy" if kind=="area" else None,
                                     marker=dict(size=5,color=colors[name]), connectgaps=False))
    if not fig.data:
        return empty_view("所选对象未记录该指标，请切换指标")
    for a, b in bands[:150]:
        fig.add_vrect(x0=min(a,b), x1=max(a,b), fillcolor="rgba(255,180,43,.14)",
                      line=dict(color="#f5ad37", dash="dot", width=1), layer="below")
    if bands:
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="断点",
                                 marker=dict(symbol="square", size=10, color="#ffbe55")))
    if marks:
        mx, my, labels = zip(*marks)
        fig.add_trace(go.Scatter(name="异常点", mode="markers", x=mx, y=my, customdata=labels,
                                 marker=dict(size=9.5, color=RED, line=dict(color="white", width=1.6)),
                                 hovertemplate="%{customdata}<br>%{y}<extra></extra>"))
    keys = sorted(ticks)
    indices = sorted({round(i*(len(keys)-1)/6) for i in range(7)})
    tickvals = [keys[i] for i in indices]
    fig.update_layout(template="plotly_white", margin=dict(l=44, r=30, t=8, b=37), height=278,
                      font=dict(family="Arial, Microsoft YaHei, sans-serif", color="#62748d", size=12),
                      hovermode="closest", hoverlabel=dict(bgcolor="white"),
                      legend=dict(orientation="h", y=1.08, yanchor="bottom", x=0,
                                  font=dict(size=12), itemclick="toggle"),
                      showlegend=True, dragmode="zoom", plot_bgcolor="white")
    fig.update_xaxes(tickvals=tickvals, ticktext=[ticks[x] for x in tickvals],
                     showgrid=False, zeroline=False, automargin=True, tickangle=0,
                     showline=True, linecolor="#e5eaf2", ticks="outside", tickcolor="white")
    fig.update_yaxes(gridcolor="#e5eaf2", griddash="dot", zeroline=False, nticks=6, automargin=True)
    return fig


def event_rows(result, points, mode, metric):
    records = []
    for p in points:
        gap = p["gap"]
        value = fmt(p["values"][metric])
        if mode == "all" or (p["reasons"] and mode in ("events", "bad")):
            records.append(("异常点" if p["reasons"] else "正常", p["group"], p["label"],
                            value, "、".join(p["reasons"]) or "无", f'#{p.get("source", p["index"])}'))
        if gap and mode in ("events", "gaps"):
            prev = result["points"][gap["before"] - 1]
            duration = "" if gap["seconds"] is None else f' · 间隔 {fmt(gap["seconds"])} s'
            records.append(("断点", p["group"], f'{gap["start"]} → {gap["end"]}',
                            f'{fmt(prev["values"][metric])} → {value}',
                            f'{gap["reason"]}{duration} · 预计缺 {gap["lost"]} 帧',
                            f'#{prev.get("source",gap["before"])} → #{p.get("source",p["index"])}'))
    return records


def distribution(points, kind="donut"):
    categories = Counter()
    for p in points:
        if not p["reasons"]:
            continue
        cause = p["reasons"][0]
        label = next((v for k, v in [("突变", "单帧突变"), ("离群", "数值离群"), ("缺失", "数据缺失"),
                                    ("越界", "坐标越界"), ("时间", "时间异常"),
                                    ("帧号", "帧号异常")] if k in cause), "其他异常")
        categories[label] += 1
    pairs = categories.most_common()
    total = sum(categories.values())
    colors = [COLORS[0], COLORS[2], COLORS[1], "#f6ad46", RED, "#7494b9"]
    fig = go.Figure(go.Pie(labels=[k for k,v in pairs] or ["暂无异常"],
                           values=[v for k,v in pairs] or [1], hole=.76 if kind=="donut" else 0, sort=False,
                           direction="clockwise", marker=dict(colors=colors if total else ["#edf1f8"],
                           line=dict(width=3, color="white")), textinfo="none",
                           hovertemplate="%{label} · %{value} 条<extra></extra>" if total else None,
                           hoverinfo="skip" if not total else "all"))
    fig.update_layout(height=176, margin=dict(l=2,r=2,t=2,b=2), showlegend=False,
                      annotations=[dict(text=f"<b>{total:,}</b>", y=.57, font=dict(size=29, color="#132239"),
                                        x=.5, showarrow=False),
                                   dict(text="异常点", y=.34, font=dict(size=12,color="#78879a"),
                                        x=.5, showarrow=False)])
    if kind == "pie":
        fig.layout.annotations = []
        if total:
            fig.update_traces(textinfo="percent",textposition="inside",textfont_color="white")
    items = [html.Div([html.I(style={"background": colors[i]}), html.Span(label),
                       html.B(f"{n:,}"), html.Span(f"{n/total:.1%}")], className="share")
             for i,(label,n) in enumerate(pairs)]
    return [dcc.Graph(figure=fig, config={"displayModeBar":False, "responsive":True}),
            html.Div(items or "当前范围内未检出异常点", className="shares")]


def scope_options(result):
    options = [{"label":"全部目标", "value":""}]
    for group in result["periods"]:
        label = object_label(result, group)
        options.append({"label":label, "value":group, "title":label})
    return options


def scope_notes(result, group):
    objects = result.get("objects", {})
    selected = [objects[group]] if group in objects else list(objects.values())
    unknown = [obj for obj in selected if obj["reason"]]
    if not unknown:
        return None
    checked = len(selected) - len(unknown)
    headers = ["对象名称", "对象 ID", "相对时间", "记录数", "有效间隔", "未判定原因", "首条记录行号"]
    body = []
    for obj in unknown:
        stamp = obj["start"] if obj["count"] == 1 else f'{obj["start"]} → {obj["end"]}'
        body.append(html.Tr([
            html.Td([html.B(obj["name"]), html.Small(obj["origin"])]),
            html.Td(html.Code(obj["id"])), html.Td(stamp), html.Td(f'{obj["count"]:,}'),
            html.Td(str(obj["intervals"])), html.Td(obj["reason"]), html.Td(f'#{obj["source"]}')
        ]))
    return html.Details([
        html.Summary([html.Strong("断点判定说明"),
                      html.Span(f"{len(unknown)} 个对象未判定", className="tag orange"),
                      html.Small(f"已判定 {checked} / {len(selected)} 个对象")]),
        html.P("相邻两条记录的时间递增才算一个有效间隔。自动估算采样周期至少需要 2 个有效间隔。未判定的对象不计入断点统计。"),
        html.Div(html.Table([html.Thead(html.Tr([html.Th(h) for h in headers])),
                             html.Tbody(body)]),className="tablewrap")
    ], className="card gap-notes", open=True)


def cards(points, result):
    n = len(points)
    times = [p["time"] for p in points if p["time"] is not None]
    groups = {p["group"] for p in points}
    bad = sum(bool(p["reasons"]) for p in points)
    gaps = [p["gap"] for p in points if p["gap"]]
    skipped = sum(bool(result.get("objects",{}).get(g,{}).get("reason")) for g in groups)
    no_period = skipped == len(groups)
    gap_value = "未判定" if no_period else f"{len(gaps):,}"
    gap_text = "有效间隔不足" if no_period else f'预计缺失 {sum(g["lost"] for g in gaps):,} 帧'
    if skipped and not no_period:
        gap_text += f" · {skipped} 个对象未判定"
    span = f"时间跨度 {fmt(max(times)-min(times))} 秒" if times else "按原始顺序分析"
    stats = [("数据总量", n, span, "data", COLORS[0]),
             ("目标数量", len(groups), f'{len(result["metrics"])} 个数值指标', "target", COLORS[1]),
             ("异常点", bad, f"异常率 {bad/n:.2%}", "alert", RED),
             ("断点", gap_value, gap_text, "gap", ORANGE)]
    return [html.Div([html.Div([html.Span(name), html.Strong(value if isinstance(value,str) else f"{value:,}"), html.Small(detail)]),
                      html.Div(icon(symbol, color, 23), className="tile", style={"background":color+"12"})],
                     className="card stat") for name,value,detail,symbol,color in stats]


def dropdown(id_, width):
    return html.Div(dcc.Dropdown(id=id_, clearable=False, searchable=True,
                                 placeholder="请选择"), style={"width": width}, className="select")


VIEWS = {"line":"折线图", "scatter":"散点图", "bar":"柱状图", "area":"面积图",
         "histogram":"直方图", "box":"箱线图", "heatmap":"相关性热力图", "track":"轨迹图",
         "objects":"对象热力图"}


def chart_selector():
    return html.Div(dcc.Dropdown(id="view", options=[{"label":v, "value":k} for k,v in VIEWS.items()],
                                 value="line", clearable=False, searchable=False, maxHeight=390),
                    className="select view-select")


def object_picker():
    return html.Div([
        html.Div([
            html.Strong("图表对象", title="仅筛选当前图表及图下统计"),
            html.Small(id="plot-count", role="status"),
            html.Button("全选", id="plot-all"),
            html.Button("清空", id="plot-clear"),
            html.Button("对象热力图", id="show-heatmap"),
        ], className="picker-actions"),
        dcc.Checklist(id="plot-groups", options=[], value=[]),
        html.Div(dropdown("plot-page", "165px"), id="plot-pages", hidden=True)
    ], className="object-picker")


def history_menu():
    return html.Div([
        html.Button(["历史数据", html.Span("▾")], id="history-toggle",
                    **{"aria-expanded":"false", "aria-controls":"history-panel"}),
        html.Div([
            html.Div([html.Span("文件名"), html.Span("上传时间"), html.Span("操作")],
                     className="history-head"),
            html.Div(id="history-list"),
            html.Small(id="history-status", role="status"),
        ], id="history-panel", className="card", hidden=True)
    ], id="history-menu")


def welcome():
    return html.Section([
        html.Div([icon("chart", COLORS[0], 32)], className="welcome-icon"),
        html.H2("上传文件开始分析"),
        html.P("将文件拖到这里，或选择文件后点击“开始分析”。"),
        html.Button([icon("upload","white"), "选择文件"], id="choose-file", className="primary"),
        dashboard_extensions.welcome_content(),
    ], id="welcome", className="card")


app.layout = html.Div([
    dcc.Store(id="session"), dcc.Store(id="interval"), dcc.Store(id="page", data=0), dcc.Store(id="imported"),
    html.Header(html.Div([
        html.Div([html.Div(icon("logo","white",26), className="brandicon"),
                  html.H1(APP_NAME)], className="row brand"),
        html.Div([html.Span([html.I(), "本地运行"], className="online"),
                  history_menu(),
                  html.Button([icon("upload","white"), "上传文件"], id="upload", className="primary")
                  ], className="row actions")
    ], className="wrap between")),
    html.Main([
        html.Section([
            html.Div([
                html.Div([html.Div(icon("file",COLORS[0],22), className="tile"),
                          html.Div([html.B(id="filename"), html.Small(id="filesize")])], className="row file"),
                html.Div([html.Button("重新选择", id="replace"),
                          html.Button("取消", id="cancel"),
                          html.Button("开始分析", id="start", className="primary")], className="row actions")
            ], className="between"),
            html.Div([html.Span(id="stage"), html.B(id="percentage")], className="between status", role="status"),
            html.Progress(id="progress", value=0, max=100, hidden=True)
        ], id="transfer", className="card transfer", hidden=True),
        dcc.Loading(html.Div(id="notice", role="alert"), type="dot", delay_show=350),
        welcome(),
        html.Div([
            html.Div([html.Div([html.Div([html.H2("数据概览"), html.Div(id="badge")], className="row"),
                                html.Div(id="meta", className="meta row")]),
                      html.Div([html.Span("分析范围"), dropdown("group","340px")], className="scope row")],
                     className="between heading"),
            html.Div(id="cards", className="cards"),
            html.Div(dashboard_extensions.report_content(), id="report-extensions"),
            html.Div(id="scope-notes"),
            html.Div([
                html.Section([html.Div([html.H3("指标变化趋势",id="chart-title"),
                              html.Div([html.Div(dropdown("metric","156px"),id="metric-control"),
                                        chart_selector()],className="row chart-controls")], className="between plothead"),
                              object_picker(),
                              html.Button("恢复全部时间",id="reset-time",hidden=True),
                              dcc.Graph(id="chart", config={"displaylogo":False, "responsive":True,
                                        "displayModeBar":False, "doubleClick":"reset"}),
                              html.Div(id="summary", className="summary")], className="card chart"),
                html.Section([html.Div([html.H3("异常类型分布"),
                              dcc.RadioItems(id="slices", options=[{"label":"环形图","value":"donut"},
                                  {"label":"饼图","value":"pie"}], value="donut", inline=True)], className="between"),
                              html.Small("按每条记录的首个异常原因统计"),
                              html.Div(id="distribution")], className="card donut")
            ], className="plots"),
            html.Section([html.Div([html.H3("检测明细"),
                                    dcc.RadioItems(id="mode", options=[
                                        {"label":name, "value":key} for name,key in
                                        [("全部事件","events"),("异常点","bad"),("断点","gaps"),("全部数据","all")]],
                                        value="events", inline=True)], className="between tablehead"),
                          html.Div(id="table", className="tablewrap"),
                          html.Div([html.Small(id="count"), html.Div([html.Button("上一页",id="prev"),
                                     html.Span(id="pageno"), html.Button("下一页", id="next")], className="row")],
                                   className="between pages")], className="card details")
        ], id="report", hidden=True),
    ], className="wrap")
])


@app.callback(Output("session","data"), Output("notice","children"), Output("report","hidden"),
              Output("meta","children"), Output("badge","children"),
              Output("group","options"), Output("group","value"),
              Output("metric","options"), Output("metric","value"),
              Input("imported","data"), State("session","data"))
def ingest(imported, session):
    if imported and imported.get("key"):
        key = imported["key"]
        result = current(imported)
    elif STARTUP_FILE is not None and not ctx.triggered_id:
        result = initial_report(STARTUP_FILE)
        key = publish(result)
    else:
        return None, "", True, "", "", [], None, [], None
    if not result or "error" in result:
        message = (result or {}).get("error", "报告已过期，请重新上传。")
        return None, html.Div(message, className="error"), True, "", "", [], None, [], None
    if session and session["key"] != key:
        with LOCK:
            CACHE.pop(session["key"], None)
    state = {"key":key, "demo":result["demo"]}
    meta = [icon("file", COLORS[0],16), html.B(result["filename"], **{"data-report-key":key}),
            html.Span(f'{result["size"]/1024:,.1f} KB'), *[html.Span(s) for s in result["steps"]]]
    if result.get("uploaded_at"):
        stamp = datetime.fromisoformat(result["uploaded_at"]).astimezone()
        meta.append(html.Span(f"上传于 {stamp:%Y-%m-%d %H:%M:%S}"))
    badge = html.Span("分析完成", className="badge")
    options = scope_options(result)
    metrics = result["metrics"]
    notes = " ".join(result["warnings"])
    return (state, html.Div(notes, className="warning") if notes else "", False, meta, badge, options,
            "", metrics, metrics[0])


def current(session):
    with LOCK:
        return CACHE.get(session["key"]) if session else None


@app.callback(Output("scope-notes","children"), Output("cards","children"),
              Input("session","data"), Input("group","value"))
def render_overview(session, group):
    result = current(session)
    points = select_points(result, group) if result else []
    return (scope_notes(result, group), cards(points, result)) if points else (None, [])


@app.callback(Output("plot-groups","options"), Output("plot-groups","value"), Output("plot-groups","style"),
              Input("session","data"), Input("group","value"),
              Input("plot-all","n_clicks"), Input("plot-clear","n_clicks"))
def plot_options(session, group, _all, _clear):
    result = current(session)
    if not result:
        return [], [], {}
    # Plain labels survive replacement of the entire list on file/scope changes.
    options = [o for o in scope_options(result)[1:] if not group or o["value"] == group]
    colors = {f"--series-{i}":color for i,color in enumerate(COLORS)}
    if group in result["periods"]:
        colors["--series-0"] = COLORS[list(result["periods"]).index(group) % len(COLORS)]
    values = [] if ctx.triggered_id == "plot-clear" else [o["value"] for o in options]
    return options, values, colors


@app.callback(Output("view","value"), Input("show-heatmap","n_clicks"),
              State("view","value"), prevent_initial_call=True)
def show_heatmap(_, view):
    return "line" if view == "objects" else "objects"


@app.callback(Output("plot-count","children"), Output("plot-page","options"),
              Output("plot-page","value"), Output("plot-pages","hidden"),
              Output("show-heatmap","children"), Output("chart","style"),
              Input("plot-groups","value"), Input("view","value"), State("plot-groups","options"))
def plot_pages(checked, view, options):
    n = len(checked)
    pages = [{"label":f"显示第 {i+1}–{min(i+CHART_PAGE,n)} 个", "value":i}
             for i in range(0, n, CHART_PAGE)]
    button = "返回折线图" if view == "objects" else "对象热力图"
    style = {}
    if view == "objects" and n > 5:
        style = {"--chart-height":f"{72 + 36*min(n,CHART_PAGE)}px"}
    return f"已选 {n} / {len(options)}", pages, 0, n <= CHART_PAGE or view == "heatmap", button, style


@app.callback(Output("distribution","children"), Input("session","data"), Input("group","value"),
              Input("slices","value"))
def render_distribution(session, group, slices):
    result = current(session)
    return distribution(select_points(result, group), slices) if result else []


@app.callback(Output("chart","figure"), Output("summary","children"),
              Output("chart-title","children"), Output("metric-control","hidden"),
              Input("session","data"), Input("group","value"), Input("metric","value"), Input("view","value"),
              Input("plot-groups","value"), Input("plot-page","value"), Input("interval","data"))
def render(session, group, metric, view, checked, offset=0, interval=None):
    result = current(session)
    title = {"histogram":"指标频数分布", "box":"指标箱线图",
             "heatmap":"指标相关性", "track":"目标轨迹", "objects":"对象热力图"}.get(view,"指标变化趋势")
    if not result or metric not in result["metrics"]:
        return go.Figure(), "暂无数据，请重新加载文件", title, False
    selected = set(checked or [])
    ordered = [g for g in result["periods"] if g in selected and (not group or g == group)]
    start = offset or 0
    visible = set(ordered if view == "heatmap" else ordered[start:start+CHART_PAGE])
    points = [p for p in result["points"] if p["group"] in visible]
    if not points:
        return empty_view("请勾选一个或多个对象"), "", title, view in ("heatmap", "track")
    if interval:
        points = [p for p in points if p["time"] is not None and interval[0] <= p["time"] <= interval[1]]
        if not points:
            return empty_view("该时间段内没有数据"), "", title, False
    fig = trend(points,metric,result,view)
    if view == "objects":
        return fig, fig.layout.meta, title, False
    if view == "heatmap":
        hint = "合并所选对象的记录计算皮尔逊相关系数 · 空白表示无法计算"
        if len(result["metrics"]) > 12:
            hint += " · 仅展示前 12 个指标"
        return fig, hint, title, True
    if view == "track":
        hint = "按记录顺序连接有效坐标 · 断点后首个位置用橙色菱形标记"
        return fig, hint, title, True
    vals = [p["values"][metric] for p in points if p["values"][metric] is not None]
    periods = {result["periods"][p["group"]] for p in points}
    stats = [html.Span([name, html.B(fmt(value))]) for name,value in
             [("最小值", min(vals)), ("平均值", mean(vals)), ("最大值", max(vals))]] if vals else ["该目标无有效值"]
    if len(periods) == 1 and None not in periods:
        stats.append(html.Span(["采样周期", html.B(fmt(next(iter(periods))) + " s")]))
    if len(ordered) > CHART_PAGE:
        stats.append("统计当前页对象")
    if view == "box":
        stats.append("箱线图按四分位距标记离群值，与异常检测规则独立")
    if view == "bar":
        stats.append("红色柱体表示异常记录")
    if view not in ("box", "histogram"):
        if max(Counter(p["group"] for p in points).values()) >= 8000:
            stats.append("趋势可能抽样，统计使用全部记录")
        if sum(bool(p["gap"]) for p in points) > 150:
            stats.append("仅高亮前 150 个断点")
    return fig, stats, title, False


@app.callback(Output("table","children"), Output("page","data"), Output("pageno","children"),
              Output("prev","disabled"), Output("next","disabled"), Output("count","children"),
              Input("session","data"), Input("group","value"), Input("metric","value"),
              Input("mode","value"), Input("prev","n_clicks"), Input("next","n_clicks"), State("page","data"))
def table(session, group, metric, mode, prev, nxt, page):
    result = current(session)
    if not result or "error" in result or metric not in result["metrics"]:
        return "", 0, "", True, True, ""
    records = event_rows(result, select_points(result, group), mode, metric)
    pages = max(1, (len(records) + 9) // 10)
    page = min(page+1,pages-1) if ctx.triggered_id == "next" else max(0,page-1) if ctx.triggered_id == "prev" else 0
    headers = ["类型", "对象名称", "目标 ID", result["clock"] or result["seq"] or "记录序号", metric, "检测说明", "源记录"]
    if result.get("acmi"):
        headers[3], headers[-1] = "相对时间", "源文件行号"
    objects = result.get("objects", {})
    body = [html.Tr([html.Td(html.Span(row[0], className="tag " + {"异常点":"red","断点":"orange"}.get(row[0],""))),
                     html.Td(objects.get(row[1], {}).get("name", "未命名对象")),
                     *[html.Td(v) for v in row[1:]]]) for row in records[page*10:page*10+10]]
    content = html.Table([html.Thead(html.Tr([html.Th(v) for v in headers])),
                          html.Tbody(body or html.Tr(html.Td("当前范围内没有匹配的记录", colSpan=len(headers))))])
    return content, page, f"{page+1} / {pages}", page==0, page==pages-1, f"共 {len(records):,} 条"


dashboard_extensions.register(app, current)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="本地 ACMI 态势数据分析")
    parser.add_argument("--file", type=Path, help="打开页面时加载的本地 .acmi 文件")
    parser.add_argument("--port", type=int, default=8050)
    args = parser.parse_args()
    STARTUP_FILE = args.file
    app.run(host="127.0.0.1", port=args.port, debug=False)
