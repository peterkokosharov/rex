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


class GitGlobalOptionTests(unittest.TestCase):
    """Review 2026-11-30 #9: git global options before the subcommand must not hide ``git push``."""

    def test_push_deny_sees_through_global_options(self):
        r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
        for cmd in ("git push", "git -C . push", "git --no-pager push origin", "git -c core.x=y push",
                    "git --git-dir=.git push", "git -C a -C b --no-pager push", "git --git-dir .git push"):
            with self.subTest(cmd=cmd):
                self.assertEqual(r.evaluate("bash", {"command": cmd}, "guard").decision, R.DENY)

    def test_other_git_commands_unaffected(self):
        r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
        self.assertNotEqual(r.evaluate("bash", {"command": "git -C . status"}, "guard").decision, R.DENY)
