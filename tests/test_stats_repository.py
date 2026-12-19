"""PlayerStats, StatsRepository, 승률 그래프 생성 단위 테스트."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from baseball.model.enums import GameMode
from baseball.model.player import Player
from baseball.model.secret_number import SecretNumber
from baseball.stats.player_stats import PlayerStats
from baseball.stats.repository import (
    CSV_HEADER,
    StatsRepository,
    build_win_rate_chart,
)


class TestPlayerStats:
    """PlayerStats 불변 객체의 검증, 누적, 승률 계산을 검증한다."""

    def test_empty_and_add_result(self) -> None:
        empty = PlayerStats.empty("홍길동")
        assert empty.plays == 0
        assert empty.wins == 0
        assert empty.win_rate == 0.0
        assert empty.win_rate_text == "0.0%"

        won = empty.add_result(True)
        lost = won.add_result(False)
        assert empty.plays == 0
        assert won == PlayerStats(name="홍길동", plays=1, wins=1)
        assert won.win_rate == pytest.approx(100.0)
        assert lost == PlayerStats(name="홍길동", plays=2, wins=1)
        assert lost.win_rate == pytest.approx(50.0)
        assert lost.win_rate_text == "50.0%"

    def test_trims_name_and_allows_comma(self) -> None:
        stats = PlayerStats(name=" 홍,길동 ", plays=3, wins=2)
        assert stats.name == "홍,길동"
        assert stats.win_rate == pytest.approx(200.0 / 3.0)
        assert stats.win_rate_text == "66.7%"

    @pytest.mark.parametrize(
        ("name", "plays", "wins"),
        [
            ("", 0, 0),
            ("   ", 1, 0),
            ("홍\n길동", 1, 0),
            ("철수", -1, 0),
            ("철수", 1, -1),
            ("철수", 2, 3),
            ("철수", True, 0),
            ("철수", 1, False),
        ],
    )
    def test_raises_for_invalid_values(
        self,
        name: str,
        plays: int,
        wins: int,
    ) -> None:
        with pytest.raises(ValueError):
            PlayerStats(name=name, plays=plays, wins=wins)

    def test_add_result_rejects_non_bool(self) -> None:
        stats = PlayerStats.empty("민수")
        with pytest.raises(TypeError):
            stats.add_result(1)  # type: ignore[arg-type]


class TestStatsRepository:
    """StatsRepository의 CSV 입출력, 예외 복구, 정렬, 원자적 교체, 동시성을 검증한다."""

    def test_load_missing_file_returns_all_modes_empty(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        loaded = repo.load_stats()

        assert list(loaded.keys()) == [GameMode.DUEL, GameMode.MULTI, GameMode.PVE]
        assert loaded[GameMode.DUEL] == ()
        assert loaded[GameMode.MULTI] == ()
        assert loaded[GameMode.PVE] == ()

    def test_record_and_accumulate_across_modes(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "nested" / "stats.csv"
        repo = StatsRepository(csv_path)

        p1, p2, p3 = Player("홍길동"), Player("김철수"), Player("이영희")
        repo.record_result(GameMode.DUEL, [p1, p2], p1)
        repo.record_result(GameMode.DUEL, [Player("홍길동"), Player("김철수")], p2)
        repo.record_result(GameMode.MULTI, [p1, p2, p3], p3)
        repo.record_result(GameMode.PVE, [p1], p1)
        repo.record_result(GameMode.PVE, [p1], None)

        # 새 저장소 인스턴스로 디스크에서 다시 읽어 영속성을 확인한다.
        reloaded = StatsRepository(csv_path).load_stats()
        assert reloaded[GameMode.DUEL] == (
            PlayerStats(name="김철수", plays=2, wins=1),
            PlayerStats(name="홍길동", plays=2, wins=1),
        )
        assert reloaded[GameMode.MULTI] == (
            PlayerStats(name="이영희", plays=1, wins=1),
            PlayerStats(name="김철수", plays=1, wins=0),
            PlayerStats(name="홍길동", plays=1, wins=0),
        )
        assert reloaded[GameMode.PVE] == (
            PlayerStats(name="홍길동", plays=2, wins=1),
        )

    def test_excludes_computer_from_pve_stats(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        user = Player("영희")
        computer = Player.computer(SecretNumber.parse("472"))

        repo.record_result(GameMode.PVE, [user, computer], computer)

        loaded = repo.load_stats()
        assert loaded[GameMode.PVE] == (PlayerStats(name="영희", plays=1, wins=0),)

    def test_preserves_comma_in_player_name(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        comma_player = Player("홍,길,동")
        opponent = Player("김철수")

        repo.record_result(GameMode.DUEL, [comma_player, opponent], comma_player)

        loaded = repo.load_stats()
        assert loaded[GameMode.DUEL] == (
            PlayerStats(name="홍,길,동", plays=1, wins=1),
            PlayerStats(name="김철수", plays=1, wins=0),
        )

    def test_sorting_wins_then_win_rate_then_name(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            "\n".join(
                [
                    CSV_HEADER,
                    "MULTI,4,2,다람쥐",
                    "MULTI,2,2,나비",
                    "MULTI,4,2,가나다",
                    "MULTI,3,2,라디오",
                    "MULTI,5,3,마바사",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        loaded = StatsRepository(csv_path).load_stats()[GameMode.MULTI]
        assert [item.name for item in loaded] == [
            "마바사",  # 3승
            "나비",    # 2승, 100.0%
            "라디오",  # 2승, 66.7%
            "가나다",  # 2승, 50.0%, 가 < 다
            "다람쥐",  # 2승, 50.0%
        ]

    def test_skips_corrupted_rows_and_merges_duplicates(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            "\n".join(
                [
                    CSV_HEADER,
                    "",
                    "INVALID,1,1,오류모드",
                    "DUEL,abc,1,문자횟수",
                    "DUEL,0,0,영판",
                    "DUEL,-2,0,음수판",
                    "DUEL,2,3,승리초과",
                    "DUEL,2,1",
                    "DUEL,2,1,   ",
                    "DUEL,2,1,철수",
                    "DUEL,1,1,철수",
                    "DUEL,1_0,1,언더스코어",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        loaded = StatsRepository(csv_path).load_stats()
        assert loaded[GameMode.DUEL] == (PlayerStats(name="철수", plays=3, wins=2),)

    def test_reads_utf8_bom_csv(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            f"{CSV_HEADER}\nPVE,2,1,한글유저\n",
            encoding="utf-8-sig",
        )

        loaded = StatsRepository(csv_path).load_stats()
        assert loaded[GameMode.PVE] == (PlayerStats(name="한글유저", plays=2, wins=1),)

    def test_skips_header_after_leading_blank_line_and_allows_name_literal(
        self,
        tmp_path: Path,
    ) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            f"\n\n{CSV_HEADER}\nDUEL,1,1,name\n",
            encoding="utf-8",
        )

        loaded = StatsRepository(csv_path).load_stats()
        assert loaded[GameMode.DUEL] == (PlayerStats(name="name", plays=1, wins=1),)

    @pytest.mark.parametrize(
        ("player_names", "winner_name"),
        [
            (["갑", "을"], "병"),
            ([], None),
            (["갑", "갑"], None),
        ],
    )
    def test_rejects_invalid_record_inputs(
        self,
        tmp_path: Path,
        player_names: list[str],
        winner_name: str | None,
    ) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        players = [Player(name) for name in player_names]
        winner = Player(winner_name) if winner_name is not None else None
        with pytest.raises(ValueError):
            repo.record_result(GameMode.DUEL, players, winner)

    def test_no_temp_file_left_and_concurrent_writes_consistent(
        self,
        tmp_path: Path,
    ) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        rounds = 20

        def write_once(_: int) -> None:
            p1, p2 = Player("유저A"), Player("유저B")
            repo.record_result(GameMode.DUEL, [p1, p2], p1)

        with ThreadPoolExecutor(max_workers=5) as executor:
            list(executor.map(write_once, range(rounds)))

        loaded = repo.load_stats()[GameMode.DUEL]
        assert loaded == (
            PlayerStats(name="유저A", plays=rounds, wins=rounds),
            PlayerStats(name="유저B", plays=rounds, wins=0),
        )
        assert list(tmp_path.glob("*.tmp")) == []

    def test_return_values_are_immutable_tuples(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        repo.record_result(GameMode.PVE, [Player("솔로")], None)
        loaded = repo.load_stats()
        assert isinstance(loaded[GameMode.PVE], tuple)


class TestWinRateChart:
    """matplotlib 기반 승률 그래프 PNG 생성 동작을 검증한다."""

    def test_returns_none_when_stats_empty(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        assert repo.render_mode_chart(GameMode.DUEL) is None
        assert build_win_rate_chart(GameMode.PVE, ()) is None

    def test_generates_valid_png_buffer(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        repo.record_result(
            GameMode.DUEL,
            [Player("홍길동"), Player("김철수")],
            Player("홍길동"),
        )
        repo.record_result(
            GameMode.DUEL,
            [Player("홍길동"), Player("김철수")],
            Player("김철수"),
        )
        repo.record_result(
            GameMode.DUEL,
            [Player("홍길동"), Player("이영희")],
            Player("홍길동"),
        )

        buffer = repo.render_mode_chart(GameMode.DUEL, top_n=2)
        assert buffer is not None
        assert buffer.tell() == 0
        png_bytes = buffer.read()
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(png_bytes) > 1000

    @pytest.mark.parametrize("invalid_top_n", [0, -1, True])
    def test_rejects_invalid_top_n(self, invalid_top_n: int) -> None:
        with pytest.raises(ValueError):
            build_win_rate_chart(
                GameMode.DUEL,
                (PlayerStats("철수", plays=1, wins=1),),
                top_n=invalid_top_n,
            )