"""숫자야구 프로그램의 통합 실행 진입점 모듈.

커맨드라인 인자(--console, --bot) 또는 대화형 메뉴를 통해
단독 시연용 콘솔 모드와 Discord 봇 모드를 선택하여 실행한다.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv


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


def get_stats_path() -> Path:
    """환경변수에서 전적 CSV 파일 경로를 조회하여 반환한다."""
    raw_path = os.getenv("STATS_FILE_PATH", "stats.csv").strip()
    return Path(raw_path) if raw_path else Path("stats.csv")


def run_console_mode() -> None:
    """단독 시연 및 테스트용 콘솔(CLI) 모드를 실행한다."""
    try:
        from baseball.console.console_app import ConsoleApp
    except ModuleNotFoundError as error:
        print(f"[오류] 필요한 모듈을 찾을 수 없다: {error.name}", file=sys.stderr)
        print("[안내] pip install -r requirements.txt 실행 여부를 확인한다.", file=sys.stderr)
        return

    app = ConsoleApp(stats_path=get_stats_path())
    app.run()


def run_bot_mode() -> None:
    """환경변수를 검증한 뒤 Discord 봇 모드를 실행한다."""
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or token == "your_discord_bot_token_here":
        print("[오류] .env 파일에 유효한 DISCORD_TOKEN이 설정되지 않았다.", file=sys.stderr)
        print("[안내] .env.example을 복사해 .env를 생성한 뒤 토큰을 입력한다.", file=sys.stderr)
        return

    guild_id_raw = os.getenv("TEST_GUILD_ID", "").strip()
    test_guild_id = int(guild_id_raw) if guild_id_raw.isdigit() else None

    try:
        from baseball.view.commands import run_discord_bot
    except ModuleNotFoundError as error:
        print(f"[오류] 필요한 모듈을 찾을 수 없다: {error.name}", file=sys.stderr)
        print("[안내] pip install -r requirements.txt 실행 여부를 확인한다.", file=sys.stderr)
        return

    run_discord_bot(
        token=token,
        stats_path=get_stats_path(),
        test_guild_id=test_guild_id,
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
    """환경변수를 로드하고 선택된 실행 모드로 프로그램을 시작한다."""
    load_dotenv()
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
    main()
