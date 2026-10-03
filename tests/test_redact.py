import json
from friction_miner.redact import redact, redact_text


def test_redacts_all_report_values_and_keys_without_mutation():
    raw = {"syntheticuser@example.com": [r"C:\Users\syntheticuser\work", "/home/syntheticuser/project", "syntheticuser", "https://example.com/a?token=abc", "api_key=secret123", "Bearer abcdef1234", "sk-proj-" + "x" * 24]}
    output = redact(raw, ("syntheticuser",))
    encoded = json.dumps(output)
    for sensitive in ("syntheticuser", "secret123", "abcdef1234", "token=abc", "sk-proj-"):
        assert sensitive not in encoded
    assert "syntheticuser@example.com" in raw


def test_preserves_evidence_ids_and_plain_text():
    text = "ep-0123456789abcdef No, fix the test. https://example.com/docs"
    assert redact_text(text) == text


def test_encoded_homes_and_private_keys():
    value = "C--Users-syntheticuser-OneDrive Bearer abc.def.ghi -----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"
    result = redact_text(value, ("syntheticuser",))
    assert "syntheticuser" not in result and "abc" not in result


def test_exported_usernames_and_url_credentials():
    result = redact({"path": "/home/syntheticuser/work", "text": "syntheticuser logged in; username=otherperson https://person:secret@example.com/private"})
    encoded = json.dumps(result)
    for secret in ("syntheticuser", "otherperson", "person:secret"):
        assert secret not in encoded
