from __future__ import annotations

import bz2
import email.policy
import gzip
import io
import lzma
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from typing import Any
import xml.etree.ElementTree as ET

from markitdown import MarkItDown

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 250
MAX_ARCHIVE_DEPTH = 3
MAX_OCR_PDF_PAGES = 12
OCR_LANG = os.getenv("OCR_LANG", "ara+eng")

TEXT_EXTENSIONS = {
    "txt", "md", "markdown", "rst", "csv", "tsv", "json", "jsonl", "ndjson",
    "xml", "yaml", "yml", "toml", "ini", "cfg", "conf", "log", "sql",
    "py", "pyw", "js", "jsx", "ts", "tsx", "html", "htm", "css", "scss",
    "sass", "less", "java", "kt", "kts", "c", "h", "cpp", "hpp", "cs",
    "go", "rs", "php", "rb", "swift", "dart", "sh", "bash", "zsh", "ps1",
    "bat", "cmd", "env", "properties", "gradle", "graphql", "proto", "vue",
    "svelte", "ipynb", "tex", "r", "jl", "pl", "lua", " Makefile".strip(),
}

SOURCE_EXTENSIONS = TEXT_EXTENSIONS - {
    "txt", "md", "markdown", "rst", "csv", "tsv", "json", "jsonl", "ndjson",
    "xml", "yaml", "yml", "toml", "ini", "cfg", "conf", "log", "html", "htm",
}


def _safe_name(name: str) -> str:
    """Keep only a harmless display name; never use it as an output path."""
    return Path(name.replace("\\", "/")).name or "uploaded-file"


def _extension(name: str) -> str:
    lowered = name.lower()
    for compound in (".tar.gz", ".tar.bz2", ".tar.xz", ".tbz2", ".tgz", ".txz"):
        if lowered.endswith(compound):
            return compound.lstrip(".")
    return Path(lowered).suffix.lstrip(".")


def _looks_like_text(data: bytes) -> bool:
    sample = data[:8192]
    if not sample or b"\x00" in sample:
        return False
    try:
        decoded = sample.decode("utf-8")
    except UnicodeDecodeError:
        return False
    printable = sum(ch.isprintable() or ch in "\r\n\t" for ch in decoded)
    return printable / max(len(decoded), 1) >= 0.88


def _decode_text(data: bytes) -> str:
    if b"\x00" in data[:8192]:
        raise ValueError("الملف ثنائي وليس ملفًا نصيًا قابلًا للقراءة مباشرة.")
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(data).best()
        if best is not None:
            return str(best)
    except Exception:
        pass
    return data.decode("utf-8-sig", errors="replace")


def _code_block(text: str, extension: str) -> str:
    language = extension if re.fullmatch(r"[a-zA-Z0-9_+-]{1,20}", extension or "") else "text"
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.rstrip()}\n{fence}"


def _ocr_image(image: Any) -> str:
    try:
        import pytesseract
        from PIL import ImageOps
        image = ImageOps.exif_transpose(image).convert("RGB")
        text = pytesseract.image_to_string(image, lang=OCR_LANG, config="--psm 6")
        return text.strip()
    except Exception:
        return ""


