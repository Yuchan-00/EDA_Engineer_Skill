# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""Deliverables of a finished ai-eda project: two PDF reports and one zip, in Korean or English.

    python deliver.py <project folder or its ir.json> [--lang ko|en] [--blocks FILE.json]

Reads what the pipeline wrote (ir.json, pipeline.json, bom.csv, reports/, report.html, the KiCad files) and writes,
in <project>/deliverables/:

* schematic/ - the KiCad project to open: the schematic drawn again on A4 sheets (draw_schematic.py), the main one a block
  diagram, then the circuits, with the checked board and a PDF of the sheets. --blocks names the division into blocks
  (references/drawing.md); without it that of the last drawing is taken, else one is guessed.
* the summary report (주요결과_보고서 / summary_report: .html, .pdf) - the main results on a few pages: an overview,
  the parts list, the schematic, the simulation results, the PCB, and what this run did not verify.
* the detailed report (상세_보고서 / detailed_report: .html, .pdf) - every stage with its full message, the
  requirements with their sources, then the pipeline's own reports bound with a table of contents: the four Korean
  stage reports (--lang ko) or the English design report `ai-eda report` writes (--lang en).
* <name>_deliverables.zip - the project, reports, referenced evidence, sources, 3D exports, README and delivery-index.json.

Rules this script keeps (the skill's): it reads and copies - every status, number and message is the pipeline's
own, taken from ir.json / pipeline.json and never re-judged; a stage that is NOT_VERIFIED or FAIL is printed as
such on the first page and in the zip's README. It runs two local programs with list arguments (kicad-cli to
draw, a Chromium-family browser to print - its throwaway profile is made inside deliverables/ and removed), opens no
network connection, and writes only inside the project folder. The zip carries the pipeline's own records, which hold
the absolute folder paths of this computer; the README says so.
Without kicad-cli the pictures are left out; without a browser the .html files are written and the PDFs are not.

Exit codes: 0 written (the README says what did not pass); 1 the project has no board yet, or pipeline.json records no
stage outcome; 2 usage error, a project id that is not a plain name, records not shaped as ai-eda writes them, an output
folder that is a link, or a file could not be read, written or replaced. Python 3.8 or newer (checked in CI on 3.8 to 3.13),
standard library only.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import errno
import glob
import hashlib
import html
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

OUT_DIR = "deliverables"
SHEETS = "schematic"  # in OUT_DIR: the KiCad project with the schematic on A4 sheets
RECORD = "ai-eda"  # in the zip: the schematic and the board as ai-eda wrote and checked them, when the project on top is the one of SHEETS
STAGE_REPORTS = ("01_이론_보고서", "02_부품선정_보고서", "03_회로_보고서", "04_최종_보고서")
BROWSER_NAMES = ("msedge", "google-chrome", "google-chrome-stable", "chrome", "chromium", "chromium-browser")
BROWSER_SUFFIXES = ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")
PRINT_FLAGS = (
    "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run", "--disable-extensions", "--disable-background-networking",
    "--disable-component-update", "--disable-sync", "--disable-breakpad", "--password-store=basic", "--use-mock-keychain",
    "--no-pdf-header-footer", "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND",
)
OK_STATUSES = ("PASS", "NOT_APPLICABLE")

