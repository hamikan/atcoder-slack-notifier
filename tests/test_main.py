import json
import os
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import URLError

import pytest

import scripts.check_contests as cc
from scripts.check_contests import JST


TODAY = "2026-09-10"
YESTERDAY = "2026-09-09"


@pytest.fixture
def main_case(monkeypatch, make_contest):
    class Clock:
        current = datetime(2026, 9, 10, 10, 0, tzinfo=JST)

        @classmethod
        def now(cls, tz):
            assert tz == JST
            return cls.current

    monkeypatch.setattr(cc, "datetime", Clock)

    monkeypatch.setenv("NOTIFICATION_MODE", "test")
    monkeypatch.setenv("CHECK_NOTIFIED_TODAY", "false")
    monkeypatch.setenv("FORCE_NEXT_CONTEST", "false")
    monkeypatch.setenv("LAST_NOTIFIED_DATE", YESTERDAY)
    monkeypatch.setenv("NOTIFIED_DATE_VARIABLE", "LAST_NOTIFIED_DATE_TEST")
    monkeypatch.delenv("SLACK_SCHEDULE_CHANGE_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("FORCE_SCHEDULE_CHANGE", raising=False)
    monkeypatch.delenv("SCHEDULE_CHANGE_NOTIFIED", raising=False)
    monkeypatch.setenv(
        "SCHEDULE_CHANGE_VARIABLE",
        "SCHEDULE_CHANGE_NOTIFIED_TEST",
    )

    contest = make_contest(
        "ABC",
        datetime(2026, 9, 10, 21, 0, tzinfo=JST),
    )

    sent = []
    saved = []

    monkeypatch.setattr(cc, "get_all_contests", lambda: [contest])
    monkeypatch.setattr(cc, "send_slack_notification", sent.append)

    def record_date(value):
        saved.append(
            (os.environ["NOTIFIED_DATE_VARIABLE"], value)
        )

    monkeypatch.setattr(cc, "set_last_notified_date", record_date)

    schedule_sent = []
    schedule_saved = []

    monkeypatch.setattr(
        cc,
        "send_schedule_change_notification",
        schedule_sent.append,
    )

    def record_schedule_changes(keys):
        schedule_saved.append(
            (os.environ["SCHEDULE_CHANGE_VARIABLE"], sorted(keys))
        )

    monkeypatch.setattr(
        cc,
        "set_notified_schedule_changes",
        record_schedule_changes,
    )

    return SimpleNamespace(
        clock=Clock,
        contest=contest,
        sent=sent,
        saved=saved,
        schedule_sent=schedule_sent,
        schedule_saved=schedule_saved,
    )


@pytest.mark.parametrize(
    ("hour", "minute", "should_send"),
    [
        (8, 59, False),
        (9, 0, True),
    ],
)
def test_scheduled_time_limit(
    monkeypatch,
    main_case,
    hour,
    minute,
    should_send,
):
    monkeypatch.setenv("NOTIFICATION_MODE", "scheduled")
    main_case.clock.current = datetime(
        2026, 9, 10, hour, minute, tzinfo=JST
    )

    cc.main()

    assert main_case.sent == (
        [main_case.contest] if should_send else []
    )
    assert main_case.saved == (
        [("LAST_NOTIFIED_DATE_TEST", TODAY)] if should_send else []
    )


@pytest.mark.parametrize(
    ("mode", "check_notified_today"),
    [
        ("scheduled", "false"),
        ("manual", "false"),
        ("test", "true"),
    ],
)
def test_main_skips_when_already_notified(
    monkeypatch,
    main_case,
    mode,
    check_notified_today,
):
    monkeypatch.setenv("NOTIFICATION_MODE", mode)
    monkeypatch.setenv("CHECK_NOTIFIED_TODAY", check_notified_today)
    monkeypatch.setenv("LAST_NOTIFIED_DATE", TODAY)

    cc.main()

    assert main_case.sent == []
    assert main_case.saved == []


@pytest.mark.parametrize(
    ("mode", "check_notified_today", "variable_name", "should_save"),
    [
        ("scheduled", "false", "LAST_NOTIFIED_DATE_PROD", True),
        ("manual", "false", "LAST_NOTIFIED_DATE_PROD", True),
        ("test", "true", "LAST_NOTIFIED_DATE_TEST", True),
        ("test", "false", "LAST_NOTIFIED_DATE_TEST", False),
    ],
)
def test_main_sends_and_records_date(
    monkeypatch,
    main_case,
    mode,
    check_notified_today,
    variable_name,
    should_save,
):
    monkeypatch.setenv("NOTIFICATION_MODE", mode)
    monkeypatch.setenv("CHECK_NOTIFIED_TODAY", check_notified_today)
    monkeypatch.setenv("NOTIFIED_DATE_VARIABLE", variable_name)

    cc.main()

    assert main_case.sent == [main_case.contest]
    assert main_case.saved == (
        [(variable_name, TODAY)] if should_save else []
    )


def test_test_mode_can_send_before_9(monkeypatch, main_case):
    main_case.clock.current = datetime(
        2026, 9, 10, 7, 0, tzinfo=JST
    )

    cc.main()

    assert main_case.sent == [main_case.contest]
    assert main_case.saved == []


def test_manual_mode_can_send_before_9(monkeypatch, main_case):
    monkeypatch.setenv("NOTIFICATION_MODE", "manual")
    monkeypatch.setenv("NOTIFIED_DATE_VARIABLE", "LAST_NOTIFIED_DATE_PROD")
    main_case.clock.current = datetime(
        2026, 9, 10, 7, 0, tzinfo=JST
    )

    cc.main()

    assert main_case.sent == [main_case.contest]
    assert main_case.saved == [("LAST_NOTIFIED_DATE_PROD", TODAY)]


def test_manual_mode_ignores_force_next_contest(
    monkeypatch,
    main_case,
    make_contest,
):
    tomorrow = make_contest(
        "ARC",
        datetime(2026, 9, 11, 21, 0, tzinfo=JST),
    )

    monkeypatch.setenv("NOTIFICATION_MODE", "manual")
    monkeypatch.setenv("FORCE_NEXT_CONTEST", "true")
    monkeypatch.setattr(cc, "get_all_contests", lambda: [tomorrow])

    cc.main()

    assert main_case.sent == []
    assert main_case.saved == []


def test_force_next_contest_selects_future_contest(
    monkeypatch,
    main_case,
    make_contest,
):
    tomorrow = make_contest(
        "ARC",
        datetime(2026, 9, 11, 21, 0, tzinfo=JST),
    )

    monkeypatch.setenv("FORCE_NEXT_CONTEST", "true")
    monkeypatch.setattr(cc, "get_all_contests", lambda: [tomorrow])

    cc.main()

    assert main_case.sent == [tomorrow]
    assert main_case.saved == []


def test_main_does_not_record_when_no_contest(
    monkeypatch,
    main_case,
):
    monkeypatch.setenv("NOTIFICATION_MODE", "scheduled")
    monkeypatch.setattr(cc, "get_all_contests", lambda: [])

    cc.main()

    assert main_case.sent == []
    assert main_case.saved == []


def test_main_does_not_record_when_send_fails(
    monkeypatch,
    main_case,
):
    monkeypatch.setenv("NOTIFICATION_MODE", "scheduled")

    def fail(contest):
        raise URLError("network error")

    monkeypatch.setattr(cc, "send_slack_notification", fail)

    with pytest.raises(URLError):
        cc.main()

    assert main_case.saved == []


def test_main_skips_when_date_changes(
    monkeypatch,
    main_case,
):
    monkeypatch.setenv("NOTIFICATION_MODE", "scheduled")

    def get_contests():
        main_case.clock.current = datetime(
            2026, 9, 11, 0, 0, tzinfo=JST
        )
        return [main_case.contest]

    monkeypatch.setattr(cc, "get_all_contests", get_contests)

    cc.main()

    assert main_case.sent == []
    assert main_case.saved == []


def test_main_rejects_unknown_mode(monkeypatch, main_case):
    monkeypatch.setenv("NOTIFICATION_MODE", "unknown")

    with pytest.raises(ValueError, match="Unknown notification mode"):
        cc.main()

    assert main_case.sent == []
    assert main_case.saved == []


@pytest.mark.parametrize(
    "variable_name",
    [
        "LAST_NOTIFIED_DATE_PROD",
        "LAST_NOTIFIED_DATE_TEST",
    ],
)
def test_set_last_notified_date(
    monkeypatch,
    variable_name,
):
    monkeypatch.setenv("NOTIFIED_DATE_VARIABLE", variable_name)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/notifier")

    run = Mock()
    monkeypatch.setattr(cc.subprocess, "run", run)

    cc.set_last_notified_date(TODAY)

    run.assert_called_once_with(
        [
            "gh", "variable", "set",
            variable_name,
            "--repo", "example/notifier",
            "--body", TODAY,
        ],
        check=True,
        timeout=20,
    )


def test_test_mode_ignores_notified_date_when_check_disabled(
    monkeypatch,
    main_case,
):
    monkeypatch.setenv("LAST_NOTIFIED_DATE", TODAY)

    cc.main()

    assert main_case.sent == [main_case.contest]
    assert main_case.saved == []

# --- 日時変更のお知らせ ---
# 2026-09-10 は木曜。ABC は土曜 21:00 が普段の日時。

UNUSUAL_KEY = "abc999@2026-09-13T21:00"


@pytest.fixture
def schedule_case(monkeypatch, main_case, make_contest):
    unusual = make_contest(
        "ABC",
        datetime(2026, 9, 13, 21, 0, tzinfo=JST),
    )
    usual = make_contest(
        "ABC",
        datetime(2026, 9, 12, 21, 0, tzinfo=JST),
    )

    monkeypatch.setenv("NOTIFICATION_MODE", "scheduled")
    monkeypatch.setenv(
        "SCHEDULE_CHANGE_VARIABLE",
        "SCHEDULE_CHANGE_NOTIFIED_PROD",
    )
    monkeypatch.setenv(
        "SLACK_SCHEDULE_CHANGE_WEBHOOK_URL",
        "https://example.com/schedule-change",
    )
    monkeypatch.setattr(
        cc,
        "get_all_contests",
        lambda: [main_case.contest, unusual, usual],
    )

    main_case.unusual = unusual
    main_case.usual = usual

    return main_case


@pytest.mark.parametrize("mode", ["scheduled", "manual"])
def test_schedule_change_is_sent_and_recorded(
    monkeypatch,
    schedule_case,
    mode,
):
    monkeypatch.setenv("NOTIFICATION_MODE", mode)

    cc.main()

    assert schedule_case.sent == [schedule_case.contest]
    assert schedule_case.schedule_sent == [schedule_case.unusual]
    assert schedule_case.schedule_saved == [
        ("SCHEDULE_CHANGE_NOTIFIED_PROD", [UNUSUAL_KEY]),
    ]


def test_schedule_change_is_not_sent_twice(
    monkeypatch,
    schedule_case,
):
    monkeypatch.setenv(
        "SCHEDULE_CHANGE_NOTIFIED",
        json.dumps([UNUSUAL_KEY]),
    )

    cc.main()

    assert schedule_case.schedule_sent == []
    assert schedule_case.schedule_saved == []


def test_schedule_change_is_sent_again_when_time_changes(
    monkeypatch,
    schedule_case,
):
    monkeypatch.setenv(
        "SCHEDULE_CHANGE_NOTIFIED",
        json.dumps(["abc999@2026-09-13T20:00"]),
    )

    cc.main()

    assert schedule_case.schedule_sent == [schedule_case.unusual]
    assert schedule_case.schedule_saved == [
        ("SCHEDULE_CHANGE_NOTIFIED_PROD", [UNUSUAL_KEY]),
    ]


def test_schedule_change_record_drops_finished_contests(
    monkeypatch,
    schedule_case,
):
    monkeypatch.setenv(
        "SCHEDULE_CHANGE_NOTIFIED",
        json.dumps(["abc111@2026-09-01T21:00", UNUSUAL_KEY]),
    )

    cc.main()

    assert schedule_case.schedule_sent == []
    assert schedule_case.schedule_saved == [
        ("SCHEDULE_CHANGE_NOTIFIED_PROD", [UNUSUAL_KEY]),
    ]


def test_schedule_change_runs_even_when_today_is_already_notified(
    monkeypatch,
    schedule_case,
):
    monkeypatch.setenv("LAST_NOTIFIED_DATE", TODAY)

    cc.main()

    assert schedule_case.sent == []
    assert schedule_case.schedule_sent == [schedule_case.unusual]


def test_schedule_change_is_skipped_before_9(
    monkeypatch,
    schedule_case,
):
    schedule_case.clock.current = datetime(
        2026, 9, 10, 8, 59, tzinfo=JST
    )

    cc.main()

    assert schedule_case.schedule_sent == []
    assert schedule_case.schedule_saved == []


def test_schedule_change_is_skipped_without_webhook(
    monkeypatch,
    schedule_case,
):
    monkeypatch.delenv("SLACK_SCHEDULE_CHANGE_WEBHOOK_URL")

    cc.main()

    assert schedule_case.sent == [schedule_case.contest]
    assert schedule_case.schedule_sent == []
    assert schedule_case.schedule_saved == []


def test_schedule_change_is_not_recorded_when_send_fails(
    monkeypatch,
    schedule_case,
):
    def fail(contest):
        raise URLError("network error")

    monkeypatch.setattr(cc, "send_schedule_change_notification", fail)

    with pytest.raises(URLError):
        cc.main()

    assert schedule_case.schedule_saved == []


@pytest.mark.parametrize(
    ("check_notified_today", "should_save"),
    [
        ("false", False),
        ("true", True),
    ],
)
def test_test_mode_schedule_change_record(
    monkeypatch,
    schedule_case,
    check_notified_today,
    should_save,
):
    monkeypatch.setenv("NOTIFICATION_MODE", "test")
    monkeypatch.setenv("CHECK_NOTIFIED_TODAY", check_notified_today)
    monkeypatch.setenv(
        "SCHEDULE_CHANGE_VARIABLE",
        "SCHEDULE_CHANGE_NOTIFIED_TEST",
    )

    cc.main()

    assert schedule_case.schedule_sent == [schedule_case.unusual]
    assert schedule_case.schedule_saved == (
        [("SCHEDULE_CHANGE_NOTIFIED_TEST", [UNUSUAL_KEY])]
        if should_save
        else []
    )


def test_test_mode_can_force_schedule_change(
    monkeypatch,
    schedule_case,
):
    monkeypatch.setenv("NOTIFICATION_MODE", "test")
    monkeypatch.setenv("CHECK_NOTIFIED_TODAY", "true")
    monkeypatch.setenv("FORCE_SCHEDULE_CHANGE", "true")
    monkeypatch.setattr(
        cc,
        "get_all_contests",
        lambda: [schedule_case.usual],
    )

    cc.main()

    assert schedule_case.schedule_sent == [schedule_case.usual]
    assert schedule_case.schedule_saved == []


def test_manual_mode_ignores_force_schedule_change(
    monkeypatch,
    schedule_case,
):
    monkeypatch.setenv("NOTIFICATION_MODE", "manual")
    monkeypatch.setenv("FORCE_SCHEDULE_CHANGE", "true")
    monkeypatch.setattr(
        cc,
        "get_all_contests",
        lambda: [schedule_case.usual],
    )

    cc.main()

    assert schedule_case.schedule_sent == []
    assert schedule_case.schedule_saved == []
