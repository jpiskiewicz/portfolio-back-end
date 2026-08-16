from messages import list_messages


def test_list_messages_orders_newest_first(monkeypatch):
    seen = {}

    def fake_exec(sql, params=(), one=False, write=False):
        seen["sql"] = sql
        return [
            {
                "id": 2,
                "ip": "1.2.3.4",
                "name": "Ada",
                "email": "ada@example.com",
                "message": "hello",
                "time": "August 16th 2026 at 14:00",
            }
        ]

    monkeypatch.setattr("messages.exec_query", fake_exec)
    rows = list_messages()
    assert rows[0]["name"] == "Ada"
    assert "ORDER BY messages.time DESC" in seen["sql"]