#: every sentence the two reports and the zip's README.txt print, per language (the pipeline's own messages, and what a program answered, are copied as they are: English)
TEXT: dict[str, dict[str, str]] = {
    "ko": {
        "summary_stem": "주요결과_보고서", "detail_stem": "상세_보고서", "summary_title": "주요 결과물 보고서", "detail_title": "상세 보고서",
        "copied": "이 보고서는 파이프라인이 기록한 값(ir.json, pipeline.json)을 옮겨 적은 것이며 새로 판정하지 않습니다. 단계별 메시지 전문과 검사별 내용은 상세 보고서에 있습니다.",
        "created": "생성", "none": "기록 없음", "release_note": "기록된 단계 {k}개 중 PASS가 아닌 단계 {n}개는 이 실행이 검증하지 않았거나 실패한 것입니다(마지막 절).",
        "h_overview": "한눈에 보기", "h_bom": "부품 목록 (BOM)", "h_sch": "회로도", "h_sim": "시뮬레이션 결과", "h_pcb": "PCB", "h_open": "통과하지 못한 단계 (실패·미검증)",
        "item": "항목", "content": "내용", "design": "설계", "parts": "부품", "parts_n": "{n}행 (bom.csv의 MPN 칸이 NOT_VERIFIED인 행 {u}개)", "sim": "시뮬레이션", "sim_n": "기대값 {n}개 중 PASS {p}개",
        "requirements": "요구사항", "value": "값", "stage": "단계", "status": "상태", "message": "메시지", "source": "출처", "stages": "단계 상태",
        "bom_note": "bom.csv {n}행. MPN 칸이 NOT_VERIFIED인 행 {u}개, Manufacturer 칸이 NOT_VERIFIED인 행 {m}개(파이프라인이 그 부품의 제조사·부품 번호를 확인하지 않았다는 표시).",
        "no_bom": "bom.csv가 없습니다(제조 출력 단계에 도달하지 못함).", "bad_bom": "bom.csv에서 부품 표를 읽지 못했습니다(파이프라인이 쓴 쉼표 구분 표의 MPN 열이 없음). 파일을 직접 여십시오.", "no_sch": "회로도 그림 없음: kicad-cli를 찾지 못했거나 회로도 파일이 없습니다. KiCad로 .kicad_sch 파일을 여십시오.",
        "sch_intro": "회로도는 A4 {n}장입니다. 첫 장은 전체 블록도이고, 그 뒤는 세부 회로입니다. KiCad에서 열 파일은 zip 맨 위의 {name}.kicad_pro이며, 같은 그림이 그 옆의 {name}_schematic.pdf에 있습니다(프로젝트 폴더에서는 둘 다 {folder}/ 안에 있습니다).",
        "sch_same": "검사를 거친 회로도(zip의 ai-eda/{name}.kicad_sch)를 읽기 쉽게 다시 그린 것입니다. KiCad 넷리스트로 비교해 부품과 연결이 같고, KiCad 규칙 검사(ERC와 보드의 DRC)에서 원래 파일에 없던 지적이 나오지 않은 것만 싣습니다.",
        "sheet": "장", "sheet_title": "제목", "file": "파일",
        "drawn": "KiCad가 그린", "spice_stage": "SPICE 단계", "exp": "기대값", "what": "분석: 벡터 (축약)", "nominal": "기준값", "measured": "측정값", "verdict": "판정", "verifies": "검증하는 요구사항",
        "no_exp": "시뮬레이션 기대값이 없습니다.", "other_checks": "계산·부품 적합성 검사", "check": "검사", "see_detail": "단계별 메시지 전문과 검사별 내용은 상세 보고서에 있습니다.",
        "layers": "층", "placed": "부품 배치 수", "tracks": "트랙 / 비아", "pcb_compile": "PCB 컴파일", "mfg": "제조 출력", "gerbers": "Gerber·드릴 파일", "nofile": "없음",
        "width": "배선 폭과 견디는 전류",
        "width_note": "{w} mm에 약 {a} A (IPC-2221 식, 바깥층 35 µm 동박, 온도 상승 10 °C). 더 큰 전류가 흐르는 배선은 넓힌 뒤 주문하십시오. 이것을 검사하는 단계는 없습니다.",
        "top": "앞면: F.Cu, F.Silkscreen, 외곽선", "bottom": "뒷면: B.Cu, B.Silkscreen, 외곽선 (뒤집어 본 그림)", "no_board_pic": "보드 그림 없음: kicad-cli를 찾지 못했거나 보드 파일이 없습니다.",
        "all_pass": "모든 단계가 PASS 또는 NOT_APPLICABLE입니다.", "latest": "검사별 최신 결과", "reason": "뜻과 할 일 / 도구의 메시지 (영어, 줄임)",
        "detail_intro": "단계별 결과와 요구사항 전문, 그리고 파이프라인이 쓴 보고서 {n}개를 한 문서로 묶었습니다. 파이프라인 보고서의 내용은 고치지 않았습니다.", "toc": "목차",
        "ch_stages": "단계별 결과 (메시지 전문)", "ch_reqs": "요구사항과 출처", "missing_reports": "다음 파이프라인 보고서가 없어 묶지 못했습니다(먼저 `ai-eda stage-reports <ir.json>` 실행):",
        "h_net": "넷 분석", "net": "넷", "kind": "종류", "net_class": "클래스", "pins": "연결된 핀", "segments": "배선 조각", "length": "동박 길이 (mm)", "vias": "비아", "on_layers": "층",
        "net_note": "넷 {n}개: 배선된 넷 {r}개, 핀이 둘 이상인데 배선 조각이 없는 넷 {u}개. 길이는 IR에 기록된 트랙 조각의 길이를 더한 값입니다(판정 아님).",
        "net_more": "긴 순서로 {k}개만 실었습니다. 전체 {n}개는 상세 보고서의 넷 분석 장에 있습니다.", "ch_nets": "넷 분석 (전체)",
        "calculated": "이 판정은 회로를 모델로 계산한 값에 대한 것이며, 실제 부품을 재어 본 것이 아닙니다. 부품값은 모두 기준값이고 온도는 {c} °C 하나입니다(허용오차와 다른 온도는 계산하지 않음).",
        "models": "계산에 쓴 모델 (설계에 적힌 설명)", "excluded": "계산에 넣지 않은 부품: {refs}.",
        "wave": "시뮬레이션 파형", "wave_cap": "해석 {a} — ngspice 결과 파일 {f} ({n}점{s})에서 그린 것. 그림은 값을 다시 계산하지 않습니다.", "wave_stride": ", {k}점 묶음마다 첫 점과 가장 낮은 점, 가장 높은 점만 표시", "wave_some": " 벡터 {m}개 중 {d}개만 그렸습니다.",
        "no_raw": "해석 {a}: 읽을 수 있는 결과 파일 {f}이(가) 없어 파형을 그리지 못했습니다. 시뮬레이션의 판정은 위 SPICE 단계의 상태를 보십시오.",
        "op_note": "해석 {a}의 결과는 한 점이라 파형이 없습니다.{rest} 결과 파일 {f}의 값:", "op_some": " (벡터 {m}개 중 {d}개)", "op_rest": " 전원과 신호가 모두 처음 값일 때의 정지 상태입니다.", "vector": "벡터", "x_time": "시간", "x_freq": "주파수", "x_sweep": "스윕",
        "borrowed": "아래 그림은 파이프라인 보고서 {f}의 그림을 그대로 옮긴 것입니다(상세 보고서에도 같은 그림이 있습니다).", "net_chart": "넷별 동박 길이",
        "net_chart_cap": "넷별 동박 길이 (mm): IR에 기록된 트랙 조각 길이의 합, 긴 순서로 {k}개.",
        "stopped": "실행이 끝까지 가지 않았습니다", "left_out": "설계에서 뺀 요구사항 (사용자 결정)", "older": "마지막 실행보다 오래된 보고서(다시 만들지 않음)",
        "edited": "검사한 뒤에 바뀐 파일이 있습니다: {f}. PASS를 포함한 모든 상태는 파이프라인이 기록한 파일에 대한 것이고, 지금 들어 있는 파일은 검사되지 않았습니다. `ai-eda run`은 이 파일들을 ir.json에서 다시 만들어 직접 고친 내용을 지웁니다. 먼저 사본을 남기고, 고친 파일은 그대로 kicad-cli(erc, drc)로 검사하십시오.", "gone": "없어짐",
        "unknown": "검사한 파일과 같은지 비교하지 못한 것이 있습니다(기록된 위치가 이 폴더가 아님): {f}.", "old_raw": "해석 {a}: 결과 파일 {f}은(는) 마지막 실행이 만든 것이 아닙니다(마지막 SPICE 결과가 가리키는 파일이 아님). 아래는 그 이전 실행의 값입니다.", "added": "검사한 실행이 만든 파일이 아님",
        "c_project": "프로젝트", "c_created": "설계 생성일", "c_issued": "보고서 작성일", "c_tool": "생성 도구", "c_verdict": "판정 (RELEASE)",
        "c_foot": "이 문서는 ai-eda 파이프라인의 기록(ir.json, pipeline.json)에서 자동으로 만들어졌습니다. 상태와 수치는 파이프라인이 기록한 그대로이며, 이 문서가 새로 판정한 것은 없습니다.",
        "from_file": "부품과 회로 값에 붙은 '사용자 요구사항'(user_requirement)이라는 출처는, 사용자가 표로 확인한 설계 파일에 그 값이 있다는 뜻입니다. 사용자가 직접 정한 값이라는 뜻은 아닙니다.",
        "r_title": "{name} - ai-eda 파이프라인 결과물", "r_open": "KiCad 10으로 여십시오: {name}.kicad_pro",
        "r_sheets": "회로도의 첫 시트는 전체 블록도이고, 그 뒤 {n}장은 세부 회로입니다. 모두 A4이며, 같은 그림이 {name}_schematic.pdf에 있습니다.\n"
                    "{record}/ 폴더는 도구가 직접 쓴 회로도(한 장)와 보드입니다. 아래의 단계별 결과는 이 파일들을 검사한 것이라 기록으로 넣었습니다. 부품과 연결, 배선은 위 프로젝트와 같으니 보거나 고칠 때는 위 프로젝트만 쓰십시오.", "r_stages": "단계별 결과 (pipeline.json에서 옮긴 것이며, 제작 승인이 아닙니다):",
        "mismatch": "파이프라인 기록과 설계 기록이 맞지 않습니다(PIPELINE/IR HASH MISMATCH): pipeline.json에 적힌 ir_file_sha256이 지금의 ir.json과 다릅니다. 단계별 결과는 지금의 ir.json에 대한 것이 아닙니다.",
        "s_aborted": "{stage} 단계에서 중단되었습니다({why}). 그 뒤의 단계는 실행되지 않았습니다", "s_blocked": "{stage} 단계에서 꼭 필요한 질문에 답이 없어 멈췄습니다. 그 뒤의 단계는 실행되지 않았습니다",
        "s_short": "{stage} 단계까지만 실행되었습니다. 그 뒤의 단계는 실행되지 않았습니다",
        "n_stopped": "실행이 끝까지 가지 않았습니다: {why}. 폴더에 이전 실행의 파일이 남아 있을 수 있으며, 그것은 이번 실행의 결과가 아닙니다.",
        "n_moved": "pipeline.json은 다른 ir.json({path})에 대한 기록입니다. 폴더를 복사했거나 옮긴 것입니다. `ai-eda relocate`와 `ai-eda run`을 실행하면 이 프로젝트의 기록이 됩니다{keep}.",
        "keep": "(바뀐 파일의 사본을 먼저 남기십시오. 실행하면 그 파일을 다시 씁니다)",
        "n_no_pictures": "그림을 그리지 못했습니다. kicad-cli를 찾지 못했거나(KICAD_CLI로 지정) 내보내기에 실패했습니다. KiCad 파일을 직접 여십시오.",
        "n_not_redrawn": "회로도를 A4 블록도와 세부 회로로 다시 그리지 못해, 도구가 그린 회로도를 그대로 실었습니다: {why}{old}",
        "n_old_sheets": " (deliverables/schematic/에 있는 것은 이전에 그린 회로도입니다.)",
        "n_kept": "deliverables/schematic/의 파일을 직접 고치신 것이 있어, 그 폴더를 {folder}/로 옮겨 두고 새로 그렸습니다. 이 zip에는 고치신 내용이 없습니다.",
        "n_missing": "상세 보고서에 묶지 못한 보고서(없음): {f}. 먼저 {command} 명령을 실행하십시오.",
        "n_older": "마지막 실행보다 오래된 채로 묶은 보고서: {f}. `ai-eda stage-reports <ir.json>` / `ai-eda report <ir.json>` 명령을 실행하면 다시 만들어집니다.",
        "n_no_pdf": "{stem}.pdf를 만들지 못했습니다: {why}. 같은 내용의 .html 파일이 있습니다.", "no_browser": "Chrome이나 Edge 같은 Chromium 계열 브라우저를 찾지 못했습니다(AI_EDA_BROWSER로 지정)",
        # what a stage that did not pass means for the reader, and what to do; whether it failed or was not verified is in its status
        "w_requirement_analysis": "요구사항은 답으로 받은 값만 기록했습니다. 첫 절의 요구사항이 원하신 것과 같은지 보십시오.",
        "w_missing_information": "빠뜨린 조건이 있는지는 검토하지 않았습니다. 꼭 필요한 조건이 첫 절의 요구사항에 모두 있는지 보십시오.",
        "w_regulatory_research": "법규와 인증은 판단하지 않았습니다. 팔거나 남에게 줄 제품이면 따로 확인하십시오.",
        "w_architecture": "회로 구성은 사용자가 표를 보고 확인하는 것입니다. 이 단계가 옳다고 판정한 것은 아닙니다.",
        "w_component_selection": "실제 부품 번호와 데이터시트를 모두 확인하지는 못했습니다. 주문 전에 품번, 핀 배치, 정격을 데이터시트와 대조하십시오.",
        "w_placement": "배치와 배선이 쓰기에 알맞은지는 판정하지 않았습니다. 커넥터가 열리는 방향을 그림에서 보고, 배선에 흐르는 전류를 PCB 절의 '배선 폭과 견디는 전류'와 비교하십시오. 보드를 고쳤으면 고친 보드에서 새로 뽑은 Gerber로 주문하십시오.",
        "w_fab_capability": "기판 업체가 만들 수 있는 최소 폭, 간격, 구멍과 비교하지 못했습니다. 주문할 업체의 값과 비교하십시오.",
        "w_ir_build": "설계 기록 자체의 점검 가운데 통과하지 못했거나 확인하지 못한 항목이 있습니다. 항목은 상세 보고서에 있습니다.",
        "w_calculation": "부품값을 계산식으로 다시 맞춰 보지 못했거나 맞지 않습니다. 이 값들의 근거는 시뮬레이션뿐입니다.",
        "w_spice": "시뮬레이션을 통과하지 못했거나 하지 못했습니다. 회로가 원하는 대로 동작한다는 근거가 없으니 이 상태로 주문하지 마십시오.",
        "w_schematic": "회로도 파일을 만들지 못했거나 확인하지 못했습니다. 이 상태로 주문하지 마십시오.",
        "w_erc": "회로도의 규칙 검사(ERC)를 통과하지 못했거나 하지 못했습니다. 이 상태로 주문하지 마십시오.",
        "w_pcb": "보드 파일을 만들지 못했거나 확인하지 못했습니다. 이 상태로 주문하지 마십시오.",
        "w_drc": "보드의 규칙 검사(DRC)를 통과하지 못했거나 하지 못했습니다. 이 상태로 주문하지 마십시오.",
        "w_manufacturability": "이 보드를 만들 수 있는지를 기판 업체의 기준과 비교하지 못했습니다. 주문할 업체에 확인하십시오.",
        "w_manufacturing_outputs": "제작용 파일(Gerber, 드릴, BOM)이 모두 만들어지거나 확인되지는 않았습니다. 이 상태로 주문하지 마십시오.",
        "w_independent_review": "단계들의 결과를 서로 맞춰 보는 검토입니다. 확인하지 못했거나 맞지 않는 항목이 남아 있습니다.",
        "w_repair": "자동으로 고치는 단계입니다. 고칠 것이 없었거나, 고치지 못한 것이 남아 있습니다.",
        "w_release": "제작해도 된다는 승인이 아닙니다. 위 항목을 확인한 뒤 주문할지는 직접 정하십시오.",
        "r_not_pass": "PASS가 아닌 단계는 이 실행이 검증하지 않았거나 실패한 것입니다. 보드나 부품을 주문하기 전에 {summary}의 마지막 절을 읽으십시오.",
        "r_contents": "들어 있는 것: KiCad 프로젝트(.kicad_pro / .kicad_sch / .kicad_pcb), gerber/(층별 파일과 드릴), bom.csv(부품 목록), cpl.csv(부품 위치), SPICE 넷리스트(.cir),\n"
                      "reports/와 report.html(파이프라인이 쓴 보고서, ERC / DRC json), {out}/(보고서 두 개와 그림), ir.json과 pipeline.json(설계 기록).\n"
                      "기판 업체에는 gerber/ 폴더만 보내면 됩니다. 다만 주문 전에 보드를 더 고쳐야 한다는 안내를 받았다면(USB 소켓 앞의 보드 끝, 큰 전류가 흐르는 배선의 폭) 이 폴더에는 그 수정이 없으니, 고친 보드에서 새로 뽑은 Gerber를 보내십시오.\n"
                      "cpl.csv는 부품 조립까지 맡길 때 쓰며, Y값이 아래로 갈수록 커져 Gerber와 부호가 반대이므로 업체의 미리보기에서 위치를 확인하십시오.\n"
                      "cpl.csv와 bom.csv에 H1, H2처럼 적힌 고정 구멍이 있으면 부품이 아니라 나사 구멍입니다.\n"
                      "bom.csv는 UTF-8입니다. Excel에서 두 번 누르면 한글이 깨질 수 있으니, 데이터 > 텍스트/CSV에서 가져오기에서 인코딩을 UTF-8로 골라 여십시오.\n"
                      "근거 파일, SPICE 결과·deck·raw 파일, 담을 수 있는 sources/ 문서와 3d/ 파일은 폴더에 있고 바뀌지 않았으면 함께 들어 있습니다.\n"
                      "delivery-index.json은 기록에 적힌 파일이 이 zip의 어디에 있는지를 SHA-256, 크기, 빠진 이유와 함께 적은 표입니다.",
        "r_rewritten": "기록에 있는 해시와 다른 파일 {n}개(기록된 뒤에 바뀜, delivery-index.json의 included_changed): {files}",
        "r_outside": "기록에 적힌 파일 {n}개는 이 프로젝트 폴더 밖의 파일로 기록되어 있어 이 zip에 없습니다(목록: delivery-index.json의 outside_project).",
        "r_paths": "파이프라인의 기록과 보고서에는 설계한 컴퓨터의 폴더 경로가 그대로 들어 있습니다. 다른 사람에게 zip을 넘기기 전에 확인하십시오.",
    },
    "en": {
        "summary_stem": "summary_report", "detail_stem": "detailed_report", "summary_title": "Summary report", "detail_title": "Detailed report",
        "copied": "This report copies what the pipeline recorded (ir.json, pipeline.json) and judges nothing anew. Full stage messages and per-check details are in the detailed report.",
        "created": "created", "none": "no record", "release_note": "Of {k} recorded stage(s), {n} are not PASS: not verified by this run, or failed (last section).",
        "h_overview": "At a glance", "h_bom": "Parts list (BOM)", "h_sch": "Schematic", "h_sim": "Simulation results", "h_pcb": "PCB", "h_open": "Stages that did not pass (failed or not verified)",
        "item": "Item", "content": "Content", "design": "Design", "parts": "Parts", "parts_n": "{n} row(s) ({u} with MPN = NOT_VERIFIED in bom.csv)", "sim": "Simulation", "sim_n": "{p} of {n} expectation(s) PASS",
        "requirements": "Requirements", "value": "Value", "stage": "Stage", "status": "Status", "message": "Message", "source": "Source", "stages": "Stage statuses",
        "bom_note": "{n} row(s) in bom.csv. MPN is NOT_VERIFIED in {u} row(s), Manufacturer in {m} (the pipeline's mark that it did not verify that part's maker and part number).",
        "no_bom": "There is no bom.csv (the manufacturing-output stage was not reached).", "bad_bom": "No parts table was read from bom.csv (it has no MPN column, so it is not the comma-separated table the pipeline wrote): open the file itself.", "no_sch": "No schematic picture: kicad-cli was not found or the schematic file is missing. Open the .kicad_sch file in KiCad.",
        "sch_intro": "The schematic is {n} A4 sheets: first the block diagram, then the circuits. The file to open in KiCad is {name}.kicad_pro on top in the zip; the same sheets are in {name}_schematic.pdf beside it (in the project folder both are in {folder}/).",
        "sch_same": "It is the checked schematic (ai-eda/{name}.kicad_sch in the zip) drawn again for reading. It is shown only because KiCad's netlists have the same parts and connections, and KiCad's rule checks (ERC, and DRC of the board) find nothing here that they do not find in the checked files.",
        "sheet": "Sheet", "sheet_title": "Title", "file": "File",
        "drawn": "drawn by KiCad from", "spice_stage": "SPICE stage", "exp": "Expectation", "what": "Analysis: vector (reduction)", "nominal": "Nominal", "measured": "Measured", "verdict": "Verdict", "verifies": "Verifies",
        "no_exp": "There are no simulation expectations.", "other_checks": "Calculation and part-fit checks", "check": "Check", "see_detail": "Full stage messages and per-check details are in the detailed report.",
        "layers": "Layers", "placed": "Parts placed", "tracks": "Tracks / vias", "pcb_compile": "PCB compile", "mfg": "Manufacturing outputs", "gerbers": "Gerber and drill files", "nofile": "none",
        "width": "Track width and the current it is good for",
        "width_note": "{w} mm: about {a} A (IPC-2221, outer layer, 35 um copper, 10 degC rise). Widen a track with more current before you order: no stage checks it.",
        "top": "Front: F.Cu, F.Silkscreen, outline", "bottom": "Back: B.Cu, B.Silkscreen, outline (mirrored view)", "no_board_pic": "No board picture: kicad-cli was not found or the board file is missing.",
        "all_pass": "Every stage is PASS or NOT_APPLICABLE.", "latest": "Latest result per check", "reason": "What it means and what to do / the tool's message (short)",
        "detail_intro": "Full stage results and requirements, followed by {n} report(s) the pipeline wrote, bound into one document. The pipeline's reports are not edited.", "toc": "Contents",
        "ch_stages": "Stage results (full messages)", "ch_reqs": "Requirements and their sources", "missing_reports": "These pipeline reports are missing and were not bound (run `ai-eda report <ir.json>` first):",
        "h_net": "Net analysis", "net": "Net", "kind": "Kind", "net_class": "Class", "pins": "Connected pins", "segments": "Track segments", "length": "Copper length (mm)", "vias": "Vias", "on_layers": "Layers",
        "net_note": "{n} net(s): {r} routed, {u} with two or more pins and no track segment. The length is the sum of the track segments recorded in the IR (not a verdict).",
        "net_more": "Only the {k} longest are shown. All {n} are in the net analysis chapter of the detailed report.", "ch_nets": "Net analysis (complete)",
        "calculated": "These verdicts are about values calculated with models, not about measurements of real parts. Every part has its nominal value and the temperature is {c} °C alone (no tolerances, no other temperature).",
        "models": "Models used (as the design describes them)", "excluded": "Parts left out of the calculation: {refs}.",
        "wave": "Simulation waveform", "wave_cap": "Analysis {a} — drawn from the ngspice result file {f} ({n} point(s){s}). The picture recomputes nothing.", "wave_stride": "; of every {k} points the first, the lowest and the highest are drawn", "wave_some": " {d} of {m} vectors are drawn.",
        "no_raw": "Analysis {a}: there is no readable result file {f}, so no waveform could be drawn. For the verdict see the status of the SPICE stage above.",
        "op_note": "Analysis {a} has a single point, so there is no waveform.{rest} Values in the result file {f}:", "op_some": " ({d} of {m} vectors)", "op_rest": " It is the state at rest, with every source at its first value.", "vector": "Vector", "x_time": "Time", "x_freq": "Frequency", "x_sweep": "Sweep",
        "borrowed": "The figures below are copied unchanged from the pipeline's report {f} (the detailed report holds the same figures).", "net_chart": "Copper length per net",
        "net_chart_cap": "Copper length per net (mm): the sum of the track segments recorded in the IR, the {k} longest.",
        "stopped": "The run did not finish", "left_out": "Left out of the design (the user's decision)", "older": "Report older than the last run (not rewritten)",
        "edited": "FILES CHANGED AFTER THE CHECKS: {f}. Every status here, PASS included, is about the files the pipeline recorded; the files as they are now were not checked. `ai-eda run` writes these files again from ir.json and your own edits are lost: keep a copy first, and check the edited files as they are with kicad-cli (erc, drc).", "gone": "missing",
        "unknown": "NOT COMPARED WITH THE CHECKED FILES (recorded in another folder than this one): {f}.", "old_raw": "Analysis {a}: the result file {f} is not of the last run (its SPICE result does not name this file). What follows is of an earlier run.", "added": "not a file of the checked run",
        "c_project": "Project", "c_created": "Design created", "c_issued": "Report issued", "c_tool": "Generated by", "c_verdict": "Verdict (RELEASE)",
        "c_foot": "This document was generated from the records of the ai-eda pipeline (ir.json, pipeline.json). Every status and number is the pipeline's own; this document judges nothing anew.",
        "from_file": "The source 'user_requirement' on parts and circuit values means that the value stands in the design file the user confirmed as a table, not that the user chose it.",
        "r_title": "{name} - deliverables of the ai-eda pipeline", "r_open": "Open the KiCad project with KiCad 10: {name}.kicad_pro",
        "r_sheets": "The first sheet of the schematic is the block diagram, the {n} after it the circuits. All are A4; {name}_schematic.pdf holds the same sheets.\n"
                    "{record}/ holds the schematic (one sheet) and the board as the tool wrote them: a record, because the stage results below are about these files. Parts, connections and tracks are those of the project above, so look at and change only that one.", "r_stages": "Stage results (copied from pipeline.json; nothing here is a release approval):",
        "mismatch": "PIPELINE/IR HASH MISMATCH: pipeline.json's ir_file_sha256 does not match ir.json; its stage outcomes are not associated with these IR bytes.",
        "s_aborted": "aborted in stage {stage} ({why}); the stages after it were not run", "s_blocked": "blocked at stage {stage} on a required question; the stages after it were not run",
        "s_short": "stopped after stage {stage}; the stages after it were not run",
        "n_stopped": "The run did not finish: {why}. Files of an earlier run may still be in the folder; they are not this run's.",
        "n_moved": "pipeline.json was recorded for another ir.json ({path}): the folder was copied or moved; run `ai-eda relocate` and `ai-eda run` to make the record this project's{keep}.",
        "keep": " (after you kept a copy of the changed files: the run writes them again)",
        "n_no_pictures": "No pictures were drawn: kicad-cli was not found (set KICAD_CLI) or its export failed; open the KiCad files instead.",
        "n_not_redrawn": "The schematic was not drawn again as a block diagram and circuits on A4 sheets, so the tool's own sheet is shown: {why}{old}",
        "n_old_sheets": " (What lies in deliverables/schematic/ was drawn earlier.)",
        "n_kept": "Files in deliverables/schematic/ had been edited: that folder was kept as {folder}/ and a new one drawn. The edits are not in this zip.",
        "n_missing": "Not bound into the detailed report (missing): {f}; run {command} first.",
        "n_older": "Older than the last run and bound as they are: {f}; run `ai-eda stage-reports <ir.json>` / `ai-eda report <ir.json>` to rewrite them.",
        "n_no_pdf": "{stem}.pdf was not written: {why}. The .html file holds the same content.", "no_browser": "no Chromium-family browser found (set AI_EDA_BROWSER)",
        "w_requirement_analysis": "Only the values given as answers were recorded. See whether the requirements in the first section are what you asked for.",
        "w_missing_information": "Nothing looked for conditions that were left out. See whether every one you need is among the requirements in the first section.",
        "w_regulatory_research": "Laws and certification were not judged. Look into them if the product is to be sold or given to others.",
        "w_architecture": "The circuit rests on the user's confirmation of its table. This stage does not say that it is right.",
        "w_component_selection": "Not every real part number and datasheet was checked. Before ordering, compare part numbers, pins and ratings with the datasheets.",
        "w_placement": "Whether the placement and the tracks suit the use was not judged. See in the pictures which way connectors open, and compare the current in the tracks with the figure in the section PCB. If the board was changed, order with the Gerber files exported from the changed one.",
        "w_fab_capability": "Not compared with the smallest widths, gaps and holes a board maker can make. Compare with the one you order from.",
        "w_ir_build": "Some checks of the design record itself did not pass or could not be made. The detailed report lists them.",
        "w_calculation": "The part values were not recomputed from formulas, or do not agree with them. The simulation is their only evidence.",
        "w_spice": "The simulation did not pass or was not made. There is no evidence that the circuit does what was asked: do not order in this state.",
        "w_schematic": "The schematic file was not made or not checked. Do not order in this state.",
        "w_erc": "The rule check of the schematic (ERC) did not pass or was not made. Do not order in this state.",
        "w_pcb": "The board file was not made or not checked. Do not order in this state.",
        "w_drc": "The rule check of the board (DRC) did not pass or was not made. Do not order in this state.",
        "w_manufacturability": "Whether this board can be made was not compared with a board maker's limits. Ask the one you order from.",
        "w_manufacturing_outputs": "Not every manufacturing file (Gerber, drill, BOM) was made or checked. Do not order in this state.",
        "w_independent_review": "This review compares the results of the stages. Some items are not verified or do not agree.",
        "w_repair": "The automatic repair. There was nothing to repair, or something is left unrepaired.",
        "w_release": "This is no approval to manufacture. Check the items above, then decide yourself whether to order.",
        "r_not_pass": "A stage that is not PASS was not verified by this run or failed; read {summary}, its last section, before ordering boards or parts.",
        "r_contents": "Contents: KiCad project (.kicad_pro / .kicad_sch / .kicad_pcb), gerber/ (layers + drill), bom.csv, cpl.csv, the SPICE netlist (.cir),\n"
                      "reports/ and report.html (the pipeline's own reports, ERC / DRC json), {out}/ (the two bound reports and the pictures), ir.json and pipeline.json (the design record).\n"
                      "A board maker needs only the folder gerber/. If you were told that the board has to be changed before ordering (its edge in front of a USB connector, the width of a track with much current), this folder does not hold that change: give them the Gerber files exported from the changed board.\n"
                      "cpl.csv is for having the parts assembled: its Y grows downwards, the opposite sign of the Gerber files, so check the places in the assembler's preview.\n"
                      "Rows H1, H2, ... of mounting holes in cpl.csv and bom.csv are screw holes, not parts.\n"
                      "bom.csv is UTF-8: Excel shows other than English text right after Data > From Text/CSV with the encoding UTF-8, not after a double click.\n"
                      "Referenced evidence, SPICE results/decks/rawfiles, permitted sources/ documents and 3d/ exports are included when available and unchanged.\n"
                      "delivery-index.json maps original references to paths relative to the ZIP extraction directory, with SHA-256, byte sizes and explicit omission outcomes.",
        "r_rewritten": "{n} packaged file(s) differ from the hash the records hold for them (changed after they were recorded; outcome included_changed in delivery-index.json): {files}",
        "r_outside": "{n} file(s) named in the records are not in this zip: they are recorded outside this project's folder (outcome outside_project in delivery-index.json).",
        "r_paths": "The pipeline's records and reports hold the absolute folder paths of the computer the design was made on; look before passing the zip on.",
    },
}
STYLE = """
@page { size: A4; margin: 16mm 15mm 18mm; @bottom-center { content: counter(page); font-size: 8pt; color: #666; } }
@page :first { @bottom-center { content: none; } }
body { margin: 0 auto; max-width: 180mm; color: #111; font-family: "Noto Sans CJK KR", "Noto Sans KR", "Malgun Gothic", "Apple SD Gothic Neo", sans-serif;
  font-size: 10pt; line-height: 1.5; word-break: keep-all; overflow-wrap: anywhere; }
h1 { font-size: 18pt; margin: 0 0 6pt; } h2 { font-size: 13.5pt; margin: 16pt 0 6pt; padding-bottom: 2pt; border-bottom: 1px solid #ccc; break-after: avoid; }
h3 { font-size: 11pt; margin: 10pt 0 4pt; break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0; font-size: 8.5pt; } th, td { border: 1px solid #bbb; padding: 2pt 5pt; text-align: left; vertical-align: top; }
th { background: #eee; white-space: nowrap; } tr { break-inside: avoid; } tr:nth-last-child(-n+2) { break-before: avoid; }
td.k, td.PASS, td.FAIL, td.NOT_VERIFIED, td.UNRESOLVED, td.USER_INPUT_REQUIRED, td.NOT_APPLICABLE { white-space: nowrap; }
.PASS { color: #0a6b2d; font-weight: 600; } .FAIL { color: #b00020; font-weight: 700; } .NOT_VERIFIED, .UNRESOLVED, .USER_INPUT_REQUIRED { color: #8a5a00; font-weight: 600; }
:root { color-scheme: light; background: #fff; }
.d-note { background: #f6f3e6; border-left: 3px solid #c9a200; padding: 4pt 8pt; margin: 6pt 0; } .small { font-size: 8.5pt; color: #444; }
.chips { display: grid; grid-template-columns: repeat(3, 1fr); gap: 3pt 10pt; margin: 6pt 0; font-size: 9pt; }
.chips div { display: flex; justify-content: space-between; border-bottom: 1px dotted #bbb; padding: 1pt 0; }
figure { margin: 8pt 0; text-align: center; break-inside: avoid; } figure svg { max-width: 100%; height: auto; max-height: 225mm; border: 1px solid #ddd; background: #fff; }
figcaption { font-size: 8.5pt; color: #444; } .page { break-before: page; } figure.board svg { max-height: 88mm; } div.board svg { max-height: 118mm; } .keep { break-inside: avoid; }
@media screen { figure.sheet { width: min(297mm, 96vw); margin-left: calc(50% - min(148.5mm, 48vw)); } figure.sheet svg { max-height: none; } }
@page sheet { size: A4 landscape; margin: 0; @bottom-center { content: none; } }
@media print { figure.sheet { page: sheet; break-before: page; break-after: page; margin: 0 0 0 -58.5mm; width: 297mm; height: 209mm; overflow: hidden; }
  figure.sheet svg { display: block; max-height: none; border: 0; } .sheet figcaption { display: none; } }
.bound { break-before: page; } .bound th { white-space: normal; } .bound th, .bound td { box-sizing: border-box; padding: 2pt 3pt; }
.cover { min-height: 245mm; display: flex; flex-direction: column; justify-content: space-between; break-after: page; }
.cover .kind { margin-top: 38mm; font-size: 12pt; letter-spacing: 3pt; color: #555; }
.cover h1 { font-size: 30pt; line-height: 1.2; margin: 5mm 0 3mm; } .cover .sub { font-size: 14pt; color: #333; } .cover .rule { border-top: 3px solid #111; width: 42mm; margin: 9mm 0; }
.cover table { width: 125mm; font-size: 10pt; } .cover td { border: 0; border-bottom: 1px solid #ccc; padding: 4pt 5pt; } .cover td.k { color: #555; width: 38mm; }
.cover .foot { font-size: 8.5pt; color: #555; }
.contents { break-after: page; } .contents h2 { font-size: 16pt; border-bottom: 2px solid #111; }
.contents ol { list-style: none; padding-left: 0; font-size: 11pt; line-height: 2.1; } .contents ol ol { padding-left: 16pt; font-size: 9.5pt; line-height: 1.6; color: #333; }
.contents a { color: inherit; text-decoration: none; }
"""


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value))


