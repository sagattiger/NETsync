"""NETsync update check: reading GitHub's compare of the running commit with main."""


from netsync.api import updates


def gh(sha, msg, date="2026-12-11T10:00:00Z"):
    return {"sha": sha * 40, "commit": {"message": msg, "committer": {"date": date}}}


def test_summarize_lists_new_commits_newest_first():
    data = {"status": "ahead", "ahead_by": 2, "commits": [gh("a", "Older change\n\nbody"), gh("b", "Newer change")]}
    r = updates.summarize(data, "1234567")
    assert r["available"] and r["behind"] == 2 and not r["diverged"]
    assert [c["message"] for c in r["commits"]] == ["Newer change", "Older change"]
    assert r["latest"] == "bbbbbbb"


def test_summarize_up_to_date():
    r = updates.summarize({"status": "identical", "ahead_by": 0, "commits": []}, "1234567")
    assert r == {"available": False, "behind": 0, "commits": [], "latest": "1234567", "diverged": False}


async def test_check_caches_and_reports_errors(monkeypatch):
    calls = []

    async def boom(commit):
        calls.append(commit)
        raise updates.httpx.ConnectError("no route")

    monkeypatch.setattr(updates, "fetch", boom)
    monkeypatch.setattr(updates, "_cache", None)
    r = await updates.check()
    assert r["available"] is None and r["error"].startswith("Couldn't reach GitHub")
    await updates.check()  # cached: GitHub is not asked again
    assert len(calls) == 1
    await updates.check(refresh=True)
    assert len(calls) == 2
