"""숫자야구 프로그램의 통합 실행 진입점 모듈.

커맨드라인 인자(--console, --bot) 또는 대화형 메뉴를 통해
콘솔 모드와 Discord 봇 모드를 선택하여 실행한다.
봇을 실행할 수 없는 환경(라이브러리 미설치, 토큰 미설정, 토큰 오류)에서는
안내 문구를 출력하고 콘솔 모드로 전환한다.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
TOKEN_PLACEHOLDER = "your_discord_bot_token_here"
MIN_PYTHON = (3, 10)


def parse_args() -> argparse.Namespace:
    """커맨드라인 실행 옵션을 파싱하여 반환한다."""
    parser = argparse.ArgumentParser(
        prog="number-baseball",
        description="숫자야구 게임 (Discord 봇 & 콘솔 듀얼 모드)",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--console",
        action="store_true",
        help="디스코드 연결 없이 로컬 콘솔(CLI) 모드로 즉시 실행한다.",
    )
    mode_group.add_argument(
        "--bot",
        action="store_true",
        help="Discord 봇 모드로 즉시 실행한다.",
    )
    return parser.parse_args()


def load_env_file() -> None:
    """프로젝트 폴더의 .env 파일을 환경변수로 읽어 들인다.

    콘솔 모드는 외부 라이브러리 없이도 실행되어야 하므로,
    python-dotenv가 설치되지 않은 환경에서는 이 단계를 건너뛴다.
    """
    try:
        from dotenv import load_dotenv
    except ModuleNotFoundError:
        return

    load_dotenv(PROJECT_DIR / ".env")


def get_stats_path() -> Path:
    """전적 CSV 파일 경로를 반환한다.

    상대 경로는 실행한 위치가 아니라 프로젝트 폴더를 기준으로 해석하므로,
    어느 폴더에서 실행해도 같은 stats.csv를 사용한다.
    """
    raw_path = os.getenv("STATS_FILE_PATH", "").strip() or "stats.csv"
    path = Path(raw_path).expanduser()
    return path if path.is_absolute() else PROJECT_DIR / path


def run_console_mode() -> None:
    """Discord 없이 실행하는 콘솔(CLI) 모드를 시작한다."""
    try:
        from baseball.console.console_app import ConsoleApp
    except ModuleNotFoundError as error:
        print(f"[오류] 필요한 모듈을 찾을 수 없다: {error.name}", file=sys.stderr)
        print("[안내] pip install -r requirements.txt 실행 여부를 확인한다.", file=sys.stderr)
        return

    app = ConsoleApp(stats_path=get_stats_path())
    app.run()


def switch_to_console(reason: str, guide: str) -> None:
    """봇을 실행할 수 없는 이유와 해결 방법을 안내한 뒤 콘솔 모드로 전환한다."""
    print(f"[안내] {reason}")
    print(f"[안내] {guide}")
    print("[안내] 콘솔 모드로 전환한다.")
    run_console_mode()


def run_bot_mode() -> None:
    """Discord 봇을 실행한다. 실행할 수 없는 환경이면 콘솔 모드로 전환한다."""
    try:
        import discord

        from baseball.view.commands import run_discord_bot
    except ModuleNotFoundError as error:
        switch_to_console(
            f"필요한 모듈을 찾을 수 없다: {error.name}",
            "pip install -r requirements.txt 를 실행하면 봇 모드를 쓸 수 있다.",
        )
        return

    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == TOKEN_PLACEHOLDER:
        switch_to_console(
            "DISCORD_TOKEN이 설정되지 않았다.",
            ".env.example을 복사해 .env를 만들고 봇 토큰을 입력하면 봇 모드를 쓸 수 있다.",
        )
        return

    guild_id_raw = os.getenv("TEST_GUILD_ID", "").strip()
    test_guild_id = int(guild_id_raw) if guild_id_raw.isdigit() else None
    if guild_id_raw and test_guild_id is None:
        print("[경고] TEST_GUILD_ID가 숫자가 아니어서 사용하지 않는다.")

    try:
        run_discord_bot(
            token=token,
            stats_path=get_stats_path(),
            test_guild_id=test_guild_id,
        )
    except discord.LoginFailure:
        switch_to_console(
            "DISCORD_TOKEN이 올바르지 않아 Discord에 로그인하지 못했다.",
            "Discord Developer Portal에서 토큰을 확인해 .env에 다시 입력한다.",
        )


def select_mode_interactive() -> str:
    """실행 인자가 없을 때 사용자에게 실행 모드를 입력받는다."""
    print("========================================")
    print("   숫자야구 게임 (Python 듀얼 모드)")
    print("========================================")
    print("1. 콘솔 모드 실행 (단독 플레이 및 테스트)")
    print("2. Discord 봇 실행 (온라인 서버 연동)")
    print("0. 종료")
    print("----------------------------------------")

    while True:
        choice = input("실행할 번호를 선택하세요 (1/2/0): ").strip()
        if choice in {"1", "2", "0"}:
            return choice
        print("[경고] 1, 2, 0 중 하나를 입력해야 한다.")


def main() -> None:
    """실행 환경을 확인하고 선택된 실행 모드로 프로그램을 시작한다."""
    if sys.version_info < MIN_PYTHON:
        required = ".".join(str(number) for number in MIN_PYTHON)
        current = sys.version.split()[0]
        print(f"[오류] Python {required} 이상이 필요하다. (현재 {current})", file=sys.stderr)
        return

    load_env_file()
    args = parse_args()

    if args.console:
        run_console_mode()
        return

    if args.bot:
        run_bot_mode()
        return

    choice = select_mode_interactive()
    if choice == "1":
        run_console_mode()
    elif choice == "2":
        run_bot_mode()
    else:
        print("프로그램을 종료한다.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        # 메뉴에서 Ctrl+C 또는 입력 종료(EOF)가 들어오면 오류 추적 없이 끝낸다.
        print("\n프로그램을 종료한다.")
