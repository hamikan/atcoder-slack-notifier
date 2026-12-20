import json
from datetime import datetime
from unittest.mock import Mock

import pytest

import scripts.check_contests as cc
from scripts.check_contests import (
    JST,
    Contest,
    get_notified_schedule_changes,
    get_schedule_change_contests,
    get_schedule_change_key,
    get_usual_schedule,
    is_unusual_schedule,
    send_schedule_change_notification,
    set_notified_schedule_changes,
)


# 2026-09-10 は木曜
NOW = datetime(2026, 9, 10, 10, 0, tzinfo=JST)


@pytest.mark.parametrize(
    ("contest_type", "start", "expected"),
    [
        ("ABC", datetime(2026, 9, 12, 21, 0, tzinfo=JST), False),
        ("ABC", datetime(2026, 9, 13, 21, 0, tzinfo=JST), True),
        ("ABC", datetime(2026, 9, 12, 20, 0, tzinfo=JST), True),
        ("ARC", datetime(2026, 9, 13, 21, 0, tzinfo=JST), False),
        ("ARC--", datetime(2026, 9, 12, 21, 0, tzinfo=JST), True),
    ],
)
def test_is_unusual_schedule(contest_type, start, expected):
    assert is_unusual_schedule(contest_type, start) is expected


@pytest.mark.parametrize(
    ("contest_type", "expected"),
    [
        ("ABC", "土曜 21:00"),
        ("ARC", "日曜 21:00"),
        ("ARC--", "日曜 21:00"),
    ],
)
def test_get_usual_schedule(contest_type, expected):
    assert get_usual_schedule(contest_type) == expected


@pytest.mark.parametrize(
    ("start", "selected"),
    [
        # 当日は通常の告知に注意書きが入るので対象外
        (datetime(2026, 9, 10, 21, 30, tzinfo=JST), False),
        (datetime(2026, 9, 11, 21, 0, tzinfo=JST), True),
        (datetime(2026, 9, 17, 21, 0, tzinfo=JST), True),
        (datetime(2026, 9, 18, 21, 0, tzinfo=JST), False),
    ],
)
def test_schedule_change_window(make_contest, start, selected):
    contest = make_contest("ABC", start)

    assert get_schedule_change_contests([contest], NOW, False) == (
        [contest] if selected else []
    )


def test_usual_schedule_is_not_selected(make_contest):
    contest = make_contest(
        "ABC",
        datetime(2026, 9, 12, 21, 0, tzinfo=JST),
    )

    assert get_schedule_change_contests([contest], NOW, False) == []


def test_schedule_change_contests_are_sorted(make_contest):
    later = make_contest(
        "ARC",
        datetime(2026, 9, 15, 21, 0, tzinfo=JST),
    )
    arc = make_contest(
        "ARC",
        datetime(2026, 9, 11, 21, 0, tzinfo=JST),
    )
    abc = make_contest(
        "ABC",
        datetime(2026, 9, 11, 21, 0, tzinfo=JST),
    )

    assert get_schedule_change_contests([later, arc, abc], NOW, False) == [
        abc,
        arc,
        later,
    ]


def test_force_schedule_change_selects_next_contest(make_contest):
    usual = make_contest(
        "ABC",
        datetime(2026, 9, 12, 21, 0, tzinfo=JST),
    )
    far = make_contest(
        "ABC",
        datetime(2026, 9, 30, 13, 0, tzinfo=JST),
    )

    assert get_schedule_change_contests([far, usual], NOW, True) == [usual]


def test_force_schedule_change_without_future_contest():
    assert get_schedule_change_contests([], NOW, True) == []


@pytest.mark.parametrize(
    "url",
    [
        "https://atcoder.jp/contests/abc440",
        "https://atcoder.jp/contests/ABC440/",
    ],
)
def test_get_schedule_change_key(url):
    contest = Contest(
        contest_type="ABC",
        name="AtCoder Beginner Contest 440",
        start=datetime(2026, 9, 13, 21, 0, tzinfo=JST),
        end=datetime(2026, 9, 13, 22, 40, tzinfo=JST),
        url=url,
    )

    assert get_schedule_change_key(contest) == "abc440@2026-09-13T21:00"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, set()),
        ("", set()),
        ('["abc440@2026-09-13T21:00"]', {"abc440@2026-09-13T21:00"}),
        ('["abc440@2026-09-13T21:00", 1]', {"abc440@2026-09-13T21:00"}),
        ("not json", set()),
        ('{"abc440": 1}', set()),
    ],
)
def test_get_notified_schedule_changes(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("SCHEDULE_CHANGE_NOTIFIED", raising=False)
    else:
        monkeypatch.setenv("SCHEDULE_CHANGE_NOTIFIED", value)

    assert get_notified_schedule_changes() == expected


def test_set_notified_schedule_changes(monkeypatch):
    monkeypatch.setenv(
        "SCHEDULE_CHANGE_VARIABLE",
        "SCHEDULE_CHANGE_NOTIFIED_PROD",
    )
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/notifier")

    run = Mock()
    monkeypatch.setattr(cc.subprocess, "run", run)

    set_notified_schedule_changes(
        {"arc230@2026-09-20T13:00", "abc440@2026-09-13T21:00"}
    )

    run.assert_called_once_with(
        [
            "gh", "variable", "set",
            "SCHEDULE_CHANGE_NOTIFIED_PROD",
            "--repo", "example/notifier",
            "--body", json.dumps(
                ["abc440@2026-09-13T21:00", "arc230@2026-09-20T13:00"]
            ),
        ],
        check=True,
        timeout=20,
    )


def test_send_schedule_change_notification(
    monkeypatch,
    fake_response,
):
    contest = Contest(
        contest_type="ABC",
        name="AtCoder Beginner Contest 440",
        start=datetime(2026, 9, 13, 21, 0, tzinfo=JST),
        end=datetime(2026, 9, 13, 22, 40, tzinfo=JST),
        url="https://atcoder.jp/contests/abc440",
    )

    monkeypatch.setenv(
        "SLACK_SCHEDULE_CHANGE_WEBHOOK_URL",
        "https://example.com/schedule-change",
    )
    monkeypatch.setenv("SLACK_CHANNEL_ID", "C123456789")

    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        return fake_response(b'{"ok":true}')

    monkeypatch.setattr(cc, "urlopen", fake_urlopen)

    send_schedule_change_notification(contest)

    request = captured["request"]
    payload = json.loads(request.data.decode())

    assert request.full_url == "https://example.com/schedule-change"
    assert request.get_method() == "POST"

    assert payload == {
        "channel_id": "C123456789",
        "contest_type": "ABC",
        "contest_id": "ABC440",
        "contest_name": "AtCoder Beginner Contest 440",
        "contest_date": "9月13日（日）",
        "start_time": "21:00",
        "end_time": "22:40",
        "duration": "100分",
        "usual_schedule": "土曜 21:00",
        "contest_url": "https://atcoder.jp/contests/abc440",
    }
