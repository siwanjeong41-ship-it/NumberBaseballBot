"""Discord 봇 구성과 게임 화면 갱신(GameScreen) 단위 테스트.

실제 Discord 서버에 접속하지 않는다. 메시지 수정 요청은 가짜 객체가 받아 적어 둔다.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

discord = pytest.importorskip("discord")

from baseball.controller.game_controller import ControllerStage, GameController  # noqa: E402
from baseball.model.enums import GameMode  # noqa: E402
from baseball.stats.repository import StatsRepository  # noqa: E402
from baseball.view.commands import GameScreen, NumberBaseballBot, build_help_embed  # noqa: E402
from baseball.view.game_view import GameView  # noqa: E402
from baseball.view.lobby_view import LobbyView  # noqa: E402
from baseball.view.secret_modal import SecretSetupView  # noqa: E402

HOST, GUEST = 111, 222


def http_error(error_class: type[Exception], status: int) -> Exception:
    """Discord가 돌려주는 HTTP 오류 객체를 흉내 낸다."""
    return error_class(SimpleNamespace(status=status, reason="테스트"), "테스트 오류")


class FakeMessage:
    """봇 권한으로 고치는 채널 메시지 역할을 하는 가짜 객체."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.edits: list[tuple[Any, Any]] = []

    async def edit(self, *, embed: Any, view: Any) -> None:
        if self.error is not None:
            raise self.error
        self.edits.append((embed, view))


class FakeResponse:
    def __init__(self) -> None:
        self.sent: list[tuple[str | None, dict[str, Any]]] = []

    async def send_message(self, content: str | None = None, **kwargs: Any) -> None:
        self.sent.append((content, kwargs))


class FakeInteraction:
    """슬래시 커맨드 한 번의 상호작용 역할을 하는 가짜 객체."""

    def __init__(self, user_id: int = HOST, error: Exception | None = None) -> None:
        self.channel_id = 10
        self.user = SimpleNamespace(id=user_id, display_name="철수")
        self.response = FakeResponse()
        self.error = error
        self.edits: list[tuple[Any, Any]] = []

    async def original_response(self) -> SimpleNamespace:
        return SimpleNamespace(id=999)

    async def edit_original_response(self, *, embed: Any, view: Any) -> None:
        if self.error is not None:
            raise self.error
        self.edits.append((embed, view))


def make_screen(
    tmp_path: Path,
    mode: GameMode,
    message: FakeMessage,
    interaction: FakeInteraction | None = None,
) -> tuple[GameController, GameScreen, FakeInteraction]:
    """가짜 메시지에 연결된 게임 화면과 컨트롤러를 만든다."""
    controller = GameController(1, mode, HOST, "철수", StatsRepository(tmp_path / "stats.csv"))
    fake_interaction = interaction if interaction is not None else FakeInteraction()
    screen = GameScreen(controller, fake_interaction)  # type: ignore[arg-type]
    screen.attach(message)  # type: ignore[arg-type]
    controller.set_snapshot_handler(screen.render)
    return controller, screen, fake_interaction