def _image_markdown(data: bytes, filename: str) -> str:
    try:
        from PIL import Image, ExifTags
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener()
        except Exception:
            pass
        Image.MAX_IMAGE_PIXELS = 40_000_000
        with Image.open(io.BytesIO(data)) as image:
            image_format = image.format or Path(filename).suffix.lstrip(".").upper()
            width, height = image.size
            frames = int(getattr(image, "n_frames", 1))
            lines = [
                f"- اسم الملف: `{filename}`",
                f"- الصيغة: `{image_format}`",
                f"- الأبعاد: `{width} × {height}` بكسل",
                f"- نمط الألوان: `{image.mode}`",
                f"- عدد الإطارات/الصفحات: `{frames}`",
            ]
            try:
                exif = image.getexif()
                tags = ExifTags.TAGS
                for key, value in exif.items():
                    label = tags.get(key, str(key))
                    if label in {"DateTime", "DateTimeOriginal", "Make", "Model", "Artist", "ImageDescription", "Software"}:
                        lines.append(f"- {label}: {str(value)[:300]}")
            except Exception:
                pass

            ocr_parts: list[str] = []
            # Animated images and multipage TIFFs are sampled to keep CPU usage bounded.
            for frame_index in range(min(frames, 5)):
                try:
                    image.seek(frame_index)
                    frame_text = _ocr_image(image.copy())
                    if frame_text:
                        heading = f"\n### الإطار/الصفحة {frame_index + 1}\n" if frames > 1 else ""
                        ocr_parts.append(heading + frame_text)
                except Exception:
                    continue

        output = "## بيانات الصورة\n" + "\n".join(lines)
        if ocr_parts:
            output += "\n\n## النص المستخرج من الصورة (OCR)\n\n" + "\n\n".join(ocr_parts)
        else:
            output += "\n\n> لم يتم العثور على نص قابل للاستخراج، أو أن خدمة OCR غير متاحة لهذا الملف."
        return output
    except Exception as exc:
        raise ValueError(f"تعذرت قراءة الصورة: {str(exc)[:180]}") from exc


def _pdf_ocr(data: bytes) -> str:
    try:
        from pdf2image import convert_from_bytes, pdfinfo_from_bytes
        import pytesseract
        info = pdfinfo_from_bytes(data)
        pages = min(int(info.get("Pages", 0)), MAX_OCR_PDF_PAGES)
        if pages <= 0:
            return ""
        images = convert_from_bytes(data, dpi=170, first_page=1, last_page=pages, fmt="png")
        parts: list[str] = []
        for index, image in enumerate(images, start=1):
            try:
                text = pytesseract.image_to_string(image, lang=OCR_LANG, config="--psm 6").strip()
                if text:
                    parts.append(f"### الصفحة {index}\n\n{text}")
            finally:
                image.close()
        result = "\n\n".join(parts)
        if int(info.get("Pages", 0)) > MAX_OCR_PDF_PAGES:
            result += f"\n\n> تم إجراء OCR لأول {MAX_OCR_PDF_PAGES} صفحة فقط لتقليل وقت المعالجة."
        return result
    except Exception:
        return ""


def _odf_markdown(data: bytes, filename: str) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml_data = archive.read("content.xml")
        root = ET.fromstring(xml_data)
        blocks: list[str] = []
        for node in root.iter():
            local = node.tag.rsplit("}", 1)[-1]
            if local not in {"h", "p"}:
                continue
            value = "".join(node.itertext()).strip()
            if value:
                blocks.append(("## " if local == "h" else "") + value)
        if not blocks:
            raise ValueError("لم يتم العثور على نص داخل مستند OpenDocument.")
        return f"# محتوى {filename}\n\n" + "\n\n".join(blocks)
    except Exception as exc:
        raise ValueError(f"تعذرت قراءة مستند OpenDocument: {str(exc)[:160]}") from exc


def _rtf_markdown(data: bytes) -> str:
    raw = data.decode("utf-8", errors="replace")
    try:
        from striprtf.striprtf import rtf_to_text
        return rtf_to_text(raw).strip()
    except Exception:
        # Conservative fallback for basic RTF documents.
        text = re.sub(r"\\'[0-9a-fA-F]{2}", " ", raw)
        text = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", text)
        text = text.replace("{", "").replace("}", "")
        return re.sub(r"\s+", " ", text).strip()


def _email_markdown(data: bytes) -> str:
    message = BytesParser(policy=email.policy.default).parsebytes(data)
    lines = ["## رسالة بريد إلكتروني"]
    for label, key in (("من", "From"), ("إلى", "To"), ("التاريخ", "Date"), ("الموضوع", "Subject")):
        value = message.get(key)
        if value:
            lines.append(f"- **{label}:** {value}")
    body = ""
    try:
        part = message.get_body(preferencelist=("plain", "html"))
        if part is not None:
            body = part.get_content()
            if part.get_content_type() == "text/html":
                from markdownify import markdownify
                body = markdownify(body)
    except Exception:
        pass
    if not body:
        payload = message.get_payload(decode=True)
        if isinstance(payload, bytes):
            body = _decode_text(payload)
    if body.strip():
        lines.extend(["", "## نص الرسالة", "", body.strip()])
    return "\n".join(lines)


