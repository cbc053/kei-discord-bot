# 케이 디스코드 봇 (Kei Discord Bot)

블루 아카이브 텐도 케이 페르소나 기반 디스코드 봇.

## 기능

- 커스텀 이모지 단독 전송 시 자동 고화질 확대 + 원본 메시지 삭제
- 이모지·스티커 사용량 통계 (`/인기`, `/비인기`)
- `/케이야` 짧은 대화 + 감정 태그 기반 반응 이미지
- 유저별 대화 기억 (자동 요약)
- OpenRouter / Gemini / OpenAI 호환 엔드포인트 전환

## 준비

1. Discord Developer Portal에서 봇 생성
   - Message Content Intent 활성화
   - 스코프: `bot` + `applications.commands`
   - 권한: 메시지 보기/보내기, 임베드, 메시지 관리, 파일 첨부
2. 같은 폴더에 `token.txt` 생성 후 봇 토큰 입력
3. AI 대화 사용 시 `openrouter.txt`에 OpenRouter API 키 입력
4. `prompt.txt`에 말투 설정 (기본 제공)

```powershell
py -m pip install -r requirements.txt
py bot.py
```

또는 `run.ps1` 실행.

## 주요 명령

| 명령 | 설명 |
|------|------|
| `/인기` | 이모지·스티커 사용량 TOP 10 |
| `/비인기` | 미사용·저조 사용 항목 |
| `/케이야 [말]` | 짧은 대화 + 반응 이미지 |
| `/통계초기화` | 집계 초기화 (관리자) |
| `/제공자` `/모델` `/엔드포인트` | AI 백엔드 전환 |

## 반응 이미지

`hosted/` 폴더 아래에 태그명으로 하위 폴더를 만들고 이미지를 넣습니다.

```
hosted/
  웃음/1.jpg
  화남/a.png
  shy/shy_1.png
```

폴더 이름이 태그입니다. 파일을 넣거나 지우면 재시작 없이 다음 대화부터 적용됩니다.

## 주의

- `token.txt`, `openrouter.txt` 등 키 파일은 `.gitignore`에 포함되어 있습니다.
- 이 저장소는 코드 공유용입니다. 실제 운영 시 키와 DB는 별도로 관리하세요.
