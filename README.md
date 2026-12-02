# 아리스 디스코드 봇

개인 서버용 이모지 확대, 사용량 통계, 아리스와의 짧은 대화를 제공합니다.

## Ubuntu에서 처음 실행하기

Python 3.10 이상과 venv를 준비합니다. 한국어 대사 카드용 글꼴은 Ubuntu에서 `apt install fonts-noto-cjk`로 설치합니다. 또는 `NanumGothic.ttf`를 `bot.py` 옆에 둡니다. 기존 봇과 다른 폴더에 설치합니다.

```sh
git clone --branch aris-rebuild https://github.com/cbc053/kei-discord-bot.git aris-bot
cd aris-bot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
mkdir -p data
```

1. WinSCP에서 `.env`를 열어 Discord 봇 토큰, OpenRouter 키와 모델 ID를 입력합니다. 첫 줄에 기존 봇의 토큰 값을 쓸 수 있습니다. 이 모델은 초기값으로 쓰입니다. Discord에서 봇 소유자가 `/모델`로 바꾼 값은 `data/openrouter-model.txt`에 저장됩니다.
2. 아리스 표정 ZIP에서 `hosted/`와 `bot_expressions.json`을 꺼내 `bot.py` 옆에 놓습니다. 매핑 파일의 상대 경로로 이미지를 찾습니다. 표정 파일 없이 시작하면 대사를 텍스트로 보냅니다.
3. 통계 백업 파일을 **첫 실행 전에** `data/aris-stats.db`로 올립니다. 새 파일을 올릴 때 봇은 정지 상태여야 합니다. 기존 봇이 백업 이후에도 사용되었다면 교체 직전 최종 집계를 반영합니다.
4. Discord 개발자 포털에서 Message Content Intent를 켭니다. 초대 범위는 bot, applications.commands이며 채널 보기, 메시지 보내기, 링크 첨부, 파일 첨부, 메시지 관리 권한을 부여합니다.
5. 같은 토큰의 기존 프로세스를 종료하고 `.venv/bin/python bot.py`로 실행합니다. nohup으로 운영하려면 대신 `nohup .venv/bin/python bot.py > bot.log 2>&1 &`를 사용합니다.

## 사용법

| 호출 | 동작 |
| --- | --- |
| /아리스야 내용 | 표정과 한두 문장을 한 장의 카드로 합쳐 답합니다. 멘션 또는 아리스 메시지에 대한 답장도 인식합니다. |
| /인기, /비인기 | 서버에 현재 등록된 이모지와 스티커의 사용 횟수를 봅니다. 반응으로 쓴 커스텀 이모지도 포함합니다. |
| /ai상태, /모델 | 봇 소유자가 OpenRouter 설정과 최근 요청 결과를 확인하고 모델을 변경합니다. |
| /통계초기화 | 서버 관리자가 확인하면 해당 서버 통계를 초기화합니다. |

커스텀 이모지 한 개만 보낸 메시지는 확대본을 먼저 올린 뒤 원본을 삭제합니다. 첨부물이나 답장이 있는 메시지는 보존합니다.

최근 대화는 서버·채널·사용자별 3왕복만 메모리에 보관합니다. 마지막 대화에서 15분이 지나면 다음 대화에 사용하지 않으며 재시작하면 모두 사라집니다. 최대 256개 대화를 보관합니다. 현재 발언과 최근 대화는 응답 생성을 위해 OpenRouter로 전달합니다. Discord에 보낸 메시지는 Discord 채널에 남습니다.

아리스 말투는 `prompt.txt`, 태그별 사용 조건과 파일은 `bot_expressions.json`에서 조정합니다. 키와 이미지, 사용 통계는 서버 폴더에서 관리합니다.

## 장기 기억과 검색

짧은 대화 기록과 별도로, 성공한 대화의 “난 공포 게임을 좋아해” 같은 한 문장에서 지정된 취향만 서버·사용자별로 저장합니다. 지원 주제는 preferences.py의 TOPICS에서 조정합니다. 같은 주제는 최신 취향으로 갱신하며 원문과 모델 대답은 장기 저장하지 않습니다. /기억 보기와 /기억 삭제는 본인만 사용할 수 있고 결과는 본인에게만 표시됩니다. 기억한 취향은 대화 요청에 포함됩니다.

웹 검색은 기본으로 켜져 있습니다. 도구 호출을 지원하는 모델에서 필요할 때 검색하며 추가 요금이 발생할 수 있습니다. 끄려면 .env에 OPENROUTER_WEB_SEARCH=false를 넣고 재시작합니다. /모델은 @preset/이름도 받습니다. 프리셋에는 사용할 모델을 지정하고 시스템 프롬프트는 비워 두세요.