def _sqlite_markdown(data: bytes, filename: str) -> str:
    if not hasattr(sqlite3.Connection, "deserialize"):
        raise ValueError("إصدار Python الحالي لا يدعم قراءة قاعدة SQLite من الذاكرة.")
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(data)
        connection.execute("PRAGMA query_only = ON")
        tables = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        lines = [f"# بنية قاعدة البيانات: {filename}"]
        for table_name, schema in tables:
            safe_table = table_name.replace('"', '""')
            lines.extend([f"\n## الجدول: {table_name}", "```sql", schema or "", "```"])
            rows = connection.execute(f'SELECT * FROM "{safe_table}" LIMIT 10').fetchall()
            columns = [item[1] for item in connection.execute(f'PRAGMA table_info("{safe_table}")').fetchall()]
            if columns and rows:
                lines.append("\n### عينة من البيانات")
                lines.append("| " + " | ".join(map(str, columns)) + " |")
                lines.append("| " + " | ".join("---" for _ in columns) + " |")
                for row in rows:
                    lines.append("| " + " | ".join(str(value).replace("|", "\\|").replace("\n", " ") for value in row) + " |")
        return "\n".join(lines)
    finally:
        connection.close()


def _media_metadata(data: bytes, filename: str) -> str:
    lines = [f"## معلومات الوسائط: {filename}"]
    try:
        from mutagen import File as MutagenFile
        media = MutagenFile(io.BytesIO(data))
        if media is not None:
            info = getattr(media, "info", None)
            if info is not None:
                for key in ("length", "bitrate", "sample_rate", "channels"):
                    value = getattr(info, key, None)
                    if value is not None:
                        lines.append(f"- {key}: `{value}`")
            tags = getattr(media, "tags", None)
            if tags:
                for key in list(tags.keys())[:30]:
                    lines.append(f"- {key}: {str(tags[key])[:300]}")
    except Exception:
        pass
    lines.append("\n> تم استخراج البيانات الوصفية فقط. تفريغ الكلام إلى نص أو تحليل محتوى الفيديو يحتاج خدمة متخصصة ولم يُفعّل تلقائيًا.")
    return "\n".join(lines)


