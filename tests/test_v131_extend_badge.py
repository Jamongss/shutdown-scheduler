"""v1.3.1 xfail 2건 수정 검증 — 상한 근처 연장 무시, 배지 대비 보정 원본 3경로.

연장 테스트는 ss.datetime 을 고정 시각으로 바꿔 남은 초를 소수점까지 정확히 맞춘다.
"""

from datetime import datetime, timedelta
from typing import Any, Optional
from unittest import mock

import pytest

from test_monitor_off import appdata, ss  # noqa: F401  (appdata 는 autouse 픽스처)
from test_monitor_schedule import _Timer, _sched_app
from test_themes import _contrast
from cfg import theme
from cfg.config import ACTION_SHUTDOWN

_MAX = ss.MAX_SCHEDULE_SECONDS
_NOW = datetime(2026, 12, 5, 9, 0, 0)

# v1.3.1 에 PALETTE_OVERRIDES 에 더한 원본 3경로 (보정 끔 시 돌아갈 값)
_NEW_RESTORE_PATHS = [
    ("rose", "shutdown", "#eb6f92"),
    ("gruv", "restart", "#fe8019"),
    ("light", "shutdown", "#cf222e"),
]


class _FrozenDatetime(datetime):
    """now() 가 항상 _NOW 를 돌려주는 datetime."""

    @classmethod
    def now(cls, tz: Optional[Any] = None) -> "_FrozenDatetime":  # type: ignore[override]
        return cls(_NOW.year, _NOW.month, _NOW.day, _NOW.hour, _NOW.minute, _NOW.second)


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    """ss 모듈의 datetime.now() 를 _NOW 로 고정한다."""
    monkeypatch.setattr(ss, "datetime", _FrozenDatetime)


def _solo_app(monkeypatch: pytest.MonkeyPatch, remaining: float) -> Any:
    """단독 모니터 예약만 있고 남은 초가 remaining 인 앱을 만든다."""
    app = _sched_app(monkeypatch)
    app.schedule_monitor_only(900)
    assert app.is_active is False and app._solo_monitor.armed
    app._solo_monitor.due = _NOW + timedelta(seconds=remaining)
    app._show_confirm_toast.reset_mock()
    app._save_schedule = mock.MagicMock()
    return app


# E-1. _capped_add 경계 — 상한 1초 안이면 0, 여유가 있으면 소수 버림
@pytest.mark.parametrize(
    "remaining, add, expected",
    [
        (_MAX - 0.5, 600, 0),
        (_MAX - 0.999, 600, 0),
        (_MAX - 1, 600, 1),
        (_MAX - 299.5, 600, 299),
        (_MAX - 300, 600, 300),
        (_MAX - 600, 600, 600),
        (_MAX, 600, 0),
        (_MAX + 10, 600, 0),
        (0, 600, 600),
    ],
)
def test_capped_add_boundaries(remaining: float, add: int, expected: int) -> None:
    assert ss._capped_add(remaining, add) == expected


# E-2. 단독 예약 상한 0.5초 전 연장 → 토스트·Timer·저장·due 모두 그대로
def test_solo_extend_near_cap_is_ignored(
    monkeypatch: pytest.MonkeyPatch, frozen: None
) -> None:
    app = _solo_app(monkeypatch, _MAX - 0.5)
    due = app._solo_monitor.due
    gen = app._solo_monitor.gen
    n = len(_Timer.created)

    app.extend_schedule(600)

    app._show_confirm_toast.assert_not_called()
    assert len(_Timer.created) == n
    app._save_schedule.assert_not_called()
    assert app._solo_monitor.due == due
    assert app._solo_monitor.gen == gen


