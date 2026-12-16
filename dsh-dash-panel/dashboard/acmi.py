"""Parse Tacview 2.x time frames and incremental, per-object motion data."""
from collections import Counter
from math import isfinite
import re

POSITION = ("经度", "纬度", "高度 (m)")
ANGLES = ("滚转角 (°)", "俯仰角 (°)", "偏航角 (°)")
LAYOUTS = {3: POSITION, 5: POSITION + ("X", "Y"), 6: POSITION + ANGLES,
           9: POSITION + ANGLES + ("X", "Y", "航向 (°)")}
SPEED = "真空速 (m/s)"
LABEL_FIELDS = {"Name", "Type", "Color", "Pilot", "Label", "CallSign", "ReplayKind"}
FIELDS = LABEL_FIELDS | {"ReferenceTime", "ReferenceLongitude", "ReferenceLatitude", "T", "TAS"}
COLORS = {"red":"红色","blue":"蓝色","green":"绿色","yellow":"黄色","white":"白色",
          "orange":"橙色","purple":"紫色","grey":"灰色","gray":"灰色","black":"黑色"}


def display_name(metadata, ordinal):
    """Return a readable label and its provenance without changing the identity key."""
    kinds = set(metadata.get("Type", "").lower().split("+")) - {""}
    color = COLORS.get(metadata.get("Color", "").lower(), "")
    if "explosion" in kinds:
        return color + "爆炸特效", "按颜色和类型生成" if color else "按类型生成"
    ordinary = {"misc", "point", "waypoint", "marker", "building", "area", "airport",
                "airfield", "civilian", "container", "label", "ground", "vehicle", "static"}
    if not metadata.get("ReplayKind") and (kinds <= ordinary or "civilian" in kinds):
        for key in ("Name", "Label", "CallSign"):
            if metadata.get(key):
                return metadata[key], f"文件字段 {key}"
    pilot = metadata.get("Pilot", "")
    if re.fullmatch(r"(?i)(red|blue|player|pilot|human|agent)[-_ ]?[A-Z]?\d+", pilot):
        return pilot, "文件字段 Pilot"
    return f"{color}对象 {ordinal:02d}", "按文件内顺序生成"


class AcmiRows(list):
    """Source lines are kept out of the numeric indicators."""
    def __init__(self):
        super().__init__()
        self.sources = []
        self.frames = []
        self.metadata = {}


def _number(s, line):
    try:
        n = float(s)
        if isfinite(n):
            return n
    except ValueError:
        pass
    raise ValueError(f"第 {line} 行包含无效的时间或数值。")


def read_acmi(text, steps):
    lines = text.splitlines()
    if len(lines) < 2 or not re.fullmatch(r"FileVersion=2\.\d+", lines[1].strip()):
        raise ValueError("需要 Tacview ACMI 2.x 格式，请检查第 2 行的版本号。")
    version = lines[1].split("=")[1].strip()
    rows = AcmiRows()
    state, pending = {}, {}
    offsets = {"经度":0., "纬度":0.}
    generations = Counter()
    stamp = 0.
    reference = None
    for line_no, line in enumerate(lines[2:], 3):
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        if line.startswith("#"):
            stamp = _number(line[1:], line_no)
            rows.frames.append(stamp)
            pending.clear()
            continue
        if line.startswith("-"):
            oid = line[1:].strip()
            state.pop(oid, None)
            pending.pop(oid, None)
            generations[oid] += 1
            continue
        oid, _, body = line.partition(",")
        if not re.fullmatch(r"[0-9a-fA-F]+", oid):
            raise ValueError(f"第 {line_no} 行的对象编号无效。")
        # Escaped commas belong to the current property, including any embedded text.
        fields = {}
        for part in re.split(r"(?<!\\),", body):
            name, eq, value = part.partition("=")
            if eq and name in FIELDS:
                fields[name] = value.strip().replace(r"\,", ",")
        if oid == "0":
            reference = fields.get("ReferenceTime", reference)
            for field, key in (("ReferenceLongitude","经度"),("ReferenceLatitude","纬度")):
                if field in fields:
                    offsets[key] = _number(fields[field], line_no)
            continue
        group = oid if not generations[oid] else f"{oid} ({generations[oid]+1})"
        if LABEL_FIELDS.intersection(fields):
            metadata = rows.metadata.setdefault(group, {})
            metadata.update({k: fields[k] for k in LABEL_FIELDS if k in fields})
        if not ("T" in fields or "TAS" in fields):
            continue
        values = state.setdefault(oid, {})
        if "TAS" in fields:
            values[SPEED] = _number(fields["TAS"], line_no) if fields["TAS"] else None
        if "T" in fields:
            parts = fields["T"].split("|")
            layout = LAYOUTS.get(len(parts))
            if not layout:
                raise ValueError(f"第 {line_no} 行的 T 字段项数不受支持。")
            for key, val in zip(layout, parts):
                if val.strip():
                    values[key] = _number(val, line_no) + offsets.get(key, 0)
                else:
                    values.setdefault(key, None)
        if not any(k in values for k in POSITION):
            continue
        if oid not in pending:
            if len(rows) >= 200_000:
                raise ValueError("记录超过 20 万条，请拆分文件。")
            pending[oid] = {"时间":stamp, "目标ID":group}
            rows.append(pending[oid])
            rows.sources.append(line_no)
        pending[oid].update(values)
    if not rows:
        raise ValueError("ACMI 中未发现可分析的 T 位置记录。")
    steps.extend([f"Tacview ACMI {version}", "增量还原", f"{len(rows.frames):,} 帧"])
    if reference:
        steps.append(f"参考时间 {reference}")
    return rows
