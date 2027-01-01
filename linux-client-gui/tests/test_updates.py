from __future__ import annotations

import io
import json
import urllib.error

from main import GithubUpdateCheckThread, UPDATE_REPOSITORIES


class FakeResponse(io.BytesIO):
    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def run_update_check(monkeypatch, responses: list[object]) -> tuple[list[dict[str, str]], list[str]]:
    requested_urls: list[str] = []

    def fake_urlopen(request, timeout: float):
        assert timeout == 8.0
        requested_urls.append(request.full_url)
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr("main.urllib.request.urlopen", fake_urlopen)
    thread = GithubUpdateCheckThread()
    received: list[dict[str, str]] = []
    thread.completed.connect(received.append)
    thread.run()
    assert received
    return received[0], requested_urls


def test_update_check_queries_upstream_and_gui_fork(monkeypatch) -> None:
    release = {
        "tag_name": "v1.2.3",
        "html_url": "https://github.com/example/project/releases/tag/v1.2.3",
        "published_at": "2026-12-30T12:00:00Z",
    }
    results, urls = run_update_check(
        monkeypatch,
        [FakeResponse(json.dumps(release).encode()), FakeResponse(json.dumps(release).encode())],
    )

    assert urls == [
        f"https://api.github.com/repos/{owner}/{repository}/releases/latest"
        for _, owner, repository in UPDATE_REPOSITORIES
    ]
    assert [item["tag"] for item in results] == ["v1.2.3", "v1.2.3"]
    assert all(item["url"] == release["html_url"] for item in results)


def test_update_check_reports_missing_release_and_http_failure(monkeypatch) -> None:
    missing = urllib.error.HTTPError("https://api.github.com", 404, "Not Found", {}, None)
    unavailable = urllib.error.HTTPError("https://api.github.com", 503, "Unavailable", {}, None)

    results, _ = run_update_check(monkeypatch, [missing, unavailable])

    assert results[0]["error_kind"] == "not_found"
    assert results[1]["error_kind"] == "http"
    assert results[1]["error_code"] == "503"


def test_update_check_reports_incomplete_metadata(monkeypatch) -> None:
    results, _ = run_update_check(
        monkeypatch,
        [FakeResponse(b'{"tag_name":"v1"}'), FakeResponse(b"[]")],
    )

    assert "incomplete" in results[0]["error"]
    assert "invalid release response" in results[1]["error"]
