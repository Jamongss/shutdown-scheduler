"""v1.3.1 모니터 끄기 기본값(True) 전환 검증.

settings.json 이 없을 때 기본값이 실제 흐름(설정 읽기 → 예약 창 → 예약 → 실행,
트레이 토글)에 어떻게 이어지는지 확인한다. 실제 tk 창이 필요한 테스트는 화면이
없으면 건너뛴다.
"""

import json
import os
from typing import Any, Callable
from unittest import mock

import pytest

from test_monitor_off import (  # noqa: F401  (appdata 는 autouse 픽스처)
    FakeDdc,
    _install_run,
    appdata,
    ddc,
    ss,
)
from test_monitor_schedule import _Var, _bare_dialog, _monitor_timers, _sched_app
from test_ui_redesign import open_dialog, tk_root  # noqa: F401  (픽스처)
from cfg.config import (
    ACTION_RESTART,
    ACTION_SHUTDOWN,
    SETTINGS_KEY_MONITOR_OFF,
)


def _write_settings(data: Any) -> str:
    """settings.json 을 직접 쓴다 (save_settings 를 거치지 않음).

    Args:
        data: JSON 으로 쓸 값

    Returns:
        settings.json 경로
    """
    path = ss._settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def _use_loaded_settings(app: Any) -> None:
    """앱 설정을 디스크에서 읽은 값으로 바꾼다 (ShutdownScheduler.__init__ 과 같음)."""
    app._settings = ss.load_settings()


# V-0. 기본값 상수 자체가 True — 다른 테스트의 ss.MONITOR_OFF_DEFAULT 비교가 자기참조라 고정함
def test_default_constant_is_true() -> None:
    assert ss.MONITOR_OFF_DEFAULT is True


# V-1. settings.json 없음 → 예약 창 스위치가 켜진 채로 열림 (실제 tk)
def test_dialog_opens_on_without_settings_file(
    open_dialog: Callable[..., tuple[Any, Any]],  # noqa: F811
) -> None:
    assert not os.path.exists(ss._settings_path())
    app, dlg = open_dialog(prepare=_use_loaded_settings)
    assert app._settings[SETTINGS_KEY_MONITOR_OFF] is True
    assert dlg._monitor_on.get() is True
    assert dlg._monitor_expand.winfo_manager() != ""
    assert dlg._selected_monitor_lead_sec() is not None


# V-2. settings.json 에 false 저장 → 기본값 True 와 무관하게 꺼진 채로 열림 (실제 tk)
def test_dialog_keeps_saved_false(
    open_dialog: Callable[..., tuple[Any, Any]],  # noqa: F811
) -> None:
    _write_settings({SETTINGS_KEY_MONITOR_OFF: False})
    app, dlg = open_dialog(prepare=_use_loaded_settings)
    assert app._settings[SETTINGS_KEY_MONITOR_OFF] is False
    assert dlg._monitor_on.get() is False
    assert dlg._selected_monitor_lead_sec() is None


# V-2a. 파일 false 는 설정 읽기에서 그대로 False, 다른 키가 섞여도 유지
@pytest.mark.parametrize(
    "data",
    [
        {SETTINGS_KEY_MONITOR_OFF: False},
        {SETTINGS_KEY_MONITOR_OFF: False, "unknown_key": 1},
    ],
)
def test_saved_false_survives_new_default(data: dict[str, Any]) -> None:
    _write_settings(data)
    assert ss.load_settings()[SETTINGS_KEY_MONITOR_OFF] is False


# V-2b. 파일 false 로 연 예약 창(스위치 꺼짐) → 종료 예약에도 lead None
def test_saved_false_shutdown_schedules_no_monitor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_settings({SETTINGS_KEY_MONITOR_OFF: False})
    app = _sched_app(monkeypatch)
    _use_loaded_settings(app)
    dlg = _bare_dialog(ACTION_SHUTDOWN)
    dlg._monitor_on = _Var(app._settings[SETTINGS_KEY_MONITOR_OFF])
    dlg.callback = app._on_dialog_confirm

    dlg._on_confirm()

    assert app._monitor_lead_sec is None
    assert _monitor_timers() == []


