"""StatsRecorder와 콘솔 모드(게임 진행, 전적 조회, 그래프 저장) 단위 테스트."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from baseball.console import console_app
from baseball.console.console_app import ConsoleApp
from baseball.model.enums import GameMode
from baseball.model.player import Player
from baseball.model.secret_number import SecretNumber
from baseball.model.session import DuelSession, PveSession
from baseball.stats.player_stats import PlayerStats
from baseball.stats.recorder import StatsRecorder
from baseball.stats.repository import CSV_HEADER, SOURCE_CONSOLE, StatsRepository

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class FailingRepository:
    """저장할 때마다 오류를 내는 가짜 저장소."""

    def record_result(
        self,
        mode: GameMode,
        players: Sequence[Player],
        winner: Player | None,
    ) -> None:
        raise OSError("디스크에 쓸 수 없다")


def run_console(
    tmp_path: Path,
    inputs: Sequence[str],
    secrets: Sequence[str] = (),
) -> list[str]:
    """준비한 입력을 차례로 넣어 콘솔 모드를 실행하고 출력된 줄 목록을 반환한다."""
    input_lines = iter(inputs)
    secret_lines = iter(secrets)
    outputs: list[str] = []

    def fake_input(prompt: str) -> str:
        try:
            return next(input_lines)
        except StopIteration:
            raise EOFError from None

    app = ConsoleApp(
        stats_path=tmp_path / "stats.csv",
        input_fn=fake_input,
        secret_input_fn=lambda prompt: next(secret_lines),
        output_fn=outputs.append,
        clock_fn=lambda: 0.0,
    )
    app.run()
    return outputs


class TestStatsRecorder:
    """게임 종료 이벤트로 전적이 저장되는지 검증한다."""

    def test_saves_result_when_game_finishes(self, tmp_path: Path) -> None:
        repository = StatsRepository(tmp_path / "stats.csv")
        user = Player("철수")
        session = PveSession([user], computer=Player.computer(SecretNumber.parse("472")))
        recorder = StatsRecorder(session, repository)
        session.add_listener(recorder)
        session.start_turns()
        assert recorder.saved is False

        session.guess(user, session.get_targets(user)[0], "472")

        assert recorder.saved is True
        assert recorder.error is None
        assert repository.load_stats()[GameMode.PVE] == (
            PlayerStats(key="console:철수", name="철수", plays=1, wins=1),
        )

    def test_aborted_game_is_not_saved(self, tmp_path: Path) -> None:
        repository = StatsRepository(tmp_path / "stats.csv")
        session = DuelSession([Player("가"), Player("나")])
        recorder = StatsRecorder(session, repository)
        session.add_listener(recorder)

        session.abort()

        assert recorder.saved is False
        assert recorder.error is None
        assert not (tmp_path / "stats.csv").exists()

    def test_save_error_is_kept_and_game_still_finishes(self) -> None:
        user = Player("철수")
        session = PveSession([user], computer=Player.computer(SecretNumber.parse("472")))
        recorder = StatsRecorder(session, FailingRepository())
        session.add_listener(recorder)
        session.start_turns()

        session.give_up(user)

        assert session.is_finished is True
        assert recorder.saved is False
        assert isinstance(recorder.error, OSError)


class TestConsoleApp:
    """콘솔 모드의 게임 진행, 전적 저장, 전적 조회를 검증한다."""

    def test_pve_give_up_is_saved_with_console_nickname(self, tmp_path: Path) -> None:
        outputs = run_console(tmp_path, ["3", "철수", "q", "y", "0"])

        loaded = StatsRepository(tmp_path / "stats.csv").load_stats(SOURCE_CONSOLE)
        assert loaded[GameMode.PVE] == (
            PlayerStats(key="console:철수", name="철수", plays=1, wins=0),
        )
        assert any(line.startswith("[저장] 전적을") for line in outputs)
        assert any("[결과] 실패!" in line for line in outputs)

    def test_duel_game_records_both_players(self, tmp_path: Path) -> None:
        # 두 사람의 비밀 숫자를 같게 두면 누가 선공이든 첫 추측에서 게임이 끝난다.
        run_console(tmp_path, ["1", "가", "나", "123", "0"], secrets=["123", "123"])

        loaded = StatsRepository(tmp_path / "stats.csv").load_stats()[GameMode.DUEL]
        assert sorted(item.name for item in loaded) == ["가", "나"]
        assert [item.plays for item in loaded] == [1, 1]
        assert sum(item.wins for item in loaded) == 1

    def test_cancelled_setup_is_not_saved(self, tmp_path: Path) -> None:
        outputs = run_console(tmp_path, ["1", "가", "나", "0"], secrets=["취소"])

        assert not (tmp_path / "stats.csv").exists()
        assert any(line.startswith("[무효]") for line in outputs)

    def test_stats_view_shows_console_stats_only(self, tmp_path: Path) -> None:
        (tmp_path / "stats.csv").write_text(
            f"{CSV_HEADER}\n"
            "PVE,discord:1001,디코유저,5,5\n"
            "PVE,console:콘솔유저,콘솔유저,2,1\n",
            encoding="utf-8",
        )

        text = "\n".join(run_console(tmp_path, ["4", "0"]))

        assert "콘솔유저" in text
        assert "1승/2전" in text
        assert "디코유저" not in text

    def test_stats_view_saves_chart_png_per_mode(self, tmp_path: Path) -> None:
        pytest.importorskip("matplotlib")
        (tmp_path / "stats.csv").write_text(
            f"{CSV_HEADER}\n"
            "PVE,console:철수,철수,2,1\n"
            "DUEL,console:철수,철수,1,1\n"
            "DUEL,console:영희,영희,1,0\n",
            encoding="utf-8",
        )

        text = "\n".join(run_console(tmp_path, ["4", "0"]))

        chart_dir = tmp_path / "charts"
        assert sorted(path.name for path in chart_dir.iterdir()) == [
            "win_rate_duel.png",
            "win_rate_pve.png",
        ]
        for path in chart_dir.iterdir():
            assert path.read_bytes().startswith(PNG_SIGNATURE)
        assert "[그래프] 모드별 승률 그래프를 저장했다." in text
        assert str(chart_dir / "win_rate_pve.png") in text

    def test_empty_stats_makes_no_chart(self, tmp_path: Path) -> None:
        text = "\n".join(run_console(tmp_path, ["4", "0"]))

        assert "저장된 전적이 없다." in text
        assert not (tmp_path / "charts").exists()

    def test_table_is_still_shown_without_matplotlib(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def raise_missing(*args: object, **kwargs: object) -> None:
            raise ModuleNotFoundError("No module named 'matplotlib'")

        monkeypatch.setattr(console_app, "build_win_rate_chart", raise_missing)
        (tmp_path / "stats.csv").write_text(
            f"{CSV_HEADER}\nPVE,console:철수,철수,2,1\n",
            encoding="utf-8",
        )

        text = "\n".join(run_console(tmp_path, ["4", "0"]))

        assert "1승/2전" in text
        assert "matplotlib이 설치되지 않아" in text
        assert not (tmp_path / "charts").exists()