class TestBotSetup:
    """봇이 명령어를 올바르게 갖추는지 검증한다."""

    def test_registers_three_slash_commands(self, tmp_path: Path) -> None:
        bot = NumberBaseballBot(tmp_path / "stats.csv")

        assert sorted(command.name for command in bot.tree.get_commands()) == [
            "도움말",
            "숫자야구",
            "전적",
        ]
        start_command = bot.tree.get_command("숫자야구")
        mode_parameter = start_command.parameters[0]
        assert mode_parameter.display_name == "모드"
        assert [choice.value for choice in mode_parameter.choices] == ["DUEL", "MULTI", "PVE"]
        assert bot.intents.message_content is False

    def test_help_embed_lists_commands(self) -> None:
        text = "\n".join(field.value for field in build_help_embed().fields)
        assert "/숫자야구" in text and "/전적" in text and "/도움말" in text

    def test_lobby_command_opens_one_game_per_channel(self, tmp_path: Path) -> None:
        async def scenario() -> None:
            bot = NumberBaseballBot(tmp_path / "stats.csv")
            first = FakeInteraction()
            await bot.open_lobby(first, GameMode.PVE)  # type: ignore[arg-type]

            controller = bot.registry.get_active(10)
            assert controller is not None
            assert controller.stage is ControllerStage.LOBBY
            _, kwargs = first.response.sent[0]
            assert isinstance(kwargs["view"], LobbyView)
            assert "ephemeral" not in kwargs

            second = FakeInteraction(user_id=GUEST)
            await bot.open_lobby(second, GameMode.DUEL)  # type: ignore[arg-type]
            content, kwargs = second.response.sent[0]
            assert content is not None and "이미 게임이 진행 중" in content
            assert kwargs["ephemeral"] is True
            assert bot.registry.get_active(10) is controller
            first.response.sent[0][1]["view"].stop()

        asyncio.run(scenario())


class TestGameScreen:
    """게임 화면이 진행 단계에 맞게 채널 메시지를 고치는지 검증한다."""

    def test_follows_game_by_editing_channel_message(self, tmp_path: Path) -> None:
        async def scenario() -> None:
            message = FakeMessage()
            controller, screen, interaction = make_screen(tmp_path, GameMode.DUEL, message)

            # 로비 화면은 LobbyView가 버튼 응답으로 직접 고치므로 건드리지 않는다.
            await controller.join_lobby(GUEST, "영희")
            await controller.wait_published()
            assert message.edits == []

            await controller.start_game(HOST)
            await controller.wait_published()
            setup_view = message.edits[-1][1]
            assert isinstance(setup_view, SecretSetupView)

            await controller.submit_secret(HOST, "123")
            await controller.submit_secret(GUEST, "123")
            await controller.wait_published()
            game_view = message.edits[-1][1]
            assert isinstance(game_view, GameView)
            assert setup_view.is_finished()

            # 같은 상태를 다시 그려 달라는 요청은 무시한다.
            edit_count = len(message.edits)
            await screen.render()
            assert len(message.edits) == edit_count

            current = controller.snapshot.current_player
            assert current is not None
            await controller.give_up(current.user_id)
            await controller.wait_published()
            assert controller.stage is ControllerStage.FINISHED
            assert message.edits[-1][1] is None
            assert game_view.is_finished()
            assert interaction.edits == []

        asyncio.run(scenario())

    def test_uses_command_response_when_channel_is_not_visible(self, tmp_path: Path) -> None:
        async def scenario() -> None:
            message = FakeMessage(http_error(discord.Forbidden, 403))
            controller, _, interaction = make_screen(tmp_path, GameMode.PVE, message)

            await controller.start_game(HOST)
            await controller.wait_published()
            await controller.give_up(HOST)
            await controller.wait_published()

            assert controller.stage is ControllerStage.FINISHED
            assert [view is None for _, view in interaction.edits] == [False, True]

        asyncio.run(scenario())

    @pytest.mark.parametrize(
        ("message_error", "response_error"),
        [
            ((discord.NotFound, 404), None),
            ((discord.Forbidden, 403), (discord.HTTPException, 401)),
        ],
    )
    def test_game_is_voided_when_screen_can_no_longer_be_edited(
        self,
        tmp_path: Path,
        message_error: tuple[type[Exception], int],
        response_error: tuple[type[Exception], int] | None,
    ) -> None:
        async def scenario() -> GameController:
            interaction = FakeInteraction(
                error=http_error(*response_error) if response_error is not None else None
            )
            message = FakeMessage(http_error(*message_error))
            controller, _, _ = make_screen(tmp_path, GameMode.PVE, message, interaction)
            await controller.start_game(HOST)
            await controller.wait_published()
            return controller

        controller = asyncio.run(scenario())
        assert controller.stage is ControllerStage.ABORTED
        assert not (tmp_path / "stats.csv").exists()
