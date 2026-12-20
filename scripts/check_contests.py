import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime, time
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from icalendar import Calendar


JST = ZoneInfo("Asia/Tokyo")

CALENDARS = {
    "ABC": "c_4307021e14d8a33ec83629bc51d69131c06318bb4d5fdc96083ed1681f0a0ed6@group.calendar.google.com",
    "ARC": "c_94bb06fbb40066133ef99d54648bf23b2811077cf541a4dc2d2eb1b8252e66fa@group.calendar.google.com",
}

NORMAL_WEEKDAYS = {
    "ABC": 5,
    "ARC": 6,
    "ARC--": 6,
}

NOTIFY_CONTEST_TYPES = {
    "ABC",
    "ARC",
    "ARC--",
}

RATED_RANGES = {
    "ABC": "0 〜 1999",
    "ARC": "1200 〜 2799",
    "ARC--": "800 〜 2399",
}

WEEKDAYS = "月火水木金土日"

# 開催日の何日前から「日時変更のお知らせ」を送るか
SCHEDULE_CHANGE_NOTICE_DAYS = 7


@dataclass(frozen=True)
class Contest:
    contest_type: str
    name: str
    start: datetime
    end: datetime
    url: str


def get_contest_type(calendar_type: str, name: str) -> str:
    if calendar_type != "ARC":
        return calendar_type

    if "Regular Contest++" in name:
        return "ARC++"

    if "Regular Contest--" in name:
        return "ARC--"

    return "ARC"


def get_ics_url(calendar_id: str) -> str:
    return (
        "https://calendar.google.com/calendar/ical/"
        f"{quote(calendar_id, safe='')}/public/basic.ics"
    )


def get_contests(calendar_type: str, calendar_id: str) -> list[Contest]:
    with urlopen(get_ics_url(calendar_id), timeout=20) as response:
        calendar = Calendar.from_ical(response.read())

    contests = []

    for event in calendar.walk("VEVENT"):
        status = str(event.get("STATUS", ""))

        if status != "CONFIRMED":
            continue

        if event.get("DTSTART") is None or event.get("DTEND") is None:
            continue

        start = event.decoded("DTSTART")
        end = event.decoded("DTEND")

        if not isinstance(start, datetime) or not isinstance(end, datetime):
            continue

        start = start.astimezone(JST)
        end = end.astimezone(JST)

        if end <= start:
            continue

        url = str(event.get("DESCRIPTION", "")).strip()

        if not url.startswith("https://atcoder.jp/contests/"):
            continue

        name = str(event.get("SUMMARY", ""))
        contest_type = get_contest_type(calendar_type, name)

        if contest_type not in NOTIFY_CONTEST_TYPES:
            continue

        contests.append(
            Contest(
                contest_type=contest_type,
                name=name,
                start=start,
                end=end,
                url=url,
            )
        )

    return contests


def get_all_contests() -> list[Contest]:
    contests = []

    for calendar_type, calendar_id in CALENDARS.items():
        contests.extend(get_contests(calendar_type, calendar_id))

    return contests


def get_next_contest(
    contests: list[Contest],
    now: datetime,
    force_next_contest: bool,
) -> Contest | None:
    if force_next_contest:
        candidates = [
            contest
            for contest in contests
            if now < contest.start
        ]
    else:
        candidates = [
            contest
            for contest in contests
            if contest.start.date() == now.date()
            and now < contest.start
        ]

    if not candidates:
        return None

    return min(
        candidates,
        key=lambda contest: (
            contest.start,
            contest.contest_type != "ABC",
        ),
    )


def get_contest_number(contest_url: str) -> str:
    contest_id = contest_url.rstrip("/").split("/")[-1].upper()

    if contest_id.startswith("ABC"):
        return contest_id.removeprefix("ABC")

    if contest_id.startswith("ARC"):
        return contest_id.removeprefix("ARC")

    return contest_id


def get_scores(contest_url: str) -> list[int] | None:
    request = Request(
        f"{contest_url}?lang=ja",
        headers={"User-Agent": "atcoder-slack-notifier"},
    )

    try:
        with urlopen(request, timeout=20) as response:
            soup = BeautifulSoup(response.read(), "html.parser")
    except (URLError, TimeoutError) as error:
        print(f"Failed to get scores: {error}")
        return None

    heading = soup.find("h3", string="配点")
    if heading is None:
        return None

    table = heading.find_next("table")
    if table is None:
        return None

    scores = []

    for row in table.select("tbody tr"):
        cells = row.find_all("td")

        if len(cells) != 2:
            continue

        score = cells[1].get_text(strip=True)

        if not score.isdigit():
            return None

        scores.append(int(score))

    return scores or None


