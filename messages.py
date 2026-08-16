#!/usr/bin/env python3

from db import exec_query

TIME_FORMAT = "'%M %D %Y at %H:%i'"


def list_messages():
    return (
        exec_query(
            f"""
            SELECT
                id,
                ip,
                name,
                email,
                message,
                DATE_FORMAT(time, {TIME_FORMAT}) as time
            FROM messages
            ORDER BY messages.time DESC, messages.id DESC
            """
        )
        or []
    )
