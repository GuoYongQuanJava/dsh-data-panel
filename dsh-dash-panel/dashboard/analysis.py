"""Group observations without sorting away duplicate/reversed clocks."""
from collections import defaultdict
from datetime import datetime, time, timezone
from math import isfinite
from statistics import median
import re
from acmi import AcmiRows, display_name


def insufficient_reason(count, valid):
    if count == 1:
        return "仅有 1 条记录，没有相邻时间可比较。"
    if valid == 0:
        return "相邻时间均未递增，无法计算采样周期。"
    return "仅有 1 个有效间隔，无法估算稳定的采样周期。"


def canonical(name):
    return re.sub(r"[\s_-]", "", name.casefold())


def coordinate_key(field):
    name = re.split(r"[(（\[]", canonical(field))[0].rstrip("°")
    if name in ("经度", "lon", "lng", "longitude"):
        return "lon"
    if name in ("纬度", "lat", "latitude"):
        return "lat"
    return name


def number(value):
    try:
        n = float(value)
        return n if isfinite(n) and not isinstance(value, bool) else None
    except (TypeError, ValueError, OverflowError):
        return None


def seconds(value, field):
    n = number(value)
    if n is not None:
        key = canonical(field)
        if key.endswith(("ms", "毫秒", "(ms)")):
            return n / 1000
        for threshold, scale in [(1e17, 1e9), (1e14, 1e6), (1e11, 1e3)]:
            if abs(n) >= threshold:
                return n / scale
        return n
    s = str(value).strip()
    try:
        if ":" in s and len(s.split(":")[0]) <= 2:
            t = time.fromisoformat(s)
            return t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1e6
        d = datetime.fromisoformat(s.replace("/", "-"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, OSError, OverflowError):
        return None


def _check_acmi_values(points, metrics, sensitivity):
    """Look for isolated reversals, not the absolute level of a moving series."""
    for key in metrics:
        bound = {"lat":90, "lon":180}.get(coordinate_key(key))
        cyclic = key in ("滚转角 (°)", "偏航角 (°)", "航向 (°)", "经度")
        changes = []
        previous = None
        started = False
        for i, p in enumerate(points):
            value = p["values"][key]
            if value is None and (started or key in ("经度", "纬度", "高度 (m)")):
                p["reasons"].append(f"{key} 缺失或无效")
            if value is not None:
                started = True
                if bound and abs(value) > bound:
                    p["reasons"].append(f"{key} 越界")
                    value = None
            delta = None
            if previous is not None and value is not None and not p["gap"] and p["time"] > points[i-1]["time"]:
                delta = value - previous
                if cyclic:
                    delta = (delta + 180) % 360 - 180
            changes.append(delta)
            previous = value
        for i in range(1,len(changes)-1):
            before, after = changes[i:i+2]
            if before is None or after is None or before * after >= 0:
                continue
            smaller = min(abs(before), abs(after))
            if abs(before + after) > smaller * .5:
                continue
            nearby = changes[max(1,i-4):i] + changes[i+2:i+6]
            scale = [abs(x) for x in nearby if x is not None]
            if len(scale) >= 2 and smaller > sensitivity * max(1e-10, sum(scale)/len(scale)):
                points[i]["reasons"].append(f"{key} 单帧突变")


def _check_values(points, metrics, sensitivity):
    for key in metrics:
        values = [p["values"][key] for p in points if p["values"][key] is not None]
        if not values:
            for p in points:
                p["reasons"].append(f"{key} 缺失或无效")
            continue
        center = median(values)
        mad = median(abs(x - center) for x in values)
        limit = sensitivity * 1.4826 * mad
        check_outliers = len(values) >= 5 and (mad > 0 or values.count(center) >= len(values) * .8)
        bound = {"lat":90, "lon":180}.get(coordinate_key(key))
        for p in points:
            x = p["values"][key]
            if x is None:
                p["reasons"].append(f"{key} 缺失或无效")
            elif bound and abs(x) > bound:
                p["reasons"].append(f"{key} 越界")
            elif check_outliers and abs(x - center) > limit:
                p["reasons"].append(f"{key} 离群")


def _check_continuity(points, period, factor, clock, seq):
    previous = None
    for p in points:
        if clock and p["time"] is None:
            p["reasons"].append("时间无效")
        if seq and p["seq"] is None:
            p["reasons"].append("帧号无效")
        if previous:
            delta = None
            skipped = 0
            if None not in (p["time"], previous["time"]):
                delta = p["time"] - previous["time"]
                if delta <= 0:
                    p["reasons"].append("时间重复" if delta == 0 else "时间倒退")
            if None not in (p["seq"], previous["seq"]):
                step = p["seq"] - previous["seq"]
                if step <= 0:
                    p["reasons"].append("帧号重复" if step == 0 else "帧号倒退")
                skipped = max(0, int(step) - 1)
            long_interval = period and delta is not None and delta > period * factor
            if skipped or long_interval:
                p["gap"] = dict(before=previous["index"], start=previous["label"], end=p["label"],
                                seconds=round(delta, 6) if delta is not None and delta >= 0 else None,
                                lost=skipped or max(1, round(delta / period) - 1),
                                reason="时间与帧号跳变" if skipped and long_interval else
                                       "帧号跳变" if skipped else "时间间隔过大")
        previous = p


def analyze(rows: list[dict], period=None, factor=1.8, sensitivity=6) -> dict:
    for _, _, result in analysis_stages(rows, period, factor, sensitivity):
        if result is not None:
            return result


def analysis_stages(rows, period=None, factor=1.8, sensitivity=6):
    """Emit stage boundaries so streaming and synchronous callers use the same rules."""
    yield 35, "识别数值指标与目标", None
    if (period is not None and not 0 < period <= 1e9) or not 1 < factor <= 10000 or not 0 < sensitivity <= 100:
        raise ValueError("请检查采样周期和检测阈值。")
    fields = dict.fromkeys(k for row in rows for k in row)
    mapping = {canonical(k): k for k in fields}

    def find(*names):
        return next((mapping[n] for n in names if n in mapping), None)

    clock = find("timestamp", "time", "t", "datetime", "ts", "timems", "timestampms",
                 "time(ms)", "时间", "时间戳", "时间毫秒", "采集时间", "时刻", "时间(ms)")
    target = find("targetid", "trackid", "objectid", "deviceid", "目标id", "目标编号", "目标号", "目标", "target", "id")
    seq = find("seq", "sequence", "frame", "frameid", "frameno", "framenumber", "帧号", "序号", "帧序号")
    metrics = [k for k in fields if k not in (clock, target, seq)
               and any(number(r.get(k)) is not None for r in rows)]
    if not metrics:
        raise ValueError("未发现可分析的数值指标，请检查表头或字段映射。")
    if len(metrics) * len(rows) > 3_000_000:
        raise ValueError("指标与记录过多，请拆分文件。")
    is_acmi = isinstance(rows, AcmiRows)
    if is_acmi and "高度 (m)" in metrics:
        metrics.remove("高度 (m)")
        metrics.insert(0,"高度 (m)")
    points, warnings = [], []
    groups = defaultdict(list)
    for i, row in enumerate(rows, 1):
        if i % 10000 == 0:
            yield 35 + int(i / len(rows) * 24), "整理数据记录", None
        group = str(row.get(target) if row.get(target) is not None else "").strip()
        group = group or ("未知目标" if target else "默认目标")
        stamp = row[clock] if is_acmi else seconds(row.get(clock), clock) if clock else None
        serial = number(row.get(seq))
        if serial is not None and not serial.is_integer():
            serial = None
        label = str(row.get(clock) if clock else row.get(seq) if seq else i)
        if is_acmi:
            label = f"{stamp:g} s"
        point = dict(index=i, group=group, label=label, time=stamp, seq=serial,
                     values={k: number(row.get(k)) for k in metrics}, gap=None, reasons=[])
        if is_acmi:
            point["source"] = rows.sources[i-1]
        points.append(point)
        groups[group].append(point)
    yield 60, "推断采样周期并检测断点", None
    periods, objects = {}, {}
    for ordinal, (group, items) in enumerate(groups.items(), 1):
        intervals = [b["time"] - a["time"] for a, b in zip(items, items[1:])
                     if None not in (a["time"], b["time"]) and b["time"] > a["time"]]
        cycle = (period or (median(intervals) if len(intervals) >= 2 else None)) if clock else None
        periods[group] = cycle
        if is_acmi:
            meta = rows.metadata.get(group, {})
            name, origin = display_name(meta, ordinal)
            objects[group] = dict(
                id=group.partition(" ")[0], name=name, origin=origin, count=len(items),
                intervals=len(intervals), source=items[0]["source"],
                start=items[0]["label"], end=items[-1]["label"],
                reason=insufficient_reason(len(items), len(intervals)) if cycle is None else None)
        _check_continuity(items, cycle, factor, clock, seq)
    yield 78, "检测异常点", None
    check = _check_acmi_values if is_acmi else _check_values
    for items in groups.values():
        check(items, metrics, sensitivity)
    if not clock:
        warnings.append("缺少时间字段，仅按帧号检测断点。" if seq else "缺少时间和帧号，无法检测断点。")
    elif not is_acmi and None in periods.values():
        warnings.append("部分目标有效时间间隔不足，无法推断周期，仅在帧号可用时检测这些目标的断点。")
    yield 95, "汇总分析结果", dict(points=points, metrics=metrics, periods=periods,
                                  warnings=warnings, clock=clock, seq=seq, target=target, acmi=is_acmi,
                                  objects=objects)
