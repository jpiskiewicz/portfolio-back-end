#!/usr/bin/env python3

import os
import re
import zipfile
from io import BytesIO

import frontmatter
from flask import Flask, jsonify, request, make_response
from flask_cors import CORS
from werkzeug.exceptions import RequestEntityTooLarge

from auth import (
    bootstrap_admin,
    clear_session_cookie,
    client_ip,
    create_session,
    load_session,
    login_limiter,
    message_limiter,
    password_hasher,
    require_admin,
    set_session_cookie,
)
from db import exec_query, init_pool, migrate, wait_for_db
from media import (
    MAX_MEDIA_BYTES,
    associate,
    delete_media,
    list_media,
    save_upload,
    send_media,
)
from messages import list_messages
from posts import (
    all_tags,
    delete_post,
    get_post,
    recent_posts,
    save_post,
    tagged_posts,
)
from pulsars import PulsarTree, rangeOfSight, search_sky
from permettere import get_run, is_configured as permettere_configured
from permettere import list_runs_response, stream_log
from train_runs import TrainRunsCache

SENSOR = (23.6, 15.8)
FOCAL = 35
EMAIL_RE = re.compile(
    r"^(([^<>()[\]\\.,;:\s@\"]+(\.[^<>()[\]\\.,;:\s@\"]+)*)|(\".+\"))@"
    r"((\[[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\])|"
    r"(([a-zA-Z\-0-9]+\.)+[a-zA-Z]{2,}))$"
)


def _cors_origins():
    return [
        os.environ.get("PUBLIC_ORIGIN", "https://www.piskiewicz.org"),
        os.environ.get("ADMIN_ORIGIN", "https://admin.piskiewicz.org"),
        "http://localhost:5173",
        "http://admin.localhost:5173",
    ]


def compute_range(north: float):
    return rangeOfSight(SENSOR, FOCAL, north)


def pulsar_payload(tree: PulsarTree, north: float):
    r = compute_range(north)
    found = search_sky(tree, *r)
    return {"range": list(r), "pulsars": [p.returnVars() for p in found]}


