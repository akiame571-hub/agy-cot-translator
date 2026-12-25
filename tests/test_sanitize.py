import pytest

from cot_translator.sanitize import SanitizationAudit, privacy_reasons, sanitize


@pytest.mark.parametrize(
    "text,reason",
    [
        ("sk-" + "a" * 25, "api_key"),
        ("AIza" + "a" * 35, "api_key"),
        ("ghp_" + "z" * 30, "api_key"),
        ("gho_" + "z" * 30, "api_key"),
        *[("xox" + kind + "-1234567890-extra", "api_key") for kind in "baprs"],
        ("AKIA" + "V" * 16, "api_key"),
        ("eyJaaaaabbbb.ccccc.ddddd", "jwt"),
        ("Authorization: Bearer " + "x" * 20, "bearer"),
        ("-----BEGIN RSA PRIVATE KEY-----", "private_key"),
        ("-----BEGIN PRIVATE KEY-----", "private_key"),
        ("password = anything", "password"),
        ('"password": "fixture"', "password"),
        ("secret.key", "sensitive_file"),
        ("lead.key", "sensitive_file"),
        ("current-mcp-url.txt", "sensitive_file"),
        ("name+test@example.org", "email"),
        ("name%40example.org", "email"),
        ("+1 (415) 555-0100", "phone"),
        ("+86 138 1234 5678", "phone"),
        ("13812345678", "phone"),
        ("192.168.1.4", "ipv4"),
        ("8.8.8.8", "ipv4"),
        ("10.0.0.1", "ipv4"),
        (r"C:\Users\fixture\app", "username_path"),
        ("C:/Users/fixture/test", "username_path"),
        (r"C:\\Users\\fixture\\app", "username_path"),
    ],
)
def test_drop_sensitive_sentence(text, reason):
    assert reason in privacy_reasons(text)
    assert sanitize("Read this " + text + " carefully.") is None


@pytest.mark.parametrize(
    "text",
    [
        "This token is a placeholder for a credential.",
        "A task-specific solver can reuse its token buffer.",
        "Keep a password secret and rotate the key regularly.",
        "The password manager should display a key icon.",
        "Use 127.0.0.1 or localhost, and bind 0.0.0.0 in the test.",
        "The server is at http://localhost:3333 and runs v1.5.28.",
        "The timeout increased on 2026-12-25.",
    ],
)
def test_technical_words_and_loopback_survive(text):
    assert sanitize(text) == text


def test_audit_rechecks_nested_export_fields_and_counts_multiple_reasons():
    audit = SanitizationAudit()
    assert not audit.accept("name@example.org in secret.key")
    assert audit.accept("This is a clean sentence.")
    report = audit.verify({"train_domain": [{"src": "Check [T0]."}]})
    assert report["dropped"] == 1
    assert report["dropped_by_reason"] == {"email": 1, "sensitive_file": 1}
    assert report["surviving_emails"] == report["surviving_secret_patterns"] == 0
    assert report["surviving_raw_usernames"] == 0
    with pytest.raises(ValueError, match="privacy audit failed") as caught:
        audit.verify({"dev_eval": [{"extra": [{"id": "something@example.org"}]}]})
    assert "something@example.org" not in str(caught.value)
