#!/usr/bin/env python3

import re
from datetime import datetime

from flask import jsonify, request

from db import exec_query

POST_DATE_FORMAT = "'%M %D %Y at %H:%i'"
LIST_COLUMNS = f"id, slug, image, hero_path, title, description, DATE_FORMAT(date, {POST_DATE_FORMAT}) as date, author"

SLUG_RE = re.compile(r"[^a-z0-9]+")


def hash_name(name: str) -> int:
    """djb2, unsigned 32-bit — must match tagColor.hashName in TypeScript."""
    h = 5381
    for ch in name.strip().lower():
        h = ((h << 5) + h) ^ ord(ch)
        h &= 0xFFFFFFFF
    return h


def _hsl_to_hex(h: float, s: float, l: float) -> str:
    sl = s / 100.0
    ll = l / 100.0
    c = (1 - abs(2 * ll - 1)) * sl
    hp = h / 60.0
    x = c * (1 - abs((hp % 2) - 1))
    if hp < 1:
        r, g, b = c, x, 0.0
    elif hp < 2:
        r, g, b = x, c, 0.0
    elif hp < 3:
        r, g, b = 0.0, c, x
    elif hp < 4:
        r, g, b = 0.0, x, c
    elif hp < 5:
        r, g, b = x, 0.0, c
    else:
        r, g, b = c, 0.0, x
    m = ll - c / 2
    return "".join(f"{round((n + m) * 255):02x}" for n in (r, g, b))


def pastel_from_name(name: str) -> str:
    hashed = hash_name(name)
    hue = hashed % 360
    sat = 42 + (hashed % 12)
    light = 60 + ((hashed >> 9) % 8)
    return _hsl_to_hex(hue, sat, light)


def slugify(title: str) -> str:
    slug = SLUG_RE.sub("-", title.lower()).strip("-")
    return slug or "post"


def unique_slug(base: str, exclude_id=None) -> str:
    slug = slugify(base)
    n = 2
    candidate = slug
    while True:
        row = exec_query("SELECT id FROM posts WHERE slug = %s", (candidate,), one=True)
        if not row or (exclude_id is not None and row["id"] == exclude_id):
            return candidate
        candidate = f"{slug}-{n}"
        n += 1


def get_tags(post_id: int):
    return exec_query(
        """
        SELECT tags.name, tags.colour, tags.bgcolour
        FROM tags JOIN posttags ON posttags.tag = tags.name
        WHERE posttags.postid = %s
        """,
        (post_id,),
    ) or []


def attach_tags(posts):
    for p in posts:
        p["tags"] = get_tags(p["id"])
    return posts


def recent_posts():
    posts = exec_query(f"SELECT {LIST_COLUMNS} FROM posts ORDER BY posts.date DESC") or []
    return attach_tags(posts)


def tagged_posts(tag: str):
    posts = exec_query(
        f"""
        SELECT {LIST_COLUMNS}
        FROM posts JOIN posttags ON posttags.postid = posts.id
        WHERE posttags.tag = %s
        ORDER BY posts.date DESC
        """,
        (tag,),
    ) or []
    return attach_tags(posts)


def get_post(key: str):
    if key.isdigit():
        p = exec_query(
            f"SELECT {LIST_COLUMNS}, DATE_FORMAT(date, '%Y-%m-%d %H:%i') as date_value, content FROM posts WHERE id = %s",
            (int(key),),
            one=True,
        )
    else:
        p = exec_query(
            f"SELECT {LIST_COLUMNS}, DATE_FORMAT(date, '%Y-%m-%d %H:%i') as date_value, content FROM posts WHERE slug = %s",
            (key,),
            one=True,
        )
    if not p:
        return None
    p["tags"] = get_tags(p["id"])
    return p


def replace_tags(post_id: int, tags):
    exec_query("DELETE FROM posttags WHERE postid = %s", (post_id,), write=True)
    for tag in tags or []:
        name = tag.get("name")
        if not name:
            continue
        colour = pastel_from_name(name)
        bgcolour = colour
        exec_query(
            "INSERT IGNORE INTO tags (name, bgcolour, colour) VALUES (%s, %s, %s)",
            (name, bgcolour, colour),
            write=True,
        )
        exec_query(
            "INSERT INTO posttags (postid, tag) VALUES (%s, %s)",
            (post_id, name),
            write=True,
        )


def parse_date(value: str | None):
    if not value:
        return datetime.now()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%d.%m.%Y %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return datetime.now()


def save_post(body: dict, post_id: int | None = None):
    title = (body.get("title") or "").strip()
    if not title:
        return None, ("title is required", 400)
    description = (body.get("description") or "").strip()
    author = (body.get("author") or "Jakub Piśkiewicz").strip()
    content = body.get("content") or ""
    hero_path = body.get("hero_path") or None
    image = 1 if hero_path else 0
    slug = unique_slug(body.get("slug") or title, exclude_id=post_id)
    date = parse_date(body.get("date"))

    if post_id is None:
        post_id = exec_query(
            """
            INSERT INTO posts (image, title, description, date, author, content, slug, hero_path)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (image, title, description, date, author, content, slug, hero_path),
            write=True,
        )
    else:
        existing = exec_query("SELECT id FROM posts WHERE id = %s", (post_id,), one=True)
        if not existing:
            return None, ("not found", 404)
        exec_query(
            """
            UPDATE posts
            SET image=%s, title=%s, description=%s, date=%s, author=%s, content=%s, slug=%s, hero_path=%s
            WHERE id=%s
            """,
            (image, title, description, date, author, content, slug, hero_path, post_id),
            write=True,
        )
    replace_tags(post_id, body.get("tags"))
    return get_post(str(post_id)), None


def delete_post(post_id: int):
    existing = exec_query("SELECT id FROM posts WHERE id = %s", (post_id,), one=True)
    if not existing:
        return False
    exec_query("DELETE FROM posttags WHERE postid = %s", (post_id,), write=True)
    exec_query("UPDATE media SET post_id = NULL WHERE post_id = %s", (post_id,), write=True)
    exec_query("DELETE FROM posts WHERE id = %s", (post_id,), write=True)
    return True


def all_tags():
    return exec_query("SELECT name, colour, bgcolour FROM tags ORDER BY name") or []
