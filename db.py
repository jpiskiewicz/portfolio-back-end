#!/usr/bin/env python3

import os
import time
from mysql.connector import Error
from mysql.connector.pooling import MySQLConnectionPool

_pool = None

SCHEMA_MIGRATIONS = [
    (
        "001_core",
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INT(10) UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            ip INT(4) UNSIGNED NULL,
            name VARCHAR(255) NOT NULL,
            email VARCHAR(255) NOT NULL,
            message TEXT NOT NULL,
            time DATETIME
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS posts (
            id INT(10) UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            image TINYINT NOT NULL,
            title VARCHAR(255) NOT NULL,
            description VARCHAR(255) NOT NULL,
            date DATETIME NOT NULL,
            author VARCHAR(255) NOT NULL,
            content MEDIUMTEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS posttags (
            relid INT(10) UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            postid INT(10) UNSIGNED NOT NULL,
            tag VARCHAR(255) NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS tags (
            name VARCHAR(255) NOT NULL PRIMARY KEY,
            bgcolour VARCHAR(6) NOT NULL,
            colour VARCHAR(6) NOT NULL
        )
        """,
    ),
    (
        "002_slug_hero",
        "ALTER TABLE posts ADD COLUMN slug VARCHAR(255) NULL",
        "ALTER TABLE posts ADD COLUMN hero_path VARCHAR(512) NULL",
        "UPDATE posts SET slug = CAST(id AS CHAR) WHERE slug IS NULL OR slug = ''",
        "UPDATE posts SET hero_path = CONCAT('/blog/', id, '.webp') WHERE image = 1 AND (hero_path IS NULL OR hero_path = '')",
        "ALTER TABLE posts ADD UNIQUE KEY posts_slug (slug)",
    ),
    (
        "003_admin",
        """
        CREATE TABLE IF NOT EXISTS admin_users (
            id TINYINT UNSIGNED NOT NULL PRIMARY KEY,
            username VARCHAR(64) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            created_at DATETIME NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash CHAR(64) NOT NULL PRIMARY KEY,
            user_id TINYINT UNSIGNED NOT NULL,
            created_at DATETIME NOT NULL,
            expires_at DATETIME NOT NULL,
            ip VARCHAR(45) NULL,
            user_agent VARCHAR(255) NULL,
            INDEX (expires_at)
        )
        """,
    ),
    (
        "004_media",
        """
        CREATE TABLE IF NOT EXISTS media (
            id CHAR(32) NOT NULL PRIMARY KEY,
            ext VARCHAR(8) NOT NULL,
            mime VARCHAR(64) NOT NULL,
            kind ENUM('hero','body') NOT NULL DEFAULT 'body',
            post_id INT(10) UNSIGNED NULL,
            original_name VARCHAR(255) NOT NULL,
            created_at DATETIME NOT NULL
        )
        """,
    ),
    (
        "005_messages_ip",
        "ALTER TABLE messages ADD COLUMN ip_text VARCHAR(45) NULL",
        "UPDATE messages SET ip_text = INET_NTOA(ip) WHERE ip IS NOT NULL",
        "ALTER TABLE messages DROP COLUMN ip",
        "ALTER TABLE messages CHANGE ip_text ip VARCHAR(45) NULL",
    ),
]


def wait_for_db(*, retries: int = 30, delay_s: float = 2.0) -> None:
    last = None
    for _ in range(retries):
        try:
            connect().close()
            return
        except Error as e:
            last = e
            hint = ""
            if e.errno == 1045:
                hint = (
                    " — password in DB_PASS does not match this data/base volume "
                    "(MySQL only reads MYSQL_* passwords on first init). "
                    "Stop compose, delete data/base/*, start again."
                )
            print(f"database not ready ({e}){hint}; retrying in {delay_s}s", flush=True)
            time.sleep(delay_s)
    raise RuntimeError(f"database not ready after {retries} attempts") from last


def _config():
    return {
        "host": os.environ.get("DB_HOST", "database"),
        "user": os.environ.get("DB_USER", "api"),
        "password": os.environ.get("DB_PASS"),
        "database": os.environ.get("DB_NAME", "api"),
        # Private compose network; skip the server's self-signed TLS cert.
        "ssl_disabled": True,
    }


def connect():
    return __import__("mysql.connector").connector.connect(**_config())


def init_pool():
    global _pool
    cfg = _config()
    cfg["pool_name"] = "portfolio"
    cfg["pool_size"] = 5
    _pool = MySQLConnectionPool(**cfg)
    return _pool


def get_conn():
    if _pool is None:
        return connect()
    return _pool.get_connection()


def exec_query(sql, params=(), one=False, write=False):
    conn = get_conn()
    try:
        with conn.cursor(dictionary=True) as cursor:
            cursor.execute(sql, params)
            if write:
                conn.commit()
                return cursor.lastrowid
            if one:
                return cursor.fetchone()
            return cursor.fetchall()
    finally:
        conn.close()


def migrate():
    exec_query(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            name VARCHAR(64) NOT NULL PRIMARY KEY,
            applied_at DATETIME NOT NULL
        )
        """,
        write=True,
    )
    applied = {row["name"] for row in exec_query("SELECT name FROM schema_migrations")}
    for name, *statements in SCHEMA_MIGRATIONS:
        if name in applied:
            continue
        for stmt in statements:
            try:
                exec_query(stmt, write=True)
            except Error as e:
                # Additive ALTERs on already-migrated columns from older deploys.
                if e.errno in (1060, 1061, 1091):
                    continue
                raise
        exec_query(
            "INSERT INTO schema_migrations (name, applied_at) VALUES (%s, NOW())",
            (name,),
            write=True,
        )
