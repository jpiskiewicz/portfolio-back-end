#!/usr/bin/env python3

import os
import re
import uuid
from io import BytesIO

from flask import send_from_directory
from PIL import Image, ImageOps, UnidentifiedImageError

from db import exec_query

MAX_MEDIA_BYTES = 8 * 1024 * 1024
ALLOWED = {
    "JPEG": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
    "WEBP": (".webp", "image/webp"),
    "GIF": (".gif", "image/gif"),
}
MEDIA_REF = re.compile(r"/media/([0-9a-f]{32})")


def media_root() -> str:
    root = os.environ.get("MEDIA_ROOT", "/app/media")
    os.makedirs(root, exist_ok=True)
    return root


def _detect(data: bytes):
    try:
        img = Image.open(BytesIO(data))
        img.verify()
    except (UnidentifiedImageError, OSError):
        return None
    kind = Image.open(BytesIO(data))
    fmt = (kind.format or "").upper()
    if fmt not in ALLOWED:
        return None
    return kind, ALLOWED[fmt]


def save_upload(file_storage, kind="body", post_id=None, make_hero_webp=False):
    data = file_storage.read()
    if len(data) > MAX_MEDIA_BYTES:
        return None, ("too large", 413)
    detected = _detect(data)
    if not detected:
        return None, ("unsupported image", 400)
    _verified, (ext, mime) = detected
    img = Image.open(BytesIO(data))
    media_id = uuid.uuid4().hex
    dest_ext = ext.lstrip(".")
    path = os.path.join(media_root(), f"{media_id}.{dest_ext}")
    img = ImageOps.exif_transpose(img)
    save_kwargs = {}
    if dest_ext in ("jpg", "jpeg"):
        save_kwargs["exif"] = b""
    img.save(path, **save_kwargs)

    hero_path = f"/media/{media_id}.{dest_ext}"
    if make_hero_webp:
        clone = img.convert("RGB") if img.mode not in ("RGB", "L") else img
        clone.thumbnail((1600, 1600))
        webp_path = os.path.join(media_root(), f"{media_id}.webp")
        clone.save(webp_path, format="WEBP", quality=80)
        dest_ext = "webp"
        mime = "image/webp"
        hero_path = f"/media/{media_id}.webp"

    exec_query(
        """
        INSERT INTO media (id, ext, mime, kind, post_id, original_name, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, NOW())
        """,
        (media_id, dest_ext, mime, kind, post_id, (file_storage.filename or "upload")[:255]),
        write=True,
    )
    return {
        "id": media_id,
        "url": hero_path,
        "kind": kind,
        "mime": mime,
    }, None


def list_media():
    return exec_query(
        "SELECT id, ext, mime, kind, post_id, original_name, created_at FROM media ORDER BY created_at DESC"
    ) or []


def referenced(media_id: str) -> bool:
    url = f"/media/{media_id}"
    row = exec_query(
        "SELECT id FROM posts WHERE hero_path LIKE %s OR content LIKE %s LIMIT 1",
        (f"%{url}%", f"%{url}%"),
        one=True,
    )
    return bool(row)


def delete_media(media_id: str):
    row = exec_query("SELECT id, ext FROM media WHERE id = %s", (media_id,), one=True)
    if not row:
        return None, ("not found", 404)
    if referenced(media_id):
        return None, ("in use", 409)
    root = media_root()
    for name in os.listdir(root):
        if name.startswith(media_id):
            try:
                os.remove(os.path.join(root, name))
            except OSError:
                pass
    exec_query("DELETE FROM media WHERE id = %s", (media_id,), write=True)
    return True, None


def associate(post_id: int, hero_media_id: str | None, content: str):
    ids = set(MEDIA_REF.findall(content or ""))
    if hero_media_id:
        ids.add(hero_media_id)
        exec_query("UPDATE media SET kind = 'hero', post_id = %s WHERE id = %s", (post_id, hero_media_id), write=True)
        prev = exec_query(
            "SELECT id FROM media WHERE post_id = %s AND kind = 'hero' AND id <> %s",
            (post_id, hero_media_id),
        ) or []
        for row in prev:
            exec_query("UPDATE media SET post_id = NULL WHERE id = %s", (row["id"],), write=True)
    for mid in ids:
        if mid == hero_media_id:
            continue
        exec_query("UPDATE media SET post_id = %s WHERE id = %s", (post_id, mid), write=True)


_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def send_media(media_id_with_ext: str):
    ext = os.path.splitext(media_id_with_ext)[1].lower()
    return send_from_directory(
        media_root(),
        media_id_with_ext,
        mimetype=_MIME.get(ext, "application/octet-stream"),
    )
