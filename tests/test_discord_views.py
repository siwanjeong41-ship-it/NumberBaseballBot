"""Discord 화면(로비, 비밀 숫자 설정, 게임 진행, 전적 조회) 구성 단위 테스트.

실제 Discord 서버에 접속하지 않고, 화면에 표시할 Embed와 버튼 구성만 검증한다.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

discord = pytest.importorskip("discord")

from baseball.controller.game_controller import GameController, GameSnapshot  # noqa: E402
from baseball.model.enums import GameMode  # noqa: E402
from baseball.stats.repository import CSV_HEADER, StatsRepository  # noqa: E402
from baseball.view.game_view import GameView, build_game_embed  # noqa: E402
from baseball.view.lobby_view import LobbyView, build_lobby_embed  # noqa: E402
from baseball.view.secret_modal import build_setup_embed  # noqa: E402
from baseball.view.stats_view import prepare_stats_payload  # noqa: E402

HOST_ID = 111


def make_controller(
    tmp_path: Path,
    mode: GameMode,
    host_name: str = "철수",
) -> GameController:
    """방장 한 명이 들어 있는 로비 상태의 컨트롤러를 만든다."""
    repository = StatsRepository(tmp_path / "stats.csv")
    return GameController(1, mode, HOST_ID, host_name, repository)


class TestLobbyScreen:
    """로비 화면의 버튼 구성과 참가자 목록을 검증한다."""

    def test_lobby_has_no_ai_button(self, tmp_path: Path) -> None:
        async def scenario() -> list[str | None]:
            view = LobbyView(make_controller(tmp_path, GameMode.DUEL))
            labels = [
                child.label
                for child in view.children
                if isinstance(child, discord.ui.Button)
            ]
            view.stop()
            return labels

        assert asyncio.run(scenario()) == ["참가", "나가기", "게임 시작", "로비 취소"]

    def test_lobby_embed_marks_host_and_escapes_markdown(self, tmp_path: Path) -> None:
        async def scenario() -> discord.Embed:
            controller = make_controller(tmp_path, GameMode.DUEL, host_name="__철수__")
            await controller.join_lobby(222, "영희")
            return build_lobby_embed(controller.snapshot)

        value = asyncio.run(scenario()).fields[0].value
        escaped_host = discord.utils.escape_markdown("__철수__")
        assert escaped_host != "__철수__"
        assert value.splitlines() == [f"1. **{escaped_host}** (방장)", "2. **영희**"]


class TestGameScreens:
    """비밀 숫자 설정 화면과 게임 진행 화면을 검증한다."""

    def test_setup_embed_shows_who_finished(self, tmp_path: Path) -> None:
        async def scenario() -> discord.Embed:
            controller = make_controller(tmp_path, GameMode.DUEL)
            await controller.join_lobby(222, "영희")
            await controller.start_game(HOST_ID)
            await controller.submit_secret(HOST_ID, "123")
            embed = build_setup_embed(controller.snapshot)
            await controller.cancel_game(reason="테스트 종료")
            return embed

        value = asyncio.run(scenario()).fields[0].value
        assert value.splitlines() == [
            "• **철수** — ✅ 설정 완료",
            "• **영희** — ⏳ 대기 중",
        ]

    def test_pve_screen_shows_turn_and_enables_buttons(self, tmp_path: Path) -> None:
        async def scenario() -> tuple[discord.Embed, tuple[bool, bool]]:
            controller = make_controller(tmp_path, GameMode.PVE)
            await controller.start_game(HOST_ID)
            embed = build_game_embed(controller.snapshot)
            view = GameView(controller)
            disabled = (view.guess_button.disabled, view.give_up_button.disabled)
            view.stop()
            await controller.cancel_game(reason="테스트 종료")
            return embed, disabled

        embed, disabled = asyncio.run(scenario())
        fields = {field.name: field.value for field in embed.fields}
        assert fields["현재 턴"] == "**철수**님 차례"
        assert fields["상태"] == "남은 시도: **10/10**"
        assert disabled == (False, False)

    def test_multi_target_select_lists_other_alive_players(self, tmp_path: Path) -> None:
        async def scenario() -> tuple[GameSnapshot, list[tuple[str, str | None]]]:
            controller = make_controller(tmp_path, GameMode.MULTI)
            await controller.join_lobby(222, "영희")
            await controller.join_lobby(333, "민수")
            await controller.start_game(HOST_ID)
            for user_id in (HOST_ID, 222, 333):
                await controller.submit_secret(user_id, "123")
            snapshot = controller.snapshot
            view = GameView(controller)
            select = next(
                child for child in view.children if isinstance(child, discord.ui.Select)
            )
            options = [(option.label, option.description) for option in select.options]
            view.stop()
            await controller.cancel_game(reason="테스트 종료")
            return snapshot, options

        snapshot, options = asyncio.run(scenario())
        assert snapshot.current_player is not None
        expected_names = sorted(
            player.name
            for player in snapshot.players
            if player.user_id != snapshot.current_player.user_id
        )
        assert sorted(label for label, _ in options) == expected_names
        assert {description for _, description in options} == {"생존 참가자"}


class TestStatsScreen:
    """/전적 화면이 Discord 전적만 보여 주는지 검증한다."""

    def test_shows_discord_stats_only(self, tmp_path: Path) -> None:
        pytest.importorskip("matplotlib")
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            f"{CSV_HEADER}\n"
            "PVE,discord:1001,디코유저,4,3\n"
            "PVE,console:콘솔유저,콘솔유저,9,9\n",
            encoding="utf-8",
        )

        embed, chart_file = asyncio.run(
            prepare_stats_payload(StatsRepository(csv_path), GameMode.PVE)
        )

        assert embed.description is not None
        assert "디코유저" in embed.description
        assert "3승/4전" in embed.description
        assert "콘솔유저" not in embed.description
        assert chart_file is not None
        assert chart_file.filename == "stats_pve.png"
        chart_file.close()

    def test_console_only_file_shows_empty_message_without_chart(
        self,
        tmp_path: Path,
    ) -> None:
        csv_path = tmp_path / "stats.csv"
        csv_path.write_text(
            f"{CSV_HEADER}\nPVE,console:콘솔유저,콘솔유저,9,9\n",
            encoding="utf-8",
        )

        embed, chart_file = asyncio.run(
            prepare_stats_payload(StatsRepository(csv_path), GameMode.PVE)
        )

        assert embed.description == "Discord에서 진행한 게임의 전적이 아직 없다."
        assert chart_file is None
