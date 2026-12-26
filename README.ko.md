<div align="center">

# EDA Engineer Skill

**AI 에이전트에게 전자회로를 맡길 때 붙이는 한 장짜리 지침**

[![License: MIT + Commons Clause](https://img.shields.io/badge/license-MIT%20%2B%20Commons%20Clause-blue)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md-black)](.agents/skills/eda-engineer/SKILL.md)
[![Hosts](https://img.shields.io/badge/hosts-Claude%20Code%20%7C%20Codex-555)](#설치)

[스킬](.agents/skills/eda-engineer/SKILL.md) / [English](README.md)

</div>

`eda-engineer`는 AI 에이전트가 전자회로를 설계하고 KiCad 회로도, 기판, 주문 파일, 조립 안내서까지 만들 때 따르는 지침입니다.
프로그램은 들어 있지 않습니다. [SKILL.md](.agents/skills/eda-engineer/SKILL.md) 한 장이 전부입니다. 템플릿도 없어서 회로는 에이전트가 요청에 맞게 직접 설계합니다.

이전 버전은 [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer)의 `ai-eda` CLI를 실행하는 스킬이었습니다. 이제 그 프로그램은 설치하지 않아도 됩니다. 이전 버전은 [커밋 817e3ce](https://github.com/Yuchan-00/EDA_Engineer_Skill/tree/817e3ce)에 남아 있습니다.

## 무엇을 시키나

- **기기를 먼저 생각합니다.** 피아노라면 화음이 나야 하듯, 누구나 기대하는 것을 먼저 적습니다. 핵심 기대를 채우지 못하면 만들기 전에 묻고, 뺀 것은 이유와 함께 알려 줍니다.
- **기판이나 220 V가 걸린 일은 만들기 전에 한 번 묻습니다.** 쓰는 곳, 전원, 가진 부품, 납땜 경험을 한 메시지로 묻고, 답을 들으면 끝까지 만듭니다.
- **회로도는 읽기 쉽게 그립니다.** 모든 장이 A4이고, 첫 장은 블록도, 다음 장부터 교과서식 회로입니다.
- **살 수 있고 납땜할 수 있는 부품을 고릅니다.** 핀 번호와 정격은 기억이 아니라 데이터시트에서 가져옵니다.
- **도구로 확인합니다.** ngspice로 나쁜 조건까지 돌리고, KiCad의 ERC와 DRC를 봅니다. 확인하지 못한 것은 못 했다고 적습니다.
- **만들 수 있게 넘겨줍니다.** 살 것, 조립 순서, 처음 전원을 넣는 순서, 한계를 안내서 하나에 담습니다.

## 이렇게 그립니다

이 지침으로 일한 에이전트가 실제로 넘겨준 도면입니다. 위는 "555 타이머로 LED 깜빡이는 회로", 아래는 "RFID 카드로 열리는 도어락" 요청입니다.

| 1쪽: 블록도 | 2쪽: 교과서식 회로 |
|---|---|
| <img src="docs/blinker-1.png" alt="LED 깜빡이의 블록도: 전원, 시간 정하기, 555 타이머, LED"> | <img src="docs/blinker-2.png" alt="LED 깜빡이의 회로도: 건전지에서 LED까지 네 단계"> |
| <img src="docs/doorlock-1.png" alt="RFID 도어락의 블록도: 어댑터, 카드 리더, 아두이노, 잠금장치, 부저, 버튼"> | <img src="docs/doorlock-2.png" alt="RFID 도어락의 회로도: 여섯 단계"> |

## 설치

이 저장소를 받은 폴더에서 실행합니다. `../my-project`는 내 프로젝트 폴더로 바꾸세요.

Claude Code:

```bash
mkdir -p ../my-project/.claude/skills && cp -r .claude/skills/eda-engineer ../my-project/.claude/skills/
```

Codex, 그리고 Agent Skills를 읽는 다른 도구:

```bash
mkdir -p ../my-project/.agents/skills && cp -r .agents/skills/eda-engineer ../my-project/.agents/skills/
```

이전 버전을 설치해 둔 프로젝트라면 그 안의 `eda-engineer` 폴더를 먼저 지우고 복사하세요.

에이전트가 쓸 컴퓨터에 [KiCad 10](https://www.kicad.org/)과 [ngspice](https://ngspice.sourceforge.io/)가 있어야 합니다. 웹 검색이 되면 부품과 데이터시트를 직접 찾습니다.
그다음 평소 말로 부탁하면 됩니다. 예: "ESP32로 방 온습도 재서 핸드폰으로 보고 싶어요."
스킬을 확실히 쓰게 하려면 맨 앞에 이름을 붙입니다. Claude Code는 `/eda-engineer`, Codex는 `$eda-engineer`입니다.

## 시험 결과

2026년 12월, 같은 AI에게 같은 요청을 이 지침이 있을 때와 없을 때 한 번씩 맡겼습니다. 요청과 사용자의 답은 시험 전에 다른 AI가 써 두었습니다. 어느 쪽인지 모르는 채점자(역시 AI) 두 명이 파일을 열어 검사하고 10점 만점으로 채점했습니다.

| 요청 | 지침 있음 | 지침 없음 |
|---|---|---|
| 12 V 어댑터에 흰색 LED 10개 | 9.0 | 8.4 |
| 브리지 정류 회로의 리플 시뮬레이션 | 9.0 | 8.0 |
| ESP32-S3 개발보드와 주문 파일 | 8.1 | 8.5 |
| 배터리로 몇 달 가는 온습도 센서 | 7.2 | 8.1 |
| **네 건 평균** | **8.3** | **8.2** |
| 555 타이머 LED 깜빡이 | 8.5 | 8.7 |
| RFID 카드 도어락 | 9.0 | 8.5 |

- 결과 전체의 점수는 거의 같습니다. 확실히 나아진 것은 회로도입니다. 위의 네 건에서 도면만 보는 다른 채점자 두 명에게 읽기 쉬운 쪽을 고르게 하자 여덟 번 모두 이 지침 쪽이었습니다(회로 그림이 얼마나 읽기 쉬운지 매긴 점수는 평균 8.9 대 6.8).
- 기판을 새로 만드는 큰 일 두 건은 지침이 없는 쪽이 이겼습니다.
- 요청마다 한 번씩만 해 봤으므로 0.5점 안쪽의 차이는 우연일 수 있습니다. 실물로 만들어 본 것은 없습니다.
- 위의 네 건으로 시험한 뒤 규칙을 몇 줄 더했습니다. 아래 두 건이 지금 지침으로 한 시험입니다.

## 하지 않는 것

- 에이전트가 허락 없이 설치, 구매, 주문, 업로드를 하지 않습니다.
- 220 V, 그리고 60 V DC나 30 V AC를 넘는 전압은 직접 만드는 기판에 올리지 않습니다.
- 실물 시험이나 인증을 대신하지 않습니다. 만들기 전에 회로도와 주문 화면을 직접 한 번 더 보세요.

## 고치기

`.agents/skills/eda-engineer/`와 `.claude/skills/eda-engineer/`는 같은 내용이어야 합니다. 한쪽을 고치면 다른 쪽에도 복사하세요. CI는 두 폴더가 같은지, 스킬 머리말을 읽을 수 있는지, README가 링크한 저장소 안의 파일이 있는지만 검사합니다.

## 감사의 말

- [KiCad](https://www.kicad.org/) - 회로도, PCB, ERC, DRC, Gerber 출력 (GPL-3.0-or-later)
- [ngspice](https://ngspice.sourceforge.io/) - 회로 시뮬레이션 (라이선스는 그 프로젝트 참조)
- [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer) - 이 스킬의 이전 버전이 실행하던 `ai-eda` CLI (MIT + Commons Clause)
- [aklofas/kicad-happy](https://github.com/aklofas/kicad-happy), [fxp/ee-skills](https://github.com/fxp/ee-skills) - 구조와 방법의 참고로만 읽음, 파일 복사 없음 (MIT; [NOTICE](NOTICE) 참조)

## 라이선스

MIT License + Commons Clause([LICENSE](LICENSE), 영문이 우선): 무료로 사용·복제·수정·공유할 수 있고 자기 에이전트에 스킬을 불러와 써도 됩니다. 다만 이 소프트웨어 자체, 또는 그 가치가 주로 이 소프트웨어에서 나오는 제품·서비스는 별도 합의 없이 팔 수 없습니다. 소스 공개 소프트웨어이며 OSI 오픈 소스는 아닙니다. 이 레포는 Agent Skill이고 MCP 서버가 아닙니다. 제3자 목록에 올라온 것은 저자가 만든 것이 아닙니다.

Copyright (c) 2026 Yuchan ([github.com/Yuchan-00](https://github.com/Yuchan-00)).