def create_app():
    wait_for_db()
    init_pool()
    migrate()
    bootstrap_admin()
    tree = PulsarTree("pulsars.csv")
    train_runs = TrainRunsCache()

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_MEDIA_BYTES + 1_048_576
    app.secret_key = os.environ.get("SESSION_SECRET", os.urandom(32))
    CORS(app, origins=_cors_origins(), supports_credentials=True)

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_e):
        return jsonify({"error": "too large"}), 413

    @app.get("/healthz")
    def healthz():
        return jsonify({"ok": True})

    @app.get("/media/<path:filename>")
    def public_media(filename):
        if not re.fullmatch(r"[0-9a-f]{32}\.(jpg|jpeg|png|webp|gif)", filename):
            return jsonify({"error": "not found"}), 404
        return send_media(filename)

    @app.post("/message")
    def receive_message():
        if not message_limiter.allow(client_ip() or "unknown"):
            return jsonify({"error": "rate limited"}), 429
        name = (request.form.get("name") or "")[:255]
        email = (request.form.get("email") or "")[:255]
        message = request.form.get("message") or ""
        if not name or not email or not message:
            return jsonify({"error": "missing fields"}), 400
        if not EMAIL_RE.match(email):
            return jsonify({"error": "invalid email"}), 400
        if len(message) > 8192:
            return jsonify({"error": "message too long"}), 400
        ip = client_ip()
        exec_query(
            "INSERT INTO messages (ip, name, email, message, time) VALUES (%s, %s, %s, %s, NOW())",
            (ip, name, email, message),
            write=True,
        )
        return "Sent."

    @app.get("/pulsars/<north>")
    def pulsars(north):
        try:
            n = float(north)
        except ValueError:
            return jsonify({"error": "invalid north"}), 400
        return pulsar_payload(tree, n)

    @app.get("/pulsars/range")
    def pulsar_range():
        try:
            n = float(request.args.get("north", "53"))
        except ValueError:
            return jsonify({"error": "invalid north"}), 400
        return list(compute_range(n))

    @app.post("/newp")
    def newp():
        return jsonify({"error": "gone; use /admin/posts"}), 410

    @app.get("/posts/recent")
    def recent():
        return recent_posts()

    @app.get("/posts/tagsearch/<string:tag>")
    def tagsearch(tag):
        return tagged_posts(tag)

    @app.get("/posts/<string:key>")
    def chosen_post(key):
        p = get_post(key)
        if not p:
            return jsonify({"error": "not found"}), 404
        return p

    @app.get("/train-runs")
    def train_runs_list():
        return jsonify(train_runs.list_runs())

    @app.get("/train-runs/<string:run_id>")
    def train_runs_detail(run_id):
        run = train_runs.get_run(run_id)
        if not run:
            return jsonify({"error": "not found"}), 404
        return jsonify(run)

    @app.get("/permettere/runs")
    def permettere_runs_list():
        if not permettere_configured():
            return jsonify({"error": "permettere not configured"}), 503
        state = (request.args.get("state") or "current").strip()
        return list_runs_response(state)

    @app.get("/permettere/runs/<string:run_id>")
    def permettere_runs_detail(run_id):
        if not permettere_configured():
            return jsonify({"error": "permettere not configured"}), 503
        return jsonify(get_run(run_id))

    @app.get("/permettere/runs/<string:run_id>/log")
    def permettere_runs_log(run_id):
        if not permettere_configured():
            return jsonify({"error": "permettere not configured"}), 503
        return stream_log(run_id)

    @app.post("/auth/login")
    def login():
        if not os.environ.get("ADMIN_PASSWORD_HASH"):
            return jsonify({"error": "admin not configured"}), 503
        if not login_limiter.allow(client_ip() or "unknown"):
            return jsonify({"error": "rate limited"}), 429
        body = request.get_json(silent=True) or request.form
        username = (body.get("username") or "").strip()
        password = body.get("password") or ""
        row = exec_query(
            "SELECT id, username, password_hash FROM admin_users WHERE username = %s",
            (username,),
            one=True,
        )
        if not row or not password_hasher.verify(password, row["password_hash"]):
            return jsonify({"error": "invalid credentials"}), 401
        token = create_session(row["id"])
        resp = make_response(jsonify({"username": row["username"]}))
        set_session_cookie(resp, token)
        return resp

    @app.post("/auth/logout")
    @require_admin
    def logout():
        exec_query("DELETE FROM sessions WHERE token_hash = %s", (request.admin["token_hash"],), write=True)
        resp = make_response(jsonify({"ok": True}))
        clear_session_cookie(resp)
        return resp

    @app.get("/auth/me")
    def me():
        session = load_session()
        if not session:
            return jsonify({"error": "unauthorized"}), 401
        return jsonify({"username": session["username"]})

    @app.get("/admin/posts")
    @require_admin
    def admin_list():
        return recent_posts()

    @app.post("/admin/posts")
    @require_admin
    def admin_create():
        body = request.get_json(silent=True) or {}
        post, err = save_post(body)
        if err:
            return jsonify({"error": err[0]}), err[1]
        associate(post["id"], body.get("hero_media_id"), body.get("content") or "")
        return post, 201

    @app.put("/admin/posts/<int:post_id>")
    @require_admin
    def admin_update(post_id):
        body = request.get_json(silent=True) or {}
        post, err = save_post(body, post_id=post_id)
        if err:
            return jsonify({"error": err[0]}), err[1]
        associate(post["id"], body.get("hero_media_id"), body.get("content") or "")
        return post

    @app.delete("/admin/posts/<int:post_id>")
    @require_admin
    def admin_delete(post_id):
        if not delete_post(post_id):
            return jsonify({"error": "not found"}), 404
        return jsonify({"ok": True})

    @app.get("/admin/tags")
    @require_admin
    def admin_tags():
        return all_tags()

    @app.get("/admin/messages")
    @require_admin
    def admin_messages():
        return list_messages()

    @app.get("/admin/media")
    @require_admin
    def admin_media_list():
        rows = list_media()
        for row in rows:
            row["url"] = f"/media/{row['id']}.{row['ext']}"
        return rows

    @app.post("/admin/media")
    @require_admin
    def admin_media_upload():
        uploaded = request.files.get("file")
        if not uploaded:
            return jsonify({"error": "file required"}), 400
        kind = request.form.get("kind") or "body"
        post_id = request.form.get("post_id")
        post_id = int(post_id) if post_id and post_id.isdigit() else None
        saved, err = save_upload(uploaded, kind=kind, post_id=post_id, make_hero_webp=(kind == "hero"))
        if err:
            return jsonify({"error": err[0]}), err[1]
        return saved, 201

    @app.delete("/admin/media/<string:media_id>")
    @require_admin
    def admin_media_delete(media_id):
        ok, err = delete_media(media_id)
        if err:
            return jsonify({"error": err[0]}), err[1]
        return jsonify({"ok": True})

    @app.post("/admin/posts/import")
    @require_admin
    def admin_import():
        md_file = request.files.get("markdown") or request.files.get("file")
        if not md_file:
            return jsonify({"error": "markdown required"}), 400
        raw = md_file.read()
        try:
            post = frontmatter.loads(raw.decode("utf-8"))
        except Exception:
            return jsonify({"error": "invalid markdown"}), 400

        meta = dict(post.metadata or {})
        content = post.content or ""
        uploads = {}

        hero_file = request.files.get("hero")
        archive = request.files.get("images") or request.files.get("zip")
        extras = request.files.getlist("body") or request.files.getlist("images[]")

        if archive and archive.filename and archive.filename.endswith(".zip"):
            try:
                with zipfile.ZipFile(BytesIO(archive.read())) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        data = zf.read(info)
                        class _F:
                            filename = os.path.basename(info.filename)
                            def read(self_inner):
                                return data
                        saved, err = save_upload(_F(), kind="body")
                        if not err:
                            uploads[os.path.basename(info.filename)] = saved["url"]
            except zipfile.BadZipFile:
                return jsonify({"error": "invalid zip"}), 400

        for extra in extras:
            if not extra or not extra.filename:
                continue
            saved, err = save_upload(extra, kind="body")
            if not err:
                uploads[os.path.basename(extra.filename)] = saved["url"]

        hero_path = None
        hero_media_id = None
        if hero_file and hero_file.filename:
            saved, err = save_upload(hero_file, kind="hero", make_hero_webp=True)
            if err:
                return jsonify({"error": err[0]}), err[1]
            hero_path = saved["url"]
            hero_media_id = saved["id"]
        elif meta.get("hero") and meta["hero"] in uploads:
            hero_path = uploads[meta["hero"]]

        for name, url in uploads.items():
            content = content.replace(f"]({name})", f"]({url})")
            content = content.replace(f"](./{name})", f"]({url})")

        body = {
            "title": meta.get("title") or "",
            "description": meta.get("description") or "",
            "author": meta.get("author") or "Jakub Piśkiewicz",
            "date": str(meta.get("date") or ""),
            "slug": meta.get("slug"),
            "tags": meta.get("tags") or [],
            "content": content,
            "hero_path": hero_path,
            "hero_media_id": hero_media_id,
        }
        saved_post, err = save_post(body)
        if err:
            return jsonify({"error": err[0], "draft": body}), err[1]
        associate(saved_post["id"], hero_media_id, content)
        return saved_post, 201

    return app


if __name__ == "__main__":
    application = create_app()
    port = int(os.environ.get("PORT", 80))
    application.run(debug=os.environ.get("FLASK_ENV") == "development", host="0.0.0.0", port=port)
