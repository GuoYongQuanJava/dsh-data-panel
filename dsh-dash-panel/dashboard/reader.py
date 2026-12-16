"""Unwrap ACMI uploads and verify the payload before parsing the time frames."""
import base64
import binascii
import gzip
import io
import re
import zipfile
import zlib

from acmi import AcmiRows, read_acmi as parse_frames

LIMIT = 32 * 1024 * 1024


def _text(data):
    encodings = ["utf-16"] if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ["utf-8-sig", "gb18030"]
    for enc in encodings:
        try:
            text = data.decode(enc).strip(" \r\n")
        except UnicodeError:
            continue
        if not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
            return text, enc.replace("-sig", "").upper()
    raise ValueError("无法识别二进制数据或字符集，请检查文件或提供协议说明。")


def _unwrap(data, steps):
    for _ in range(5):
        if not data or len(data) > LIMIT:
            raise ValueError("内容为空或超过 32 MiB 的处理上限。")
        stream = io.BytesIO(data)
        if data.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=stream) as f:
                data = f.read(LIMIT + 1)
            steps.append("GZIP 解压")
        elif data.startswith(b"PK\x03\x04"):
            with zipfile.ZipFile(stream) as z:
                files = [f for f in z.infolist() if not f.is_dir()]
                if len(files) != 1 or files[0].flag_bits & 1:
                    raise ValueError("ZIP 内应仅有一个未加密数据文件。")
                with z.open(files[0]) as f:
                    data = f.read(LIMIT + 1)
            steps.append("ZIP 解压")
        else:
            text, enc = _text(data)
            compact = text.replace("\n", "").replace("\r", "")
            if re.fullmatch(r"[A-Za-z0-9+/]{6,}={0,2}", compact) and len(compact) % 4 == 0:
                data = base64.b64decode(compact, validate=True)
                steps.append("Base64 解码")
            else:
                steps.append(enc)
                return text
    raise ValueError("文件包装层数过多。")


def read_acmi(raw: bytes) -> tuple[AcmiRows, list[str]]:
    steps = []
    try:
        text = _unwrap(raw, steps)
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, NotImplementedError) as exc:
        raise ValueError("压缩数据损坏或压缩方式暂不支持。") from exc
    except binascii.Error as exc:
        raise ValueError("文件的 Base64 编码不完整。") from exc
    if text.partition("\n")[0].strip() != "FileType=text/acmi/tacview":
        raise ValueError("未识别到 Tacview ACMI 文件头，请选择 ACMI 2.x 文件。")
    rows = parse_frames(text, steps)
    if "Base64 解码" not in steps:
        steps.append("无需解码")
    return rows, steps