def _run_legacy_office(data: bytes, filename: str, extension: str) -> str:
    command_name = "antiword" if extension == "doc" else "catppt"
    executable = shutil.which(command_name)
    if not executable:
        raise ValueError(f"قراءة ملفات .{extension} القديمة تحتاج أداة النظام {command_name}، وهي غير متاحة على الخادم.")
    with tempfile.NamedTemporaryFile(suffix=f".{extension}") as temp:
        temp.write(data)
        temp.flush()
        try:
            result = subprocess.run(
                [executable, temp.name], capture_output=True, text=True,
                timeout=20, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("استغرق استخراج نص الملف وقتًا أطول من المسموح.") from exc
    text = (result.stdout or "").strip()
    if result.returncode != 0 and not text:
        detail = (result.stderr or "تعذّر استخراج النص.").strip()[:160]
        raise ValueError(detail)
    if not text:
        raise ValueError("لم يتم العثور على نص قابل للاستخراج في الملف.")
    return text


def _valid_archive_member(name: str) -> bool:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    return not path.is_absolute() and ".." not in path.parts and not re.match(r"^[A-Za-z]:", normalized)


def _convert_zip(data: bytes, filename: str, converter: MarkItDown, depth: int, state: dict[str, int]) -> str:
    parts = [f"# محتويات الأرشيف: {filename}"]
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise ValueError("الأرشيف يحتوي عددًا كبيرًا جدًا من الملفات.")
            for info in infos:
                if not _valid_archive_member(info.filename):
                    continue
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    parts.append(f"\n## الملف: {info.filename}\n\n> تخطّينا الملف لأن طريقة ضغطه غير مدعومة بأمان.")
                    continue
                if info.file_size > MAX_FILE_BYTES:
                    parts.append(f"\n## الملف: {info.filename}\n\n> تخطّينا الملف لأنه أكبر من الحد المسموح.")
                    continue
                if info.file_size and (not info.compress_size or info.file_size / max(info.compress_size, 1) > 100):
                    parts.append(f"\n## الملف: {info.filename}\n\n> تخطّينا الملف بسبب نسبة ضغط مرتفعة وغير آمنة.")
                    continue
                state["entries"] += 1
                if state["entries"] > MAX_ARCHIVE_ENTRIES:
                    raise ValueError("تجاوز الأرشيف الحد الآمن لعدد الملفات.")
                with archive.open(info, "r") as source:
                    content = source.read(MAX_FILE_BYTES + 1)
                if len(content) > MAX_FILE_BYTES:
                    continue
                state["expanded"] += len(content)
                if state["expanded"] > MAX_ARCHIVE_BYTES:
                    raise ValueError("تجاوز الأرشيف الحد الآمن للحجم بعد فك الضغط.")
                try:
                    markdown, method = convert_to_markdown(info.filename, content, converter, depth=depth + 1, state=state)
                    parts.extend([f"\n## الملف: {info.filename} ({method})\n", markdown])
                except Exception as exc:
                    parts.append(f"\n## الملف: {info.filename}\n\n> تعذّر تحويل الملف الداخلي: {str(exc)[:160]}")
    except zipfile.BadZipFile as exc:
        raise ValueError("ملف ZIP تالف أو ليس أرشيفًا صالحًا.") from exc
    if len(parts) == 1:
        raise ValueError("لم يتم العثور على ملفات قابلة للتحويل داخل أرشيف ZIP.")
    return "\n\n".join(parts)


def _convert_tar(data: bytes, filename: str, converter: MarkItDown, depth: int, state: dict[str, int]) -> str:
    parts = [f"# محتويات الأرشيف: {filename}"]
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        members = [item for item in archive.getmembers() if item.isfile()]
        if len(members) > MAX_ARCHIVE_ENTRIES:
            raise ValueError("الأرشيف يحتوي عددًا كبيرًا جدًا من الملفات.")
        for member in members:
            if not _valid_archive_member(member.name) or member.size > MAX_FILE_BYTES:
                continue
            state["expanded"] += member.size
            state["entries"] += 1
            if state["expanded"] > MAX_ARCHIVE_BYTES or state["entries"] > MAX_ARCHIVE_ENTRIES:
                raise ValueError("تجاوز الأرشيف الحد الآمن للحجم أو عدد الملفات بعد فك الضغط.")
            source = archive.extractfile(member)
            if source is None:
                continue
            content = source.read(MAX_FILE_BYTES + 1)
            if len(content) > MAX_FILE_BYTES:
                continue
            try:
                markdown, method = convert_to_markdown(member.name, content, converter, depth=depth + 1, state=state)
                parts.extend([f"\n## الملف: {member.name} ({method})\n", markdown])
            except Exception as exc:
                parts.append(f"\n## الملف: {member.name}\n\n> تعذّر تحويل الملف الداخلي: {str(exc)[:160]}")
    if len(parts) == 1:
        raise ValueError("لم يتم العثور على ملفات قابلة للاستخراج في الأرشيف.")
    return "\n\n".join(parts)


def _convert_7z(data: bytes, filename: str, converter: MarkItDown, depth: int, state: dict[str, int]) -> str:
    try:
        import py7zr
    except Exception as exc:
        raise ValueError("دعم 7Z غير مثبت على الخادم.") from exc
    class MemoryStream(py7zr.Py7zIO):
        def __init__(self) -> None:
            self.buffer = io.BytesIO()
        def write(self, chunk: bytes) -> int:
            return self.buffer.write(chunk)
        def read(self, size: int | None = None) -> bytes:
            return self.buffer.read(-1 if size is None else size)
        def seek(self, offset: int, whence: int = 0) -> int:
            return self.buffer.seek(offset, whence)
        def flush(self) -> None:
            self.buffer.flush()
        def close(self) -> None:
            self.buffer.flush()
        def size(self) -> int:
            return len(self.buffer.getvalue())

    class MemoryFactory(py7zr.WriterFactory):
        def __init__(self) -> None:
            self.files: dict[str, MemoryStream] = {}
        def create(self, member_name: str) -> MemoryStream:
            stream = MemoryStream()
            self.files[member_name] = stream
            return stream

    parts = [f"# محتويات الأرشيف: {filename}"]
    try:
        with py7zr.SevenZipFile(io.BytesIO(data), mode="r", max_extract_size=MAX_ARCHIVE_BYTES) as archive:
            if archive.needs_password():
                raise ValueError("هذا الأرشيف مشفّر. فك تشفيره قبل رفعه.")
            infos = archive.list()
            files = [info for info in infos if getattr(info, "is_file", False) and _valid_archive_member(info.filename)]
            if len(files) > MAX_ARCHIVE_ENTRIES:
                raise ValueError("الأرشيف يحتوي عددًا كبيرًا جدًا من الملفات.")
            total = sum(int(getattr(info, "uncompressed", 0) or 0) for info in files)
            if total > MAX_ARCHIVE_BYTES:
                raise ValueError("حجم الملفات بعد فك الضغط يتجاوز الحد الآمن.")
            factory = MemoryFactory()
            archive.extract(targets=[info.filename for info in files], factory=factory, enable_symlink=False)
            for member_name, stream in factory.files.items():
                content = stream.getvalue()
                state["expanded"] += len(content)
                state["entries"] += 1
                if state["expanded"] > MAX_ARCHIVE_BYTES or state["entries"] > MAX_ARCHIVE_ENTRIES:
                    raise ValueError("تجاوز الأرشيف الحد الآمن للحجم أو عدد الملفات بعد فك الضغط.")
                try:
                    markdown, method = convert_to_markdown(member_name, content, converter, depth=depth + 1, state=state)
                    parts.extend([f"\n## الملف: {member_name} ({method})\n", markdown])
                except Exception as exc:
                    parts.append(f"\n## الملف: {member_name}\n\n> تعذّر تحويل الملف الداخلي: {str(exc)[:160]}")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"تعذّر فك أرشيف 7Z: {str(exc)[:180]}") from exc
    if len(parts) == 1:
        raise ValueError("لم يتم العثور على ملفات قابلة للتحويل داخل أرشيف 7Z.")
    return "\n\n".join(parts)


