"""Request authentication and upload validation."""

from __future__ import annotations

import hashlib
import hmac
import io
import re
import zipfile
from dataclasses import dataclass

from fastapi import Header, HTTPException, status

from .config import get_settings


async def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Optional shared-key guard. On Cloud Run, prefer IAM-authenticated invocation
    (``--no-allow-unauthenticated``) or IAP in front of the service."""
    expected = get_settings().api_key
    if expected and not (x_api_key and hmac.compare_digest(x_api_key, expected)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid API key")


@dataclass
class ValidatedUpload:
    filename: str
    content_type: str
    data: bytes
    sha256: str
    file_type: str  # pdf | xlsx | glb


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")

DOCUMENT_TYPES = {
    ".pdf": ("pdf", "application/pdf"),
    ".xlsx": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".xlsm": ("xlsx", "application/vnd.ms-excel.sheet.macroEnabled.12"),
}
MODEL_TYPES = {".glb": ("glb", "model/gltf-binary")}


def sanitize_filename(name: str) -> str:
    name = name.replace("\\", "/").split("/")[-1]
    name = _SAFE_NAME.sub("_", name).strip(" .")
    return name[:120] or "upload"


def _check_magic(file_type: str, data: bytes) -> None:
    if file_type == "pdf" and not data.startswith(b"%PDF-"):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File content is not a valid PDF")
    if file_type == "xlsx":
        if not data.startswith(b"PK\x03\x04"):
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File content is not a valid Excel workbook")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "xl/workbook.xml" not in zf.namelist():
                    raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Archive is not an Excel workbook")
        except zipfile.BadZipFile as exc:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Corrupt Excel workbook") from exc
    if file_type == "glb" and not data.startswith(b"glTF"):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File content is not a binary glTF (GLB)")


def validate_upload(filename: str, data: bytes, *, allowed: dict[str, tuple[str, str]], max_mb: int) -> ValidatedUpload:
    safe = sanitize_filename(filename)
    ext = "." + safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
    if ext not in allowed:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Unsupported file type '{ext or 'none'}'. Allowed: {', '.join(sorted(allowed))}",
        )
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Uploaded file is empty")
    if len(data) > max_mb * 1024 * 1024:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File exceeds the {max_mb} MB limit")
    file_type, content_type = allowed[ext]
    _check_magic(file_type, data)
    return ValidatedUpload(safe, content_type, data, hashlib.sha256(data).hexdigest(), file_type)
