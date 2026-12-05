from app.redaction import Redactor

R = Redactor(salt="x")


def test_patterns_are_masked():
    cases = {
        "mail ayse.yilmaz@example.com ok": "ayse.yilmaz@example.com",
        "Bearer abcdefghijklmnop123456": "abcdefghijklmnop123456",
        "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl": "eyJhbGciOiJIUzI1NiJ9",
        "GET https://api.x.io/v1?api_key=SECRET123456&page=2": "SECRET123456",
        "postgres://admin:hunter2@db.internal:5432/app": "hunter2",
        "password=Gizli123! sonra": "Gizli123!",
        '{"token": "tok_live_998877"}': "tok_live_998877",
        "IBAN TR330006100519786457841326": "TR330006100519786457841326",
        "kart 4111 1111 1111 1111": "4111 1111 1111 1111",
        "TCKN 10000000146": "10000000146",
        "tel +90 532 123 45 67": "532 123 45 67",
        "tel 0532 123 45 67": "0532 123 45 67",
        "key AKIAIOSFODNN7EXAMPLE": "AKIAIOSFODNN7EXAMPLE",
        "hash 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08": "9f86d081884c7d65",
    }
    for text, secret in cases.items():
        out = R.text(text)
        assert secret not in out, (text, out)
        assert "REDACTED" in out or "***" in out


def test_ordinary_text_survives():
    for text in ["The connection timed out after 3000 ms", "Order 12345678901 not found on 2026-12-04 14:22:01",
                 "HTTP 502 from 10.0.0.5:8443", "Cannot read properties of undefined (reading 'choices') [line 42]",
                 "retry 3 of 5 failed, item 1234567890123"]:
        assert R.text(text) == text, text


def test_non_tckn_and_non_luhn_numbers_survive():
    assert R.text("id 12345678901") == "id 12345678901"          # fails the TCKN checksum
    assert R.text("ref 1234 5678 9012 3456") == "ref 1234 5678 9012 3456"  # fails Luhn


def test_structural_redaction_by_key():
    out = R.data({"user": "ali", "password": "p", "nested": {"apiKey": "k", "Authorization": "Bearer zzzzzzzzzz"},
                  "items": [{"clientSecret": "s", "note": "mail a@b.co"}], "author": "Ali", "count": 3})
    assert out["password"].startswith("[REDACTED") and out["nested"]["apiKey"].startswith("[REDACTED")
    assert out["nested"]["Authorization"].startswith("[REDACTED") and out["items"][0]["clientSecret"].startswith("[REDACTED")
    assert out["user"] == "ali" and out["author"] == "Ali" and out["count"] == 3
    assert "a@b.co" not in out["items"][0]["note"]


def test_options():
    assert Redactor(enabled=False).text("a@b.co") == "a@b.co"
    assert "10.0.0.5" not in Redactor(redact_ips=True).text("host 10.0.0.5 down")
    assert Redactor(extra_patterns=[r"SP-\d+"]).text("order SP-123456") == "order [REDACTED]"
    assert Redactor(extra_keys=["customerNo"]).data({"customerNo": "42"})["customerNo"] == "[REDACTED]"
    named = Redactor(workflow_names=True, salt="s")
    assert named.wfname("Bordro") == named.wfname("Bordro") != "Bordro" and named.wfname("Bordro").startswith("workflow-")
    assert R.person("Ada Lovelace, Alan Turing") == "A. L., A. T."
    assert R.person("mehmet.demir@example.com") == "m***@example.com"