# E-3. 단독 예약 여유가 있으면 늘린 만큼 연장하고 정확한 문구를 띄움
@pytest.mark.parametrize(
    "room, word", [(299.5, "4분 59초"), (300, "5분"), (5000, "10분")]
)
def test_solo_extend_with_room_toasts_added(
    monkeypatch: pytest.MonkeyPatch, frozen: None, room: float, word: str
) -> None:
    app = _solo_app(monkeypatch, _MAX - room)
    n = len(_Timer.created)

    app.extend_schedule(600)

    added = min(600, int(room))
    new_due = _NOW + timedelta(seconds=_MAX - room + added)
    assert app._solo_monitor.due == new_due
    assert len(_Timer.created) > n
    app._save_schedule.assert_called_once_with()
    app._show_confirm_toast.assert_called_once_with(
        f"{new_due:%H:%M}으로 {word} 연장", toast_type="monitor_schedule"
    )


# E-4. 종료 예약 여유 299.5초 → "4분 59초 연장" 고정 (기존 10-5 는 두 값 중 하나만 확인)
def test_shutdown_extend_exact_text_with_room(
    monkeypatch: pytest.MonkeyPatch, frozen: None
) -> None:
    app = _sched_app(monkeypatch)
    app.schedule_action(ACTION_SHUTDOWN, 1800)
    app.scheduled_time = _NOW + timedelta(seconds=_MAX - 299.5)
    app._show_confirm_toast.reset_mock()

    app.extend_schedule(600)

    expected_time = _NOW + timedelta(seconds=_MAX - 299.5 + 299)
    assert app.scheduled_time == expected_time
    app._show_confirm_toast.assert_called_once_with(
        f"{expected_time:%H:%M}으로 4분 59초 연장", toast_type="schedule"
    )


# E-5. 종료 예약 상한 0.5초 전 → scheduled_time·저장도 그대로 (기존 10-6 은 토스트·Timer 만 봄)
def test_shutdown_extend_near_cap_keeps_state(
    monkeypatch: pytest.MonkeyPatch, frozen: None
) -> None:
    app = _sched_app(monkeypatch)
    app.schedule_action(ACTION_SHUTDOWN, 1800, 600)
    app.scheduled_time = _NOW + timedelta(seconds=_MAX - 0.5)
    app._show_confirm_toast.reset_mock()
    app._save_schedule = mock.MagicMock()
    linked_gen = app._linked_monitor.gen
    n = len(_Timer.created)

    app.extend_schedule(600)

    assert app.scheduled_time == _NOW + timedelta(seconds=_MAX - 0.5)
    assert len(_Timer.created) == n
    assert app._linked_monitor.gen == linked_gen
    app._save_schedule.assert_not_called()
    app._show_confirm_toast.assert_not_called()


# T-1. 보정 끔이면 새 3경로가 원본으로, 보정 켬이면 새 값(원본과 다름)으로
@pytest.mark.parametrize("theme_id, action, original", _NEW_RESTORE_PATHS)
def test_new_restore_paths_toggle(theme_id: str, action: str, original: str) -> None:
    path = f"actions.{action}.accentText"
    assert theme.PALETTE_OVERRIDES[theme_id][path] == original
    fixed = theme.get_theme(theme_id)["tokens"]["actions"][action]["accentText"]
    restored = theme.get_theme(theme_id, False)["tokens"]["actions"][action]
    assert restored["accentText"] == original
    assert fixed != original
    # 원본은 배지 대비 4.5 미만이었음 — 보정이 실제로 필요했던 경로인지 확인함
    surface = theme.get_theme(theme_id, False)["tokens"]["surface"]
    badge = theme.mix(restored["accent"], surface, 0.16)
    assert _contrast(original, badge) < 4.5


# T-2. 보정 켬 상태 배지 대비 4.5 이상 — 테마 10종 전부, 동작 3종 전부
def test_badge_contrast_all_ten_themes() -> None:
    assert len(theme.THEMES) == 10
    for theme_id in theme.THEMES:
        tokens = theme.get_theme(theme_id)["tokens"]
        assert set(tokens["actions"]) == {"shutdown", "restart", "monitor"}
        for name, group in tokens["actions"].items():
            badge = theme.mix(group["accent"], tokens["surface"], 0.16)
            assert _contrast(group["accentText"], badge) >= 4.5, (theme_id, name)