def one_line(text: object, limit: int = 0) -> str:
    flat = " ".join(str(text or "").split())
    return flat if not limit or len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def load_json(path: Path) -> dict:
    """The JSON object in ``path``; an empty dict when the file is missing, unreadable or not an object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))  # with or without the mark that some editors put before the text
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def run(cmd: list[str], timeout: float = 300.0) -> tuple[int, str]:
    env = None
    if PRINT_FLAGS[0] in cmd and os.name != "nt" and len(os.fsencode(os.environ.get("TMPDIR", ""))) > 57 and os.access("/tmp", os.W_OK | os.X_OK):
        env = {**os.environ, "TMPDIR": "/tmp"}  # Chromium keeps a file there and stops when the path of it is longer than 103 to 107 bytes
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return done.returncode, done.stdout + done.stderr


def find_program(env: str, names: tuple[str, ...], patterns: list[str]) -> str | None:
    """A program by environment variable, then PATH, then install folders (the newest version folder).

    Only absolute PATH entries are searched: on Windows a bare name is otherwise looked up in the current folder first,
    so a file named like the browser lying in the project folder would be run.
    """
    if os.environ.get(env):
        return os.environ[env]
    absolute = os.pathsep.join(d for d in os.environ.get("PATH", "").split(os.pathsep) if d and os.path.isabs(d))
    for n in names:
        found = shutil.which(n, path=absolute)
        if found and os.path.isabs(found):
            return found

    def version(hit: str) -> tuple[tuple[int, ...], str]:  # ...\KiCad\10.0\bin\kicad-cli.exe -> (10, 0): 10.0 is newer than 9.0
        return tuple(int(x) for x in re.findall(r"\d+", Path(hit).parent.parent.name)), hit

    hits = sorted((h for pattern in patterns if pattern for h in glob.glob(pattern)), key=version)
    return hits[-1] if hits else None


def find_kicad_cli() -> str | None:
    local = os.environ.get("LOCALAPPDATA", "")
    return find_program("KICAD_CLI", ("kicad-cli",), [
        r"C:\Program Files\KiCad\*\bin\kicad-cli.exe", os.path.join(local, "Programs", "KiCad", "*", "bin", "kicad-cli.exe") if local else "",
        "/usr/bin/kicad-cli", "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
    ])


def find_browser() -> str | None:
    roots = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    patterns = [os.path.join(r, s) for r in roots if r for s in BROWSER_SUFFIXES]
    patterns += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    return find_program("AI_EDA_BROWSER", BROWSER_NAMES, patterns)


def print_pdf(page: Path, pdf: Path, browser: str | None) -> str | None:
    """Print ``page`` to ``pdf`` with a headless browser; the reason as text when it could not."""
    if browser is None:
        return TEXT["en"]["no_browser"]
    pdf.unlink(missing_ok=True)
    profile = tempfile.mkdtemp(prefix=".eda-deliver-profile-", dir=str(pdf.parent))  # inside the project: this script writes nowhere else
    try:
        code, said = run([browser, *PRINT_FLAGS, f"--user-data-dir={profile}", f"--print-to-pdf={pdf}", page.resolve().as_uri()], 180.0)
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    if not pdf.exists() or pdf.stat().st_size == 0:
        pdf.unlink(missing_ok=True)
        return f"the browser wrote no PDF (exit {code}): {one_line(said, 200)}"
    return None


def printed_once(svg: str) -> str:
    """The picture of a schematic without what KiCad draws a second time later on: the pins and texts of a symbol whose pin touches
    another symbol. Drawn twice at one place, they look bolder than those of the other symbols."""
    pieces = re.split(r'(<g style="[^"]*">|<text\b[^>]*>[^<]*</text>\s*<g class="stroked-text">.*?</g>|<path d="[^"]*" />)', svg, flags=re.S)
    styles, seen = [""], set()
    for piece in pieces:
        styles.append(piece if piece.startswith("<g style") else styles[-1])
    for i in range(len(pieces) - 2, 0, -2):  # from the end, because the last one lies on top
        if not pieces[i].startswith("<g style"):
            key = styles[i + 1], pieces[i]
            if key in seen:
                pieces[i] = ""
            seen.add(key)
    return "".join(pieces)


def inline_svg(path: Path) -> str | None:
    """The ``<svg>`` element of a KiCad export, ready to sit in an HTML page (its XML prolog and doctype removed)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    start = text.find("<svg")
    if start < 0:
        return None
    return printed_once(text[start:]) if "Eeschema" in text[start: start + 2000] else text[start:]


def circuit_box(sch: Path, margin: float = 12.0) -> tuple[float, float, float, float] | None:
    """``(x, y, width, height)`` in mm of what a schematic sheet draws: every placed symbol, wire, junction and label, plus a margin.

    The coordinates are read from the .kicad_sch text (``(at x y`` and ``(xy x y)``) after the ``lib_symbols`` block,
    whose numbers are symbol-local, is cut out. ``None`` when nothing is placed or the file cannot be read.
    """
    try:
        text = sch.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    start = text.find("(lib_symbols")
    if start >= 0:
        depth, i = 0, start
        while i < len(text):
            depth += text[i] == "("
            depth -= text[i] == ")"
            i += 1
            if depth == 0:
                break
        text = text[:start] + text[i:]
    points = [(float(x), float(y)) for x, y in re.findall(r"\((?:xy|at)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)", text)]
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs) - margin, min(ys) - margin, max(xs) - min(xs) + 2 * margin, max(ys) - min(ys) + 2 * margin


def fill_width(svg: str) -> str:
    """``svg`` without its fixed size in mm, so the page scales it to the column (a 40 mm board is otherwise drawn 40 mm wide)."""
    return re.sub(r'(<svg\b[^>]*?)\swidth="[^"]*"\s+height="[^"]*"', r'\1 width="100%"', svg, count=1, flags=re.S)


def crop_svg(svg: str, box: tuple[float, float, float, float] | None) -> str:
    """``svg`` (a KiCad sheet export, user units = mm) showing only ``box``, scaled to the page width; unchanged without a box or a viewBox."""
    m = re.search(r'width="[^"]*"\s+height="[^"]*"\s+viewBox="([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)"', svg)
    if box is None or m is None:
        return svg
    x0, y0, w0, h0 = (float(g) for g in m.groups())
    x, y = max(box[0], x0), max(box[1], y0)
    w, h = min(box[0] + box[2], x0 + w0) - x, min(box[1] + box[3], y0 + h0) - y
    if w <= 0 or h <= 0:
        return svg
    return svg[: m.start()] + f'width="100%" viewBox="{x:.2f} {y:.2f} {w:.2f} {h:.2f}"' + svg[m.end():]


def redraw(project: Path, blocks: Path | None, lang: str, folder: Path) -> tuple[dict | None, str]:
    """The schematic on A4 sheets in ``folder``, by draw_schematic.py: what it made, or ``None`` and the reason. ``blocks``: the file that
    divides it, else that of the last drawing there, else a guess. ValueError for a mistake in that file."""
    sys.dont_write_bytecode = True  # no cache folder in the skill's own
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import draw_schematic  # it lies beside this file and uses this one's functions, so it is not imported above

    try:
        made = draw_schematic.make(project, folder, blocks, lang)
    except (OSError, draw_schematic.Mistake):  # a full disk, a file open in another program: said as for every other file of this script
        raise
    except Exception as e:  # noqa: BLE001 - whatever these files hold, the reports can still be written
        return None, str(e) if isinstance(e, (draw_schematic.NotHere, ValueError)) else f"{type(e).__name__}: {e}"
    if made["problems"]:
        return None, f"{one_line('; '.join(made['problems'][:3]), 230)} (see {made['main'].parent.relative_to(project).as_posix()}/)"
    return made, ""