def is_unusual_schedule(contest_type: str, start: datetime) -> bool:
    is_normal_weekday = start.weekday() == NORMAL_WEEKDAYS[contest_type]
    is_normal_time = start.hour == 21 and start.minute == 0

    return not (is_normal_weekday and is_normal_time)


def get_schedule_notice(contest_type: str, start: datetime) -> str:
    if not is_unusual_schedule(contest_type, start):
        return ""

    return "普段と開催日時が異なるので気をつけてください。"


def get_usual_schedule(contest_type: str) -> str:
    weekday = WEEKDAYS[NORMAL_WEEKDAYS[contest_type]]
    return f"{weekday}曜 21:00"


def get_schedule_change_contests(
    contests: list[Contest],
    now: datetime,
    force_schedule_change: bool,
) -> list[Contest]:
    if force_schedule_change:
        contest = get_next_contest(contests, now, True)
        return [] if contest is None else [contest]

    candidates = [
        contest
        for contest in contests
        if 1 <= (contest.start.date() - now.date()).days
        <= SCHEDULE_CHANGE_NOTICE_DAYS
        and is_unusual_schedule(contest.contest_type, contest.start)
    ]

    return sorted(
        candidates,
        key=lambda contest: (
            contest.start,
            contest.contest_type != "ABC",
        ),
    )


def get_schedule_change_key(contest: Contest) -> str:
    # 開始日時を含めるので、日時がもう一度変わったら別のお知らせとして扱う
    contest_id = contest.url.rstrip("/").split("/")[-1].lower()
    return f"{contest_id}@{contest.start.strftime('%Y-%m-%dT%H:%M')}"


def get_notified_schedule_changes() -> set[str]:
    value = os.environ.get("SCHEDULE_CHANGE_NOTIFIED", "").strip()

    if not value:
        return set()

    try:
        keys = json.loads(value)
    except json.JSONDecodeError:
        print("SCHEDULE_CHANGE_NOTIFIED is not valid JSON. Treat as empty.")
        return set()

    if not isinstance(keys, list):
        print("SCHEDULE_CHANGE_NOTIFIED is not a list. Treat as empty.")
        return set()

    return {key for key in keys if isinstance(key, str)}


def format_scores(scores: list[int] | None) -> str:
    if scores is None:
        return "未公開"

    return " - ".join(map(str, scores))


def format_date(dt: datetime) -> str:
    weekday = WEEKDAYS[dt.weekday()]
    return f"{dt.month}月{dt.day}日（{weekday}）"


