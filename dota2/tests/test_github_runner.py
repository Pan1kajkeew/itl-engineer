from __future__ import annotations

import unittest
import urllib.request
from email.message import Message

from dota2.github_runner import _GitHubRedirectHandler


class GitHubArtifactRedirectTests(unittest.TestCase):
    def setUp(self):
        self.handler = _GitHubRedirectHandler()
        self.request = urllib.request.Request(
            "https://api.github.com/repos/example/project/actions/artifacts/123/zip",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": "Bearer test-token",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ITL-Dota2-test",
            },
        )

    def test_cross_host_redirect_does_not_forward_github_credentials(self):
        redirected = self.handler.redirect_request(
            self.request,
            None,
            302,
            "Found",
            Message(),
            "https://artifact-storage.example.net/signed-download",
        )

        self.assertIsNotNone(redirected)
        header_names = {name.lower() for name in redirected.headers}
        header_names.update(name.lower() for name in redirected.unredirected_hdrs)
        self.assertNotIn("authorization", header_names)
        self.assertNotIn("x-github-api-version", header_names)
        self.assertNotIn("accept", header_names)

    def test_same_host_redirect_keeps_github_authorization(self):
        redirected = self.handler.redirect_request(
            self.request,
            None,
            302,
            "Found",
            Message(),
            "https://api.github.com/repos/example/project/next",
        )

        self.assertIsNotNone(redirected)
        headers = {name.lower(): value for name, value in redirected.headers.items()}
        self.assertEqual(headers.get("authorization"), "Bearer test-token")
        self.assertEqual(headers.get("x-github-api-version"), "2022-11-28")


if __name__ == "__main__":
    unittest.main()