def show_wires(settings: dict) -> bool:
    """Gives KiCad's usual widths to the net classes of a project file that tell none for their wires, and says whether there were any:
    KiCad draws no wire of such a class, and ai-eda writes one for a clearance above 0.2 mm."""
    nets = settings.get("net_settings")
    classes = nets.get("classes") if isinstance(nets, dict) else None
    bare = [c for c in classes if isinstance(c, dict) and "wire_width" not in c] if isinstance(classes, list) else []
    for c in bare:
        c.update({"wire_width": 6, "bus_width": 12, **c})
    return bool(bare)


def draw(project: Path, name: str, out: Path, made: dict | None = None) -> dict[str, Path]:
    """SVG pictures of the schematic sheets and of the board (KiCad's own renderer); empty without kicad-cli or the files. ``made``: the
    schematic on A4 sheets, else the one sheet ai-eda drew is taken."""
    cli, pictures = find_kicad_cli(), {}
    sch, pcb = made["main"] if made else project / f"{name}.kicad_sch", project / f"{name}.kicad_pcb"
    folder = out / "pictures"
    for stale in folder.glob("*.svg"):  # pictures of an earlier call are not this run's, with or without kicad-cli today
        stale.unlink()
    if cli is None:
        return pictures
    folder.mkdir(parents=True, exist_ok=True)
    if sch.exists():
        with tempfile.TemporaryDirectory(dir=str(folder)) as scratch:
            settings = {} if made else load_json(sch.with_suffix(".kicad_pro"))
            if show_wires(settings):  # in a copy: the checked files stay as they are
                for sheet in project.glob("*.kicad_sch"):
                    shutil.copy(sheet, scratch)
                sch = Path(scratch) / sch.name
                sch.with_suffix(".kicad_pro").write_text(json.dumps(settings), encoding="utf-8")
            run([cli, "sch", "export", "svg", *([] if made else ["--exclude-drawing-sheet"]), "--no-background-color", "-o", str(folder), str(sch)])
        sheets = [folder / f"{name}.svg", *(folder / f"{name}-{stem}.svg" for stem, _ in made["sheets"][1:])] if made else sorted(folder.glob("*.svg"))
        for i, sheet in enumerate(sheets):
            if sheet.is_file():
                pictures[f"schematic{i or ''}"] = sheet
        if made:
            sch.with_suffix(".kicad_prl").unlink(missing_ok=True)  # kicad-cli leaves its view settings
    if pcb.exists():
        for key, layers in (("board_top", "F.Cu,F.Silkscreen,Edge.Cuts"), ("board_bottom", "B.Cu,B.Silkscreen,Edge.Cuts")):
            target = folder / f"{key}.svg"
            run([cli, "pcb", "export", "svg", "-o", str(target), "--layers", layers, "--page-size-mode", "2", "--exclude-drawing-sheet", *(["--mirror"] if key == "board_bottom" else []), str(pcb)])
            if target.exists():
                pictures[key] = target
    return pictures


def read_raw(path: Path) -> dict | None:
    """An ngspice rawfile (ASCII or binary) as ``{"plot", "names", "rows"}``; ``None`` when it is not one.

    ``rows`` holds one list of floats per point, in the order of ``names`` (lower case, as ngspice writes them); ``units`` is what each of
    them is measured in, empty where ngspice's own word for it is none of UNITS. A complex analysis (ac) gives the magnitude of every vector
    and the real part of the sweep variable.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None
    marker = next((m for m in (b"Values:", b"Binary:") if m in data), None)
    if marker is None:
        return None
    cut = data.index(marker)
    head = data[:cut].decode("utf-8", "replace")

    def field(name: str) -> str:
        m = re.search(rf"^{re.escape(name)}:[ \t]*(.*)$", head, re.M)
        return m.group(1).strip() if m else ""

    try:
        nvars, npoints = int(field("No. Variables")), int(field("No. Points"))
    except ValueError:
        return None
    is_complex = "complex" in field("Flags").lower()
    listed = re.findall(r"^[ \t]+\d+[ \t]+(\S+)[ \t]+(\S+)", head, re.M)
    names, units = [name.lower() for name, _ in listed], [UNITS.get(kind.lower(), "") for _, kind in listed]
    if len(names) != nvars or nvars < 1 or npoints < 1:
        return None
    body = data[cut + len(marker):]
    width = 2 if is_complex else 1
    try:
        if marker == b"Binary:":
            start = 2 if body.startswith(b"\r\n") else 1  # exactly the marker's own line end: a data byte may be 0x0A or 0x0D too
            flat = struct.unpack(f"<{npoints * nvars * width}d", body[start: start + npoints * nvars * width * 8])
            numbers = [complex(flat[i], flat[i + 1]) if is_complex else flat[i] for i in range(0, len(flat), width)]
        else:
            tokens = body.decode("utf-8", "replace").split()
            numbers = []
            for point in range(npoints):
                chunk = tokens[point * (nvars + 1) + 1: (point + 1) * (nvars + 1)]
                numbers += [complex(*(float(x) for x in tok.split(","))) if is_complex else float(tok) for tok in chunk]
    except (ValueError, TypeError, struct.error):
        return None
    if len(numbers) != npoints * nvars:
        return None
    rows = [[(numbers[r * nvars + c].real if c == 0 else abs(numbers[r * nvars + c])) if is_complex else numbers[r * nvars + c] for c in range(nvars)] for r in range(npoints)]
    return {"plot": field("Plotname"), "names": names, "units": units, "rows": rows, "complex": is_complex}


def raw_name(vector: str, names: list[str]) -> str | None:
    """The rawfile vector an expectation's ``v(NET)`` / ``i(SOURCE)`` names, or ``None`` (a phase or part vector is not drawn)."""
    v = vector.strip().lower()
    m = re.fullmatch(r"i\((.+)\)", v)
    candidates = [v] + ([f"i(v{m.group(1)})", f"v{m.group(1)}#branch", f"{m.group(1)}#branch"] if m else [])
    return next((c for c in candidates if c in names), None)


#: what ngspice calls a vector's kind in a rawfile, and its unit
UNITS = {"voltage": "V", "current": "A", "power": "W", "frequency": "Hz", "time": "s"}
#: a node or a device inside a subcircuit, such as v(xu1.5) or i(b.xu1.bah), unless a net of the design has that name
INNER = re.compile(r"(?:[vi]\()?@?(?:[a-z]\.)?x\w*\.")
WAVE_COLORS = ("#2a78d6", "#eb6834", "#1baf7a", "#9b59b6", "#c9a200", "#555555")


def round_ticks(low: float, high: float) -> list[float]:
    """Three to eight round numbers between ``low`` and ``high``, 1, 2 or 5 (or ten times that) apart: zero, where it lies between them, is one."""
    step = 10 ** math.floor(math.log10((high - low) / 3))
    step *= next(k for k in (5, 2, 1) if k * step <= (high - low) / 3 * (1 + 1e-9))
    return [n * step for n in range(math.ceil(low / step - 1e-9), math.floor(high / step + 1e-9) + 1)]


def decade_ticks(low: float, high: float) -> list[float]:
    """The powers of ten between 10**low and 10**high as exponents, every second or third one of many, and with 2 and 5 between a few; round
    numbers where there is none."""
    whole = list(range(math.ceil(low - 1e-9), math.floor(high + 1e-9) + 1))
    if len(whole) > 2:
        return [float(n) for n in whole if n % math.ceil(len(whole) / 7) == 0]
    some = [n + math.log10(k) for n in range(math.floor(low), math.ceil(high) + 1) for k in (1, 2, 5) if low - 1e-9 <= n + math.log10(k) <= high + 1e-9]
    return some if len(some) > 1 else [math.log10(x) for x in round_ticks(10 ** low, 10 ** high)]


def with_prefix(value: float, unit: str, step: float = 0.0, digits: int = 4) -> str:
    """A number as a person writes it: 0.012 A is 12 mA. With as many digits as it takes to tell it from the next one on an axis, ``step`` away."""
    power = 0
    if value and step:
        digits = max(digits, math.floor(math.log10(abs(value)) + 1e-9) - math.floor(math.log10(step) + 1e-9) + 1)
    value = float(f"{value:.{digits}g}")  # rounded first: 0.9999998 V is 1 V and not 1000 mV
    if value and unit and 1e-15 <= abs(value) < 1e12:
        power = min(3, math.floor(math.log10(abs(value)) / 3 + 1e-9))
    return f"{value / 1000 ** power:.{digits}g} {'fpnµm kMG'[power + 5].strip()}{unit}".strip()


def tick_names(places: list[float], unit: str) -> list[str]:
    """What stands beside the lines of an axis: every number with the digits that tell it from its neighbours."""
    return [with_prefix(place, unit, min((abs(place - other) for other in places if other != place), default=0.0)) for place in places]


def waveform_svg(title: str, x_label: str, xs: list[float], series: list[tuple[str, list[float]]], log_x: bool, units: tuple[str, str] = ("", "")) -> str:
    """A line chart of ``series`` over ``xs`` as an SVG element (axes with round numbers in the ``units`` of x and y, a legend); no smoothing,
    no fitting."""
    w, h, bottom = 680.0, 300.0, 40.0
    log_x = log_x and sum(1 for x in xs if x > 0) >= 2  # nothing to place on a logarithmic axis: a linear one
    if log_x:
        keep = [i for i, x in enumerate(xs) if x > 0]
        xs, series = [math.log10(xs[i]) for i in keep], [(n, [ys[i] for i in keep]) for n, ys in series]
    x0, x1 = min(xs), max(xs)
    values = [y for _, ys in series for y in ys if math.isfinite(y)]
    y0, y1 = (min(values), max(values)) if values else (0.0, 1.0)
    least = 1e-15 if units[1] == "A" else 1e-12
    if y1 - y0 <= max(least, 1e-6 * max(abs(y0), abs(y1))):  # steady but for the last digits of the solver: a flat line, not its rounding enlarged
        middle = (y0 + y1) / 2
        half = 0.05 * (abs(middle) if abs(middle) > least else 1.0)
        y0, y1 = middle - half, middle + half
    pad = (y1 - y0) * 0.05
    y0, y1 = y0 - pad, y1 + pad
    y_ticks, x_ticks = round_ticks(y0, y1), (decade_ticks if log_x else round_ticks)(x0, x1) if x1 > x0 else [x0]
    y_names, x_names = tick_names(y_ticks, units[1]), tick_names([10 ** x for x in x_ticks] if log_x else x_ticks, units[0])
    letter = 5.8  # the width of one of them, at most
    left, right = max(64.0, 10 + letter * max(map(len, y_names))), max(24.0, 2 + letter / 2 * len(x_names[-1]))
    marks, x, y = [], left, 32.0  # of the legend, with a second line for what the first has no room for
    for name, _ in series:
        if marks and x + 22 + letter * len(name) > w:
            x, y = left, y + 13
        marks.append((x, y))
        x += max(110.0, 32 + letter * len(name))
    top = y + 12
    sx = lambda x: left + (x - x0) / ((x1 - x0) or 1.0) * (w - left - right)  # noqa: E731
    sy = lambda y: h - bottom - (y - y0) / (y1 - y0) * (h - top - bottom)  # noqa: E731
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 {w:g} {h:g}" role="img" font-size="10" fill="#222"><title>{esc(title)}</title>',
           f'<rect x="{left}" y="{top}" width="{w - left - right}" height="{h - top - bottom}" fill="#fff" stroke="#999"/>']
    for yv, name in zip(y_ticks, y_names):
        out.append(f'<line x1="{left}" x2="{w - right}" y1="{sy(yv):.1f}" y2="{sy(yv):.1f}" stroke="{"#e3e3e3" if yv else "#999"}"/>'
                   f'<text x="{left - 5}" y="{sy(yv) + 3:.1f}" text-anchor="end">{esc(name)}</text>')
    for xv, name in zip(x_ticks, x_names):
        out.append(f'<line x1="{sx(xv):.1f}" x2="{sx(xv):.1f}" y1="{top}" y2="{h - bottom}" stroke="#e3e3e3"/><text x="{sx(xv):.1f}" y="{h - bottom + 14}" text-anchor="middle">{esc(name)}</text>')
    out.append(f'<text x="{(left + w - right) / 2:.1f}" y="{h - 6}" text-anchor="middle">{esc(x_label)}</text><text x="{left}" y="16" font-size="12" font-weight="600">{esc(title)}</text>')
    for i, (name, ys) in enumerate(series):
        color = WAVE_COLORS[i % len(WAVE_COLORS)]
        points = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in zip(xs, ys) if math.isfinite(y))
        out.append(f'<polyline fill="none" stroke="{color}" stroke-width="1.3" points="{points}"/>')
        x, y = marks[i]
        out.append(f'<line x1="{x:g}" x2="{x + 16:g}" y1="{y:g}" y2="{y:g}" stroke="{color}" stroke-width="2"/><text x="{x + 20:g}" y="{y + 3:g}">{esc(name)}</text>')
    out.append("</svg>")
    return "".join(out)


def drawn_points(rows: list[list[float]], columns: list[int], block: int) -> list[int]:
    """The points to draw of a long result: of every ``block`` its first and each column's lowest and highest, so a short peak is not lost."""
    keep = {len(rows) - 1}
    for start in range(0, len(rows), block):
        part = range(start, min(start + block, len(rows)))
        keep.update([start, *(pick(part, key=lambda i: rows[i][c]) for c in columns for pick in (min, max))])
    return sorted(keep)