# V-3. 기본값 True(파일 없음) + 재시작 예약 → lead None, 모니터 Timer 0개, 실행 시 DDC 0회
@pytest.mark.parametrize("total", [1800, 0])
def test_restart_with_default_on_never_turns_off_monitor(
    monkeypatch: pytest.MonkeyPatch, ddc: FakeDdc, total: int
) -> None:
    app = _sched_app(monkeypatch, ACTION_RESTART)
    _use_loaded_settings(app)
    assert app._settings[SETTINGS_KEY_MONITOR_OFF] is True
    dlg = _bare_dialog(ACTION_RESTART)
    dlg._monitor_on = _Var(app._settings[SETTINGS_KEY_MONITOR_OFF])
    dlg._total_seconds = total
    assert dlg._selected_monitor_lead_sec() is None

    # 즉시(0초) 경로는 확인창을 거치므로 콜백 인자를 직접 만들어 넘김
    app._on_dialog_confirm(
        ACTION_RESTART, 0, total // 60, 0, dlg._selected_monitor_lead_sec()
    )
    assert app._monitor_lead_sec is None
    assert _monitor_timers() == []
    assert "모니터" not in app._show_confirm_toast.call_args.args[0]

    calls = _install_run(monkeypatch, ddc, returncode=0)
    app._execute_action()
    assert calls == [["shutdown", "/r", "/t", "0", "/f"]]
    assert ddc.events == ["run"]


# V-3a. 재시작 탭으로 바꿔도 스위치 값은 True 그대로지만 lead 는 None (실제 tk)
def test_dialog_restart_tab_ignores_default_on(
    open_dialog: Callable[..., tuple[Any, Any]],  # noqa: F811
) -> None:
    _, dlg = open_dialog(prepare=_use_loaded_settings)
    dlg._set_action(ACTION_RESTART)
    assert dlg._monitor_on.get() is True
    assert dlg._selected_monitor_lead_sec() is None
    assert dlg._monitor_desc[0].cget("text") == "재시작에는 적용하지 않습니다"


# V-4. 파일 없이 트레이 토글을 처음 누르면 True → False 로 바뀌어 저장됨
def test_first_toggle_without_file_turns_off_and_saves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _sched_app(monkeypatch)
    _use_loaded_settings(app)
    app.tray_icon = mock_tray = mock.MagicMock()
    assert not os.path.exists(ss._settings_path())

    app._toggle_monitor_off()

    assert app._settings[SETTINGS_KEY_MONITOR_OFF] is False
    with open(ss._settings_path(), encoding="utf-8") as f:
        assert json.load(f)[SETTINGS_KEY_MONITOR_OFF] is False
    assert ss.load_settings()[SETTINGS_KEY_MONITOR_OFF] is False
    assert app._show_confirm_toast.call_args.kwargs["toast_type"] == "monitor_off_off"
    assert app._show_confirm_toast.call_args.args[0] == (
        "다음 예약부터 모니터 끄기를 기본으로 끕니다."
    )
    mock_tray.update_menu.assert_called_once()

    # 두 번째 누름은 다시 켜짐 — 파일 값이 기준이 됨
    app._toggle_monitor_off()
    assert ss.load_settings()[SETTINGS_KEY_MONITOR_OFF] is True


# V-4a. 앱 설정 dict 에 키가 아예 없어도 첫 토글은 기본값(True) 기준으로 False 가 됨
def test_toggle_with_missing_key_uses_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _sched_app(monkeypatch)
    app._settings = {}
    app._toggle_monitor_off()
    assert app._settings[SETTINGS_KEY_MONITOR_OFF] is False
    assert ss.load_settings()[SETTINGS_KEY_MONITOR_OFF] is False
