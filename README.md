# 숫자야구 (Discord 봇 + 콘솔)

1~9 중 서로 다른 숫자 3자리를 맞히는 숫자야구 게임이다. 같은 게임 로직을 Discord 봇과 콘솔 두 가지 화면으로 실행하고, 전적은 `stats.csv` 파일에 저장한다.

Discord 봇을 설정하지 않아도 콘솔 모드로 모든 게임 모드를 실행할 수 있다.

## 실행 환경

- Python 3.10 이상 (3.13에서 테스트했다)

| 라이브러리 | 사용 목적 |
|---|---|
| discord.py | Discord 봇, 슬래시 커맨드, 버튼, 입력창 |
| python-dotenv | `.env` 파일에서 봇 토큰 읽기 |
| matplotlib | 전적 승률 그래프 생성 |
| pytest | 단위 테스트 실행 |

## 설치

```
python -m venv .venv
.venv\Scripts\activate          (Windows)
source .venv/bin/activate       (macOS, Linux)
pip install -r requirements.txt
```

## 콘솔 모드 실행

```
python main.py --console
```

- 메뉴에서 1:1 PvP, 다인 PvP(3~5명), PvE, 전적 조회를 고른다.
- 닉네임은 1~10자이고 한 게임 안에서 겹칠 수 없다. 전적은 닉네임으로 집계한다.
- 비밀 숫자는 입력할 때 화면에 표시되지 않는다. IDE의 실행 창에서는 가려지지 않을 수 있으므로 터미널(명령 프롬프트, PowerShell)에서 실행한다.
- 턴마다 60초 안에 입력해야 한다. 60초를 넘겨 입력하면 시간 초과로 처리한다.
- 자기 차례에 `q` 또는 `기권`을 입력하면 확인을 거쳐 기권한다.
- 비밀 숫자 입력 중 `q` 또는 `취소`를 입력하거나 게임 중 Ctrl+C를 누르면 무효가 되고 전적에 남지 않는다.
- 전적 조회는 모드별 순위표를 출력하고, 승률 그래프를 `charts` 폴더에 PNG 파일로 저장한다.

게임 진행과 전적 저장은 외부 라이브러리 없이도 동작한다. 그래프 저장에만 matplotlib이 필요하다.

## Discord 봇 실행

