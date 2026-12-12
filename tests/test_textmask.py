# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""ai_runtime_rex.textmask: what a UI shows and a session file keeps has secret-looking values masked
(rex web review M2 / M-a). A guard rail, not a guarantee: each case below is one shape seen in tool output."""
import pytest

from ai_runtime_rex.textmask import MASK, mask_deep, mask_text

PEM = ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow-secret-body\nline2\n-----END RSA PRIVATE KEY-----")


@pytest.mark.parametrize("text, secret", [
    ("AI_REX_API_KEY=sk-live-123", "sk-live-123"),
    ("export GITHUB_TOKEN = ghp_abc", "ghp_abc"),
    ("+DB_PASSWORD=x1", "x1"),
    ("-SECRET: y2", "y2"),
    ("run with API_KEY=abc123 now", "abc123"),
    ('env API_KEY="two words" here', "two words"),
    ("set TOKEN='tok en' ok", "tok en"),
    ("curl -H 'Authorization: Bearer abc.def-ghi' https://x", "abc.def-ghi"),
    ("authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
    ('{"api_key": "j1", "n": 1}', "j1"),
    ("{'api_key': 'p1', 'n': 1}", "p1"),
    ('"{\\"api_key\\": \\"e1\\", \\"n\\": 1}"', "e1"),
    ("tool --api-key k1 --model m", "k1"),
    ("tool --api-key=k2", "k2"),
    ("tool --auth-token t3 x", "t3"),
    ("tool --password=p4", "p4"),
    ("<password>pw5</password>", "pw5"),
    ("<ApiKey>pw6</ApiKey>", "pw6"),
    (PEM, "MIIEow-secret-body"),
    ("key is sk-proj-ABCDEFGHIJKLMNOPQRST in text", "sk-proj-ABCDEFGHIJKLMNOPQRST"),
    ("ghp_ABCDEFGHIJKLMNOPQRSTUVWX1234", "ghp_ABCDEFGHIJKLMNOPQRSTUVWX1234"),
    ("slack xoxb-123456789012-abcdefABCDEF", "xoxb-123456789012-abcdefABCDEF"),
    ("aws AKIAABCDEFGHIJKLMNOP id", "AKIAABCDEFGHIJKLMNOP"),
    ("https://user:pw7@host/x", "pw7"),
    # recheck item 2
    ('curl -H "X-Api-Key: abc123" https://x', "abc123"),
    ("curl --header 'X-Auth-Token: tt99' x", "tt99"),
    ("curl -u alice:s3cr3t https://x", "s3cr3t"),
    ("mysql -u root -pPa55word db", "Pa55word"),
    ("PGPASSWORD=pg1 psql", "pg1"),
    ("DB_PASS=dbp1", "dbp1"),
    ("export SMTP_PASS='sp 1'", "sp 1"),
    ("github_pat_11ABCDEFG0123456789_abcdefghijklmnop", "github_pat_11ABCDEFG0123456789_abcdefghijklmnop"),
    ("stripe sk_live_ABCDEFGHIJKLMNOP1234 ok", "sk_live_ABCDEFGHIJKLMNOP1234"),
    ("AIzaSyA-1234567890abcdefghijklmnopqrstu", "AIzaSyA-1234567890abcdefghijklmnopqrstu"),
    ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U x",
     "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"),
])
def test_secret_is_masked(text, secret):
    masked = mask_text(text)
    assert secret not in masked and MASK in masked


@pytest.mark.parametrize("text", [
    "max_tokens=5", "tool --max-tokens 5", "--keyboard us", "PATH=/usr/bin", "sk-learn is a library",
    "the key point", "keep_recent: 3", "<b>bold</b>", "author: me",
    "curl -H 'Accept: application/json' x", "docker run -p 8080:80 img", "ssh -u root host", "bypass=1",
    "passport: X1", "mysql -p db",
])
def test_ordinary_text_is_kept(text):
    assert mask_text(text) == text


def test_pem_keeps_its_frame():
    masked = mask_text(PEM)
    assert masked.startswith("-----BEGIN RSA PRIVATE KEY-----") and masked.endswith("-----END RSA PRIVATE KEY-----")


def test_mask_deep_walks_dicts_lists_and_keys():
    data = {"command": "export API_KEY=abc", "headers": {"Authorization": "Bearer x"}, "n": [1, "TOKEN=t"],
            "max_tokens": 5}
    assert mask_deep(data) == {"command": "export API_KEY=***", "headers": {"Authorization": MASK},
                               "n": [1, "TOKEN=***"], "max_tokens": 5}


def test_config_keeps_its_names():
    from ai_runtime_rex.core.config import config
    assert config.is_secret_key("api_key") and config.MASK == MASK
    assert config.mask_url_credentials("https://a:b@h") == "https://***@h"