def _convert_rar(data: bytes, filename: str, converter: MarkItDown, depth: int, state: dict[str, int]) -> str:
    try:
        import rarfile
    except Exception as exc:
        raise ValueError("دعم RAR غير مثبت على الخادم.") from exc
    parts = [f"# محتويات الأرشيف: {filename}"]
    with tempfile.NamedTemporaryFile(suffix=".rar") as temp:
        temp.write(data)
        temp.flush()
        try:
            with rarfile.RarFile(temp.name) as archive:
                if archive.needs_password():
                    raise ValueError("هذا الأرشيف مشفّر. فك تشفيره قبل رفعه.")
                infos = [info for info in archive.infolist() if not info.isdir() and _valid_archive_member(info.filename)]
                if len(infos) > MAX_ARCHIVE_ENTRIES:
                    raise ValueError("الأرشيف يحتوي عددًا كبيرًا جدًا من الملفات.")
                if sum(info.file_size for info in infos) > MAX_ARCHIVE_BYTES:
                    raise ValueError("حجم الملفات بعد فك الضغط يتجاوز الحد الآمن.")
                for info in infos:
                    content = archive.read(info)
                    state["expanded"] += len(content)
                    state["entries"] += 1
                    if state["expanded"] > MAX_ARCHIVE_BYTES or state["entries"] > MAX_ARCHIVE_ENTRIES:
                        raise ValueError("تجاوز الأرشيف الحد الآمن للحجم أو عدد الملفات بعد فك الضغط.")
                    try:
                        markdown, method = convert_to_markdown(info.filename, content, converter, depth=depth + 1, state=state)
                        parts.extend([f"\n## الملف: {info.filename} ({method})\n", markdown])
                    except Exception as exc:
                        parts.append(f"\n## الملف: {info.filename}\n\n> تعذّر تحويل الملف الداخلي: {str(exc)[:160]}")
        except rarfile.RarCannotExec as exc:
            raise ValueError("لفك RAR يلزم وجود unar على الخادم؛ لم يتم العثور عليه.") from exc
    if len(parts) == 1:
        raise ValueError("لم يتم العثور على ملفات قابلة للتحويل داخل الأرشيف.")
    return "\n\n".join(parts)


