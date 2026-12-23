<div align="center">

# EDA Engineer Skill

**AI 에이전트를 위한 검증 우선 전자회로 설계**

[![License: MIT + Commons Clause](https://img.shields.io/badge/license-MIT%20%2B%20Commons%20Clause-blue)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md-black)](.agents/skills/eda-engineer/SKILL.md)
[![Hosts](https://img.shields.io/badge/hosts-Claude%20Code%20%7C%20Codex-555)](#지원-호스트)

[스킬](.agents/skills/eda-engineer/SKILL.md) / [파이프라인](.agents/skills/eda-engineer/references/pipeline.md) / [답변 키](.agents/skills/eda-engineer/references/answers.md) / [English](README.md)

</div>

`eda-engineer` 스킬은 AI 에이전트가 AI EDA Engineer 참고 시스템의 `ai-eda` CLI로 작은 전자회로를 설계·시뮬레이션·검사하게
합니다 — KiCad 회로도와 PCB, ngspice 시뮬레이션, ERC/DRC, BOM/CPL, 독립 검토까지. 모든 숫자에는 출처가 있고, 모든 판정은
도구가 내리며, "확인하지 못함"은 그 자체로 하나의 상태입니다.

## 빠른 시작

에이전트가 스킬을 읽는 폴더로 복사합니다:

```bash
# Claude Code
cp -r .claude/skills/eda-engineer <your-project>/.claude/skills/
# Codex (그리고 Agent Skills를 읽는 다른 호스트)
cp -r .agents/skills/eda-engineer <your-project>/.agents/skills/
```

- 스킬은 `ai-eda` CLI를 움직입니다. 먼저 [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer) 참고 시스템을 설치하세요([스킬이 기대하는 것](.agents/skills/eda-engineer/SKILL.md)).
- ERC / DRC에는 `kicad-cli`(KiCad 10 이상), SPICE에는 공유 ngspice 라이브러리가 필요합니다([자세히](.agents/skills/eda-engineer/references/pipeline.md)).
- CLI가 없을 때: [CLI 없이 하는 법](.agents/skills/eda-engineer/references/without-cli.md).

그다음 평소 말로 요청하면 됩니다 — "12 V를 5 V로 나누는 분배기 설계해 줘", "design a divider". 스킬이 실제로 실행하는 명령:

```bash
ai-eda new divider --dir ./divider --request "12 V to 5 V unloaded divider"
ai-eda run ./divider/ir.json --answer application="<용도>" --answer jurisdiction="<KR, EU 또는 US>" \
  --answer input_voltage="12 V" --answer output_voltage="5 V" --no-pdf      # 설계 표에서 멈춤
ai-eda run ./divider/ir.json --answer confirm_design=yes --no-pdf            # 사용자가 확인한 뒤에만
ai-eda stage-reports ./divider/ir.json && ai-eda report ./divider/ir.json
python <skill>/scripts/deliver.py ./divider --lang ko --blocks ./divider_blocks.json   # A4 회로도, PDF 보고서 두 개, zip 하나
```

회로의 용도와 판매·사용 지역은 에이전트가 사용자에게 묻습니다. 대신 채우지 않습니다. 에이전트가 직접 설계한 회로는 먼저
[scripts/precheck.py](.agents/skills/eda-engineer/scripts/precheck.py)로 점검합니다. 같은 시뮬레이션, ERC, DRC를 임시 폴더에서
돌려, 설계 표를 보여 드리기 전에 잘못을 고칩니다. 블록도와 세부 회로도의 바탕이 되는 블록 파일도 에이전트가 씁니다.

## 예상 결과와 한계

- 오프라인 실행이 잘 끝나도 대부분의 단계는 PASS가 아니라 NOT_VERIFIED입니다. 위의 분배기 예는 SPICE, ERC, DRC, 보드가 PASS이고 19단계 중 12단계가 NOT_VERIFIED입니다. 실패했다는 뜻이 아니라 부품, 데이터시트, 규제의 증거를 확인하지 않았다는 뜻입니다.
- RELEASE는 어떤 설계에서도 `not releasable`입니다. 이 시스템은 규제 적합성을 판정하지 않습니다. zip은 직접 검토할 자료이지 주문 승인이 아닙니다.
- 부품 번호를 직접 고르지 않으면 BOM에 제조사 부품 번호가 없습니다.
- 시뮬레이션 PASS는 목표값과 비교한 결과입니다. 목표값은 대부분 에이전트가 정하며, 부품 공칭값과 한 온도에서만 봅니다. 일반 모델을 쓰면 회로 구조가 동작한다는 뜻이지 고른 부품의 성능이 확인된 것은 아닙니다.
- 에이전트가 설계하는 회로에는 유닛이 하나이고 미연결(NC) 핀이 없는 KiCad 심볼만 쓸 수 있습니다(이중·사중 연산증폭기와 일부 레귤레이터 불가). 만든 뒤에 회로를 바꾸려면 새 프로젝트를 만들고 다시 확인해야 합니다.
- 에이전트가 직접 설계한 보드는 보통 IC의 작은 부품을 그 IC 가까이에 놓고, 4 cm² 이상이면 M3 고정 구멍 네 개(H1~H4)를 넣습니다. 일반 템플릿의 보드는 어느 부품이 어느 핀의 것인지 모르는 도구의 기본 배치를 따릅니다. 만든 뒤에는 사용자가 KiCad에서만 부품을 옮길 수 있습니다. 이때는 zip을 푼 프로젝트에서 작업하세요. 프로젝트 폴더의 보드는 다음 `ai-eda run`이 아무 말 없이 다시 써서 고친 내용이 사라집니다.
- 보드는 낮은 전압과 작은 전류용입니다. 전압과 전류가 얼마든 모든 넷의 간격은 0.25 mm, 배선 폭은 0.4 mm(약 1.2 A)입니다. 패드 간격이 1 mm보다 좁은 부품이 있는 보드에서는 0.2 mm와 0.25 mm(약 0.9 A)입니다. 이것과 레귤레이터의 발열을 보는 검사는 없습니다. 에이전트는 콘센트 전원 같은 위험한 전압을 보드에 넣지 않고, 발열을 어림해 알려 주고, KiCad에서 넓혀야 할 배선을 알려 줍니다.
- 가격을 좌우하는 동박 층수와 비아 종류는 도구가 정하고, 에이전트가 그 결과를 알려 드립니다. 도구는 USB 소켓, 잭, 나사 단자가 어느 쪽으로 열리는지도 모릅니다. 그래서 에이전트가 확인을 받기 전에 바깥쪽으로 돌려 놓으며, 이 보드에는 고정 구멍이 들어가지 않습니다. USB 소켓은 주문하기 전에 보드 끝을 소켓 앞면까지 더 안으로 옮겨야 합니다(대부분 0.5~2 mm). KiCad에서 직접 하거나, 에이전트에게 사본에서 해 달라고 하면 됩니다. zip에는 옮기기 전의 보드가 들어 있습니다. 주문하기 전에 보드 그림을 직접 보세요.
- A4 회로도의 배치는 프로그램이 찾은 것이며, 한 장에는 부품이 26개까지 들어갑니다. 연결은 검사한 설계와 비교하지만, 읽기 좋은지를 판정하는 도구는 없습니다. 에이전트가 모든 시트를 눈으로 확인하고, 사용자는 KiCad에서 부품과 배선을 직접 옮길 수 있습니다.
- 주문하기 전에 다이오드, 트랜지스터, IC의 핀 배치를 데이터시트와 직접 비교하세요. 어느 단계도 대신 확인하지 않습니다. 데이터시트가 없으면 에이전트는 데이터시트를 요청하거나, KiCad 라이브러리의 핀 번호로 진행할지 사용자에게 묻고, 그 핀은 확인하지 않은 것으로 표시합니다.

## 설명

- 요구사항에서 KiCad 프로젝트까지, 확인 한 번: 에이전트가 회로를 직접 설계해 설계 파일(`ai-eda run --design FILE.json`)로 쓰고, 요청 전체에 맞는 템플릿이 있을 때만 템플릿을 씁니다. 어느 쪽이든 표로 보여 주고, 확인하기 전에는 설계에 아무것도 넣지 않습니다. 설계 파일은 그 표를 보여 주기 전에 시뮬레이션과 검사를 거칩니다.
- 읽기 위한 회로도, 모두 A4: 첫 시트(main)는 블록도이고, 뒤의 시트에는 세부 회로를 교과서 방식으로 그립니다(입력은 왼쪽, 출력은 오른쪽, 전원은 위, 접지는 아래). 스킬이 검사를 마친 설계를 KiCad 프로젝트로 다시 그리며, KiCad로 비교해 부품과 연결이 같고 ERC와 DRC에서 새 지적이 없을 때만 전달합니다.
- `ai-eda`의 회로도 설정은 사용자의 것: 스킬은 `topology.schematic_layout`을 쓰지 않습니다. 검사는 도구가 그린 시트를 대상으로 하며, 이 시트는 도구의 기본값이나 사용자가 고른 방식대로 그려집니다.
- 살 수 있는 부품값: 저항·커패시터·인덕터는 IEC 60063 E 계열 값으로 놓고 그 값으로 회로를 판정합니다.
- 기대값을 적은 ngspice 시뮬레이션, 보고서에 파형.
- ERC와 DRC는 모델이 아니라 `kicad-cli`가 판정합니다.
- 참고 시스템의 결정론적 배치·배선, 모든 트랙과 비아를 그 규칙까지 추적.
- 결과 전달: 요약 보고서와 상세 보고서(PDF, 한국어 또는 영어), KiCad 프로젝트(A4 회로도. 검사를 받은 원본 파일은 `ai-eda/` 폴더에 있음)·Gerber·드릴·BOM·CPL·보고서를 묶은 zip 하나.
- 넘지 않는 선: 에이전트가 스스로 설치·구매·업로드·푸시하지 않음, 사용자 대신 설계를 확인하지 않음, 부품 사실은 기억이 아니라 제조사 데이터시트에서.

## 지원 호스트

| 호스트 | 스킬 폴더 | 비고 |
|---|---|---|
| Claude Code | `.claude/skills/eda-engineer/` | `.agents` 폴더와 바이트 동일한 사본 |
| Codex | `.agents/skills/eda-engineer/` | Codex 전용 메타데이터 `agents/openai.yaml` |
| 그 밖의 Agent Skills 호스트 | `.agents/skills/eda-engineer/` | 설명문으로 `SKILL.md`를 불러옴 |

## 문서

#### 스킬

- [SKILL.md](.agents/skills/eda-engineer/SKILL.md) - 에이전트가 할 수 있는 것과 없는 것, 기본 흐름
- [references/pipeline.md](.agents/skills/eda-engineer/references/pipeline.md) - 단계, 상태, 종료 코드, 외부 행위
- [references/answers.md](.agents/skills/eda-engineer/references/answers.md) - `--answer` 답변 키
- [references/design-file.md](.agents/skills/eda-engineer/references/design-file.md) - 에이전트가 쓰는 설계 파일: 사전 점검, 실측한 완전한 예제, 핀 순서, 시뮬레이션 문법, 부품 배치
- [references/drawing.md](.agents/skills/eda-engineer/references/drawing.md) - A4 회로도의 바탕이 되는 블록 파일, 시트에서 확인할 것
- [references/without-cli.md](.agents/skills/eda-engineer/references/without-cli.md) - CLI 없이 할 일
- [scripts/precheck.py](.agents/skills/eda-engineer/scripts/precheck.py) - 사용자가 확인하기 전에 설계 파일을 시뮬레이션, ERC, DRC로 점검
- [scripts/draw_schematic.py](.agents/skills/eda-engineer/scripts/draw_schematic.py) - A4 회로도를 그린 뒤 검사를 마친 회로도와 비교. [sheet_layout.py](.agents/skills/eda-engineer/scripts/sheet_layout.py)는 부품과 배선의 자리를 정하고, [block_diagram.py](.agents/skills/eda-engineer/scripts/block_diagram.py)는 첫 시트의 블록도를 그립니다
- [scripts/deliver.py](.agents/skills/eda-engineer/scripts/deliver.py) - 실행 끝의 A4 회로도, 보고서, zip

#### 도구

- [tools/check_skill_portable.py](tools/check_skill_portable.py) - 이식성 검사(`--sync`가 `.claude` 사본을 맞춤)
- [tools/check_report.py](tools/check_report.py) - 보고서에 약속한 절 제목이 있는지 검사
- [tests/](tests/) - 도구와 `precheck.py`, `draw_schematic.py`, `deliver.py`의 테스트(`python -m unittest discover -s tests`, 표준 라이브러리만; `pytest`도 됨). 실제 `ai-eda`와 KiCad를 쓰는 테스트는 `ai-eda`가 설치되지 않은 곳(CI 포함)에서는 건너뜁니다
- [tests/test_contract.py](tests/test_contract.py) - 스킬이 적은 사실(외부 행동, 단계, LLM 제공자, 확인 단어, 하위 명령, 플래그, 템플릿, 설계 파일 예제의 키와 신호원·해석·리덕션 파라미터 표, 소자, `deliver.py`가 다시 쓰는 그림 제목, `precheck.py`가 부르는 것)을 AI EDA Engineer 체크아웃과 대조: `AI_EDA_ENGINEER_SRC=<체크아웃> python -m unittest tests.test_contract`
- [.github/workflows/ci.yml](.github/workflows/ci.yml) - CI(PR과 `main` 푸시에서 돕니다): Python 3.8~3.13(Linux)과 3.12(Windows, macOS)에서 테스트, `references/pipeline.md`에 적힌 참고 시스템 커밋과의 대조 테스트

## 기여

- `.agents/skills/eda-engineer/`와 `.claude/skills/eda-engineer/`를 같게 유지하세요: `python tools/check_skill_portable.py --sync`.
- "측정함"이라는 주장에는 명령·버전·결과의 기록이 있어야 합니다.
- 부품 사실(핀 배치, 핀 기능, 정격)은 기억이 아니라 제조사 데이터시트에서 읽고 출처를 적습니다.
- 테스트를 통과시키려고 허용 오차를 넓히지 않습니다.
- 더 새로운 AI EDA Engineer에서 읽은 사실을 반영할 때는 `references/pipeline.md` 맨 위의 커밋과 CI 워크플로의 `AI_EDA_ENGINEER_COMMIT`을 함께 바꾸고, `tests/test_contract.py`가 통과하게 하세요.

## 감사의 말

- [AI EDA Engineer](https://github.com/Yuchan-00/AI_EDA_Engineer) 참고 시스템 - 스킬이 움직이는 `ai-eda` CLI (MIT + Commons Clause)
- [KiCad](https://www.kicad.org/) - 회로도, PCB, ERC, DRC, Gerber 출력, 외부 도구로 실행 (GPL-3.0-or-later)
- [ngspice](https://ngspice.sourceforge.io/) - 회로 시뮬레이션, 공유 라이브러리로 불러옴 (라이선스는 그 프로젝트 참조)
- [aklofas/kicad-happy](https://github.com/aklofas/kicad-happy), [fxp/ee-skills](https://github.com/fxp/ee-skills) - 구조와 방법의 참고로만 읽음, 파일 복사 없음 (MIT; [NOTICE](NOTICE) 참조)

## 라이선스

MIT License + Commons Clause([LICENSE](LICENSE), 영문이 우선): 무료로 사용·복제·수정·공유할 수 있고 자기 에이전트에 스킬을 불러와 써도 됩니다. 다만 이 소프트웨어 자체, 또는 그 가치가 주로 이 소프트웨어에서 나오는 제품·서비스는 별도 합의 없이 팔 수 없습니다. 소스 공개 소프트웨어이며 OSI 오픈 소스는 아닙니다. 이 레포는 Agent Skill이고 MCP 서버가 아닙니다. 제3자 목록에 올라온 것은 저자가 만든 것이 아닙니다.

Copyright (c) 2026 Yuchan ([github.com/Yuchan-00](https://github.com/Yuchan-00)).
