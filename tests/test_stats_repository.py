"""PlayerStats, StatsRepository, 승률 그래프 생성 단위 테스트."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from baseball.model.enums import GameMode
from baseball.model.player import Player
from baseball.model.secret_number import SecretNumber
from baseball.stats.chart import build_win_rate_chart
from baseball.stats.player_stats import PlayerStats
from baseball.stats.repository import (
    CSV_HEADER,
    SOURCE_CONSOLE,
    SOURCE_DISCORD,
    StatsRepository,
    make_player_key,
)


def console_stats(name: str, plays: int, wins: int) -> PlayerStats:
    """콘솔 닉네임 기준 전적 객체를 만드는 테스트 보조 함수."""
    return PlayerStats(key=f"console:{name}", name=name, plays=plays, wins=wins)


class TestPlayerStats:
    """PlayerStats 불변 객체의 검증, 누적, 승률 계산을 검증한다."""

    def test_empty_and_add_result(self) -> None:
        empty = PlayerStats.empty("console:홍길동", "홍길동")
        assert empty.plays == 0
        assert empty.wins == 0
        assert empty.win_rate == 0.0
        assert empty.win_rate_text == "0.0%"

        won = empty.add_result(True)
        lost = won.add_result(False)
        assert empty.plays == 0
        assert won == console_stats("홍길동", plays=1, wins=1)
        assert won.win_rate == pytest.approx(100.0)
        assert lost == console_stats("홍길동", plays=2, wins=1)
        assert lost.win_rate == pytest.approx(50.0)
        assert lost.win_rate_text == "50.0%"

    def test_trims_name_and_allows_comma(self) -> None:
        stats = PlayerStats(key=" console:홍,길동 ", name=" 홍,길동 ", plays=3, wins=2)
        assert stats.key == "console:홍,길동"
        assert stats.name == "홍,길동"
        assert stats.win_rate == pytest.approx(200.0 / 3.0)
        assert stats.win_rate_text == "66.7%"

    def test_source_is_taken_from_key(self) -> None:
        assert PlayerStats.empty("discord:1234", "철수").source == SOURCE_DISCORD
        assert PlayerStats.empty("console:철수", "철수").source == SOURCE_CONSOLE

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
            PlayerStats(key="console:철수", name=name, plays=plays, wins=wins)

    @pytest.mark.parametrize(
        "key",
        ["", "   ", "console", "console:", ":철수", "con\nsole:철수"],
    )
    def test_raises_for_invalid_key(self, key: str) -> None:
        with pytest.raises(ValueError):
            PlayerStats(key=key, name="철수")

    def test_add_result_rejects_non_bool(self) -> None:
        stats = PlayerStats.empty("console:민수", "민수")
        with pytest.raises(TypeError):
            stats.add_result(1)  # type: ignore[arg-type]


class TestPlayerKey:
    """참가자 종류에 따라 전적 키가 다르게 만들어지는지 검증한다."""

    def test_discord_player_uses_user_id(self) -> None:
        assert make_player_key(Player("철수", user_id=1234)) == "discord:1234"

    def test_console_player_uses_nickname(self) -> None:
        assert make_player_key(Player("철수")) == "console:철수"


class TestStatsRepository:
    """StatsRepository의 CSV 입출력, 예외 복구, 정렬, 원자적 교체, 동시성을 검증한다."""

    def test_load_missing_file_returns_all_modes_empty(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        loaded = StatsRepository(csv_path).load_stats()

        assert list(loaded.keys()) == [GameMode.DUEL, GameMode.MULTI, GameMode.PVE]
        assert loaded[GameMode.DUEL] == ()
        assert loaded[GameMode.MULTI] == ()
        assert loaded[GameMode.PVE] == ()
        assert not csv_path.exists()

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
            console_stats("김철수", plays=2, wins=1),
            console_stats("홍길동", plays=2, wins=1),
        )
        assert reloaded[GameMode.MULTI] == (
            console_stats("이영희", plays=1, wins=1),
            console_stats("김철수", plays=1, wins=0),
            console_stats("홍길동", plays=1, wins=0),
        )
        assert reloaded[GameMode.PVE] == (
            console_stats("홍길동", plays=2, wins=1),
        )

    def test_excludes_computer_from_pve_stats(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        user = Player("영희")
        computer = Player.computer(SecretNumber.parse("472"))

        repo.record_result(GameMode.PVE, [user, computer], computer)

        loaded = repo.load_stats()
        assert loaded[GameMode.PVE] == (console_stats("영희", plays=1, wins=0),)

    def test_discord_stats_follow_user_id_when_nickname_changes(
        self,
        tmp_path: Path,
    ) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")

        repo.record_result(GameMode.PVE, [Player("옛이름", user_id=1001)], None)
        renamed = Player("새이름", user_id=1001)
        repo.record_result(GameMode.PVE, [renamed], renamed)

        loaded = repo.load_stats()
        assert loaded[GameMode.PVE] == (
            PlayerStats(key="discord:1001", name="새이름", plays=2, wins=1),
        )

    def test_same_display_name_with_different_ids_is_kept_separate(
        self,
        tmp_path: Path,
    ) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        first = Player("철수", user_id=1001)
        second = Player("철수", user_id=1002)

        repo.record_result(GameMode.DUEL, [first, second], first)

        loaded = repo.load_stats()
        assert loaded[GameMode.DUEL] == (
            PlayerStats(key="discord:1001", name="철수", plays=1, wins=1),
            PlayerStats(key="discord:1002", name="철수", plays=1, wins=0),
        )

    def test_load_stats_filters_by_source(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        discord_user = Player("철수", user_id=1001)
        console_user = Player("철수")
        repo.record_result(GameMode.PVE, [discord_user], discord_user)
        repo.record_result(GameMode.PVE, [console_user], None)

        assert repo.load_stats(SOURCE_DISCORD)[GameMode.PVE] == (
            PlayerStats(key="discord:1001", name="철수", plays=1, wins=1),
        )
        assert repo.load_stats(SOURCE_CONSOLE)[GameMode.PVE] == (
            console_stats("철수", plays=1, wins=0),
        )
        assert len(repo.load_stats()[GameMode.PVE]) == 2

    def test_preserves_comma_in_player_name(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        comma_player = Player("홍,길,동")
        opponent = Player("김철수")

        repo.record_result(GameMode.DUEL, [comma_player, opponent], comma_player)

        loaded = repo.load_stats()
        assert loaded[GameMode.DUEL] == (
            console_stats("홍,길,동", plays=1, wins=1),
            console_stats("김철수", plays=1, wins=0),
        )

    def test_sorting_wins_then_win_rate_then_name(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            "\n".join(
                [
                    CSV_HEADER,
                    "MULTI,console:다람쥐,다람쥐,4,2",
                    "MULTI,console:나비,나비,2,2",
                    "MULTI,console:가나다,가나다,4,2",
                    "MULTI,console:라디오,라디오,3,2",
                    "MULTI,console:마바사,마바사,5,3",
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
                    "INVALID,console:오류모드,오류모드,1,1",
                    "DUEL,console:문자횟수,문자횟수,abc,1",
                    "DUEL,console:영판,영판,0,0",
                    "DUEL,console:음수판,음수판,-2,0",
                    "DUEL,console:승리초과,승리초과,2,3",
                    "DUEL,console:열부족,2,1",
                    "DUEL,console:열초과,열초과,2,1,9",
                    "DUEL,console:이름없음,   ,2,1",
                    "DUEL,키형식오류,키형식오류,2,1",
                    "DUEL,console:철수,철수,2,1",
                    "DUEL,console:철수,철수,1,1",
                    "DUEL,console:언더스코어,언더스코어,1_0,1",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        loaded = StatsRepository(csv_path).load_stats()
        assert loaded[GameMode.DUEL] == (console_stats("철수", plays=3, wins=2),)

    def test_writes_utf8_bom_so_excel_shows_korean(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        repo = StatsRepository(csv_path)
        repo.record_result(GameMode.PVE, [Player("한글유저")], None)

        raw = csv_path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        assert raw.decode("utf-8-sig").splitlines() == [
            CSV_HEADER,
            "PVE,console:한글유저,한글유저,1,0",
        ]

    def test_reads_csv_without_bom_and_header_after_blank_lines(
        self,
        tmp_path: Path,
    ) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            f"\n\n{CSV_HEADER}\nDUEL,console:name,name,1,1\n",
            encoding="utf-8",
        )

        loaded = StatsRepository(csv_path).load_stats()
        assert loaded[GameMode.DUEL] == (console_stats("name", plays=1, wins=1),)

    def test_reads_legacy_format_as_console_stats(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            "mode,plays,wins,name\nPVE,2,1,철수\nDUEL,1,1,홍,길,동\n",
            encoding="utf-8",
        )
        repo = StatsRepository(csv_path)

        loaded = repo.load_stats()
        assert loaded[GameMode.PVE] == (console_stats("철수", plays=2, wins=1),)
        assert loaded[GameMode.DUEL] == (console_stats("홍,길,동", plays=1, wins=1),)

        # 다음 저장부터는 현재 형식으로 다시 기록된다.
        repo.record_result(GameMode.PVE, [Player("철수")], None)
        assert csv_path.read_text(encoding="utf-8-sig").splitlines()[0] == CSV_HEADER
        assert repo.load_stats()[GameMode.PVE] == (
            console_stats("철수", plays=3, wins=1),
        )

    def test_reads_cp949_file_resaved_by_excel(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            f"{CSV_HEADER}\r\nPVE,console:한글유저,한글유저,2,1\r\n",
            encoding="cp949",
            newline="",
        )

        loaded = StatsRepository(csv_path).load_stats()
        assert loaded[GameMode.PVE] == (console_stats("한글유저", plays=2, wins=1),)

    def test_unreadable_file_is_reported_then_backed_up_on_save(
        self,
        tmp_path: Path,
    ) -> None:
        csv_path = tmp_path / "stats.csv"
        broken_bytes = b"\xff\xfe\x00\x81\xff\xff"
        csv_path.write_bytes(broken_bytes)
        repo = StatsRepository(csv_path)

        # 조회는 파일을 건드리지 않고 읽을 수 없다는 사실만 알린다.
        with pytest.raises(ValueError):
            repo.load_stats()
        assert csv_path.read_bytes() == broken_bytes

        # 저장할 때는 원본을 .bak으로 보존하고 새 파일에 결과를 기록한다.
        repo.record_result(GameMode.PVE, [Player("철수")], None)
        assert (tmp_path / "stats.csv.bak").read_bytes() == broken_bytes
        assert repo.load_stats()[GameMode.PVE] == (
            console_stats("철수", plays=1, wins=0),
        )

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
            console_stats("유저A", plays=rounds, wins=rounds),
            console_stats("유저B", plays=rounds, wins=0),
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

    def test_chart_can_be_limited_to_one_source(self, tmp_path: Path) -> None:
        repo = StatsRepository(tmp_path / "stats.csv")
        repo.record_result(GameMode.PVE, [Player("콘솔유저")], None)

        assert repo.render_mode_chart(GameMode.PVE, source=SOURCE_DISCORD) is None
        assert repo.render_mode_chart(GameMode.PVE, source=SOURCE_CONSOLE) is not None

    @pytest.mark.parametrize("invalid_top_n", [0, -1, True])
    def test_rejects_invalid_top_n(self, invalid_top_n: int) -> None:
        with pytest.raises(ValueError):
            build_win_rate_chart(
                GameMode.DUEL,
                (console_stats("철수", plays=1, wins=1),),
                top_n=invalid_top_n,
            )