def waveforms_html(project: Path, name: str, ir: dict, t: dict[str, str], covered: tuple[str, ...] = ()) -> str:
    """One waveform per analysis, drawn from its ngspice rawfile; an operating point gets its values as a table and a missing file is said.

    ``covered`` holds the titles of the pipeline's own waveform figures already on the page: an analysis named there is not
    drawn a second time.
    """
    simulation, spice = ir.get("simulation") or {}, latest_results(ir).get("spice")
    # the newest SPICE result names every rawfile of the last simulation with its hash, and none when nothing was simulated
    of_run = {str(e.get("content_hash")) for e in (spice or {}).get("evidence") or [] if isinstance(e, dict)}
    wanted: dict[str, list[str]] = {}
    for e in simulation.get("expectations") or []:
        if isinstance(e, dict):
            wanted.setdefault(str(e.get("analysis_id")), []).append(str(e.get("vector") or ""))
    parts: list[str] = []
    loaded = []
    for analysis in simulation.get("analyses") or []:
        if not isinstance(analysis, dict) or not analysis.get("id"):
            continue
        ident, kind = str(analysis["id"]), str(analysis.get("kind") or "")
        path = project / "spice" / ident / f"{name}.{kind}.raw"  # the folder is the analysis' id, the file its kind
        params = analysis.get("params")
        source = params.get("source") if isinstance(params, dict) else None
        loaded.append((ident, kind, path, read_raw(path), str(source.get("value") or "") if isinstance(source, dict) else ""))
    nets = {f"v({str(net.get('name')).lower()})" for net in ir.get("nets") or () if isinstance(net, dict)}

    def inside(vector: str) -> bool:
        return vector not in nets and bool(INNER.match(vector))

    for ident, kind, path, raw, source in loaded:
        shown = path.relative_to(project).as_posix()
        if raw is None:
            parts.append(f'<p class="d-note">{esc(t["no_raw"].format(a=ident, f=shown))}</p>')
            continue
        if spice is not None and "sha256:" + file_sha256(path) not in of_run:
            parts.append(f'<p class="d-note">{esc(t["old_raw"].format(a=ident, f=shown))}</p>')
        names, rows, unit_of = raw["names"], raw["rows"], dict(zip(raw["names"], raw["units"]))
        judged = [n for n in dict.fromkeys(raw_name(v, names) for v in wanted.get(ident, [])) if n]
        if len(rows) < 2:  # one point: nothing to draw, the numbers themselves; what a solver leaves of zero, such as 1e-78 V, is zero
            value = dict(zip(names, rows[0]))
            # where it was taken, what is judged, the nets, and last the insides of a model
            listed = list(dict.fromkeys([*names[:kind != "op"], *judged, *sorted(names, key=inside)]))
            cells = [[key_cell(f"|{n}|" if raw["complex"] and n != names[0] else n), esc(with_prefix(0.0 if abs(value[n]) < 1e-15 else value[n], unit_of[n], digits=6))] for n in listed[:40]]
            parts.append(f'<p class="small">{esc(t["op_note"].format(a=ident, f=shown, rest=t["op_rest"] * (kind == "op")) + (t["op_some"].format(d=len(cells), m=len(listed)) if len(cells) < len(listed) else ""))}</p>'
                         + table([t["vector"], t["value"]], cells))
            continue
        if any(re.search(rf"해석 {re.escape(ident)}(?: \(|$)", title) for title in covered):
            continue
        picked = judged or [n for n in names[1:] if n.startswith("v(") and not inside(n)] or names[1:]  # none is judged: the node voltages
        groups = [(unit, [n for n in picked if unit_of[n] == unit][:len(WAVE_COLORS)]) for unit in ("V", "A", *sorted({unit_of[n] for n in picked} - {"V", "A"}))]
        every, picked = len(picked), [n for _, group in groups for n in group]
        block = math.ceil(len(rows) / 1000)
        shown_rows = [rows[i] for i in drawn_points(rows, [names.index(n) for n in picked], block)]
        xs = [r[0] for r in shown_rows]
        x_label, log_x = (t["x_freq"], True) if kind == "ac" else (t["x_time"], False) if kind == "tran" else (f'{t["x_sweep"]}: {source or names[0]}', False)
        caption = t["wave_cap"].format(a=ident, f=shown, n=len(rows), s=t["wave_stride"].format(k=block) if block > 1 else "") + (t["wave_some"].format(d=len(picked), m=every) if len(picked) < every else "")
        charts = ""
        for unit, group in groups:  # a current of milliamperes is a flat line on an axis of volts: a chart of its own
            if group:  # an ac vector is drawn as its magnitude
                series = [(f"|{n}|" if raw["complex"] else n, [r[names.index(n)] for r in shown_rows]) for n in group]
                charts += waveform_svg(f'{t["wave"]} — {ident}' + f" ({unit})" * bool(unit), x_label, xs, series, log_x, (raw["units"][0], unit))
        parts.append(f"<figure>{charts}<figcaption>{esc(caption)}</figcaption></figure>")
    return "".join(parts)


#: the pipeline's result figures the summary repeats, by the words in their titles (Korean stage reports)
SIM_FIGURES = ("이론 공칭값 대 시뮬레이션", "시뮬레이션 파형")
NET_FIGURES = ("넷별 동박 길이", "넷별 배선 지연과 임계 길이")
WAVE_TITLE = "시뮬레이션 파형"
#: what the pipeline's caption says of a long waveform: drawn from evenly spaced points, a steady tone seems to beat. The summary draws those itself
THINNED = "균등 간격으로 최대"
BOARD_FIGURES = ("보드 그림 (동박 포함)",)


def run_started(record: Path) -> float:
    """When the recorded run finished its first stage: a report written before that is an earlier run's.

    The run writes its reports first and pipeline.json last, so the record's own file time would call every report old.
    A record without readable stage times gives its file time. A zip keeps local clock times: unpacked in another time zone
    every file time is off by whole quarter hours, which the record's own file time (written right after the last stage,
    two seconds of rounding) shows and the result follows.
    """
    state = load_json(record).get("state")
    outcomes = state.get("outcomes") if isinstance(state, dict) else None
    times = []
    for outcome in outcomes if isinstance(outcomes, list) else []:
        at = outcome.get("at") if isinstance(outcome, dict) else None
        try:
            times.append(datetime.datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp())
        except (ValueError, OverflowError, OSError):
            continue
    written = record.stat().st_mtime
    return min(times) + math.floor((written - max(times) + 2) / 900) * 900 if times else written


def pipeline_figures(project: Path, stem: str, wanted: tuple[str, ...]) -> tuple[list[str], bool]:
    """The ``<figure>`` blocks of a pipeline stage report whose title holds one of ``wanted``, unchanged; and whether that report is older than the last run."""
    path = project / "reports" / f"{stem}.html"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        record = project / "pipeline.json"
        stale = record.exists() and path.stat().st_mtime < run_started(record)
    except OSError:
        return [], False
    found = []
    for m in re.finditer(r"<figure>.*?</figure>", text, re.S):
        title = re.search(r"<title>(.*?)</title>", m.group(0), re.S)
        if title and any(w in title.group(1) for w in wanted) and THINNED not in m.group(0):
            found.append(m.group(0))
    return found, stale


def borrowed_html(project: Path, stem: str, wanted: tuple[str, ...], t: dict[str, str]) -> tuple[str, list[str]]:
    """The wanted figures of one pipeline report with a line saying where they come from (and a note when that report is older than the last run)."""
    figures, stale = pipeline_figures(project, stem, wanted)
    if not figures:
        return "", []
    note = f'<p class="small">{esc(t["borrowed"].format(f=stem + ".html"))}</p>' + (f'<p class="d-note">{esc(t["older"])}: {esc(stem)}.html</p>' if stale else "")
    # the line that says where the figures come from stays on the page of the first one
    return f'<div class="keep">{note}{figures[0]}</div>' + "".join(figures[1:]), figures


def track_length(track: dict) -> float:
    """The centreline length of a track (mm): the straight distance, or the arc through ``mid`` when the track has one."""
    (ax, ay), (bx, by) = track["start"], track["end"]
    chord = math.hypot(bx - ax, by - ay)
    if track.get("mid") is None:
        return chord
    mx, my = track["mid"]
    a, b = math.hypot(mx - ax, my - ay), math.hypot(bx - mx, by - my)
    cross = abs((mx - ax) * (by - ay) - (my - ay) * (bx - ax))  # twice the area of start, mid, end
    if cross < 1e-12:
        return a + b
    radius = a * b * chord / (2.0 * cross)
    # each half's angle at the centre from its chord; the two halves add up whatever the sweep (mid lies on the arc)
    half = [2.0 * math.asin(min(1.0, c / (2.0 * radius))) for c in (a, b)]
    if a * a > b * b + chord * chord:  # the start-mid half is itself more than a half circle
        half[0] = 2.0 * math.pi - half[0]
    if b * b > a * a + chord * chord:
        half[1] = 2.0 * math.pi - half[1]
    return radius * sum(half)


def carries(width_mm: float) -> float:
    """The current in A that heats an outer track of 35 um copper by 10 degC: IPC-2221, with the constants of ai-eda's own circuit report (precheck.py has the same)."""
    return 0.048 * 10 ** 0.44 * (width_mm * 0.035 / 0.0254 ** 2) ** 0.725


def width_note(board: Path, ir: dict, t: dict[str, str]) -> str:
    """The width of the tracks, from the narrowest to the widest, and the current that is good for, or an empty text without a track: no stage compares it with
    the circuit's currents. They are read from the ``board`` that is packed, which may have been widened after the run; the record has them where it tells none."""
    text = board.read_text(encoding="utf-8", errors="replace") if board.is_file() else ""
    given: list = [float(width) for width in re.findall(r"\((?:segment|arc)\s+(?:\((?:start|mid|end)\s[^()]*\)\s*)+\(width\s+([\d.]+)\)", text)]
    given = given or [track.get("width_mm") for track in (ir.get("pcb") or {}).get("tracks") or [] if isinstance(track, dict)]
    widths = [width for width in given if isinstance(width, (int, float)) and width > 0]
    ends = [min(widths), max(widths)] if widths else []

    def span(texts: list[str]) -> str:
        return "~".join(dict.fromkeys(texts))

    return t["width_note"].format(w=span([f"{width:g}" for width in ends]), a=span([f"{carries(width):.1f}" for width in ends])) if ends else ""


def copper(ir: dict) -> tuple[dict[str, int], dict[str, float], dict[str, set[str]], dict[str, int]]:
    """Per net, from the tracks and vias the IR records: segment count, summed segment length (mm), layers used, via count."""
    pcb = ir.get("pcb") or {}
    segments: dict[str, int] = {}
    length: dict[str, float] = {}
    layers: dict[str, set[str]] = {}
    vias: dict[str, int] = {}
    for tr in pcb.get("tracks") or []:
        if not isinstance(tr, dict):
            continue
        net = str(tr.get("net"))
        try:
            length[net] = length.get(net, 0.0) + track_length(tr)
        except (KeyError, TypeError, ValueError):
            pass
        segments[net] = segments.get(net, 0) + 1
        layers.setdefault(net, set()).add(str(tr.get("layer")))
    for via in pcb.get("vias") or []:
        if isinstance(via, dict):
            vias[str(via.get("net"))] = vias.get(str(via.get("net")), 0) + 1
    return segments, length, layers, vias


def bars_svg(title: str, rows: list[tuple[str, float]]) -> str:
    """Horizontal bars, one per ``(name, value)``, longest first as given; the value is printed at the end of its bar."""
    w, left, right, top, row_h = 680.0, 150.0, 60.0, 28.0, 16.0
    h = top + row_h * len(rows) + 10
    biggest = max((v for _, v in rows), default=0.0) or 1.0
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 {w:g} {h:g}" role="img" font-size="10" fill="#222"><title>{esc(title)}</title>',
           f'<text x="{left}" y="16" font-size="12" font-weight="600">{esc(title)}</text>']
    for i, (name, value) in enumerate(rows):
        y = top + row_h * i
        width = (w - left - right) * value / biggest
        out.append(f'<text x="{left - 6}" y="{y + 11:.1f}" text-anchor="end">{esc(name)}</text><rect class="bar" x="{left}" y="{y + 2:.1f}" width="{width:.1f}" height="{row_h - 5}" fill="#2a78d6"/>'
                   f'<text x="{left + width + 4:.1f}" y="{y + 11:.1f}">{value:.2f}</text>')
    out.append("</svg>")
    return "".join(out)


def net_table(ir: dict, t: dict[str, str], limit: int | None = None) -> tuple[str, int, int, int, int]:
    """The nets of the design with what the IR records about them (pins, track segments, copper length, vias, layers): the table and four counts."""
    segments, length, layers, vias = copper(ir)
    nets = [n for n in ir.get("nets") or [] if isinstance(n, dict)]
    routed = sum(1 for n in nets if segments.get(str(n.get("name"))))
    unrouted = sum(1 for n in nets if len(n.get("pins") or []) >= 2 and not segments.get(str(n.get("name"))))
    order = sorted(nets, key=lambda n: -length.get(str(n.get("name")), 0.0))[:limit] if limit is not None and len(nets) > limit else nets
    rows = []
    for n in order:
        name = str(n.get("name"))
        pins = [f"{pin.get('component_ref')}.{pin.get('pin_number')}" for pin in n.get("pins") or [] if isinstance(pin, dict)]
        rows.append([
            key_cell(name), key_cell(n.get("kind") or "-"), key_cell(n.get("net_class") or "-"), esc(", ".join(pins[:10]) + (f" … (+{len(pins) - 10})" if len(pins) > 10 else "")),
            key_cell(segments.get(name, 0)), key_cell(f"{length.get(name, 0.0):.2f}"), key_cell(vias.get(name, 0)), esc(", ".join(sorted(layers.get(name, []))) or "-"),
        ])
    html_table = table([t["net"], t["kind"], t["net_class"], t["pins"], t["segments"], t["length"], t["vias"], t["on_layers"]], rows)
    return html_table, len(nets), routed, unrouted, len(order)


def latest_results(ir: dict) -> dict[str, dict]:
    """The newest validation result of every check id (the IR keeps the whole log; the last entry of an id is the current one)."""
    newest: dict[str, dict] = {}
    for result in (ir.get("validation") or {}).get("results", []):
        newest[str(result.get("check_id"))] = result
    return newest


def status_cell(status: object) -> str:
    return f'<td class="{esc(status)}">{esc(status)}</td>'


def key_cell(text: object) -> str:
    """A cell that is never wrapped (a stage name, a reference, an id)."""
    return f'<td class="k">{esc(text)}</td>'


def badge(status: object, none: str) -> str:
    return f'<span class="{esc(status)}">{esc(status or none)}</span>'