def _convert_gzip(data: bytes, filename: str, converter: MarkItDown, depth: int, state: dict[str, int]) -> str:
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        content = stream.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("الملف بعد فك ضغط GZ يتجاوز الحد الأقصى.")
    inner_name = filename[:-3] if filename.lower().endswith(".gz") else f"{filename}.txt"
    if not Path(inner_name).suffix:
        inner_name += ".txt"
    state["expanded"] += len(content)
    if state["expanded"] > MAX_ARCHIVE_BYTES:
        raise ValueError("تجاوز الملف المضغوط الحد الآمن بعد فك الضغط.")
    markdown, method = convert_to_markdown(inner_name, content, converter, depth=depth + 1, state=state)
    return f"# محتويات {filename}\n\n{markdown}"


def _convert_compressed_text(data: bytes, filename: str, converter: MarkItDown, depth: int, state: dict[str, int], kind: str) -> str:
    decoder = {"bz2": bz2.decompress, "xz": lzma.decompress}[kind]
    content = decoder(data)
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("الملف بعد فك الضغط يتجاوز الحد الأقصى.")
    inner_name = filename.rsplit(".", 1)[0]
    if not Path(inner_name).suffix:
        inner_name += ".txt"
    state["expanded"] += len(content)
    if state["expanded"] > MAX_ARCHIVE_BYTES:
        raise ValueError("تجاوز الملف المضغوط الحد الآمن بعد فك الضغط.")
    markdown, _ = convert_to_markdown(inner_name, content, converter, depth=depth + 1, state=state)
    return f"# محتويات {filename}\n\n{markdown}"