def send_slack_notification(contest: Contest) -> None:
    webhook_url = os.environ["SLACK_WORKFLOW_WEBHOOK_URL"]

    contest_number = get_contest_number(contest.url)
    duration = int((contest.end - contest.start).total_seconds() // 60)
    scores = get_scores(contest.url)

    payload = {
        "channel_id": os.environ["SLACK_CHANNEL_ID"],
        "contest_type": contest.contest_type,
        "contest_id": f"{contest.contest_type}{contest_number}",
        "contest_name": contest.name,
        "contest_date": format_date(contest.start),
        "start_time": contest.start.strftime("%H:%M"),
        "end_time": contest.end.strftime("%H:%M"),
        "duration": f"{duration}分",
        "rated_range": RATED_RANGES[contest.contest_type],
        "contest_url": contest.url,
        "scores": format_scores(scores),
        "time_notice": get_schedule_notice(contest.contest_type, contest.start),
    }

    post_to_slack(webhook_url, payload)


def send_schedule_change_notification(contest: Contest) -> None:
    webhook_url = os.environ["SLACK_SCHEDULE_CHANGE_WEBHOOK_URL"]

    contest_number = get_contest_number(contest.url)
    duration = int((contest.end - contest.start).total_seconds() // 60)

    payload = {
        "channel_id": os.environ["SLACK_CHANNEL_ID"],
        "contest_type": contest.contest_type,
        "contest_id": f"{contest.contest_type}{contest_number}",
        "contest_name": contest.name,
        "contest_date": format_date(contest.start),
        "start_time": contest.start.strftime("%H:%M"),
        "end_time": contest.end.strftime("%H:%M"),
        "duration": f"{duration}分",
        "usual_schedule": get_usual_schedule(contest.contest_type),
        "contest_url": contest.url,
    }

    post_to_slack(webhook_url, payload)


def post_to_slack(webhook_url: str, payload: dict[str, str]) -> None:
    request = Request(
        webhook_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urlopen(request, timeout=20) as response:
        print(response.read().decode())


def set_repository_variable(name: str, value: str) -> None:
    subprocess.run(
        [
            "gh", "variable", "set",
            name,
            "--repo", os.environ["GITHUB_REPOSITORY"],
            "--body", value,
        ],
        check=True,
        timeout=20,
    )


def set_last_notified_date(value: str) -> None:
    set_repository_variable(os.environ["NOTIFIED_DATE_VARIABLE"], value)


def set_notified_schedule_changes(keys: set[str]) -> None:
    set_repository_variable(
        os.environ["SCHEDULE_CHANGE_VARIABLE"],
        json.dumps(sorted(keys)),
    )


def notify_today_contest(
    contests: list[Contest],
    mode: str,
    today: str,
    check_notified_today: bool,
) -> None:
    if check_notified_today:
        if os.environ["LAST_NOTIFIED_DATE"] == today:
            print("Already notified today. Skip notification.")
            return

    now = datetime.now(JST)

    if check_notified_today and now.date().isoformat() != today:
        print("JST date changed. Skip notification.")
        return

    force_next_contest = (
        mode == "test"
        and os.environ.get("FORCE_NEXT_CONTEST") == "true"
    )

    contest = get_next_contest(
        contests,
        now,
        force_next_contest,
    )

    if contest is None:
        print("No contest to notify.")
        return

    print(
        f"Notify: "
        f"{contest.contest_type} "
        f"{contest.name}"
    )

    send_slack_notification(contest)

    if check_notified_today:
        set_last_notified_date(today)
        print(f"Recorded notification date: {today}")


def notify_schedule_changes(contests: list[Contest], mode: str) -> None:
    if not os.environ.get("SLACK_SCHEDULE_CHANGE_WEBHOOK_URL"):
        print(
            "SLACK_SCHEDULE_CHANGE_WEBHOOK_URL is not set. "
            "Skip schedule change notification."
        )
        return

    now = datetime.now(JST)

    force_schedule_change = (
        mode == "test"
        and os.environ.get("FORCE_SCHEDULE_CHANGE") == "true"
    )

    # 本番は常に、テストは CHECK_NOTIFIED_TODAY のときだけ送信済みの記録を使う
    # （強制送信のときは記録を読み書きしない）
    use_record = not force_schedule_change and (
        mode in {"scheduled", "manual"}
        or os.environ.get("CHECK_NOTIFIED_TODAY", "false").lower() == "true"
    )

    targets = get_schedule_change_contests(
        contests,
        now,
        force_schedule_change,
    )
    notified = get_notified_schedule_changes() if use_record else set()

    # お知らせの期間を過ぎたコンテストの記録は消す
    record = notified & {get_schedule_change_key(contest) for contest in targets}
    saved = False

    for contest in targets:
        key = get_schedule_change_key(contest)

        if key in record:
            print(f"Schedule change already notified: {key}")
            continue

        print(
            f"Notify schedule change: "
            f"{contest.contest_type} "
            f"{contest.name}"
        )

        send_schedule_change_notification(contest)
        record.add(key)

        if use_record:
            set_notified_schedule_changes(record)
            saved = True

    if use_record and not saved and record != notified:
        set_notified_schedule_changes(record)


def main() -> None:
    mode = os.environ["NOTIFICATION_MODE"]

    # scheduled: 定期実行で本番に送る
    # manual: 手動実行で本番に送る（09:00 前でも送るが、重複防止は有効）
    # test: 手動実行でテストチャンネルに送る
    if mode not in {"scheduled", "manual", "test"}:
        raise ValueError(f"Unknown notification mode: {mode}")

    now = datetime.now(JST)
    today = now.date().isoformat()

    check_notified_today = (
        mode in {"scheduled", "manual"}
        or os.environ.get("CHECK_NOTIFIED_TODAY", "false").lower() == "true"
    )

    if mode == "scheduled":
        if now.time() < time(9, 0):
            print("Before 09:00 JST. Skip notification.")
            return

    contests = get_all_contests()

    notify_today_contest(contests, mode, today, check_notified_today)
    notify_schedule_changes(contests, mode)


if __name__ == "__main__":
    main()