def table(headers: list[str], rows: list[list[str]]) -> str:
    """An HTML table; cells are already HTML (escape text with :func:`esc` before passing it)."""
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(c if c.startswith("<td") else f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def figure(svg: str | None, caption: str, missing: str) -> str:
    if svg is None:
        return f'<p class="d-note">{esc(missing)}</p>'
    return f"<figure>{svg}<figcaption>{esc(caption)}</figcaption></figure>"


def quantity(traced: dict | None) -> str:
    if not isinstance(traced, dict) or traced.get("value") is None:
        return "-"
    value = traced["value"]
    text = f"{value:.6g}" if isinstance(value, float) else str(value)
    return f"{text} {traced.get('unit') or ''}".strip()


def requirements(ir: dict) -> list[dict]:
    return [r for r in (ir.get("requirements") or {}).get("requirements") or [] if isinstance(r, dict)]


def from_a_design_file(ir: dict) -> bool:
    """Whether the parts come from a design file: ai-eda then stamps every value ``user_requirement``, whoever chose it."""
    notes = [(c.get("provenance") or {}).get("note") for c in ir.get("components") or [] if isinstance(c, dict)]
    return any(str(note or "").startswith("design file sha256:") for note in notes)


def left_out(ir: dict) -> list[str]:
    """The requirement keys the user left out of the design (``requirements.left_out``), as text."""
    return [str(x.get("key") or x.get("id") or x) if isinstance(x, dict) else str(x) for x in (ir.get("requirements") or {}).get("left_out") or []]


def run_stopped(record: dict, stages: list[dict], t: dict[str, str]) -> str | None:
    """One sentence when the run record says the pipeline did not reach its last stage (aborted, blocked, no release outcome); ``None`` for a finished run."""
    state = record.get("state") if isinstance(record.get("state"), dict) else {}
    last = stages[-1].get("stage") if stages else "-"
    if record.get("aborted"):
        return t["s_aborted"].format(stage=record.get("aborted_stage") or last, why=record.get("aborted"))
    if state.get("blocked"):
        return t["s_blocked"].format(stage=last)
    if not any(s.get("stage") == "release" for s in stages):
        return t["s_short"].format(stage=last)
    return None


def page(title: str, lang: str, body: str, style: str = STYLE) -> str:
    return f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><title>{esc(title)}</title><style>{style}</style></head><body>{body}</body></html>'


def cover_html(kind: str, name: str, ir: dict, stages: list[dict], pipeline: dict, lang: str, stopped: str | None = None, finding: str = "") -> str:
    """The cover page: the kind of report, the project, a small table of facts and the pipeline's RELEASE line."""
    t = TEXT[lang]
    release = next((s for s in stages if s.get("stage") == "release"), {})
    topology = (ir.get("topology") or {}).get("name")
    rows = [
        (t["c_project"], esc(name)), (t["design"], esc((ir.get("topology") or {}).get("name") or "-")),
        (t["c_created"], esc(str((ir.get("project") or {}).get("created_at", "-"))[:10])), (t["c_issued"], esc(datetime.date.today().isoformat())),
        (t["c_tool"], esc(f"ai-eda {pipeline.get('ai_eda_version', '-')}")), (t["c_verdict"], badge(release.get("status"), t["none"])),
    ]
    facts = "".join(f"<tr>{key_cell(k)}<td>{v}</td></tr>" for k, v in rows)
    return (
        f'<section class="cover"><div><div class="kind">AI-EDA</div><h1>{esc(kind)}</h1><div class="sub">{esc(name)}{esc(" — " + str(topology) if topology else "")}</div>'
        + (f'<p class="d-note FAIL"><b>{esc(finding)}</b></p>' if finding else "")
        + f'<div class="rule"></div><table><tbody>{facts}</tbody></table>' + (f'<p class="d-note"><b>{esc(t["stopped"])}</b>: {esc(stopped)}</p>' if stopped else "")
        + f'</div><div class="foot">{esc(t["c_foot"])}</div></section>'
    )


def contents_html(entries: list[tuple[str, str, list[tuple[str, str]]]], lang: str, intro: str = "") -> str:
    """The contents page: ``(anchor, title, [(anchor, sub-title), ...])`` per chapter, each a link into the document; ``intro`` is a line under the list."""
    items = "".join(
        f'<li><a href="#{a}">{esc(title)}</a>' + ("<ol>" + "".join(f'<li><a href="#{sa}">{esc(st)}</a></li>' for sa, st in subs) + "</ol>" if subs else "") + "</li>"
        for a, title, subs in entries
    )
    note = f'<p class="small">{esc(intro)}</p>' if intro else ""
    return f'<section class="contents"><h2>{esc(TEXT[lang]["toc"])}</h2><ol>{items}</ol>{note}</section>'


def summary_html(project: Path, name: str, ir: dict, stages: list[dict], pictures: dict[str, Path], lang: str, pipeline: dict, stopped: str | None = None,
                 sheets: list[tuple[str, str]] | None = None) -> str:
    """``sheets``: name and title of the A4 sheets whose pictures ``pictures`` holds, else it holds the tool's own sheet."""
    t = TEXT[lang]
    status = {s.get("stage"): s for s in stages}
    results = latest_results(ir)
    open_stages = [s for s in stages if s.get("status") not in OK_STATUSES]
    release = status.get("release", {})
    bom: list[dict] = []
    no_bom = t["no_bom"]
    if (project / "bom.csv").exists():
        no_bom = t["bad_bom"]
        data = (project / "bom.csv").read_bytes()  # an edited BOM may be in another code page, or UTF-16 with its two mark bytes
        encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        try:
            bom = list(csv.DictReader(io.StringIO(data.decode(encoding, "replace"), newline="")))
        except csv.Error:  # Python before 3.11 refuses a NUL
            pass
        if bom and "MPN" not in bom[0]:  # saved with other separators: a count of its cells would be false
            bom = []
    unverified = sum(1 for row in bom if row.get("MPN") == "NOT_VERIFIED")  # counts of cells, copied: this script does not decide what is confirmed
    no_maker = sum(1 for row in bom if row.get("Manufacturer") == "NOT_VERIFIED")
    stop_line = f'<p class="d-note"><b>{esc(t["stopped"])}</b>: {esc(stopped)}</p>' if stopped else ""
    expectations = [e for e in ((ir.get("simulation") or {}).get("expectations") or []) if isinstance(e, dict)]
    passed = sum(1 for e in expectations if results.get(f"spice.{e.get('id')}", {}).get("status") == "PASS")

    def stage_line(stage_name: str, limit: int = 110) -> str:
        s = status.get(stage_name, {})
        return f"{badge(s.get('status'), t['none'])} — {esc(one_line(s.get('message'), limit))}"

    keys = ("h_overview", "h_bom", "h_sch", "h_sim", "h_net", "h_pcb", "h_open")
    title = {key: f"{n}. {t[key]}" for n, key in enumerate(keys, 1)}  # the numbers are made here, once
    heads = [(f"s{n}", title[key]) for n, key in enumerate(keys, 1)]
    finding = findings(project, ir, pipeline, t)
    edited = changed_since_checks(project, ir, pipeline, t)
    edit_line = f'<p class="d-note FAIL"><b>{esc(edited)}</b></p>' if edited else ""
    parts: list[str] = [cover_html(t["summary_title"], name, ir, stages, pipeline, lang, stopped, finding), contents_html([(a, title, []) for a, title in heads], lang)]
    # 1. at a glance: the verdict, a few facts, the requirements as key = value, the stages as name + status only
    parts.append(f'<h2 id="s1">{esc(title["h_overview"])}</h2>')
    parts.append(
        f'<p class="d-note"><b>RELEASE: {badge(release.get("status"), t["none"])}</b> — {esc(one_line(release.get("message"), 150))}<br>{esc(t["release_note"].format(n=len(open_stages), k=len(stages)))}</p>'
        f'{stop_line}{edit_line}<p class="small">{esc(t["copied"])}</p>'
    )
    parts.append(table([t["item"], t["content"]], [
        [key_cell(t["design"]), esc((ir.get("topology") or {}).get("name") or "-")],
        [key_cell(t["requirements"]), esc(", ".join(f"{r.get('key')} = {quantity(r.get('value'))}" for r in requirements(ir)) or "-")],
        *([[key_cell(t["left_out"]), esc(", ".join(left_out(ir)))]] if left_out(ir) else []),
        [key_cell(t["parts"]), esc(t["parts_n"].format(n=len(bom), u=unverified) if bom else no_bom)],
        [key_cell(t["sim"]), f"{badge(status.get('spice', {}).get('status'), t['none'])} — {esc(t['sim_n'].format(n=len(expectations), p=passed))}"],
        [key_cell("ERC"), stage_line("erc")], [key_cell("DRC"), stage_line("drc")], [key_cell(t["mfg"]), stage_line("manufacturing_outputs", 90)],
    ]))
    parts.append(f"<h3>{esc(t['stages'])}</h3>" + '<div class="chips">' + "".join(f"<div><span>{esc(s.get('stage'))}</span>{badge(s.get('status'), t['none'])}</div>" for s in stages) + "</div>")

    parts.append(f'<h2 class="page" id="s2">{esc(title["h_bom"])}</h2>')
    if bom:
        cols = [c for c in ("Reference", "Value", "Description", "Manufacturer", "MPN", "Footprint", "Qty") if c in bom[0]]
        parts.append(table(cols, [[(status_cell(row[c]) if row[c] == "NOT_VERIFIED" else key_cell(row[c] or "") if c in ("Reference", "Value", "Qty") else esc(row[c] or "")) for c in cols] for row in bom]))
        parts.append(f'<p class="small">{esc(t["bom_note"].format(n=len(bom), u=unverified, m=no_maker))}</p>')
    else:
        parts.append(f'<p class="d-note">{esc(no_bom)}</p>')

    parts.append(f'<h2 class="page" id="s3">{esc(title["h_sch"])}</h2>')
    drawn = [k for k in pictures if k.startswith("schematic")]
    if sheets:
        where = f"{OUT_DIR}/{SHEETS}"
        parts.append(f'<p>{esc(t["sch_intro"].format(n=len(sheets), folder=where, name=name))}</p>'
                     + table([t["sheet"], t["sheet_title"], t["file"]], [[f'<a href="#sheet{i}">{i}</a>', esc(called), esc(f"{stem}.kicad_sch")] for i, (stem, called) in enumerate(sheets, 1)])
                     + f'<p class="small">{esc(t["sch_same"].format(name=name))}</p><p>ERC: {stage_line("erc", 200)}</p>')
        for i, (stem, called) in enumerate(sheets, 1):
            picture = pictures.get(f"schematic{i - 1 or ''}")
            svg = inline_svg(picture) if picture else None
            parts.append(figure(fill_width(svg) if svg else None, f"{i}. {called} — {stem}.kicad_sch", t["no_sch"]).replace("<figure>", f'<figure class="sheet" id="sheet{i}">'))
    else:
        if not drawn:
            parts.append(figure(None, "", t["no_sch"]))
        for k in drawn:
            svg = inline_svg(pictures[k])
            if svg is not None and len(drawn) == 1:  # one sheet: show the circuit, not the empty rest of the sheet
                svg = crop_svg(svg, circuit_box(project / f"{name}.kicad_sch"))
            parts.append(figure(svg, f"{pictures[k].name} — {t['drawn']} {name}.kicad_sch", t["no_sch"]))
        parts.append(f"<p>ERC: {stage_line('erc', 200)}</p>")

    parts.append(f'<h2 class="page" id="s4">{esc(title["h_sim"])}</h2>')
    parts.append(f"<p>{esc(t['spice_stage'])}: {stage_line('spice', 300)}</p>" + models_html(results.get("spice", {}), t))
    rows = []
    for e in expectations:
        r = results.get(f"spice.{e.get('id')}", {})
        measured = (r.get("details") or {}).get("measured")
        rows.append([
            key_cell(e.get("id")), esc(f"{e.get('analysis_id')}: {e.get('vector')} ({e.get('reduce')})"), key_cell(quantity(e.get("nominal"))),
            key_cell(f"{measured:.6g}" if isinstance(measured, (int, float)) and not isinstance(measured, bool) else "-"),
            status_cell(r.get("status", t["none"])), esc(one_line(r.get("message"), 160)), esc(e.get("requirement_id") or "-"),
        ])
    parts.append(table([t["exp"], t["what"], t["nominal"], t["measured"], t["verdict"], t["message"], t["verifies"]], rows) if rows else f'<p class="d-note">{esc(t["no_exp"])}</p>')
    other = [(k, r) for k, r in results.items() if k in ("calc.recompute", "component.fit", "domain.power.thermal", "domain.analog.bias")]
    if other:
        parts.append(f"<h3>{esc(t['other_checks'])}</h3>" + table([t["check"], t["status"], t["message"]], [[key_cell(k), status_cell(r.get("status")), esc(one_line(r.get("message"), 200))] for k, r in other]))
    sim_figures, sim_list = borrowed_html(project, "04_최종_보고서", SIM_FIGURES, t) if lang == "ko" else ("", [])
    covered = tuple(html.unescape(title) for f in sim_list for title in re.findall(r"<title>(.*?)</title>", f, re.S) if WAVE_TITLE in title)
    parts.append(f'<p class="small">{esc(t["see_detail"])}</p>')
    parts.append(f"<h3>{esc(t['wave'])}</h3>" + sim_figures + waveforms_html(project, name, ir, t, covered))

    parts.append(f'<h2 class="page" id="s5">{esc(title["h_net"])}</h2>')
    nets_html, n_nets, n_routed, n_unrouted, n_shown = net_table(ir, t, limit=40)
    parts.append(f'<p class="small">{esc(t["net_note"].format(n=n_nets, r=n_routed, u=n_unrouted))}' + (f' {esc(t["net_more"].format(k=n_shown, n=n_nets))}' if n_shown < n_nets else "") + "</p>" + nets_html)
    net_figures, _ = borrowed_html(project, "03_회로_보고서", NET_FIGURES, t) if lang == "ko" else ("", [])
    if net_figures:
        parts.append(net_figures)
    else:  # no pipeline figure to repeat (English report, or the stage reports are missing): the same numbers as bars
        longest = sorted(((n, v) for n, v in copper(ir)[1].items() if v > 0), key=lambda item: -item[1])[:25]
        if longest:
            parts.append(f'<figure>{bars_svg(t["net_chart"], longest)}<figcaption>{esc(t["net_chart_cap"].format(k=len(longest)))}</figcaption></figure>')

    parts.append(f'<h2 class="page" id="s6">{esc(title["h_pcb"])}</h2>' + edit_line)
    pcb = ir.get("pcb") or {}
    gerbers = sorted(p.name for p in (project / "gerber").glob("*")) if (project / "gerber").is_dir() else []
    widths = width_note(project / f"{name}.kicad_pcb", ir, t)
    parts.append(table([t["item"], t["content"]], [
        [key_cell(t["layers"]), esc(", ".join(str(layer.get("name")) for layer in pcb.get("layers", []) if isinstance(layer, dict)) or "-")],
        [key_cell(t["placed"]), esc(len(pcb.get("placements", [])))], [key_cell(t["tracks"]), esc(f"{len(pcb.get('tracks', []))} / {len(pcb.get('vias', []))}")],
        *([[key_cell(t["width"]), esc(widths)]] if widths else []),
        [key_cell(t["pcb_compile"]), stage_line("pcb", 60)], [key_cell("DRC"), stage_line("drc", 200)], [key_cell(t["mfg"]), stage_line("manufacturing_outputs", 200)],
        [key_cell(t["gerbers"]), esc(", ".join(gerbers) or t["nofile"])],
    ]))
    board_figures, _ = borrowed_html(project, "03_회로_보고서", BOARD_FIGURES, t) if lang == "ko" else ("", [])
    if board_figures:  # the pipeline's own board picture: both copper layers in colour with the part names, as in the detailed report
        parts.append(f'<div class="board">{board_figures}</div>')  # no higher than what the table above leaves of the page
    else:  # English report, or no stage report: KiCad's rendering of each side
        for key, caption in (("board_top", t["top"]), ("board_bottom", t["bottom"])):
            svg = inline_svg(pictures[key]) if key in pictures else None
            parts.append(figure(fill_width(svg) if svg else None, f"{caption} — {t['drawn']} {name}.kicad_pcb", f"{t['no_board_pic']} ({caption})").replace("<figure>", '<figure class="board">'))

    parts.append(f'<h2 class="page" id="s7">{esc(title["h_open"])}</h2>')
    parts.append(stop_line)
    counts: dict[str, int] = {}
    for r in results.values():
        counts[str(r.get("status"))] = counts.get(str(r.get("status")), 0) + 1
    parts.append(f'<p class="small">{esc(t["latest"])}: ' + esc(", ".join(f"{k} {v}" for k, v in sorted(counts.items()))) + f". {esc(t['see_detail'])}</p>")  # below the table it stood alone on a page
    if open_stages:
        rows = []
        for s in open_stages:
            said = [esc(t.get(f"w_{s.get('stage')}", "")), f'<span class="small">{esc(one_line(s["message"], 100))}</span>' if s.get("message") else ""]
            rows.append([key_cell(s.get("stage")), status_cell(s.get("status")), "<br>".join(text for text in said if text)])
        parts.append(table([t["stage"], t["status"], t["reason"]], rows))
    elif not stopped:  # only a finished run with every recorded stage PASS / NOT_APPLICABLE may say so
        parts.append(f"<p>{esc(t['all_pass'])}</p>")
    return page(f"{t['summary_title']}: {name}", lang, "".join(parts))


def models_html(spice: dict, t: dict[str, str]) -> str:
    """What the simulation's verdicts are about, as the pipeline recorded it: the conditions, the model cards with their notes, the parts left out."""
    details = spice.get("details") or {}
    conditions, text = details.get("conditions") or {}, ""
    if conditions.get("corners") == "not simulated" and conditions.get("temperature_c") is not None:
        text += f'<p class="d-note">{esc(t["calculated"].format(c=quantity({"value": conditions["temperature_c"]})))}</p>'
    cards = [[key_cell(card.get("of")), esc(re.sub(r"^.*?\bmodel card sha256:[0-9a-f]+ (?:from )?", "", one_line(card.get("note"))))] for card in details.get("model_cards") or []]
    if cards:
        text += table([t["parts"], t["models"]], cards)
    left = [str(part.get("ref")) for part in details.get("excluded") or [] if part.get("reason") != "mechanical mounting hole"]
    return text + (f'<p class="small">{esc(t["excluded"].format(refs=", ".join(left)))}</p>' if left else "")


def detail_html(project: Path, name: str, ir: dict, stages: list[dict], lang: str, pipeline: dict, stopped: str | None = None) -> tuple[str, int, list[str], list[str]]:
    """Full stage messages, requirements and nets, then the pipeline's own reports bound with a table of contents.

    Also returns how many reports were bound, the names of the ones that are missing, and the names of the ones that
    are older than pipeline.json (written before the last run and not rewritten since).
    """
    t = TEXT[lang]
    sources = [project / "reports" / f"{stem}.html" for stem in STAGE_REPORTS] if lang == "ko" else [project / "report.html"]
    reqs = requirements(ir)
    req_rows = []
    for r in reqs:
        value = r.get("value") if isinstance(r.get("value"), dict) else {}
        provenance = value.get("provenance") if isinstance(value.get("provenance"), dict) else {}
        req_rows.append([key_cell(r.get("id")), esc(r.get("text")), esc(quantity(value)), esc(provenance.get("kind", "-"))])
    reqs_html = table(["id", t["requirements"], t["value"], t["source"]], req_rows)
    if left_out(ir):
        reqs_html += f'<p class="small">{esc(t["left_out"])}: {esc(", ".join(left_out(ir)))}</p>'
    stop_line = f'<p class="d-note"><b>{esc(t["stopped"])}</b>: {esc(stopped)}</p>' if stopped else ""
    chapters: list[tuple[str, str]] = [
        (t["ch_stages"], stop_line + table([t["stage"], t["status"], t["message"]], [[key_cell(s.get("stage")), status_cell(s.get("status")), esc(one_line(s.get("message")))] for s in stages])),
        (t["ch_reqs"], reqs_html),
        (t["ch_nets"], net_table(ir, t)[0]),
    ]
    toc: list[tuple[str, str, list[tuple[str, str]]]] = [(f"c{n}", f"{n}. {title}", []) for n, (title, _) in enumerate(chapters, 1)]
    sections = [f'<section{" class=bound" if n > 1 else ""} id="c{n}"><h2>{n}. {esc(title)}</h2>{body}</section>' for n, (title, body) in enumerate(chapters, 1)]
    styles, bound = "", 0
    missing = [p.name for p in sources if not p.exists()]
    record = project / "pipeline.json"
    older: list[str] = []
    for path in sources:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if not styles:
            m = re.search(r"<style>(.*?)</style>", text, re.S)
            styles = m.group(1) if m else ""
        m = re.search(r"<body[^>]*>(.*)</body>", text, re.S)
        body = m.group(1) if m else text
        if path.name == "report.html":  # its links are relative to the project folder; this page lives one level down
            body = body.replace('href="reports/', 'href="../reports/')
        stale = record.exists() and path.stat().st_mtime < run_started(record)
        if stale:
            older.append(path.name)
        n = len(sections) + 1
        counter = iter(range(1, 100_000))
        heads: list[tuple[str, str]] = []

        def anchor(match: re.Match[str], n: int = n, counter=counter, heads: list[tuple[str, str]] = heads) -> str:
            ident = f"c{n}-{next(counter)}"
            heads.append((ident, html.unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()))  # tags off, entities back to text: escaped once, where printed
            return f'<h2 id="{ident}"{match.group(1)}>{match.group(2)}</h2>'

        body = re.sub(r"<h2([^>]*)>(.*?)</h2>", anchor, body, flags=re.S)
        title = re.search(r"<title>(.*?)</title>", text, re.S)
        label = re.sub(r"\s+", " ", html.unescape(title.group(1))).strip() if title else path.stem
        toc.append((f"c{n}", f"{n}. {label}", heads))
        flag = f'<p class="d-note">{esc(t["older"])}: {esc(path.name)}</p>' if stale else ""
        sections.append(f'<section class="bound" id="c{n}">{flag}{body}</section>')
        bound += 1
    if missing:
        sections.append(f'<p class="d-note">{esc(t["missing_reports"])} {esc(", ".join(missing))}</p>')
    intro = t["detail_intro"].format(n=bound) + (" " + t["from_file"] if from_a_design_file(ir) else "")
    cover = cover_html(t["detail_title"], name, ir, stages, pipeline, lang, stopped, findings(project, ir, pipeline, t)) + contents_html(toc, lang, intro)
    # the pipeline's own style first (its reports rely on it), then this script's tables and table of contents
    return page(f"{t['detail_title']}: {name}", lang, cover + "".join(sections), styles + "\n" + STYLE), bound, missing, older


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def hash_matches(recorded: str, actual: str) -> bool:
    recorded = recorded.lower()
    return (recorded[7:] if recorded.startswith("sha256:") else recorded) == actual


def file_set_sha256(paths: list[Path]) -> str:
    """The pipeline's hash of a set of files: the name and the bytes of each, sorted by name (``hash_file_set`` in ai_eda/ir/project.py)."""
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.name):
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