def convert_to_markdown(
    filename: str,
    data: bytes,
    converter: MarkItDown,
    *,
    depth: int = 0,
    state: dict[str, int] | None = None,
) -> tuple[str, str]:
    """Convert a broad range of document, text, image, media and archive formats."""
    filename = _safe_name(filename)
    extension = _extension(filename)
    state = state if state is not None else {"expanded": 0, "entries": 0}

    if not data:
        raise ValueError("الملف فارغ.")
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("حجم الملف يتجاوز الحد الأقصى (25 ميجابايت).")
    if depth > MAX_ARCHIVE_DEPTH:
        raise ValueError("تجاوز الأرشيف الحد الأقصى لمستويات الضغط المتداخلة.")

    if extension in {"zip", "cbz"}:
        return _convert_zip(data, filename, converter, depth, state), "فك أرشيف ZIP"
    if extension in {"tar", "tar.gz", "tgz", "tar.bz2", "tbz2", "tar.xz", "txz"}:
        return _convert_tar(data, filename, converter, depth, state), "فك أرشيف TAR"
    if extension == "7z":
        return _convert_7z(data, filename, converter, depth, state), "فك أرشيف 7Z"
    if extension in {"rar", "cbr"}:
        return _convert_rar(data, filename, converter, depth, state), "فك أرشيف RAR"
    if extension == "gz":
        return _convert_gzip(data, filename, converter, depth, state), "فك ضغط GZ"
    if extension == "bz2":
        return _convert_compressed_text(data, filename, converter, depth, state, "bz2"), "فك ضغط BZ2"
    if extension == "xz":
        return _convert_compressed_text(data, filename, converter, depth, state, "xz"), "فك ضغط XZ"

    if extension in {"gpg", "pgp", "asc", "p7m", "p7s"}:
        raise ValueError("هذا الملف مشفّر أو موقّع رقميًا؛ يجب فك تشفيره أو استخراج محتواه أولًا.")

    if extension in {"png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp", "heic", "heif", "avif"}:
        return _image_markdown(data, filename), "بيانات الصورة وOCR"

    if extension in {"odt", "ods", "odp"}:
        return _odf_markdown(data, filename), "استخراج OpenDocument"
    if extension == "rtf":
        text = _rtf_markdown(data)
        if text:
            return text, "استخراج RTF"
    if extension == "eml":
        return _email_markdown(data), "استخراج البريد الإلكتروني"
    if extension in {"sqlite", "sqlite3", "db"}:
        return _sqlite_markdown(data, filename), "قراءة قاعدة SQLite"
    if extension in {"doc", "ppt"}:
        return _run_legacy_office(data, filename, extension), "استخراج نص Office قديم"

    # First use the official MarkItDown converter for its native formats:
    # PDF, DOCX, PPTX, XLSX/XLS, HTML, CSV, JSON, XML, ZIP, EPUB, MSG, IPYNB, etc.
    direct_error = None
    converted = ""
    try:
        result = converter.convert_stream(io.BytesIO(data), file_extension=extension)
        converted = (result.markdown or "").strip()
        if converted:
            if extension == "pdf" and len(converted) < 80:
                ocr = _pdf_ocr(data)
                if ocr:
                    return converted + "\n\n## نص الصفحات المصوّرة (OCR)\n\n" + ocr, "MarkItDown + OCR للـPDF"
            return converted, "Microsoft MarkItDown"
    except Exception as exc:
        direct_error = str(exc).splitlines()[0][:180]

    if extension == "pdf":
        ocr = _pdf_ocr(data)
        if ocr:
            return "# النص المستخرج من PDF\n\n" + ocr, "OCR للـPDF"
        raise ValueError("لم يُستخرج نص من PDF. قد يكون الملف محميًا أو لم تتوفر أدوات OCR على الخادم.")

    if extension in {"wav", "mp3", "m4a", "mp4", "flac", "ogg", "opus", "aac", "wma", "aiff", "aif"}:
        return _media_metadata(data, filename), "استخراج بيانات الوسائط"
    if extension in {"mov", "mkv", "avi", "webm", "m4v", "wmv", "flv"}:
        return _media_metadata(data, filename), "استخراج بيانات الفيديو"

    if extension in {"doc", "ppt"}:
        raise ValueError(direct_error or "تعذّر استخراج محتوى الملف.")

    if extension in TEXT_EXTENSIONS or extension == "" or _looks_like_text(data):
        text = _decode_text(data)
        if extension in {"json", "jsonl", "ndjson"}:
            try:
                import json
                parsed = json.loads(text)
                text = json.dumps(parsed, ensure_ascii=False, indent=2)
            except Exception:
                pass
        if extension in SOURCE_EXTENSIONS:
            return _code_block(text, extension), "قراءة نص/كود"
        return text, "قراءة نصية احتياطية"

    detail = f" تفاصيل المحرك: {direct_error}" if direct_error else ""
    raise ValueError(
        "هذه الصيغة غير مدعومة حاليًا أو تحتاج برنامجًا متخصصًا غير مثبت على الخادم."
        + detail
    )


def support_summary() -> list[tuple[str, str]]:
    return [
        ("المستندات", "PDF مع OCR للصفحات المصوّرة، DOCX، DOC، PPTX، PPT، XLSX، XLS، ODT، ODS، ODP، RTF، EPUB"),
        ("الصور", "PNG، JPG/JPEG، GIF، WebP، TIFF، BMP، HEIC/HEIF، AVIF مع OCR عربي/إنجليزي عند توفر Tesseract"),
        ("الأرشيفات", "ZIP، 7Z، RAR عند توفر unar، TAR، TAR.GZ، GZ، BZ2، XZ"),
        ("النصوص والبيانات", "TXT، Markdown، CSV، TSV، JSON، JSONL، XML، YAML، TOML، SQL، LOG وملفات الأكواد الشائعة"),
        ("البريد وقواعد البيانات", "EML، MSG، SQLite/DB، وملفات Jupyter Notebook"),
        ("الصوت والفيديو", "استخراج البيانات الوصفية من صيغ صوت وفيديو شائعة؛ تفريغ الكلام وتحليل الفيديو غير مفعّلين تلقائيًا"),
    ]
