# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Opus review 2026-11-30 #1: webfetch deny must see the host urlsplit connects to."""

from __future__ import annotations

import unittest

from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.rules import PermissionRules, _host

CFG = {"allow": ["webfetch(https://*)", "webfetch(http://*)"], "deny": ["webfetch(domain:evil.com)"]}


class WebfetchHostTests(unittest.TestCase):
    def test_host_matches_urlsplit(self):
        self.assertEqual(_host("http://a@b@evil.com/"), "evil.com")
        self.assertEqual(_host("http://user:pw@Evil.COM:8080/x"), "evil.com")
        self.assertEqual(_host("http://evil.com./"), "evil.com")
        self.assertEqual(_host("http://[::1]:80/"), "::1")
        self.assertEqual(_host("not a url"), "")

    def test_deny_not_bypassed(self):
        r = PermissionRules(CFG, "/ws", persist=False)
        for url in ("http://a@b@evil.com/", "http://evil.com./", "https://u:p@evil.com/x",
                    "https://EVIL.com.:443/", "https://x.evil.com./"):
            with self.subTest(url=url):
                self.assertEqual(r.evaluate("webfetch", {"url": url}, "guard").decision, R.DENY)

    def test_other_hosts_still_allowed(self):
        r = PermissionRules(CFG, "/ws", persist=False)
        self.assertEqual(r.evaluate("webfetch", {"url": "https://good.org/"}, "guard").decision, R.ALLOW)


if __name__ == "__main__":
    unittest.main()