#: the artifacts a board is ordered or built from: a change to one of them after the checks is said first in every output
CHECKED_KINDS = ("spice_netlist", "kicad_sch", "kicad_pro", "kicad_pcb", "bom", "cpl", "gerber", "drill")


def project_folders(project: Path, ir: dict, record: dict) -> list[str]:
    """The folders the records may have been written in, the surest first: the one ir.json names (`ai-eda relocate` changes it
    together with the artifact paths), the one the last run worked in, and this one."""
    ran, meta = record.get("ir_file"), ir.get("project")
    folder = meta.get("workdir") if isinstance(meta, dict) else None
    ran_in = str((PureWindowsPath if PureWindowsPath(ran).drive else PurePosixPath)(ran).parent) if isinstance(ran, str) and ran else ""
    return [f for f in (folder, ran_in, str(project)) if isinstance(f, str) and f]


def recorded_path(project: Path, reference: str, folders: list[str]) -> Path | None:
    """Where a file the records name lies in this folder, also after the folder was copied, moved or taken to another
    system; ``None`` when it was recorded outside all of ``folders`` (:func:`project_folders`)."""
    flavour = PureWindowsPath if PureWindowsPath(reference).drive else PurePosixPath  # the spelling of the system that wrote the record
    path = flavour(reference)
    if not path.is_absolute():
        return None if path.drive else project / reference

    def below(target: PurePath, roots: list[PurePath]) -> Path | None:
        for root in roots:
            try:
                return project.joinpath(*target.relative_to(root).parts)
            except ValueError:
                continue
        return None

    roots = [flavour(f) for f in folders]
    found = below(path, roots)
    if found is None and (flavour is PureWindowsPath) == (os.name == "nt"):  # one folder can have two names here: a link, macOS /var, a Windows short name
        found = below(Path(reference).parent.resolve() / path.name, [*roots, *(Path(f).resolve() for f in folders)])
    return found


def changed_since_checks(project: Path, ir: dict, record: dict, t: dict[str, str]) -> str:
    """The design and manufacturing files whose bytes are not the ones the pipeline recorded, and those that could not be compared; empty when all match."""
    artifacts, folders = ir.get("artifacts"), project_folders(project, ir, record)
    found: list[str] = []
    unknown: list[str] = []
    known: set[Path] = set()
    for key, artifact in sorted((artifacts if isinstance(artifacts, dict) else {}).items()):
        if not isinstance(artifact, dict) or str(artifact.get("kind") or key) not in CHECKED_KINDS or not artifact.get("content_hash"):
            continue
        members = [str(f) for f in artifact.get("files") or []]
        paths = [recorded_path(project, f, folders) for f in members or [str(artifact.get("path"))]]
        here = [p for p in paths if p is not None]
        if len(here) != len(paths):
            unknown.append(str(key))
            continue
        known.update(here)
        gone = [p for p in here if not p.is_file()]
        if gone:
            found += [f"{p.relative_to(project).as_posix()} ({t['gone']})" for p in gone]
        elif not hash_matches(str(artifact["content_hash"]), file_set_sha256(here) if members else file_sha256(here[0])):
            found.append(", ".join(p.relative_to(project).as_posix() for p in here) if len(here) < 3 else f"{here[0].parent.relative_to(project).as_posix()}/ ({key}, {len(here)})")
    if not unknown:  # a second file for a layer or the drills, put there by hand, would go to the manufacturer unnoticed
        for folder in sorted({p.parent for p in known} - {project}):
            added = [p.relative_to(project) for p in sorted(folder.iterdir()) if p.is_file() and p not in known] if folder.is_dir() else []
            found += [f"{p.as_posix()} ({t['added']})" for p in added if not exclusion_reason(p, str((ir.get("project") or {}).get("id") or ""))]
    return " ".join([t["edited"].format(f="; ".join(dict.fromkeys(found)))] * bool(found) + [t["unknown"].format(f=", ".join(unknown))] * bool(unknown))


def findings(project: Path, ir: dict, record: dict, t: dict[str, str]) -> str:
    """What the cover of both reports says before anything else: records that do not belong together, files changed after the checks."""
    return " ".join(first_findings(project, ir, record, t))


def first_findings(project: Path, ir: dict, record: dict, t: dict[str, str]) -> list[str]:
    mismatch = pipeline_association(project, record)["outcome"] == "mismatch"
    return [x for x in (t["mismatch"] if mismatch else "", changed_since_checks(project, ir, record, t)) if x]


def pipeline_association(project: Path, pipeline: dict) -> dict:
    recorded = pipeline.get("ir_file_sha256")
    actual = file_sha256(project / "ir.json")
    outcome = "not_recorded" if not recorded else "match" if hash_matches(str(recorded), actual) else "mismatch"
    return {"outcome": outcome, "recorded_sha256": recorded, "sha256": actual,
            "message": TEXT["en"]["mismatch"] if outcome == "mismatch" else ""}


def record_references(value: object, location: str):
    """Only reference fields, never paths guessed from messages, notes or URLs."""
    if isinstance(value, str) and value:
        yield location, value, None
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from record_references(item, f"{location}[{i}]")
    elif isinstance(value, dict):
        if value.get("path"):
            # with ``files`` the recorded hash covers the whole set, never this one file (see ``file_sets`` in the index)
            yield location + ".path", value["path"], None if value.get("files") else value.get("content_hash") or value.get("sha256")
        elif value.get("url"):
            yield location + ".url", value["url"], None
        for key in ("files", "evidence", "artifact"):
            if key in value:
                yield from record_references(value[key], location + "." + key)


def spice_references(value: object, location: str):
    if isinstance(value, dict):
        for key, item in sorted(value.items()):
            if key in ("raw_output_path", "deck_path", "netlist_path", "output_dir", "result_dir", "workdir") and isinstance(item, str) and item:
                yield location + "." + key, item, value.get(key[:-5] + "_hash") if key.endswith("_path") else None
            elif isinstance(item, (dict, list)):
                yield from spice_references(item, location + "." + key)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from spice_references(item, f"{location}[{i}]")


SOURCE_SUFFIXES = {".pdf", ".html", ".htm", ".txt", ".md", ".json"}
MODEL_SUFFIXES = {".step", ".stp", ".glb", ".png"}
SPICE_SUFFIXES = {".raw", ".cir", ".spice", ".sp", ".ckt", ".lib", ".mod", ".json", ".log", ".txt"}


def exclusion_reason(relative: Path, name: str = "") -> str:
    """Why a file is not packaged, or an empty text. ``name`` is the project id: its own files keep their name whatever it is."""
    parts = [p.casefold() for p in relative.parts]
    own = bool(name) and relative.name.startswith((name + ".", name + "-"))
    if any(p.startswith(".") or p.split(".")[0] in ("private", "secrets", "credentials", "__pycache__") for p in (parts[:-1] if own else parts)):
        return "hidden, lock or private path"
    if any(":" in p or any(ord(c) < 32 for c in p) for p in parts):
        return "unsafe archive path"
    if relative.suffix.lower() in (".key", ".pem", ".pfx", ".p12", ".env", ".kicad_prl"):
        return "private/local settings file"
    return ""


def delivery_index(project: Path, name: str, files: list[Path], moved: dict[str, str] | None = None) -> tuple[dict, dict[str, Path]]:
    """Index paths relative to the ZIP extraction directory; keep every record occurrence. ``moved``: the files whose place in the zip is
    not that in the project folder, by both places."""
    project = project.resolve()
    ir, pipeline = load_json(project / "ir.json"), load_json(project / "pipeline.json")
    folders = project_folders(project, ir, pipeline)
    pending = []
    for i, result in enumerate((ir.get("validation") or {}).get("results") or []):
        if isinstance(result, dict):
            for field in ("evidence", "artifact"):
                pending.extend(record_references(result.get(field), f"ir.json:validation.results[{i}].{field}"))
    artifacts = ir.get("artifacts") or {}
    if isinstance(artifacts, dict):
        for key, artifact in sorted(artifacts.items()):
            pending.extend(record_references(artifact, f"ir.json:artifacts.{key}"))
    else:
        pending.extend(record_references(artifacts, "ir.json:artifacts"))
    pending.extend(("listed file", p.relative_to(project).as_posix(), None) for p in files)
    pending.extend(("listed folder", folder, None) for folder in ("sources", "3d") if (project / folder).exists())
    rows, selected, metadata = [], {}, {}
    expanded, parsed = set(), set()
    newest: dict[str, str] = {}

    def expand(folder: Path, location: str) -> None:
        if folder in expanded:
            return
        expanded.add(folder)
        for child in sorted(folder.iterdir()):
            pending.append((location, child.relative_to(project).as_posix(), None))

    def below(path: Path | None) -> Path | None:
        """``path`` when it lies in the project folder, by its name and by where a link leads, else ``None``."""
        if path is None:
            return None
        path = Path(os.path.abspath(path))
        try:
            if path != project and project not in path.parents:
                # the project folder spelled another way (a Windows 8.3 short name such as RUNNER~1, macOS /var for
                # /private/var, a symlinked parent): judged by where the file really is, then named by that place
                path = project / path.resolve().relative_to(project)
            path.resolve().relative_to(project)
        except ValueError:
            return None
        return path

    for location, reference, recorded in pending:
        row = {"record": location, "reference": reference, "recorded_sha256": recorded,
               "outcome": "excluded", "package_path": None}
        rows.append(row)
        if not isinstance(reference, str) or "://" in reference:
            row["reason"] = "not a local file reference; no network fetch"
            continue
        # Do not reinterpret a foreign absolute path as a relative filename on POSIX.
        windows = PureWindowsPath(reference)
        foreign = windows.drive and (os.name != "nt" or not windows.is_absolute())
        path = None if foreign else below(project / Path(reference.replace("\\", "/")))
        if path is None and "\0" not in reference:  # the folder was copied, moved or taken to another system after the record was written
            path = below(recorded_path(project, reference, folders))
        if path is None:
            row["outcome"] = "outside_project"
            continue
        relative, resolved = path.relative_to(project), path.resolve()
        reason = exclusion_reason(relative, name) or exclusion_reason(resolved.relative_to(project), name)
        if reason:
            row["reason"] = reason
            continue
        if not path.exists():
            row["outcome"] = "missing"
            continue
        if path.is_dir():
            # Directory references can expand only these explicit evidence folders.
            if not relative.parts or relative.parts[0] not in ("sources", "3d", "spice") or path.is_symlink() or resolved != path:
                row["reason"] = "directory expansion not permitted"
                continue
            expand(path, location + " -> folder")
            row.update(outcome="included", kind="directory", package_path=f"{name}/{relative.as_posix()}")
            continue
        if not path.is_file():
            row["reason"] = "not a regular file"
            continue
        permitted = {"sources": SOURCE_SUFFIXES, "3d": MODEL_SUFFIXES}.get(relative.parts[0])
        if permitted is not None and path.suffix.lower() not in permitted:
            row["reason"] = "file type not permitted in this listed folder"
            continue
        package_path = f"{name}/{(moved or {}).get(relative.as_posix(), relative.as_posix())}"
        if package_path not in metadata:
            metadata[package_path] = {"sha256": file_sha256(path), "size": path.stat().st_size}
        row.update(metadata[package_path], outcome="included", kind="file", package_path=package_path)
        if recorded:  # the log keeps every run's records: the last one of a file is the current one
            newest[package_path] = str(recorded)
        selected[package_path] = path
        if relative.parts[0] == "spice":
            if path.suffix.lower() == ".json" and resolved not in parsed:
                parsed.add(resolved)
                pending.extend(spice_references(load_json(path), relative.as_posix()))
            if path.suffix.lower() == ".raw" and path.parent != project / "spice":
                # Companion decks/logs in the referenced analysis folder, not all project files.
                if path.parent not in expanded:
                    expanded.add(path.parent)
                    pending.extend((relative.as_posix() + " -> analysis folder", p.relative_to(project).as_posix(), None)
                                   for p in sorted(path.parent.iterdir()) if p.is_file() and p.suffix.lower() in SPICE_SUFFIXES)
    # kept in the package: the index says that a file's bytes are not the recorded ones instead of leaving it out
    changed = {p for p, recorded in newest.items() if not hash_matches(recorded, metadata[p]["sha256"])}
    for row in rows:
        if row.get("kind") == "file" and row["recorded_sha256"] and not hash_matches(str(row["recorded_sha256"]), row["sha256"]):
            if row["package_path"] in changed:
                row.update(outcome="included_changed", reason="the recorded hash differs from the current bytes (changed after it was recorded); packaged as it is now")
            else:
                row["superseded_record"] = True  # an earlier run's record of a file that a later record matches
    # every other row naming a file whose recorded hash differs says so too, so no row reads as a matching record
    for row in rows:
        if row["package_path"] in changed and row["outcome"] == "included":
            row["changed_since_record"] = True
    for row in rows:
        if row.get("kind") == "directory" and not any(p.startswith(row["package_path"] + "/") for p in selected):
            row.update(outcome="excluded", package_path=None, reason="directory has no included files")
    file_sets = []
    for key, artifact in sorted(artifacts.items()) if isinstance(artifacts, dict) else ():
        if isinstance(artifact, dict) and artifact.get("files") and artifact.get("content_hash"):
            paths = [recorded_path(project, str(f), folders) for f in artifact["files"]]
            here = [p for p in paths if p is not None]
            actual = file_set_sha256(here) if len(here) == len(paths) and all(p.is_file() for p in here) else None
            file_sets.append({"record": f"ir.json:artifacts.{key}", "files": len(paths), "recorded_sha256": artifact["content_hash"], "sha256": actual,
                              "outcome": "not_compared" if len(here) != len(paths) else "missing" if actual is None else "match" if hash_matches(str(artifact["content_hash"]), actual) else "changed"})
    return {"schema_version": 1, "path_base": "ZIP extraction directory",
            "pipeline_ir_association": pipeline_association(project, pipeline),
            "policy": "Only referenced files and listed folders; hidden/private paths and locks excluded. A file whose recorded hash differs from its current bytes is packaged as it is now with outcome included_changed. Records are unchanged.",
            "file_sets": file_sets,
            "references": sorted(rows, key=lambda r: (str(r["reference"]), r["record"])),
            "files": {p: metadata[p] for p in sorted(selected)}}, selected