1. [Discord Developer Portal](https://discord.com/developers/applications)에서 New Application으로 애플리케이션을 만든다.
2. Bot 메뉴에서 Reset Token을 눌러 토큰을 복사한다. Privileged Gateway Intents는 켜지 않아도 된다.
3. OAuth2 메뉴의 URL Generator에서 Scopes는 `bot`, `applications.commands`를 고르고, Bot Permissions는 View Channels, Send Messages, Embed Links, Attach Files를 고른다. 만들어진 주소로 들어가 봇을 서버에 초대한다.
4. `.env.example`을 복사해 `.env` 파일을 만들고 `DISCORD_TOKEN`에 토큰을 넣는다.
5. (선택) `TEST_GUILD_ID`에 서버 ID를 넣으면 명령어가 그 서버에 바로 등록된다. 비워 두면 전체 서버용으로 등록되고 표시되기까지 시간이 걸릴 수 있다. 서버 ID는 Discord 설정의 고급에서 개발자 모드를 켠 뒤 서버 이름을 우클릭해 복사한다.
6. 봇을 실행한다. 종료는 Ctrl+C이다.

```
python main.py --bot
```

토큰은 코드에 넣지 않는다. `.env` 파일은 `.gitignore`에 등록되어 저장소에 올라가지 않는다.

토큰이 없거나 틀리면, 또는 라이브러리가 설치되지 않았으면 안내 문구를 출력하고 콘솔 모드로 전환한다. 인자 없이 `python main.py`를 실행하면 모드를 고르는 메뉴가 나온다.

## Discord 명령어

| 명령어 | 설명 |
|---|---|
| `/숫자야구` | 모드를 골라 게임 로비를 연다 |
| `/전적` | 모드별 전적 순위와 승률 그래프를 본다 |
| `/도움말` | 규칙과 명령어 안내를 본다 |

- 로비는 방을 만든 사람만 시작하거나 취소할 수 있다. 5분 동안 조작이 없으면 자동으로 취소된다.
- 비밀 숫자는 본인에게만 보이는 입력창으로 정한다. 180초 안에 모두 정하지 않으면 무효가 된다.
- 한 채널에서는 게임을 하나만 진행할 수 있다.
- 봇을 종료하면 진행 중이던 게임은 무효가 된다.

## 게임 규칙

- 숫자와 자리가 모두 맞으면 스트라이크(S), 숫자만 맞으면 볼(B)이다. 하나도 맞지 않으면 `OUT!!`이다.
- **1:1 PvP**: 2명이 서로의 비밀 숫자를 번갈아 추측하고 먼저 맞히면 이긴다.
- **다인 PvP**: 3~5명이 상대를 지목해 추측한다. 숫자를 맞히면 그 상대가 탈락하고 마지막 1명이 우승한다.
- **PvE**: 컴퓨터의 숫자를 10회 안에 맞힌다. 실패하면 정답을 공개한다.
- 턴 제한 시간은 60초이고, 시간 초과는 기권과 같게 처리한다. PvE는 실패, 1:1은 상대 승리, 다인은 본인 탈락이다.
- 형식이 잘못된 입력은 턴, 시도 횟수, 남은 시간을 그대로 둔다.

## 전적 파일

- 게임이 정상 종료되면 프로젝트 폴더의 `stats.csv`에 자동으로 저장하고, 전적을 조회할 때 파일에서 다시 읽는다.
- 열은 `mode,player_key,name,plays,wins`이다. Discord 전적은 사용자 ID(`discord:<ID>`), 콘솔 전적은 닉네임(`console:<닉네임>`)으로 구분한다.
- `/전적`은 Discord 전적만, 콘솔 전적 조회는 콘솔 전적만 보여 준다.
- 순위는 승리 수, 승률, 이름 순으로 정한다.
- 형식이 잘못된 줄은 건너뛴다. 파일 전체를 읽을 수 없으면 `stats.csv.bak`으로 보존하고 새 파일에 기록한다.
- 저장 위치는 `.env`의 `STATS_FILE_PATH`로 바꿀 수 있다.

## 테스트

```
python -m pytest
```

테스트 159개가 게임 규칙, 전적 저장, 콘솔 진행, Discord 게임 제어와 화면 구성을 검증한다. Discord 서버에는 접속하지 않는다.

## 폴더 구조

```
NumberBaseballBot/
├── main.py              실행 진입점 (--console, --bot)
├── requirements.txt     필요한 라이브러리
├── .env.example         봇 토큰 설정 예시
├── baseball/
│   ├── model/           게임 규칙, 판정, 참가자, 세션
│   ├── stats/           stats.csv 저장·조회, 승률 그래프, 전적 기록
│   ├── controller/      Discord 게임 진행 제어, 턴 타이머
│   ├── console/         콘솔 화면
│   └── view/            Discord 화면 (명령어, 버튼, 입력창)
└── tests/               단위 테스트
```

게임 세션은 공통 흐름을 담은 `GameSession`을 `PveSession`과 `PvpSession`이 상속하고, `PvpSession`을 `DuelSession`과 `MultiSession`이 상속한다. 콘솔 화면과 Discord 화면은 같은 세션과 같은 전적 저장 코드를 쓴다.

## 문제 해결

| 증상 | 해결 |
|---|---|
| Discord에 명령어가 보이지 않는다 | `.env`의 `TEST_GUILD_ID`에 서버 ID를 넣고 봇을 다시 실행한다 |
| 봇 모드로 실행했는데 콘솔 모드가 뜬다 | 출력된 안내 문구를 보고 `.env`의 토큰이나 라이브러리 설치를 확인한다 |
| 그래프의 한글이 깨진다 | `assets/fonts` 폴더를 만들고 한글 글꼴 파일(.ttf, .otf)을 넣는다 |
| 비밀 숫자가 화면에 보인다 | IDE 실행 창 대신 터미널에서 실행한다 |
| 전적 저장에 실패했다는 경고가 뜬다 | 엑셀 등에서 `stats.csv`를 열어 두었으면 닫는다 |