def own_reports(out: Path) -> list[Path]:
    """The report files this script writes into ``out`` (both languages, .html and .pdf) that exist now."""
    stems = sorted({TEXT[lang][key] for lang in TEXT for key in ("summary_stem", "detail_stem")})
    return [p for stem in stems for p in (out / f"{stem}.html", out / f"{stem}.pdf") if p.is_file()]


def safe_name(name: str) -> bool:
    """Whether a project id can name files inside the project folder and the zip's top folder: one plain name, no path."""
    return bool(name) and name not in (".", "..") and not any(c in name for c in '/\\:') and not any(ord(c) < 32 for c in name)


def make_zip(project: Path, name: str, stages: list[dict], notes: list[str], summary_stem: str, stopped: str | None = None, *, lang: str = "en", target: Path | None = None,
             drawn: list[Path] | None = None) -> Path:
    """``drawn``: the files of the KiCad project with the A4 sheets. It then stands on top in the zip, the only one to open, and the files
    ai-eda wrote and checked under RECORD."""
    project = project.resolve()
    if not safe_name(name):
        raise ValueError("project id must be a single safe archive folder name")
    # the project's own files by their exact names (an id with [ or * in it is not a pattern), the folders by pattern
    files = [p for p in (project / f"{name}{ext}" for ext in (".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_prl", ".cir")) if p.is_file()]
    for pattern in ("bom.csv", "cpl.csv", "ir.json", "pipeline.json", "report.html", "gerber/*", "reports/*", f"{OUT_DIR}/pictures/*.svg"):
        files += [p for p in sorted(project.glob(pattern)) if p.is_file()]
    files += own_reports(project / OUT_DIR)  # the two reports this script wrote, not whatever else lies in deliverables/
    moved = {f"{name}{ext}": f"{RECORD}/{name}{ext}" for ext in (".kicad_pro", ".kicad_sch", ".kicad_pcb")} if drawn else {}
    moved.update({p.resolve().relative_to(project).as_posix(): p.name for p in drawn or []})
    index, selected = delivery_index(project, name, files + (drawn or []), moved)
    t = TEXT[lang]
    ir = load_json(project / "ir.json")
    first, widths = first_findings(project, ir, load_json(project / "pipeline.json"), t), width_note(project / f"{name}.kicad_pcb", ir, t)
    notes = [n for n in notes if n not in first]
    rewritten = sorted({r["package_path"] for r in index["references"] if r["outcome"] == "included_changed"})
    outside = {r["reference"] for r in index["references"] if r["outcome"] == "outside_project"}
    pdf = project / OUT_DIR / f"{summary_stem}.pdf"
    summary = f"{OUT_DIR}/{summary_stem}.{'pdf' if pdf.is_file() and pdf.stat().st_size > 0 else 'html'}"  # the file that is really in the zip
    readme = [
        t["r_title"].format(name=name), "",
        *[line for text in first for line in (text, "")],
        t["r_open"].format(name=name), *([t["r_sheets"].format(n=sum(p.suffix == ".kicad_sch" for p in drawn) - 1, name=name, record=RECORD)] if drawn else []), "",
        t["r_stages"], *[f"  {str(s.get('stage')):<24} {s.get('status')}" for s in stages], *([f"  {t['stopped'].upper()}: {stopped}"] if stopped else []), "",
        t["r_not_pass"].format(summary=summary), *([f"{t['width']}: {widths}"] if widths else []), *([""] + notes if notes else []), "",
        t["r_contents"].format(out=OUT_DIR),
        *([t["r_rewritten"].format(n=len(rewritten), files=", ".join(p.split("/", 1)[1] for p in rewritten))] if rewritten else []),
        *([t["r_outside"].format(n=len(outside))] if outside else []), "",
        t["r_paths"],
    ]
    generated = {f"{name}/README.txt": ("\n".join(readme) + "\n").encode("utf-8")}
    archive_paths = [*selected, *generated, f"{name}/delivery-index.json"]
    if len({p.casefold() for p in archive_paths}) != len(archive_paths):
        raise ValueError("duplicate archive path (including case-insensitive or generated-file collision)")
    for path, data in generated.items():
        index["files"][path] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    index["files"] = dict(sorted(index["files"].items()))
    generated[f"{name}/delivery-index.json"] = (json.dumps(index, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    target = target or project / f"{name}_deliverables.zip"
    # Validate before replacing an existing package, and hash the exact bytes written.
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".zip", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as z:
            for archive_path in sorted(archive_paths):
                if archive_path in generated:
                    z.writestr(archive_path, generated[archive_path])
                else:
                    path = selected[archive_path]
                    data = path.read_bytes()
                    info = index["files"][archive_path]
                    if hashlib.sha256(data).hexdigest() != info["sha256"] or len(data) != info["size"]:
                        raise ValueError(f"file changed while packaging: {path}")
                    z.writestr(zipfile.ZipInfo.from_file(path, archive_path, strict_timestamps=False), data, compress_type=zipfile.ZIP_DEFLATED)
        if os.name == "posix":  # a temporary file is private (0600); the package gets the mode any other new file would
            mask = os.umask(0)
            os.umask(mask)
            os.chmod(temporary, 0o666 & ~mask)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def large_zip_note(package: Path, limit: int = 20_000_000) -> str:
    """What makes the zip too large for most mail servers, or an empty text: a finely stepped simulation leaves tens of MB of samples."""
    size = package.stat().st_size
    if size <= limit:
        return ""
    with zipfile.ZipFile(package) as z:
        samples = sum(i.compress_size for i in z.infolist() if "/spice/" in i.filename)
    return f"The zip has {size / 1e6:.0f} MB, {samples / 1e6:.0f} MB of them the simulation's own records (the folder spice/); the board, the parts list and the reports need none of it."


def os_error_message(e: OSError) -> str:
    """What to tell the user about a file the script could not write or replace, by the error's kind."""
    what = e.filename or e
    if e.errno == errno.ENOSPC:
        return f"cannot write {what}: the disk is full - free some space and run again"
    if e.errno == errno.EROFS:
        return f"cannot write {what}: the folder is on a read-only file system"
    if isinstance(e, PermissionError):  # on Windows a file held open by another program is also refused this way
        return f"cannot write or replace {what}: permission denied - it may be open in another program, or the folder is not writable"
    return f"cannot write or replace {what}: {e.strerror or e}"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a Korean file name on a console of another code page is printed escaped, not a crash
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="backslashreplace")
            except (ValueError, OSError):
                pass
    ap = argparse.ArgumentParser(description="two PDF reports and one zip from a finished ai-eda project")
    ap.add_argument("project", help="the project folder or its ir.json")
    ap.add_argument("--lang", choices=sorted(TEXT), default="ko", help="language of the two reports and the README in the zip (default ko); ask the user which one they want")
    ap.add_argument("--blocks", metavar="FILE.json", help="how the schematic is divided into blocks and what they are called (default: as in the last drawing, else guessed)")
    ap.add_argument("--no-pdf", action="store_true", help="write the .html reports only")
    args = ap.parse_args(argv)
    given = Path(args.project).resolve()
    project = given.parent if given.is_file() else given
    ir = load_json(project / "ir.json")
    if not ir:
        print(f"{project}: no readable ir.json", file=sys.stderr)
        return 2
    name = str((ir.get("project") if isinstance(ir.get("project"), dict) else {}).get("id") or project.name)
    if not safe_name(name):  # checked before any file is read or written: an id like "../x" would name files outside the project
        print(f"{project}: the project id {name!r} in ir.json is not a single plain name; nothing was written", file=sys.stderr)
        return 2
    record = load_json(project / "pipeline.json")
    state = record.get("state") if isinstance(record.get("state"), dict) else {}
    stages = [s for s in state.get("outcomes") or [] if isinstance(s, dict)] if isinstance(state.get("outcomes"), list) else []
    if not stages:  # no record of what the pipeline found: nothing honest can be reported
        print(f"{project}: pipeline.json records no stage outcome (missing, unreadable or empty) - run `ai-eda run` first; nothing was written", file=sys.stderr)
        return 1
    if not (project / f"{name}.kicad_pcb").exists():
        print(f"{project}: no {name}.kicad_pcb yet - run the pipeline to the PCB stage first", file=sys.stderr)
        return 1
    t = TEXT[args.lang]
    notes: list[tuple[bool, dict[str, str]]] = []

    def note(key: str, warning: bool = False, **values: dict) -> None:
        """A sentence in English for the console and in the report's language for the README; ``warning`` for one that opens both."""
        notes.append((warning, {lang: TEXT[lang][key].format(**{k: v[lang] if isinstance(v, dict) else v for k, v in values.items()}) for lang in {"en", args.lang}}))

    out = project / OUT_DIR
    for folder in (out, out / "pictures", out / SHEETS):  # a link would make this script delete and write files somewhere else
        if folder.exists() and folder.resolve() != project / folder.relative_to(project):
            print(f"{folder} is a link to {folder.resolve()}: this script writes only inside the project folder; nothing was written", file=sys.stderr)
            return 2
    try:
        stopped = run_stopped(record, stages, t)
        capability = latest_results(ir).get("mfg.capability") or {}
        for stage in stages:  # the pipeline records this stage without a message; its one check says what is missing
            if stage.get("stage") == "manufacturability" and not stage.get("message") and capability.get("message"):
                stage["message"] = f"mfg.capability: {capability['message']}"
        if pipeline_association(project, record)["outcome"] == "mismatch":
            note("mismatch", True)
        edited = {lang: changed_since_checks(project, ir, record, TEXT[lang]) for lang in TEXT}
        if edited["en"]:
            notes.append((True, edited))
        if stopped:
            note("n_stopped", why={lang: run_stopped(record, stages, TEXT[lang]) for lang in TEXT})
        recorded_for = record.get("ir_file")
        if isinstance(recorded_for, str) and recorded_for and Path(recorded_for) != project / "ir.json":
            note("n_moved", path=recorded_for, keep={lang: TEXT[lang]["keep"] if edited["en"] else "" for lang in TEXT})
        print("drawing the schematic on A4 sheets, a minute or more for a large one ...", flush=True)
        made, why = redraw(project, Path(args.blocks).resolve() if args.blocks else None, args.lang, out / SHEETS)
        out.mkdir(exist_ok=True)
        for stale in own_reports(out):  # a report of an earlier call (another language, an older run) is not this run's; other files stay
            stale.unlink()
        pictures = draw(project, name, out, made)
        if not pictures:
            note("n_no_pictures")
        elif made is None:
            note("n_not_redrawn", why=one_line(why, 300), old={lang: TEXT[lang]["n_old_sheets"] if (out / SHEETS).is_dir() else "" for lang in TEXT})
        elif made["kept"]:
            note("n_kept", folder=Path(made["kept"]).relative_to(project).as_posix())
        detail, bound, missing, older = detail_html(project, name, ir, stages, args.lang, record, stopped)
        if missing:
            note("n_missing", f=", ".join(missing), command="`ai-eda stage-reports <ir.json>`" if args.lang == "ko" else "`ai-eda report <ir.json>`")
        if older:
            note("n_older", f=", ".join(older))
        pages = {t["summary_stem"]: summary_html(project, name, ir, stages, pictures, args.lang, record, stopped, made and made["sheets"]), t["detail_stem"]: detail}
        browser = None if args.no_pdf else find_browser()
        for stem, text in pages.items():
            target = out / f"{stem}.html"
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            if args.no_pdf:
                continue
            problem = print_pdf(target, out / f"{stem}.pdf", browser)
            if problem:
                note("n_no_pdf", stem=stem, why={lang: TEXT[lang]["no_browser"] if browser is None else problem for lang in TEXT})
        package = make_zip(project, name, stages, [said[args.lang] for warning, said in notes if not warning], t["summary_stem"], stopped, lang=args.lang,  # it finds what the warnings say itself
                           drawn=made and [p for p in made["files"] if p.suffix != ".json"])
        large = large_zip_note(package)
    except ValueError as e:
        print(f"cannot package project: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(os_error_message(e), file=sys.stderr)
        return 2
    except (AttributeError, KeyError, TypeError) as e:
        print(f"{project}: ir.json or pipeline.json is not shaped as ai-eda writes it ({type(e).__name__}: {e}); no package was written", file=sys.stderr)
        return 2
    print(f"reports: {out}")
    for p in own_reports(out):
        print(f"  {p.name}  ({p.stat().st_size // 1024} kB)")
    print(f"zip: {package}  ({package.stat().st_size // 1024} kB)")
    not_pass = [f"{s.get('stage')} {s.get('status')}" for s in stages if s.get("status") not in OK_STATUSES]
    print("stages that did not pass (copied from the pipeline): " + (", ".join(not_pass) or "none of the recorded ones"))
    for warning, said in notes:
        print(("WARNING: " if warning else "note: ") + said["en"])
    for said in made["notes"] if made else ():  # for the one who writes the blocks file, not for the reports
        print(f"note: schematic: {said}")
    if large:
        print("note: " + large)
    return 0


if __name__ == "__main__":
    sys.exit(main())
