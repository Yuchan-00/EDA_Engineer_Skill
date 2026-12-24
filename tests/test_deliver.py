# Copyright (c) 2026 Yuchan (github.com/Yuchan-00). MIT License with Commons Clause (no selling) - see LICENSE.
"""scripts/deliver.py on a hand-made project folder: what it writes, what it copies, what it refuses (no KiCad, no browser needed)."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import importlib.util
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
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / ".agents" / "skills" / "eda-engineer" / "scripts" / "deliver.py"
SPEC = importlib.util.spec_from_file_location("deliver", SCRIPT)
deliver = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deliver)

STAGES = [
    {"stage": "spice", "status": "PASS", "message": "1 analysis(es) run, 1 expectation(s): 1 PASS"},
    {"stage": "schematic", "status": "PASS", "message": "demo.kicad_sch"},
    {"stage": "erc", "status": "PASS", "message": "0 error(s), 0 warning(s)"},
    {"stage": "pcb", "status": "PASS", "message": "demo.kicad_pcb"},
    {"stage": "drc", "status": "FAIL", "message": "2 error(s): clearance <too small> & more"},
    {"stage": "release", "status": "NOT_VERIFIED", "message": "not releasable: overall validation is FAIL (drc)"},
]
IR = {
    "project": {"id": "demo", "created_at": "2026-11-12T00:00:00Z"},
    "topology": {"name": "demo divider"},
    "requirements": {"requirements": [{"id": "req.output_voltage", "key": "output_voltage", "text": "output_voltage: 5 V", "value": {"value": 5.0, "unit": "V", "provenance": {"kind": "user_requirement"}}}]},
    "simulation": {
        "analyses": [{"id": "op", "kind": "op"}, {"id": "tran", "kind": "tran"}, {"id": "ac", "kind": "ac"}],
        "expectations": [
            {"id": "v_out", "analysis_id": "op", "vector": "v(VOUT)", "reduce": "value", "nominal": {"value": 5.0, "unit": "V"}, "requirement_id": "req.output_voltage"},
            {"id": "v_rise", "analysis_id": "tran", "vector": "v(VOUT)", "reduce": "max", "nominal": {"value": 5.0, "unit": "V"}},
        ],
    },
    "nets": [
        {"name": "VOUT", "kind": "signal", "net_class": "Default", "pins": [{"component_ref": "R1", "pin_number": "2"}, {"component_ref": "R2", "pin_number": "1"}]},
        {"name": "NC", "kind": "signal", "net_class": "Default", "pins": [{"component_ref": "J1", "pin_number": "3"}, {"component_ref": "J1", "pin_number": "4"}]},
    ],
    "validation": {"results": [
        {"check_id": "spice.v_out", "status": "FAIL", "message": "old run", "details": {"measured": 4.0}},
        {"check_id": "spice.v_out", "status": "PASS", "message": "v(VOUT) = 4.98 V, nominal 5 V", "details": {"measured": 4.98}},
    ]},
    "pcb": {"layers": [{"name": "F.Cu"}, {"name": "B.Cu"}], "placements": [1, 2], "vias": [{"net": "VOUT"}],
            "tracks": [{"net": "VOUT", "layer": "F.Cu", "start": [0, 0], "end": [3, 4]}, {"net": "VOUT", "layer": "B.Cu", "start": [3, 4], "end": [3, 10]}]},
}


def make_project(folder: Path, *, board: bool = True) -> Path:
    project = folder / "demo"
    (project / "reports").mkdir(parents=True)
    (project / "gerber").mkdir()
    (project / "ir.json").write_text(json.dumps(IR), encoding="utf-8")
    (project / "pipeline.json").write_text(json.dumps({"state": {"outcomes": STAGES}}), encoding="utf-8")
    (project / "bom.csv").write_text("Reference,Value,Description,Manufacturer,MPN,Package,Footprint,Supplier,SupplierPN,DatasheetHash,Qty\nR1,14k,upper,NOT_VERIFIED,NOT_VERIFIED,x,Resistor_SMD:R_0603,x,x,x,1\n", encoding="utf-8")
    for name in ("demo.kicad_pro", "demo.kicad_sch", "demo.cir", "cpl.csv", "gerber/demo-F_Cu.gbr", "gerber/demo.drl"):
        (project / name).write_text("x", encoding="utf-8")
    if board:
        (project / "demo.kicad_pcb").write_text("x", encoding="utf-8")
    (project / "reports" / "01_이론_보고서.html").write_text("<html><head><title>이론 보고서: demo</title><style>p{}</style></head><body><h1>이론</h1><h2>동작 원리</h2><p>본문</p></body></html>", encoding="utf-8")
    # ngspice rawfiles as the pipeline leaves them: a three-point transient, a one-point operating point, and none for the ac analysis
    (project / "spice" / "tran").mkdir(parents=True)
    (project / "spice" / "op").mkdir()
    (project / "spice" / "tran" / "demo.tran.raw").write_text(
        "Title: demo\nPlotname: Transient Analysis\nFlags: real\nNo. Variables: 2\nNo. Points: 3\nVariables:\n\t0\ttime\ttime\n\t1\tv(vout)\tvoltage\nValues:\n"
        " 0\t0.0\n\t0.0\n 1\t1.0e-3\n\t2.5\n 2\t2.0e-3\n\t5.0\n", encoding="utf-8")
    (project / "spice" / "op" / "demo.op.raw").write_text(
        "Title: demo\nPlotname: Operating Point\nFlags: real\nNo. Variables: 1\nNo. Points: 1\nVariables:\n\t0\tv(vout)\tvoltage\nValues:\n 0\t5.0\n", encoding="utf-8")
    # two more stage reports with the result figures the summary repeats
    (project / "reports" / "04_최종_보고서.html").write_text(
        "<html><head><title>최종 보고서: demo</title></head><body><h2>측정 파형</h2><figure><svg><title>시뮬레이션 파형 — 해석 tran</title></svg><figcaption>파이프라인 파형</figcaption></figure>"
        "<figure><svg><title>보드 3D</title></svg><figcaption>옮기지 않는 그림</figcaption></figure></body></html>", encoding="utf-8")
    (project / "reports" / "03_회로_보고서.html").write_text(
        "<html><head><title>회로 보고서: demo</title></head><body><h2>넷</h2><figure><svg><title>넷별 동박 길이</title></svg><figcaption>파이프라인 넷 차트</figcaption></figure>"
        "<figure><svg><title>demo: 보드 그림 (동박 포함)</title></svg><figcaption>파이프라인 보드 그림</figcaption></figure></body></html>", encoding="utf-8")
    (project / "report.html").write_text("<html><head><title>demo - design report</title><style>p{}</style></head><body><h1>demo</h1><h2>Pipeline stages</h2><p>body</p></body></html>", encoding="utf-8")
    return project


def run(*args: str) -> subprocess.CompletedProcess[str]:
    # a kicad-cli that cannot be started: the pictures are left out, and the script must say so instead of failing
    env = {**os.environ, "KICAD_CLI": str(ROOT / "no-such-kicad-cli"), "PYTHONUTF8": "1", "TZ": "KST-9"}
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8", env=env)


class DeliverTest(unittest.TestCase):
    def test_evidence_package_resolves_after_extraction_without_changing_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            contents = {
                "spice/tran/nested/sweep.raw": b"nested ngspice output",
                "spice/tran/nested/sweep.cir": b"companion deck",
                "spice/extra/results/raw.raw": b"directory reference",
                "sources/vendor/datasheet.pdf": b"archived source",
                "sources/vendor/archive.html": b"listed source document",
                "3d/demo.step": b"STEP export",
                "3d/demo.glb": b"GLB export",
                "3d/demo.png": b"listed PNG export",
                "evidence/measurement.txt": b"measurement",
                "sources/changed.pdf": b"changed source bytes",
                "private/notes.txt": b"private",
                "sources/.env": b"secret",
                "sources/tool.exe": b"not a source document",
                "sources/vendor/.ai-eda.lock": b"nested lock",
                ".ai-eda.lock": b"lock",
                "unrelated.txt": b"unrelated",
                "unlisted/subdir/file.txt": b"not selected by directory reference",
            }
            for relative, data in contents.items():
                path = project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            outside = Path(tmp) / "outside.txt"
            outside.write_text("outside", encoding="utf-8")
            raw = str(project / "spice/tran/nested/sweep.raw")
            result = {"analyses": {"tran": {"result": {
                "raw_output_path": raw,
                "raw_output_hash": "sha256:" + hashlib.sha256(contents["spice/tran/nested/sweep.raw"]).hexdigest(),
                "deck_path": "spice/tran/nested/sweep.cir",
                "deck_hash": hashlib.sha256(contents["spice/tran/nested/sweep.cir"]).hexdigest(),
                "output_dir": "spice/extra",
            }}}}
            (project / "spice/results.json").write_text(json.dumps(result), encoding="utf-8")
            ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
            ir["validation"]["results"].append({"check_id": "spice", "evidence": [
                {"path": "spice/results.json", "content_hash": "sha256:" + deliver.file_sha256(project / "spice/results.json")},
                {"path": "sources/vendor/datasheet.pdf", "content_hash": "sha256:" + deliver.file_sha256(project / "sources/vendor/datasheet.pdf")},
                {"path": "sources/changed.pdf", "content_hash": "sha256:" + "0" * 64},
                {"path": "missing.raw"}, {"path": str(outside)},
                {"path": "../outside.txt"}, {"path": ".ai-eda.lock"},
                {"path": "private/notes.txt"}, {"path": "sources/.env"},
                {"path": "sources/vendor/.ai-eda.lock"}, {"path": "sources/tool.exe"},
                {"url": "https://example.invalid/datasheet.pdf"},
                {"path": "unlisted"},
            ], "artifact": "evidence/measurement.txt"})
            ir["artifacts"] = {"model": {"path": str(project / "3d/demo.step"),
                                         "content_hash": deliver.file_sha256(project / "3d/demo.step"),
                                         "files": ["3d/demo.glb"]}}
            (project / "ir.json").write_bytes((json.dumps(ir, indent=3) + "\r\n").encode("utf-8"))
            pipeline = {"state": {"outcomes": STAGES}, "ir_file_sha256": "sha256:" + deliver.file_sha256(project / "ir.json")}
            (project / "pipeline.json").write_text(json.dumps(pipeline), encoding="utf-8")
            originals = {p: p.read_bytes() for p in [project / "ir.json", project / "pipeline.json", *project.glob("*.kicad_*")]}
            done = run(str(project), "--lang", "en", "--no-pdf")
            self.assertEqual(done.returncode, 0, done.stderr)
            extracted = Path(tmp) / "recipient"
            with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                names = z.namelist()
                self.assertEqual(names, sorted(names))
                self.assertEqual(len(names), len(set(names)))
                z.extractall(extracted)
            index = json.loads((extracted / "demo/delivery-index.json").read_text(encoding="utf-8"))
            self.assertEqual(index["pipeline_ir_association"]["outcome"], "match")
            self.assertEqual(set(index["files"]), set(names) - {"demo/delivery-index.json"})
            for path, info in index["files"].items():
                data = (extracted / path).read_bytes()
                self.assertEqual(info["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(info["size"], len(data))
            by_reference = {}
            for ref in index["references"]:
                by_reference.setdefault(ref["reference"], []).append(ref)
                if ref["outcome"] == "included":
                    self.assertTrue((extracted / ref["package_path"]).exists(), ref)
                    if ref["kind"] == "file":
                        self.assertEqual(ref["sha256"], deliver.file_sha256(extracted / ref["package_path"]))
            for ref, outcome in {
                raw: "included", "sources/vendor/datasheet.pdf": "included",
                str(project / "3d/demo.step"): "included", "3d/demo.glb": "included",
                "evidence/measurement.txt": "included", "missing.raw": "missing",
                "sources/changed.pdf": "included_changed", str(outside): "outside_project",
                "../outside.txt": "outside_project", ".ai-eda.lock": "excluded",
                "private/notes.txt": "excluded", "sources/.env": "excluded",
                "sources/tool.exe": "excluded", "sources/vendor/.ai-eda.lock": "excluded",
                "https://example.invalid/datasheet.pdf": "excluded", "unlisted": "excluded",
            }.items():
                self.assertTrue(all(r["outcome"] == outcome or (outcome == "included_changed" and r["outcome"] == "included"
                                                                and r.get("changed_since_record")) for r in by_reference[ref]), (ref, by_reference[ref]))
                if outcome not in ("included", "included_changed"):
                    self.assertTrue(all(r["package_path"] is None for r in by_reference[ref]))
            self.assertIn("demo/spice/tran/nested/sweep.cir", names)
            self.assertIn("demo/spice/extra/results/raw.raw", names)
            self.assertIn("demo/sources/vendor/archive.html", names)
            self.assertIn("demo/3d/demo.png", names)
            self.assertIn("demo/sources/changed.pdf", names)  # rewritten after recording: packaged, flagged in the index
            for omitted in ("unrelated.txt", "private/notes.txt", "sources/.env", "sources/tool.exe", "unlisted/subdir/file.txt"):
                self.assertNotIn("demo/" + omitted, names)
            self.assertFalse(any(n.endswith(".ai-eda.lock") for n in names))
            for p, data in originals.items():
                self.assertEqual(p.read_bytes(), data)
                self.assertEqual((extracted / "demo" / p.name).read_bytes(), data)
            # Stable index and ordering on a repeated packaging call; the existing ZIP uses file timestamps.
            second = deliver.make_zip(project, "demo", STAGES, [], "summary_report", target=Path(tmp) / "second.zip")
            with zipfile.ZipFile(second) as z:
                again = json.loads(z.read("demo/delivery-index.json"))
                self.assertEqual(again["references"], index["references"])
                self.assertEqual(z.namelist(), names)

    def test_duplicate_archive_paths_are_rejected_before_replacing_package(self) -> None:
        for reserved in ("README.txt", "delivery-index.json", "readme.txt"):
            with self.subTest(reserved=reserved), tempfile.TemporaryDirectory() as tmp:
                project = make_project(Path(tmp))
                (project / reserved).write_text("recorded evidence", encoding="utf-8")
                ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
                ir["artifacts"] = {"collision": {"path": reserved}}
                (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
                target = project / "demo_deliverables.zip"
                target.write_bytes(b"previous package")
                with self.assertRaisesRegex(ValueError, "duplicate archive path"):
                    deliver.make_zip(project, "demo", STAGES, [], "summary_report")
                self.assertEqual(target.read_bytes(), b"previous package")

    def test_stale_pipeline_ir_hash_is_prominent_in_summary_index_and_readme(self) -> None:
        for lang in ("en", "ko"):
            with self.subTest(lang=lang), tempfile.TemporaryDirectory() as tmp:
                project = make_project(Path(tmp))
                record = {"state": {"outcomes": STAGES}, "ir_file_sha256": "sha256:" + "0" * 64}
                (project / "pipeline.json").write_text(json.dumps(record), encoding="utf-8")
                before = (project / "ir.json").read_bytes()
                done = run(str(project), "--no-pdf", "--lang", lang)
                self.assertEqual(done.returncode, 0, done.stderr)
                finding = "PIPELINE/IR HASH MISMATCH"
                summary = (project / "deliverables" / (deliver.TEXT[lang]["summary_stem"] + ".html")).read_text(encoding="utf-8")
                self.assertLess(summary.index(finding), summary.index('class="contents"'))
                self.assertIn("\nWARNING: " + finding, done.stdout)  # the agent passes every WARNING line on
                with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                    index = json.loads(z.read("demo/delivery-index.json"))
                    self.assertIn(finding, z.read("demo/README.txt").decode("utf-8"))
                    self.assertEqual(z.read("demo/ir.json"), before)
                association = index["pipeline_ir_association"]
                self.assertEqual(association["outcome"], "mismatch")
                self.assertIn(finding, association["message"])
                self.assertEqual(association["sha256"], hashlib.sha256(before).hexdigest())

    def test_symlink_outside_project_is_not_packaged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            outside = Path(tmp) / "outside.pdf"
            outside.write_bytes(b"external data")
            (project / "sources").mkdir()
            link = project / "sources/linked.pdf"
            try:
                link.symlink_to(outside)
            except OSError as e:
                self.skipTest(f"symlinks not available: {e}")
            package = deliver.make_zip(project, "demo", STAGES, [], "summary_report")
            with zipfile.ZipFile(package) as z:
                self.assertNotIn("demo/sources/linked.pdf", z.namelist())
                index = json.loads(z.read("demo/delivery-index.json"))
            ref = next(r for r in index["references"] if r["reference"] == "sources/linked.pdf")
            self.assertEqual(ref["outcome"], "outside_project")

    def test_korean_reports_and_zip_copy_the_pipelines_statuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            done = run(str(project), "--no-pdf")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("stages that did not pass (copied from the pipeline): drc FAIL, release NOT_VERIFIED", done.stdout)
            self.assertIn("note: No pictures were drawn: kicad-cli was not found", done.stdout)
            summary = (project / "deliverables" / "주요결과_보고서.html").read_text(encoding="utf-8")
            detail = (project / "deliverables" / "상세_보고서.html").read_text(encoding="utf-8")
            # the first page says what is open; the newest result of a check wins; text from the pipeline is escaped
            self.assertIn('RELEASE: <span class="NOT_VERIFIED">NOT_VERIFIED</span>', summary)
            self.assertIn('<td class="PASS">PASS</td>', summary)
            self.assertNotIn("old run", summary)
            self.assertIn("output_voltage = 5 V", summary)
            self.assertIn('<td class="k">drc</td><td class="FAIL">FAIL</td>', summary)
            self.assertNotIn("<too small>", summary)  # the pipeline's text is escaped wherever it is printed
            self.assertIn("기록된 단계 6개 중 PASS가 아닌 단계 2개", summary)
            self.assertNotIn("모든 단계가 PASS", summary)
            self.assertIn("1행 (bom.csv의 MPN 칸이 NOT_VERIFIED인 행 1개)", summary)  # a count of cells, not a verdict on the part
            # simulation: the transient is drawn from its rawfile, the operating point is a table with the reason, the missing file is said
            # ... and the pipeline's own result figures are repeated unchanged: its waveform covers the one transient, so no second drawing
            self.assertIn("<figcaption>파이프라인 파형</figcaption>", summary)
            self.assertIn("<figcaption>파이프라인 넷 차트</figcaption>", summary)
            self.assertIn("파이프라인 보고서 04_최종_보고서.html의 그림을 그대로 옮긴 것입니다", summary)
            self.assertNotIn("옮기지 않는 그림", summary)
            # the PCB section shows the pipeline's board figure in place of the two KiCad sides
            self.assertIn("<figcaption>파이프라인 보드 그림</figcaption>", summary)
            self.assertNotIn("보드 그림 없음", summary)
            self.assertEqual(summary.count("<polyline"), 0)
            self.assertIn("해석 op의 결과는 한 점이라 파형이 없습니다", summary)
            self.assertIn("해석 ac: 읽을 수 있는 결과 파일 spice/ac/demo.ac.raw이(가) 없어", summary)
            # nets: 5 mm + 6 mm of track on two layers and one via; a two-pin net without a segment is counted, not hidden
            self.assertIn('<td class="k">VOUT</td><td class="k">signal</td><td class="k">Default</td><td>R1.2, R2.1</td><td class="k">2</td><td class="k">11.00</td><td class="k">1</td><td>B.Cu, F.Cu</td>', summary)
            self.assertIn("넷 2개: 배선된 넷 1개, 핀이 둘 이상인데 배선 조각이 없는 넷 1개", summary)
            # a cover, a contents page, then the numbered sections
            self.assertLess(summary.index('class="cover"'), summary.index('class="contents"'))
            self.assertLess(summary.index('class="contents"'), summary.index('<h2 id="s1">1. 한눈에 보기</h2>'))
            self.assertIn('<h2 class="page" id="s7">7. 통과하지 못한 단계 (실패·미검증)</h2>', summary)
            # the summary keeps stage messages short; the detailed report carries them whole, then the bound report
            self.assertIn("clearance &lt;too small&gt; &amp; more", detail)
            self.assertIn("동작 원리", detail)
            self.assertIn('href="#c4-1"', detail)
            self.assertIn("<figcaption>파이프라인 넷 차트</figcaption>", detail)  # the same figures stay in the detailed report  # chapters 1-3 are this script's (stages, requirements, nets); the first bound report is the fourth
            self.assertIn("3. 넷 분석 (전체)", detail)
            self.assertIn("다음 파이프라인 보고서가 없어 묶지 못했습니다", detail)  # one of the four Korean stage reports is not in the folder: named, not passed over
            self.assertIn("묶지 못했습니다(먼저 `ai-eda stage-reports &lt;ir.json&gt;` 실행): 02_부품선정_보고서.html", detail)
            with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                names = set(z.namelist())
                readme = z.read("demo/README.txt").decode("utf-8")
            for wanted in ("demo/demo.kicad_pro", "demo/demo.kicad_sch", "demo/demo.kicad_pcb", "demo/gerber/demo.drl", "demo/bom.csv", "demo/cpl.csv",
                           "demo/reports/01_이론_보고서.html", "demo/deliverables/주요결과_보고서.html", "demo/deliverables/상세_보고서.html", "demo/ir.json"):
                self.assertIn(wanted, names)
            self.assertIn("drc                      FAIL", readme)
            for sentence in ("제작 승인이 아닙니다", "Excel", "KiCad 10으로 여십시오: demo.kicad_pro", "deliverables/주요결과_보고서.html의 마지막 절", "폴더 경로가 그대로", "기판 업체에는 gerber/ 폴더만", "이 폴더에는 그 수정이 없으니, 고친 보드에서 새로 뽑은 Gerber를 보내십시오.\n", "Y값이 아래로 갈수록 커져", "나사 구멍입니다",
                             "\n그림을 그리지 못했습니다. ", "\n상세 보고서에 묶지 못한 보고서(없음): 02_부품선정_보고서.html. 먼저 `ai-eda stage-reports <ir.json>` 명령을"):  # in the reports' language too
                self.assertIn(sentence, readme)
            self.assertNotRegex(readme, "No pictures were drawn|Not bound|Older than")
            self.assertIn("\nnote: No pictures were drawn: ", done.stdout)
            self.assertNotRegex(readme, "[{}]")

    def test_a_value_of_the_design_file_is_not_called_the_users_choice(self) -> None:
        """ai-eda stamps every value of a confirmed design file user_requirement; the bound reports print it as the user's requirement."""
        for lang, sentence in (("ko", "사용자가 직접 정한 값이라는 뜻은 아닙니다"), ("en", "not that the user chose it")):
            for note, said in (("design file sha256:" + "0" * 64, 1), ("template divider v0.3", 0), (None, 0)):
                with self.subTest(lang=lang, note=note), tempfile.TemporaryDirectory() as tmp:
                    project = make_project(Path(tmp))
                    ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
                    ir["components"] = [{"ref": "R1"}, {"ref": "R2", "provenance": {"kind": "user_requirement", "note": note}}]
                    (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
                    self.assertEqual(run(str(project), "--no-pdf", "--lang", lang).returncode, 0)
                    detail = (project / "deliverables" / (deliver.TEXT[lang]["detail_stem"] + ".html")).read_text(encoding="utf-8")
                    self.assertEqual(detail.count(sentence), said)

    def test_english_reports_replace_the_korean_ones(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            self.assertEqual(run(str(project), "--no-pdf").returncode, 0)
            done = run(str(project / "ir.json"), "--no-pdf", "--lang", "en")
            self.assertEqual(done.returncode, 0, done.stderr)
            with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                readme = z.read("demo/README.txt").decode("utf-8")
            for sentence in ("nothing here is a release approval", "bom.csv is UTF-8", "read deliverables/summary_report.html, its last section", "absolute folder paths", "needs only the folder gerber/", "this folder does not hold that change: give them the Gerber files exported from the changed board.\n", "Y grows downwards", "screw holes, not parts"):
                self.assertIn(sentence, readme)
            out = project / "deliverables"
            self.assertEqual(sorted(p.name for p in out.glob("*.html")), ["detailed_report.html", "summary_report.html"])  # the Korean pair of the first call is gone
            summary = (out / "summary_report.html").read_text(encoding="utf-8")
            self.assertIn("1. At a glance", summary)
            self.assertIn("5. Net analysis", summary)
            # the English report does not repeat the Korean figures: it draws the waveform and the copper lengths itself
            self.assertEqual(summary.count("<polyline"), 1)
            self.assertIn("spice/tran/demo.tran.raw (3 point(s))", summary)
            self.assertEqual(summary.count('<rect class="bar"'), 1)
            self.assertNotIn("파이프라인 파형", summary)
            self.assertNotIn("파이프라인 보드 그림", summary)
            self.assertIn("No board picture", summary)  # no kicad-cli in this test, and the Korean figure is not used in English
            self.assertIn("7. Stages that did not pass (failed or not verified)", summary)
            self.assertIn("Pipeline stages", (out / "detailed_report.html").read_text(encoding="utf-8"))

    def test_a_project_without_a_board_or_without_an_ir_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp), board=False)
            done = run(str(project), "--no-pdf")
            self.assertEqual(done.returncode, 1)
            self.assertIn("no demo.kicad_pcb yet", done.stderr)
            self.assertFalse((project / "demo_deliverables.zip").exists())
            empty = Path(tmp) / "empty"
            empty.mkdir()
            self.assertEqual(run(str(empty)).returncode, 2)

    def test_a_project_without_a_run_record_is_refused_and_never_called_all_pass(self) -> None:
        for content in (None, "not json", "{}", '{"state": null}', '{"state": {"outcomes": []}}', "[1, 2]"):
            with tempfile.TemporaryDirectory() as tmp:
                project = make_project(Path(tmp))
                if content is None:
                    (project / "pipeline.json").unlink()
                else:
                    (project / "pipeline.json").write_text(content, encoding="utf-8")
                done = run(str(project), "--no-pdf")
                self.assertEqual(done.returncode, 1, content)
                self.assertIn("pipeline.json records no stage outcome", done.stderr)
                self.assertFalse((project / "deliverables").exists(), content)
                self.assertFalse((project / "demo_deliverables.zip").exists(), content)

    def test_a_run_that_stopped_is_said_on_the_cover_in_the_last_section_and_in_the_readme(self) -> None:
        cases = (
            ({"state": {"outcomes": STAGES[:4]}, "aborted": "RuntimeError", "aborted_stage": "drc"}, "aborted in stage drc (RuntimeError)", "drc 단계에서 중단되었습니다(RuntimeError)"),
            ({"state": {"outcomes": STAGES[:2], "blocked": True}}, "blocked at stage schematic on a required question", "schematic 단계에서 꼭 필요한 질문에 답이 없어 멈췄습니다"),
            ({"state": {"outcomes": STAGES[:4]}}, "stopped after stage pcb", "pcb 단계까지만 실행되었습니다"),
        )
        for record, sentence, korean in cases:
            with tempfile.TemporaryDirectory() as tmp:
                project = make_project(Path(tmp))
                (project / "pipeline.json").write_text(json.dumps(record), encoding="utf-8")
                done = run(str(project), "--no-pdf", "--lang", "en")
                self.assertEqual(done.returncode, 0, done.stderr)
                summary = (project / "deliverables" / "summary_report.html").read_text(encoding="utf-8")
                self.assertGreaterEqual(summary.count(f"The run did not finish</b>: {sentence}"), 3, sentence)  # cover, section 1, last section
                self.assertNotIn("Every stage is PASS", summary)
                with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                    self.assertIn(f"THE RUN DID NOT FINISH: {sentence}", z.read("demo/README.txt").decode("utf-8"))
                self.assertIn("note: The run did not finish", done.stdout)
                done = run(str(project), "--no-pdf")
                self.assertIn(f"note: The run did not finish: {sentence}", done.stdout)  # the console stays English, the reports and the README are the user's
                summary = (project / "deliverables" / "주요결과_보고서.html").read_text(encoding="utf-8")
                self.assertGreaterEqual(summary.count(f"실행이 끝까지 가지 않았습니다</b>: {korean}"), 3, korean)
                with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                    readme = z.read("demo/README.txt").decode("utf-8")
                self.assertIn(f"\n실행이 끝까지 가지 않았습니다: {korean}", readme)
                self.assertNotIn("not run", summary + readme)

    def test_pictures_of_an_earlier_call_do_not_ship_when_none_can_be_drawn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            old = project / "deliverables" / "pictures"
            old.mkdir(parents=True)
            (old / "board_top.svg").write_text("<svg/>", encoding="utf-8")
            self.assertEqual(run(str(project), "--no-pdf").returncode, 0)
            with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                names = z.namelist()
                readme = z.read("demo/README.txt").decode("utf-8")
            self.assertFalse([n for n in names if n.endswith(".svg")])
            self.assertIn("deliverables/주요결과_보고서.html의 마지막 절", readme)  # no PDF was written: the README names the file that is there

    def test_a_project_id_that_is_a_path_is_refused_before_anything_is_written(self) -> None:
        for bad in ("../outside", "a/b", "..", "c:x"):
            with tempfile.TemporaryDirectory() as tmp:
                project = make_project(Path(tmp))
                (Path(tmp) / "outside.kicad_pcb").write_text("x", encoding="utf-8")  # what "../outside" would point at
                ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
                ir["project"]["id"] = bad
                (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
                done = run(str(project), "--no-pdf")
                self.assertEqual(done.returncode, 2, bad)
                self.assertIn("not a single plain name", done.stderr)
                self.assertFalse((project / "deliverables").exists(), bad)

    def test_other_files_in_deliverables_are_neither_deleted_nor_packaged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            out = project / "deliverables"
            out.mkdir()
            mine = (out / "my_notes.html", out / "quote_from_fab.pdf")
            for p in mine:
                p.write_text("the user's own file", encoding="utf-8")
            (out / "summary_report.html").write_text("an English report of an earlier call", encoding="utf-8")
            self.assertEqual(run(str(project), "--no-pdf").returncode, 0)
            for p in mine:
                self.assertTrue(p.exists(), p.name)
            self.assertFalse((out / "summary_report.html").exists())  # this script's own report of the other language is replaced
            with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                names = z.namelist()
            self.assertIn("demo/deliverables/주요결과_보고서.html", names)
            self.assertFalse([n for n in names if "my_notes" in n or "quote_from_fab" in n])

    def test_a_record_that_spells_the_project_folder_another_way_is_still_inside(self) -> None:
        """A Windows 8.3 short name or macOS /var for /private/var: here a symlinked parent, the same folder by another name."""
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"
            real.mkdir()
            alias = Path(tmp) / "alias"
            try:
                alias.symlink_to(real, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("no symlinks on this system")
            project = make_project(real)
            spelled = str(alias / "demo" / "evidence" / "measurement.txt")
            (project / "evidence").mkdir()
            (project / "evidence" / "measurement.txt").write_text("measured", encoding="utf-8")
            ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
            ir["validation"]["results"].append({"check_id": "x", "status": "PASS", "evidence": [{"path": spelled}]})
            (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
            index, selected = deliver.delivery_index(project, "demo", [])
            rows = [r for r in index["references"] if r["reference"] == spelled]
            self.assertEqual([r["outcome"] for r in rows], ["included"])
            self.assertEqual(rows[0]["package_path"], "demo/evidence/measurement.txt")
            self.assertIn("demo/evidence/measurement.txt", selected)

    def test_a_stage_recorded_without_a_message_shows_its_checks_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            ir = json.loads(json.dumps(IR))
            ir["validation"]["results"] += [{"check_id": "mfg.capability", "status": "NOT_VERIFIED", "message": text} for text in ("of an earlier run", "6 not proven: min_track_width_mm")]
            (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
            empty = [*STAGES, {"stage": "manufacturability", "status": "NOT_VERIFIED", "message": ""}, {"stage": "repair", "status": "NOT_VERIFIED", "message": ""}]
            (project / "pipeline.json").write_text(json.dumps({"state": {"outcomes": empty}}), encoding="utf-8")
            done = run(str(project), "--no-pdf")
            self.assertEqual(done.returncode, 0, done.stderr)
            summary, detail = ((project / "deliverables" / report).read_text(encoding="utf-8") for report in ("주요결과_보고서.html", "상세_보고서.html"))
            self.assertIn('<td class="k">manufacturability</td><td class="NOT_VERIFIED">NOT_VERIFIED</td><td>mfg.capability: 6 not proven: min_track_width_mm</td>', detail)
            self.assertIn('<td class="k">repair</td><td class="NOT_VERIFIED">NOT_VERIFIED</td><td></td>', detail)  # nothing is made up for another stage
            ko = deliver.TEXT["ko"]
            self.assertIn(f'<td class="k">manufacturability</td><td class="NOT_VERIFIED">NOT_VERIFIED</td><td>{ko["w_manufacturability"]}<br><span class="small">mfg.capability: 6 not proven: min_track_width_mm</span></td>', summary)
            self.assertIn(f'<td class="k">repair</td><td class="NOT_VERIFIED">NOT_VERIFIED</td><td>{ko["w_repair"]}</td>', summary)
            self.assertEqual(json.loads((project / "pipeline.json").read_text(encoding="utf-8"))["state"]["outcomes"][-2]["message"], "")  # the record itself stays

    def test_every_text_is_there_in_both_languages(self) -> None:
        ko, en = deliver.TEXT["ko"], deliver.TEXT["en"]
        self.assertEqual(set(ko), set(en))
        for key in ko:
            with self.subTest(key):
                self.assertEqual(*(sorted(set(re.findall(r"{(\w+)}", text[key]))) for text in (ko, en)))
                if key.startswith(("w_", "n_", "s_", "r_")) and key != "r_title":  # a sentence, not a stage's or a file's name
                    self.assertRegex(ko[key], "[가-힣]")
                    self.assertNotRegex(en[key], "[가-힣]")

    def test_the_last_section_says_in_plain_words_what_a_stage_means(self) -> None:
        """The README sends the user there before ordering; the pipeline's own messages are English and written for its developers."""
        stages = [{"stage": "component_selection", "status": "NOT_VERIFIED", "message": "existence checked for 6 component(s): <none>"}, {"stage": "erc", "status": "PASS", "message": "0"},
                  {"stage": "a_new_stage", "status": "NOT_VERIFIED", "message": "said"}]
        for lang, words in (("ko", "품번, 핀 배치, 정격을 데이터시트와 대조하십시오."), ("en", "compare part numbers, pins and ratings with the datasheets.")):
            with tempfile.TemporaryDirectory() as tmp:
                last = deliver.summary_html(make_project(Path(tmp)), "demo", IR, stages, {}, lang, {}).split('id="s7"', 1)[1]
            self.assertIn(words + '<br><span class="small">existence checked for 6 component(s): &lt;none&gt;</span></td>', last)
            self.assertIn('<td class="k">a_new_stage</td><td class="NOT_VERIFIED">NOT_VERIFIED</td><td><span class="small">said</span></td>', last)
            self.assertNotIn(deliver.esc(deliver.TEXT[lang]["w_erc"]), last)

    def test_the_simulation_section_says_what_its_verdicts_are_about(self) -> None:
        """A PASS of a model the agent wrote is no property of the part; the PDF is read without the chat that says so."""
        note = "design file sha256:" + "0" * 64 + "; model card sha256:" + "a" * 64 + " from generic <LED> card written for this design; not a part's model"
        spice = {"check_id": "spice", "status": "PASS", "details": {
            "conditions": {"corners": "not simulated", "temperature_c": 27.0}, "model_cards": [{"of": "D1", "note": note}, {"of": "Q1", "note": "the maker's own card"}, {"of": "Q2", "note": note.partition(" from ")[0] + " (the file names no source)"}],
            "excluded": [{"ref": "H1", "reason": "mechanical mounting hole"}, {"ref": "J1", "reason": "connector"}, {"ref": "U1", "reason": "MCU"}]}}
        for lang, words in (("ko", ("실제 부품을 재어 본 것이 아닙니다", "온도는 27 °C 하나입니다", "계산에 넣지 않은 부품: J1, U1.")),
                            ("en", ("not about measurements of real parts", "the temperature is 27 °C alone", "Parts left out of the calculation: J1, U1."))):
            t = deliver.TEXT[lang]
            html = deliver.models_html(spice, t)
            for text in (*words, "<td>generic &lt;LED&gt; card written for this design; not a part&#x27;s model</td>", "<td>the maker&#x27;s own card</td>", "<td>(the file names no source)</td>", f"<th>{t['models']}</th>"):
                self.assertIn(text, html)
            ir = {**IR, "validation": {"results": [*IR["validation"]["results"], spice]}}
            with tempfile.TemporaryDirectory() as tmp:
                summary = deliver.summary_html(make_project(Path(tmp)), "demo", ir, STAGES, {}, lang, {})
            self.assertLess(summary.index('id="s4"'), summary.index(html))
            self.assertLess(summary.index(html), summary.index(f"<th>{t['measured']}</th>"))  # before the values
            self.assertEqual(deliver.models_html({}, t), "")  # no record: nothing is said
            for conditions in ({"corners": "worst case", "temperature_c": 27.0}, {"corners": "not simulated"}):
                self.assertEqual(deliver.models_html({"details": {"conditions": conditions}}, t), "")  # nor what the record does not say

    def test_the_current_the_tracks_are_good_for_is_in_the_report_and_in_the_readme(self) -> None:
        """No stage compares it with the circuit's currents: a board for 5 A PASSes them all with tracks for 1.2 A (measured), and its Gerber files are in the zip."""
        ko = ("배선 폭과 견디는 전류", "{} (IPC-2221 식, 바깥층 35 µm 동박, 온도 상승 10 °C). 더 큰 전류가 흐르는 배선은 넓힌 뒤 주문하십시오.")
        en = ("Track width and the current it is good for", "{} (IPC-2221, outer layer, 35 um copper, 10 degC rise). Widen a track with more current before you order")
        for lang, (name, words), one, several in (("ko", ko, "0.4 mm에 약 1.2 A", "0.11~0.4 mm에 약 0.5~1.2 A"), ("en", en, "0.4 mm: about 1.2 A", "0.11~0.4 mm: about 0.5~1.2 A")):
            for widths, said in (((0.4, 0.4), one), ((0.4, 0.11, 0.25), several), ((None, 0), "")):  # it narrows a track at a pad where nothing wider gets out
                with self.subTest(lang=lang, widths=widths), tempfile.TemporaryDirectory() as tmp:
                    project = make_project(Path(tmp))
                    ir = {**IR, "pcb": {**IR["pcb"], "tracks": [{**IR["pcb"]["tracks"][0], "width_mm": width} for width in widths]}}
                    (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
                    self.assertEqual(run(str(project), "--no-pdf", "--lang", lang).returncode, 0)
                    summary = (project / "deliverables" / (deliver.TEXT[lang]["summary_stem"] + ".html")).read_text(encoding="utf-8")
                    with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                        readme = z.read("demo/README.txt").decode("utf-8")
                    self.assertEqual(f'<td class="k">{name}</td><td>{words.format(said)}' in summary, bool(said))
                    self.assertEqual(f"\n{name}: {words.format(said)}" in readme, bool(said))
                    self.assertEqual((name in summary, name in readme), (bool(said),) * 2)  # nothing is said without a track

    def test_a_board_widened_after_the_run_is_told_with_the_widths_it_has_now(self) -> None:
        """The record still says 0.4 mm (measured): the reader would take the wide board for the one that is good for 1.2 A."""
        board = """(kicad_pcb (version 20241229)
\t(footprint "R" (fp_line (start 0 0) (end 1 0) (stroke (width 0.12) (type solid))) (fp_arc (start 0 0) (mid 1 1) (end 2 0) (stroke (width 0.1) (type solid))))
\t(gr_line (start 0 0) (end 9 0) (stroke (width 0.05) (type default)) (layer "Edge.Cuts"))
\t(segment\n\t\t(start 30.8 19)\n\t\t(end 30.8 18.95)\n\t\t(width {})\n\t\t(layer "F.Cu")\n\t\t(net "GND")\n\t)
\t(arc (start 1 1) (mid 2 2) (end 3 1) (width {}) (layer "F.Cu") (net "VIN"))\n)
"""
        for widths, said in ((("3", "3"), "3 mm에 약 5.3 A"), (("0.4", "2.5"), "0.4~2.5 mm에 약 1.2~4.6 A"), (None, "0.25 mm에 약 0.9 A")):
            with self.subTest(widths=widths), tempfile.TemporaryDirectory() as tmp:
                project = make_project(Path(tmp))
                ir = {**IR, "pcb": {**IR["pcb"], "tracks": [{**IR["pcb"]["tracks"][0], "width_mm": 0.25}]}}
                (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
                if widths:
                    (project / "demo.kicad_pcb").write_text(board.format(*widths), encoding="utf-8")
                self.assertEqual(run(str(project), "--no-pdf").returncode, 0)
                with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                    self.assertIn(f"\n배선 폭과 견디는 전류: {said} (IPC", z.read("demo/README.txt").decode("utf-8"))
                self.assertIn(said, (project / "deliverables" / (deliver.TEXT["ko"]["summary_stem"] + ".html")).read_text(encoding="utf-8"))

    def test_the_counts_of_the_last_section_stand_above_its_table(self) -> None:
        """Below it the sentence stood alone on the last page of an English summary (measured)."""
        for lang in ("ko", "en"):
            t = deliver.TEXT[lang]
            with tempfile.TemporaryDirectory() as tmp:
                section = deliver.summary_html(make_project(Path(tmp)), "demo", IR, STAGES, {}, lang, {}).split('id="s7"', 1)[1]
            self.assertEqual(section.count(t["latest"]), 1)
            self.assertLess(section.index(t["latest"]), section.index("<table"))

    def test_where_the_messages_are_is_said_under_the_verdicts_and_not_after_the_pictures(self) -> None:
        """After the last waveform the sentence stood alone on a page (measured)."""
        for lang in ("ko", "en"):
            t = deliver.TEXT[lang]
            with tempfile.TemporaryDirectory() as tmp:
                section = deliver.summary_html(make_project(Path(tmp)), "demo", IR, STAGES, {}, lang, {}).split('id="s4"', 1)[1].split('id="s5"', 1)[0]
            self.assertEqual(section.count(t["see_detail"]), 1)
            self.assertLess(section.index(f"<th>{t['measured']}</th>"), section.index(t["see_detail"]))
            self.assertLess(section.index(t["see_detail"]), section.index(f"<h3>{t['wave']}</h3>"))

    def test_what_makes_a_zip_too_large_to_mail_is_said(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "demo.zip"
            with zipfile.ZipFile(package, "w") as z:
                z.writestr("demo/spice/tran/demo.tran.raw", b"x" * 3_000_000)
                z.writestr("demo/report.html", b"x" * 1_000_000)
            self.assertEqual(deliver.large_zip_note(package), "")
            self.assertTrue(deliver.large_zip_note(package, 3_900_000).startswith("The zip has 4 MB, 3 MB of them the simulation's own records (the folder spice/);"))
            project, said = make_project(Path(tmp)), io.StringIO()
            with mock.patch.object(deliver, "large_zip_note", return_value="The zip has 78 MB"), contextlib.redirect_stdout(said):
                self.assertEqual(deliver.main([str(project), "--no-pdf"]), 0)
            self.assertIn("\nnote: The zip has 78 MB\n", said.getvalue())

    def test_the_summary_sends_nobody_to_the_detailed_report_for_a_waveform(self) -> None:
        """The pipeline's own reports, which the detailed report binds, draw none when an expectation reads the current of a source."""
        for lang in ("ko", "en"):
            for word in ("파형", "waveform"):
                self.assertNotIn(word, deliver.TEXT[lang]["see_detail"].lower())

    def test_os_errors_are_explained_by_their_kind(self) -> None:
        import errno
        self.assertIn("disk is full", deliver.os_error_message(OSError(errno.ENOSPC, "No space left", "x.zip")))
        self.assertIn("permission denied", deliver.os_error_message(PermissionError(errno.EACCES, "denied", "x.zip")))
        self.assertIn("Input/output error", deliver.os_error_message(OSError(errno.EIO, "Input/output error", "x.zip")))


def raw_text(plot: str, names: list, rows: list, *, is_complex: bool = False) -> str:
    """An ASCII ngspice rawfile, with ngspice's own word for the kind of every vector."""
    head = f"Title: x\nPlotname: {plot}\nFlags: {'complex' if is_complex else 'real'}\nNo. Variables: {len(names)}\nNo. Points: {len(rows)}\nVariables:\n"
    kinds = [n if n in ("time", "frequency") else "current" if re.match(r"i\(|.*#branch$", n) else "power" if n.endswith("[p]") else "voltage" for n in names]
    head += "".join(f"\t{i}\t{n}\t{kind}\n" for i, (n, kind) in enumerate(zip(names, kinds))) + "Values:\n"
    cell = (lambda v: f"{v},0.0") if is_complex else str
    return head + "".join(f" {i}\t" + "\n\t".join(cell(v) for v in row) + "\n" for i, row in enumerate(rows))


def sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


class WaveformTest(unittest.TestCase):
    """The rawfiles as ai-eda names them: spice/<analysis id>/<project>.<analysis kind>.raw."""

    def drawn(self, analysis: dict, raw: str, lang: str = "en", vector: str = "v(OUT)", nets: tuple = ()) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            folder = project / "spice" / analysis["id"]
            folder.mkdir(parents=True)
            (folder / f"demo.{analysis['kind']}.raw").write_text(raw, encoding="utf-8")
            ir = {"nets": [{"name": net} for net in nets], "simulation": {"analyses": [analysis], "expectations": [{"id": "e", "analysis_id": analysis["id"], "vector": vector}]}}
            return deliver.waveforms_html(project, "demo", ir, deliver.TEXT[lang])

    def test_an_analysis_whose_id_is_not_its_kind_is_drawn(self) -> None:
        raw = raw_text("AC Analysis", ["frequency", "v(out)"], [[10.0, 0.1], [100.0, 0.5], [1000.0, 0.7]], is_complex=True)
        for lang in deliver.TEXT:
            html = self.drawn({"id": "response", "kind": "ac"}, raw, lang)
            self.assertIn("<polyline", html)
            self.assertIn("spice/response/demo.ac.raw", html)
            self.assertIn(deliver.TEXT[lang]["x_freq"], html)
            self.assertIn("|v(out)|", html)
            self.assertIn(">100 Hz<", html)  # the middle tick of a logarithmic axis from 10 to 1000

    def test_a_dc_sweep_is_a_sweep_and_not_a_frequency(self) -> None:
        # "characteristic" holds the letters "ac"; a sweep from below zero has no logarithmic axis at all
        raw = raw_text("DC transfer characteristic", ["v(v-sweep)", "v(out)"], [[-1.0, 0.0], [-0.5, 0.2], [0.0, 0.4]])
        html = self.drawn({"id": "dc", "kind": "dc", "params": {"source": {"value": "VSUP"}}}, raw)
        self.assertIn("Sweep: VSUP", html)
        self.assertNotIn("Frequency", html)
        self.assertIn(">-1 V<", html)
        currents = self.drawn({"id": "dc", "kind": "dc"}, raw_text("DC transfer characteristic", ["i(i-sweep)", "v(out)"], [[0.0, 0.0], [0.004, 0.4]]))
        self.assertIn("Sweep: i(i-sweep)", currents)
        self.assertIn(">4 mA<", currents)

    def test_a_transient_has_a_time_axis(self) -> None:
        html = self.drawn({"id": "wave", "kind": "tran"}, raw_text("Transient Analysis", ["time", "v(out)"], [[0.0, 0.0], [0.5, 1.0], [1.0, 0.0]]))
        self.assertIn(">Time<", html)

    def test_currents_are_not_drawn_on_the_axis_of_the_voltages(self) -> None:
        raw = raw_text("Transient Analysis", ["time", "v(sw)", "i(vcoil)"], [[0.0, 12.0, 0.0], [0.5, 0.2, 0.05], [1.0, 0.1, 0.07]])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "spice" / "onoff"
            folder.mkdir(parents=True)
            (folder / "demo.tran.raw").write_text(raw, encoding="utf-8")
            expectations = [{"id": n, "analysis_id": "onoff", "vector": n} for n in ("v(SW)", "i(COIL)")]
            html = deliver.waveforms_html(Path(tmp), "demo", {"simulation": {"analyses": [{"id": "onoff", "kind": "tran"}], "expectations": expectations}}, deliver.TEXT["en"])
        volts, amperes = html.split("<svg")[1:]
        self.assertIn("onoff (V)", volts)
        self.assertIn(">v(sw)<", volts)
        self.assertNotIn("i(vcoil)", volts)
        self.assertIn("onoff (A)", amperes)
        self.assertIn(">60 mA<", amperes)
        self.assertNotIn(">80 mA<", amperes)  # the axis ends 5 % above 0.07 A, not above 12 V

    def test_a_short_peak_of_a_long_run_stays_in_the_picture(self) -> None:
        rows = [[i * 1e-6, 0.0, 1.0] for i in range(5000)]
        rows[2503][1], rows[3777][2] = 9.0, -9.0
        points = deliver.drawn_points(rows, [1, 2], 5)
        self.assertLessEqual({0, 2503, 3777, 4999}, set(points))
        self.assertEqual(points, sorted(points))
        self.assertLess(len(points), 1100)
        html = self.drawn({"id": "wave", "kind": "tran"}, raw_text("Transient Analysis", ["time", "v(out)"], [r[:2] for r in rows]))
        self.assertIn(">8 V<", html)  # the axis still reaches the peak
        self.assertAlmostEqual(min(float(point.split(",")[1]) for point in re.search(r'points="([^"]+)"', html).group(1).split()), 44 + 216 * 0.45 / 9.9, delta=0.1)
        self.assertIn("of every 5 points", html)

    def test_the_axes_are_numbered_with_round_numbers_and_zero(self) -> None:
        for low, high, wanted in ((-1.49, 1.6, ["-1 V", "0 V", "1 V"]), (0, 0.0735, ["0 V", "20 mV", "40 mV", "60 mV"]), (2.7e-6, 1.01e-5, ["4 µV", "6 µV", "8 µV", "10 µV"]),
                                  (4.999, 5.0012, ["4.999 V", "4.9995 V", "5 V", "5.0005 V", "5.001 V"]), (0.5, 1500, ["200 V", "400 V", "600 V", "800 V", "1 kV", "1.2 kV", "1.4 kV"])):
            ticks = deliver.round_ticks(low, high)
            self.assertEqual([deliver.with_prefix(tick, "V", ticks[1] - ticks[0]) for tick in ticks], wanted)
        for low, high, wanted in ((10, 1000, ["10 Hz", "100 Hz", "1 kHz"]), (100, 300, ["100 Hz", "200 Hz"]), (1000, 1100, ["1 kHz", "1.02 kHz", "1.04 kHz", "1.06 kHz", "1.08 kHz", "1.1 kHz"]),
                                  (1e-2, 1e9, ["10 mHz", "1 Hz", "100 Hz", "10 kHz", "1 MHz", "100 MHz"])):
            self.assertEqual([deliver.with_prefix(10 ** tick, "Hz") for tick in deliver.decade_ticks(math.log10(low), math.log10(high))], wanted)
        svg = deliver.waveform_svg("t", "Time", [0.0, 0.0021], [("a", [-0.2, 0.2])], False, ("s", "V"))
        self.assertEqual(re.findall(r">(-?[\d.]+ [a-zµ]*[sV])<", svg), ["-200 mV", "-100 mV", "0 V", "100 mV", "200 mV", "0 s", "500 µs", "1 ms", "1.5 ms", "2 ms"])

    def test_neighbouring_lines_of_an_axis_never_carry_the_same_number(self) -> None:
        def x_names(low: float, high: float) -> list:
            return re.findall(r'text-anchor="middle">([^<]+Hz)<', deliver.waveform_svg("t", "x", [low, high], [("a", [0.0, 1.0])], True, ("Hz", "V")))
        self.assertEqual(x_names(15.99e6, 16.01e6), ["15.99 MHz", "15.995 MHz", "16 MHz", "16.005 MHz", "16.01 MHz"])
        self.assertEqual(x_names(1e-2, 1e9), ["10 mHz", "1 Hz", "100 Hz", "10 kHz", "1 MHz", "100 MHz"])

    def test_a_steady_value_is_a_flat_line_and_not_its_last_digits(self) -> None:
        # the solver's own rounding, enlarged to the whole axis, gave labels such as "360902257 V" of a node at 2.977 V: the rest was cut off
        for level, unit, wanted in ((2.97744, "V", ["2.9 V", "3 V", "3.1 V"]), (41.84615384615384, "V", ["40 V", "41 V", "42 V", "43 V", "44 V"]), (-5.3422851e-3, "A", [f"-5.{n} mA" for n in (6, 5, 4, 3, 2, 1)]),
                                    (0.0, "V", ["-40 mV", "-20 mV", "0 V", "20 mV", "40 mV"])):
            for noise in (0.0, 4e-13 * (abs(level) or 1), 1e-15):
                svg = deliver.waveform_svg("t", "x", [0.0, 1.0, 2.0], [("a", [level - noise, level, level + noise])], False, ("s", unit))
                self.assertEqual(re.findall(r'text-anchor="end">([^<]+)<', svg), wanted)
                heights = [float(point.split(",")[1]) for point in re.search(r'points="([^"]+)"', svg).group(1).split()]
                self.assertLess(max(heights) - min(heights), 0.2)
        leak = deliver.waveform_svg("t", "x", [0.0, 1.0, 2.0], [("a", [0.0, 2e-13, 4e-13])], False, ("s", "A"))  # a current so small is one, a voltage is not
        self.assertEqual(re.findall(r'text-anchor="end">([^<]+)<', leak), ["0 A", "100 fA", "200 fA", "300 fA", "400 fA"])

    def test_no_word_of_a_chart_leaves_the_picture_or_covers_another(self) -> None:
        names = [f"v(a_rather_long_net_{i})" for i in range(6)]
        for ys, xs, units in (([2.97744, 2.97749], [0.0, 1.0], ("s", "V")), ([-1.0, 1.0], [0.1, 0.100005], ("s", "V")), ([0.0, 1e-3], [1e6, 1.000001e6], ("Hz", "A"))):
            svg = deliver.waveform_svg("t", "x", xs, [(name, ys) for name in names], units[0] == "Hz", units)
            words = []
            for x, y, anchor, text in re.findall(r'<text x="([\d.]+)" y="([\d.]+)"(?: text-anchor="(\w+)")?[^>]*>([^<]*)</text>', svg):
                long = 5.8 * len(text)
                start = float(x) - {"end": long, "middle": long / 2, "": 0}[anchor]
                self.assertGreaterEqual(start, 0, text)
                self.assertLessEqual(start + long, 680, text)
                words.append((float(y), start, start + long, text))
            for one, two in zip(sorted(words), sorted(words)[1:]):
                self.assertFalse(one[0] == two[0] and one[2] > two[1], (one, two))
            frame = float(re.search(r'<rect x="[\d.]+" y="([\d.]+)"', svg).group(1))
            self.assertTrue(all(y < frame for y, *_, text in words if text in names))

    def test_a_number_is_rounded_before_its_prefix_is_chosen(self) -> None:
        for value, wanted in ((0.99999979, "1 V"), (999.9996, "1 kV"), (999999.6, "1 MV"), (0.0354, "35.4 mV"), (-999999999987.99, "-1e+12 V"), (2.5e-13, "250 fV"), (float("nan"), "nan V")):
            self.assertEqual(deliver.with_prefix(value, "V", digits=6), wanted)

    def test_an_operating_point_is_a_table_with_units(self) -> None:
        raw = raw_text("Operating Point", ["v(out)", "i(vusb)", "v#branch", "v(hp)", "@q1[p]"], [[3.300125, -0.0113265, 2.5e-5, -7.2e-78, 1.04486e-3]])
        self.assertEqual(re.findall(r'<td class="k">([^<]*)</td><td>([^<]*)</td>', self.drawn({"id": "bias", "kind": "op"}, raw)),
                         [("v(out)", "3.30012 V"), ("i(vusb)", "-11.3265 mA"), ("v#branch", "25 µA"), ("v(hp)", "0 V"), ("@q1[p]", "1.04486 mW")])
        for lang, words in (("ko", "해석 bias의 결과는 한 점이라 파형이 없습니다. 전원과 신호가 모두 처음 값일 때의 정지 상태입니다. 결과 파일 spice/bias/demo.op.raw의 값:"),
                            ("en", "so there is no waveform. It is the state at rest, with every source at its first value. Values in the result file spice/bias/demo.op.raw:")):
            self.assertIn(words, self.drawn({"id": "bias", "kind": "op"}, raw, lang))  # else a supply that starts at 0 V makes a table of zeros a riddle
        single = self.drawn({"id": "tone", "kind": "ac"}, raw_text("AC Analysis", ["frequency", "v(out)"], [[1000.0, 0.5]], is_complex=True))
        self.assertEqual(re.findall(r'<td class="k">([^<]*)</td><td>([^<]*)</td>', single), [("frequency", "1 kHz"), ("|v(out)|", "500 mV")])
        self.assertIn("so there is no waveform. Values in the result file", single)  # one frequency is no state at rest

    def test_a_long_table_begins_with_what_is_judged_and_says_what_is_left_out(self) -> None:
        names = ["v(xu1.5)", "i(b.xu1.bah)", *(f"v(n{i})" for i in range(44)), "v(+3.3v)"]
        html = self.drawn({"id": "bias", "kind": "op"}, raw_text("Operating Point", names, [[1.0] * len(names)]), vector="v(N43)")
        listed = re.findall(r'<td class="k">([^<]*)</td>', html)
        self.assertEqual((listed[0], len(listed)), ("v(n43)", 40))
        self.assertNotIn("v(xu1.5)", listed)
        self.assertIn("(40 of 47 vectors)", html)
        few = self.drawn({"id": "bias", "kind": "op"}, raw_text("Operating Point", names[:2] + names[-1:], [[1.0] * 3]))
        self.assertEqual(re.findall(r'<td class="k">([^<]*)</td>', few), ["v(+3.3v)", "v(xu1.5)", "i(b.xu1.bah)"])
        self.assertNotIn("vectors)", few)

    def test_a_net_whose_name_looks_like_the_inside_of_a_model_is_a_net(self) -> None:
        names, nets = ["v(xlr.hot)", "v(xu1.5)", "v(out)"], ("XLR.HOT", "OUT")
        table = self.drawn({"id": "bias", "kind": "op"}, raw_text("Operating Point", names, [[1.0] * 3]), vector="v(OTHER)", nets=nets)
        self.assertEqual(re.findall(r'<td class="k">([^<]*)</td>', table), ["v(xlr.hot)", "v(out)", "v(xu1.5)"])
        chart = self.drawn({"id": "wave", "kind": "tran"}, raw_text("Transient Analysis", ["time", *names], [[0.0] * 4, [1.0] * 4]), vector="v(OTHER)", nets=nets)
        self.assertEqual([name for name in names if f">{name}</text>" in chart], ["v(xlr.hot)", "v(out)"])

    def test_a_logarithmic_axis_without_positive_points_is_drawn_linear(self) -> None:
        self.assertIn("<polyline", deliver.waveform_svg("t", "x", [-1.0, 0.0], [("a", [1.0, 2.0])], True))

    def test_only_the_analyses_the_pipeline_drew_in_full_are_left_to_its_figures(self) -> None:
        raw = raw_text("Transient Analysis", ["time", "v(out)"], [[0.0, 0.0], [1.0, 1.0]])
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            ir = json.loads(json.dumps(IR))
            ir["simulation"] = {"analyses": [{"id": n, "kind": "tran"} for n in ("st", "step", "step_2", "long")], "expectations": []}
            for ident in ("st", "step", "step_2", "long"):
                (project / "spice" / ident).mkdir()
                (project / "spice" / ident / "demo.tran.raw").write_text(raw, encoding="utf-8")
            figure = "<figure><svg><title>시뮬레이션 파형 — 해석 {}</title></svg><figcaption>{}</figcaption></figure>"
            (project / "reports" / "04_최종_보고서.html").write_text("<title>x</title>" + figure.format("step (1/2)", "앞 절반; 12점") + figure.format("step (2/2)", "뒤 절반; 12점")
                                                                 + figure.format("long", "긴 해석; 5000점 중 균등 간격으로 최대 2000점만 그림"), encoding="utf-8")
            html = deliver.summary_html(project, "demo", ir, STAGES, {}, "ko", {})
        self.assertIn("앞 절반; 12점", html)
        self.assertIn("뒤 절반; 12점", html)
        self.assertNotIn("긴 해석", html)  # evenly spaced points of a long run: drawn here instead, with its peaks
        drawn = re.findall(r"<title>시뮬레이션 파형 — (\S+) \(V\)</title>", html)
        self.assertEqual(drawn, ["st", "step_2", "long"])  # "st" and "step_2" are other analyses than the "step" the pipeline drew

    def test_the_waveform_of_an_earlier_run_is_called_that(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            of_run = [{"path": str(raw), "content_hash": sha(raw.read_bytes())} for raw in (project / "spice").rglob("*.raw")]
            for evidence, said in ((of_run, False), ([], True)):  # the last run simulated nothing: the files are an older run's
                ir = {**IR, "validation": {"results": [{"check_id": "spice", "status": "NOT_VERIFIED", "evidence": evidence}]}}
                html = deliver.waveforms_html(project, "demo", ir, deliver.TEXT["en"])
                for ident in ("tran", "op"):
                    self.assertEqual(f"Analysis {ident}: the result file spice/{ident}/demo.{ident}.raw is not of the last run" in html, said)

    def test_the_caption_says_how_many_vectors_are_drawn(self) -> None:
        names = [f"v(n{i})" for i in range(9)]
        html = self.drawn({"id": "wave", "kind": "tran"}, raw_text("Transient Analysis", ["time", *names], [[0.0] * 10, [1.0] * 10]), vector="v(OTHER)")
        self.assertEqual(html.count("<polyline"), 6)
        self.assertIn("6 of 9 vectors are drawn.", html)
        self.assertNotIn("vectors are drawn", self.drawn({"id": "wave", "kind": "tran"}, raw_text("Transient Analysis", ["time", *names], [[0.0] * 10, [1.0] * 10]), vector="v(N3)"))

    def test_a_missing_result_file_is_named_without_guessing_why(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html = deliver.waveforms_html(Path(tmp), "demo", {"simulation": {"analyses": [{"id": "a", "kind": "tran"}]}}, deliver.TEXT["en"])
        self.assertIn("spice/a/demo.tran.raw", html)
        self.assertNotIn("did not run", html)

    def test_binary_rawfile_keeps_data_bytes_that_look_like_line_ends(self) -> None:
        # 0x0A / 0x0D as the first data bytes: stripping every line-end byte shifted the whole file
        first = struct.unpack("<d", bytes([0x0A, 0x0D, 0x0A, 0, 0, 0, 0xF0, 0x3F]))[0]
        values = [first, 2.0, 3.0, 4.0]
        head = "Title: x\nPlotname: Transient Analysis\nFlags: real\nNo. Variables: 2\nNo. Points: 2\nVariables:\n\t0\ttime\ttime\n\t1\tv(out)\tvoltage\nBinary:"
        with tempfile.TemporaryDirectory() as tmp:
            for end in ("\n", "\r\n"):
                path = Path(tmp) / "x.raw"
                path.write_bytes((head + end).encode() + struct.pack("<4d", *values))
                self.assertEqual(deliver.read_raw(path)["rows"], [values[:2], values[2:]])
            path.write_bytes((head.replace("real", "complex") + "\n").encode() + struct.pack("<8d", 10.0, 0.0, 3.0, 4.0, 20.0, 0.0, 0.0, 2.0))
            self.assertEqual(deliver.read_raw(path)["rows"], [[10.0, 5.0], [20.0, 2.0]])

    def test_rounded_corners_are_measured_along_the_arc(self) -> None:
        r = math.sqrt(0.5)
        self.assertAlmostEqual(deliver.track_length({"start": [1, 0], "mid": [r, r], "end": [0, 1]}), math.pi / 2)
        self.assertAlmostEqual(deliver.track_length({"start": [1, 0], "mid": [-r, -r], "end": [0, 1]}), 3 * math.pi / 2)
        self.assertAlmostEqual(deliver.track_length({"start": [1, 0], "mid": [0, 1], "end": [r, -r]}), 7 * math.pi / 4)
        self.assertAlmostEqual(deliver.track_length({"start": [r, -r], "mid": [0, 1], "end": [1, 0]}), 7 * math.pi / 4)
        self.assertAlmostEqual(deliver.track_length({"start": [0, 0], "mid": [1, 0], "end": [2, 0]}), 2.0)
        self.assertAlmostEqual(deliver.track_length({"start": [0, 0], "end": [3, 4]}), 5.0)
        length = deliver.copper({"pcb": {"tracks": [{"net": "A", "start": [1, 0], "mid": [r, r], "end": [0, 1]}, {"net": "A", "start": [0, 1], "end": [0, 3]}]}})[1]
        self.assertAlmostEqual(length["A"], math.pi / 2 + 2)


class RecordedFilesTest(unittest.TestCase):
    """What the reports, the README and the console say about files that are, or are not, the recorded ones."""

    def project(self, tmp: str, *, name: str = "demo") -> Path:
        project = make_project(Path(tmp))
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        if name != "demo":
            for path in sorted(project.rglob("demo*")):
                path.rename(path.with_name(path.name.replace("demo", name, 1)))
            ir["project"]["id"] = name
        gerbers = [project / "gerber" / f"{name}-{layer}.gbr" for layer in ("B_Cu", "Edge_Cuts", "F_Cu")]
        drill = [project / "gerber" / f"{name}{pair}.drl" for pair in ("", "-front-in1")]

        def set_hash(paths: list) -> str:  # ai_eda.ir.project.hash_file_set
            whole = hashlib.sha256()
            for path in sorted(paths, key=lambda p: p.name):
                path.write_text(path.name, encoding="utf-8")
                whole.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
            return "sha256:" + whole.hexdigest()

        single = {"spice_netlist": f"{name}.cir", "kicad_sch": f"{name}.kicad_sch", "kicad_pro": f"{name}.kicad_pro", "kicad_pcb": f"{name}.kicad_pcb", "bom": "bom.csv", "cpl": "cpl.csv"}
        ir["artifacts"] = {
            **{kind: {"kind": kind, "path": str(project / file), "content_hash": sha((project / file).read_bytes()), "files": []} for kind, file in single.items()},
            "gerber": {"kind": "gerber", "path": str(gerbers[0]), "content_hash": set_hash(gerbers), "files": [str(p) for p in gerbers]},
            "drill": {"kind": "drill", "path": str(drill[0]), "content_hash": set_hash(drill), "files": [str(p) for p in drill]},
        }
        # the log keeps the first run's record of a file the second run wrote again
        ir["validation"]["results"] += [{"check_id": "spice.v_out", "status": "PASS", "details": {"measured": 5.0}, "evidence": [{"path": str(project / f"{name}.cir"), "content_hash": h}]}
                                        for h in (sha(b"the first run's netlist"), sha((project / f"{name}.cir").read_bytes()))]
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        (project / "pipeline.json").write_text(json.dumps({"ir_file": str((project / "ir.json").resolve()), "state": {"outcomes": STAGES}}), encoding="utf-8")
        return project

    def deliver(self, project: Path, lang: str = "en") -> tuple:
        done = run(str(project), "--lang", lang, "--no-pdf")
        self.assertEqual(done.returncode, 0, done.stderr)
        stem = {"en": ("summary_report", "detailed_report"), "ko": ("주요결과_보고서", "상세_보고서")}[lang]
        reports = [(project / "deliverables" / f"{s}.html").read_text(encoding="utf-8") for s in stem]
        with zipfile.ZipFile(next(project.glob("*_deliverables.zip"))) as z:
            top = z.namelist()[0].split("/")[0]
            return done.stdout, reports, z.read(f"{top}/README.txt").decode("utf-8"), json.loads(z.read(f"{top}/delivery-index.json")), z.namelist()

    def test_an_untouched_project_reports_no_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out, reports, readme, index, _ = self.deliver(self.project(tmp))
        for text in (out, readme, *reports):
            self.assertNotIn("CHANGED", text)
            self.assertNotIn("differ from the hash", text)
            self.assertNotIn("named in the records are not in this zip", text)
        self.assertEqual([s["outcome"] for s in index["file_sets"]], ["match", "match"])
        self.assertFalse([r for r in index["references"] if r["outcome"] == "included_changed"])
        self.assertEqual(sum(1 for r in index["references"] if r.get("superseded_record")), 1)

    def test_a_board_edited_after_the_checks_is_said_first_everywhere(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            (project / "demo.kicad_pcb").write_text("edited by hand", encoding="utf-8")
            out, reports, readme, index, names = self.deliver(project)
            _, korean, readme_ko, _, _ = self.deliver(project, "ko")
        self.assertIn("WARNING: FILES CHANGED AFTER THE CHECKS: demo.kicad_pcb.", out)
        self.assertLess(readme_ko.index("검사한 뒤에 바뀐 파일이 있습니다: demo.kicad_pcb."), readme_ko.index("KiCad 10으로 여십시오"))
        self.assertNotIn("FILES CHANGED AFTER", readme_ko)  # said once, in the reader's language
        for html in reports:
            self.assertLess(html.index("FILES CHANGED AFTER THE CHECKS: demo.kicad_pcb."), html.index('<section class="contents">'))
        for html in korean:
            self.assertIn("검사한 뒤에 바뀐 파일이 있습니다: demo.kicad_pcb.", html)
        for html, times in zip(reports, (3, 1)):  # the summary says it on the cover, at a glance and beside the PCB
            self.assertEqual(html.count("the files as they are now were not checked. `ai-eda run` writes these files again from ir.json"), times)
        for html, times in zip(korean, (3, 1)):
            self.assertEqual(html.count("지금 들어 있는 파일은 검사되지 않았습니다. `ai-eda run`은 이 파일들을 ir.json에서 다시 만들어"), times)
        self.assertLess(readme.index("FILES CHANGED AFTER THE CHECKS"), readme.index("Stage results"))
        self.assertEqual(readme.count("FILES CHANGED AFTER THE CHECKS"), 1)
        self.assertIn("demo/demo.kicad_pcb", names)
        self.assertIn("included_changed", {r["outcome"] for r in index["references"]})

    def test_every_file_the_checks_read_is_watched(self) -> None:
        for file in ("demo.cir", "demo.kicad_sch", "demo.kicad_pro", "demo.kicad_pcb", "bom.csv", "cpl.csv", "gerber/demo.drl"):
            with self.subTest(file), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp)
                with open(project / file, "ab") as f:
                    f.write(b"\n")
                self.assertRegex(self.deliver(project)[0], f"FILES CHANGED AFTER THE CHECKS: {file}[.,]")

    def test_a_changed_and_a_missing_gerber(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            (project / "gerber" / "demo.drl").write_text("other holes", encoding="utf-8")
            (project / "gerber" / "demo-F_Cu.gbr").write_text("other copper", encoding="utf-8")
            out, _, _, index, _ = self.deliver(project)
            self.assertIn("FILES CHANGED AFTER THE CHECKS: gerber/demo.drl, gerber/demo-front-in1.drl; gerber/ (gerber, 3).", out)
            self.assertEqual([s["outcome"] for s in index["file_sets"]], ["changed", "changed"])
            (project / "gerber" / "demo.drl").unlink()
            out, _, _, index, _ = self.deliver(project)
            self.assertIn("gerber/demo.drl (missing)", out)
            self.assertEqual(index["file_sets"][0]["outcome"], "missing")

    def test_a_file_put_beside_the_gerbers_is_said(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            (project / "gerber" / ".DS_Store").write_text("not packaged, not said", encoding="utf-8")
            self.assertNotIn("CHANGED", self.deliver(project)[0])
            (project / "gerber" / "demo-F_Cu.gtl").write_text("a second top layer", encoding="utf-8")
            out, _, _, _, names = self.deliver(project)
            self.assertIn("FILES CHANGED AFTER THE CHECKS: gerber/demo-F_Cu.gtl (not a file of the checked run).", out)
            self.assertIn("demo/gerber/demo-F_Cu.gtl", names)

    def test_a_copied_project_is_compared_with_its_own_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            copy = Path(tmp) / "copy"
            shutil.copytree(project, copy)
            (project / "demo.kicad_pcb").write_text("the original changes", encoding="utf-8")
            self.assertNotIn("CHANGED", self.deliver(copy)[0])
            (copy / "demo.kicad_pcb").write_text("the copy changes", encoding="utf-8")
            self.assertIn("CHANGED AFTER THE CHECKS: demo.kicad_pcb", self.deliver(copy)[0])

    def test_a_copied_project_is_packaged_whole(self) -> None:
        """The records name every file by the folder it was made in; the README says that the simulation's files are in the zip."""
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
            raw, gone, link = project / "spice" / "tran" / "demo.tran.raw", project / "spice" / "gone.raw", str(project) + "/../secret.txt"
            ir["validation"]["results"].append({"check_id": "spice", "status": "PASS", "evidence": [{"path": str(raw), "content_hash": sha(raw.read_bytes())}, {"path": str(gone)}, {"path": link}, {"path": "/etc/hostname"}, {"path": "/a\0b/c.raw"}]})
            (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
            (Path(tmp) / "secret.txt").write_text("not of the project", encoding="utf-8")
            copy = Path(tmp) / "copy"
            shutil.copytree(project, copy)
            for remove in (False, True):  # copied, and moved: the old folder is no longer there
                with self.subTest(moved=remove):
                    if remove:
                        shutil.rmtree(project)
                    _, _, readme, index, names = self.deliver(copy)
                    self.assertIn("demo/spice/tran/demo.tran.raw", names)
                    self.assertFalse([n for n in names if "secret" in n])
                    self.assertEqual({r["reference"]: r["outcome"] for r in index["references"] if r["reference"] in (str(raw), str(gone), link, "/etc/hostname", "/a\0b/c.raw")},
                                     {str(raw): "included", str(gone): "missing", **dict.fromkeys((link, "/etc/hostname", "/a\0b/c.raw"), "outside_project")})
                    self.assertIn("\n3 file(s) named in the records are not in this zip: they are recorded outside this project's folder", readme)
            self.assertIn("\n기록에 적힌 파일 3개는 이 프로젝트 폴더 밖의 파일로 기록되어 있어 이 zip에 없습니다", self.deliver(copy, "ko")[2])

    def recorded_in(self, project: Path, folder: str, *, ran_in: str = "", workdir: str = "") -> None:
        """Rewrite the records as if ``folder`` (spelled as its system spells it) had been the project folder."""
        separator = "\\" if ":" in folder else "/"
        ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
        ir["project"]["workdir"] = workdir or folder
        for artifact in ir["artifacts"].values():
            spelled = [separator.join([folder, *Path(f).relative_to(project).parts]) for f in (artifact["path"], *artifact["files"])]
            artifact.update(path=spelled[0], files=spelled[1:])
        (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
        (project / "pipeline.json").write_text(json.dumps({"ir_file": separator.join([ran_in or folder, "ir.json"]), "state": {"outcomes": STAGES}}), encoding="utf-8")

    def test_a_project_recorded_elsewhere_is_compared_with_the_files_here(self) -> None:
        # made on another system; relocated and then copied again; and records that name a folder nobody knows
        for case, folder, known in (("windows", {"folder": "C:\\Users\\me\\demo"}, True), ("posix", {"folder": "/home/me/demo"}, True),
                                    ("relocated", {"folder": "/home/me/second", "ran_in": "/home/me/first"}, True), ("unknown", {"folder": "/a", "ran_in": "/b", "workdir": "/c"}, False)):
            with self.subTest(case), tempfile.TemporaryDirectory() as tmp:
                project = self.project(tmp)
                self.recorded_in(project, **folder)
                out, reports, readme, index, _ = self.deliver(project)
                self.assertNotIn("CHANGED", out)
                self.assertEqual({s["outcome"] for s in index["file_sets"]}, {"match" if known else "not_compared"})
                for text in (out, readme, *reports):
                    self.assertEqual("NOT COMPARED WITH THE CHECKED FILES (recorded in another folder than this one): bom, cpl," in text, not known)
                (project / "demo.kicad_pcb").write_text("edited by hand", encoding="utf-8")
                self.assertEqual("FILES CHANGED AFTER THE CHECKS: demo.kicad_pcb." in self.deliver(project)[0], known)

    def test_a_recorded_path_is_read_below_the_folder_it_was_written_in(self) -> None:
        up = Path(tempfile.gettempdir()).resolve() / "up"
        for project, was, reference, found in (
            (up, up / "hp", up / "hp" / "gerber" / "a.gbr", "gerber/a.gbr"),  # the contents moved one folder up
            (up / "copy", up, up / "a.gbr", "a.gbr"),  # a copy inside its original
            (up / "gerber", up, up / "gerber" / "a.gbr", "gerber/a.gbr"),  # the same, in a folder with the name of one of its own
            (up, up / "hp", up.parent / "other" / "a.gbr", None),
        ):
            folders = deliver.project_folders(project, {"project": {"workdir": str(was)}}, {"ir_file": str(was / "ir.json")})
            self.assertEqual(deliver.recorded_path(project, str(reference), folders), found and project / found)

    def test_a_folder_that_was_recorded_under_another_of_its_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / "disk" / "demo" / "gerber").mkdir(parents=True)
            try:
                (home / "link").symlink_to(home / "disk", target_is_directory=True)
            except OSError as e:
                self.skipTest(f"symlinks not available: {e}")
            linked, real, copy = home / "link" / "demo", home / "disk" / "demo", home / "copy"
            for was, wrote in ((linked, real), (real, linked)):
                folders = deliver.project_folders(copy, {"project": {"workdir": str(was)}}, {})
                self.assertEqual(deliver.recorded_path(copy, str(wrote / "gerber" / "a.gbr"), folders), copy / "gerber" / "a.gbr")

    def test_a_project_called_private_is_packaged_whole(self) -> None:
        for name in ("private", "secrets.v2"):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                names = self.deliver(self.project(tmp, name=name))[4]
                for suffix in (".kicad_pcb", ".kicad_sch", ".kicad_pro", ".cir"):
                    self.assertIn(f"{name}/{name}{suffix}", names)
                self.assertIn(f"{name}/gerber/{name}-F_Cu.gbr", names)

    def test_reports_of_this_run_are_not_called_old(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            stages = [dict(s, at="2026-12-21T13:46:31.396888Z") for s in STAGES]  # the run writes its reports, then pipeline.json
            (project / "pipeline.json").write_text(json.dumps({"state": {"outcomes": stages}}), encoding="utf-8")
            started = datetime.datetime(2026, 12, 21, 13, 46, 31, tzinfo=datetime.timezone.utc).timestamp()
            report = project / "report.html"
            os.utime(project / "pipeline.json", (started + 20, started + 20))
            os.utime(report, (started + 10, started + 10))
            self.assertNotIn("Older than the last run", self.deliver(project)[0])
            for stem in ("03_회로_보고서", "04_최종_보고서"):
                os.utime(project / "reports" / f"{stem}.html", (started + 10, started + 10))
            self.assertNotIn("오래된 보고서", self.deliver(project, "ko")[1][0])
            os.utime(project / "reports" / "04_최종_보고서.html", (started - 10, started - 10))
            self.assertIn("오래된 보고서(다시 만들지 않음): 04_최종_보고서.html", self.deliver(project, "ko")[1][0])
            os.utime(report, (started - 10, started - 10))
            self.assertIn("Older than the last run", self.deliver(project)[0])

    def test_a_zip_unpacked_in_another_time_zone_keeps_its_order_of_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / "pipeline.json"
            start = datetime.datetime(2026, 12, 21, 13, 46, 31, tzinfo=datetime.timezone.utc)
            record.write_text(json.dumps({"state": {"outcomes": [{"at": (start + datetime.timedelta(seconds=s)).isoformat()} for s in (0, 9, 40)]}}), encoding="utf-8")
            for shift in (0, 9 * 3600, -8 * 3600, 5.75 * 3600):  # Seoul, Los Angeles, Kathmandu from UTC
                for lag in (-1.9, 0.2, 300):  # a zip keeps even seconds; printing PDFs takes time
                    os.utime(record, (start.timestamp() + 40 + shift + lag,) * 2)
                    self.assertAlmostEqual(deliver.run_started(record), start.timestamp() + shift, places=3)

    def test_a_file_that_cannot_be_read_is_one_line(self) -> None:
        for error, words in ((PermissionError(13, "Permission denied", "cpl.csv"), "cpl.csv: permission denied"), (OSError(5, "Input/output error", "cpl.csv"), "cpl.csv: Input/output error")):
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(deliver, "file_sha256", side_effect=error), contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(deliver.main([str(self.project(tmp)), "--no-pdf"]), 2)
            self.assertIn(words, said.getvalue())

    def test_a_bom_saved_by_another_program_is_read_or_said_to_be_unreadable(self) -> None:
        table = "Reference,Value,Manufacturer,MPN\r\nR1,14k,Some Maker,NOT_VERIFIED\r\nR2,10k,NOT_VERIFIED,NOT_VERIFIED\r\n"
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            for data in (table.encode("utf-8"), table.encode("utf-8-sig"), table.encode("utf-16")):
                (project / "bom.csv").write_bytes(data)
                self.assertIn("2 row(s) in bom.csv. MPN is NOT_VERIFIED in 2 row(s), Manufacturer in 1 ", self.deliver(project)[1][0])
            for data in (table.replace(",", ";").encode("utf-8"), table.replace(",", "\t").encode("utf-16"), b""):
                (project / "bom.csv").write_bytes(data)
                summary = self.deliver(project)[1][0]
                self.assertEqual(summary.count("No parts table was read from bom.csv"), 2)
                self.assertNotIn("MPN is NOT_VERIFIED in", summary)
            (project / "bom.csv").write_bytes(b"Reference,MPN\nR1,1\x004k\nR2\n")  # a NUL, which Python before 3.11 refuses, and a short row
            self.assertNotIn(">None<", self.deliver(project)[1][0])

    def test_odd_files_do_not_stop_the_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            (project / "bom.csv").write_bytes("Reference,Value,MPN\nR1,14k,저항\n".encode("cp949"))
            os.utime(project / "cpl.csv", (0, 0))  # before 1980, which a zip cannot hold
            out = self.deliver(project)[0]
            self.assertIn("bom.csv", out)
            if os.name == "posix":
                mask = os.umask(0)
                os.umask(mask)
                self.assertEqual((project / "demo_deliverables.zip").stat().st_mode & 0o777, 0o666 & ~mask)

    def test_records_of_another_shape_are_an_error_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = self.project(tmp)
            for odd in ({"simulation": ["x"]}, {"artifacts": {"gerber": {"content_hash": "sha256:0", "files": 5}}}):
                (project / "ir.json").write_text(json.dumps({"project": {"id": "demo"}, **odd}), encoding="utf-8")
                done = run(str(project), "--no-pdf")
                self.assertEqual(done.returncode, 2)
                self.assertIn("is not shaped as ai-eda writes it", done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertFalse((project / "demo_deliverables.zip").exists())

    @unittest.skipIf(os.name == "nt", "a symbolic link needs a privilege on Windows")
    def test_a_linked_output_folder_is_refused(self) -> None:
        for link in ("deliverables", "deliverables/pictures"):
            with self.subTest(link), tempfile.TemporaryDirectory() as tmp:
                project, other = self.project(tmp), Path(tmp) / "other"
                other.mkdir()
                for name in ("summary_report.html", "mine.svg"):
                    (other / name).write_text("mine", encoding="utf-8")
                (project / link).parent.mkdir(exist_ok=True)
                (project / link).symlink_to(other, target_is_directory=True)
                done = run(str(project), "--lang", "en", "--no-pdf")
                self.assertEqual(done.returncode, 2)
                self.assertIn("is a link to", done.stderr)
                self.assertEqual({p.name: p.read_text(encoding="utf-8") for p in other.iterdir()}, {"summary_report.html": "mine", "mine.svg": "mine"})


class ProgramsTest(unittest.TestCase):
    """What the script asks kicad-cli and the browser for, with both replaced: CI has no KiCad."""

    def test_the_pictures_are_asked_layer_by_layer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            asked = {}

            def fake(cmd: list, timeout: float = 0.0) -> tuple:
                target = Path(cmd[cmd.index("-o") + 1])
                (target if target.suffix == ".svg" else target / "demo.svg").write_text("<svg/>", encoding="utf-8")
                asked[target.name] = cmd
                return 0, ""

            with mock.patch.object(deliver, "find_kicad_cli", return_value="kicad-cli"), mock.patch.object(deliver, "run", fake):
                pictures = deliver.draw(project, "demo", project / "deliverables")
        self.assertEqual(sorted(pictures), ["board_bottom", "board_top", "schematic"])
        for name, layers, mirrored in (("board_top.svg", "F.Cu,F.Silkscreen,Edge.Cuts", False), ("board_bottom.svg", "B.Cu,B.Silkscreen,Edge.Cuts", True)):
            self.assertEqual(asked[name][asked[name].index("--layers") + 1], layers)
            self.assertEqual("--mirror" in asked[name], mirrored)

    def test_the_wires_are_drawn_also_where_the_net_class_tells_no_width(self) -> None:
        """KiCad draws none of such a class, and ai-eda writes one for a clearance above 0.2 mm."""
        for classes, drawn in (([{"name": "Default", "clearance": 0.3}], [{"name": "Default", "clearance": 0.3, "wire_width": 6, "bus_width": 12}]),
                               ([{"name": "Default", "wire_width": 8}], [{"name": "Default", "wire_width": 8}]), (None, None), (["Default"], ["Default"]), ({"Default": {}}, {"Default": {}})):
            with self.subTest(classes=classes), tempfile.TemporaryDirectory() as tmp:
                project, asked = make_project(Path(tmp)), []
                checked = {"demo.kicad_sch": "(kicad_sch)", "demo.kicad_pro": json.dumps({"net_settings": {"classes": classes}})}
                for name, text in checked.items():
                    (project / name).write_text(text, encoding="utf-8")

                def fake(cmd: list, timeout: float = 0.0) -> tuple:
                    if cmd[1] == "sch":
                        sch = Path(cmd[-1])
                        asked.append((sch.read_text(encoding="utf-8"), json.loads(sch.with_suffix(".kicad_pro").read_text(encoding="utf-8"))["net_settings"]["classes"]))
                    return 0, ""

                with mock.patch.object(deliver, "find_kicad_cli", return_value="kicad-cli"), mock.patch.object(deliver, "run", fake):
                    deliver.draw(project, "demo", project / "deliverables")
                self.assertEqual(asked, [("(kicad_sch)", drawn)])
                self.assertEqual({name: (project / name).read_text(encoding="utf-8") for name in checked}, checked)
                self.assertEqual(list((project / "deliverables" / "pictures").iterdir()), [])
        for odd in ({}, {"net_settings": None}, {"net_settings": [1]}, {"net_settings": {"classes": 3}}):  # a file that somebody edited stops no report
            self.assertFalse(deliver.show_wires(odd))

    def test_the_browser_is_offline_and_leaves_nothing_behind(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page, pdf = Path(tmp) / "a.html", Path(tmp) / "a.pdf"
            page.write_text("x", encoding="utf-8")
            for content, problem in ((b"%PDF", False), (b"", True)):
                with mock.patch.object(deliver, "run", side_effect=lambda cmd, timeout: (pdf.write_bytes(content), (0, ""))[1]) as asked:
                    said = deliver.print_pdf(page, pdf, "browser")
                self.assertEqual(said is not None, problem)
                self.assertEqual(pdf.exists(), not problem)
                self.assertIn("--host-resolver-rules=MAP * ~NOTFOUND", asked.call_args[0][0])
                self.assertEqual([p.name for p in Path(tmp).iterdir() if p.is_dir()], [])

    def test_a_deep_temp_folder_does_not_stop_the_browser(self) -> None:
        """Chromium ends without a picture or a PDF when the path of a file it keeps there gets too long (measured: 63 bytes of TMPDIR)."""
        browser, deep, korean = ["browser", *deliver.PRINT_FLAGS], "/tmp/" + "x" * 60, "/tmp/" + "임시" * 10  # of 65 bytes each
        for cmd, folder, short in ((browser, deep, os.name != "nt"), (browser, korean, os.name != "nt"), (browser, "/tmp/" + "x" * 20, False), (["kicad-cli"], deep, False)):
            with mock.patch.dict(os.environ, {"TMPDIR": folder, "KEPT": "1"}), mock.patch.object(deliver.subprocess, "run", return_value=subprocess.CompletedProcess(cmd, 0, "", "")) as started:
                self.assertEqual(deliver.run(cmd), (0, ""))
            env = started.call_args[1]["env"]
            self.assertEqual((env["TMPDIR"], env["KEPT"]) if env else None, ("/tmp", "1") if short else None)

    def test_the_newest_installed_version_is_taken(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for version in ("9.0", "10.0"):
                (Path(tmp) / version / "bin").mkdir(parents=True)
                (Path(tmp) / version / "bin" / "tool").write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PATH": ""}):
                found = deliver.find_program("EDA_NO_SUCH_VARIABLE", ("tool",), [str(Path(tmp) / "*" / "bin" / "tool")])
        self.assertIn("10.0", found)

    def test_the_schematic_is_cropped_to_what_is_placed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sch = Path(tmp) / "a.kicad_sch"
            sch.write_text("(kicad_sch (lib_symbols (symbol (pin (at -900 -900 0)))) (symbol (at 50 60 0)) (wire (pts (xy 50 60) (xy 90 100))))", encoding="utf-8")
            box = deliver.circuit_box(sch, margin=10)
        self.assertEqual(box, (40, 50, 60, 60))
        svg = '<svg width="297mm" height="210mm" viewBox="0 0 297 210"><g/></svg>'
        self.assertIn('viewBox="40.00 50.00 60.00 60.00"', deliver.crop_svg(svg, box))
        self.assertEqual(deliver.crop_svg(svg, None), svg)


class CopiedValuesTest(unittest.TestCase):
    """Statuses, numbers and names the reports copy; only the cells asserted below are guarded."""

    def test_measured_values_counts_and_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
            ir["requirements"]["left_out"] = [{"key": "enclosure"}]
            ir["nets"] += [{"name": f"N{i}", "pins": []} for i in range(45)]
            (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
            summary = deliver.summary_html(project, "demo", ir, STAGES, {}, "en", {})
            detail = deliver.detail_html(project, "demo", ir, STAGES, "en", {})[0]
        self.assertIn('<td class="k">5 V</td><td class="k">4.98</td><td class="PASS">PASS</td>', summary)  # nominal, measured, verdict
        self.assertIn('<td class="k">5 V</td><td class="k">-</td><td class="no record">no record</td>', summary)  # v_rise was never judged
        self.assertIn('<td class="k">v(vout)</td><td>5 V</td>', summary)  # the operating point's own value
        self.assertEqual(summary.count('<td class="k">DRC</td><td><span class="FAIL">FAIL</span>'), 2)  # at a glance, PCB
        self.assertIn('<td class="k">R1</td><td class="k">14k</td>', summary)
        self.assertIn("<td>5 V</td><td>user_requirement</td>", detail)
        self.assertIn("1 of 2 expectation(s) PASS", summary)
        self.assertIn("enclosure", summary)
        self.assertIn("user_requirement", detail)
        self.assertIn("Only the 40 longest are shown. All 47 are", summary)
        self.assertIn(">N44<", detail)
        for s in STAGES:
            self.assertIn(f'<span>{s["stage"]}</span><span class="{s["status"]}">{s["status"]}</span>', summary)
            self.assertIn(f'<td class="k">{s["stage"]}</td><td class="{s["status"]}">{s["status"]}</td>', detail)
        for html in (summary, detail):
            self.assertIn('<td class="k">Verdict (RELEASE)</td><td><span class="NOT_VERIFIED">NOT_VERIFIED</span></td>', html)

    def test_a_current_is_found_under_the_names_ngspice_gives_it(self) -> None:
        for name in ("i(vamm)", "vamm#branch", "i(amm)", "amm#branch"):
            self.assertEqual(deliver.raw_name("i(AMM)", ["time", name]), name)
        self.assertIsNone(deliver.raw_name("vp(OUT)", ["time", "v(out)"]))

    def test_a_rising_wave_rises_and_a_thinned_one_says_so(self) -> None:
        svg = deliver.waveform_svg("t", "x", [0.0, 1.0], [("a", [0.0, 1.0])], False)
        (_, first), (_, last) = [tuple(map(float, p.split(","))) for p in svg.split('points="')[1].split('"')[0].split()]
        self.assertGreater(first, last)  # y grows downwards in an SVG
        html = WaveformTest().drawn({"id": "w", "kind": "tran"}, raw_text("Transient Analysis", ["time", "v(in)", "v(out)"], [[0.0, 1.0, 0.0], [1.0, 1.0, 1.0]]))
        first, last = [float(p.split(",")[1]) for p in html.split('points="')[1].split('"')[0].split()]
        self.assertGreater(first, last)  # v(out) is drawn, not its neighbour
        rows = [[float(i), float(i)] for i in range(3001)]
        html = WaveformTest().drawn({"id": "w", "kind": "tran"}, raw_text("Transient Analysis", ["time", "v(out)"], rows))
        self.assertIn("3001 point(s); of every 4 points", html)
        self.assertEqual(len(html.split('points="')[1].split('"')[0].split()), 1501)

    def test_a_moved_project_and_a_write_error_are_said(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            (project / "pipeline.json").write_text(json.dumps({"ir_file": str(Path(tmp) / "elsewhere" / "ir.json"), "state": {"outcomes": STAGES}}), encoding="utf-8")
            done = run(str(project), "--no-pdf")
            self.assertIn("pipeline.json was recorded for another ir.json", done.stdout)
            with zipfile.ZipFile(project / "demo_deliverables.zip") as z:
                readme = z.read("demo/README.txt").decode("utf-8")
            self.assertRegex(readme, r"\npipeline\.json은 다른 ir\.json\(.*elsewhere.*\)에 대한 기록입니다\. .* 이 프로젝트의 기록이 됩니다\.\n")
            (project / "demo_deliverables.zip").unlink()
            (project / "demo_deliverables.zip").mkdir()  # nothing can be written in its place
            done = run(str(project), "--no-pdf")
            self.assertEqual(done.returncode, 2)
            self.assertIn("cannot write or replace", done.stderr)

    def test_private_keys_stay_out_and_a_file_changing_meanwhile_stops_the_package(self) -> None:
        for name in ("sources/a.key", "sources/b.pem", "demo.kicad_prl", "secrets/x.txt", ".hidden/x.txt"):
            self.assertTrue(deliver.exclusion_reason(Path(name), "demo"), name)
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp)).resolve()
            index, selected = deliver.delivery_index(project, "demo", [project / "cpl.csv"])
            (project / "cpl.csv").write_text("changed meanwhile", encoding="utf-8")
            with mock.patch.object(deliver, "delivery_index", return_value=(index, selected)):
                with self.assertRaisesRegex(ValueError, "changed while packaging"):
                    deliver.make_zip(project, "demo", STAGES, [], "summary_report")
            self.assertEqual(list(project.glob("*.zip")), [])

    def test_the_readme_names_a_changed_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = make_project(Path(tmp))
            ir = json.loads((project / "ir.json").read_text(encoding="utf-8"))
            ir["artifacts"] = {"kicad_step": {"path": "cpl.csv", "content_hash": "sha256:" + "0" * 64}}
            (project / "ir.json").write_text(json.dumps(ir), encoding="utf-8")
            with zipfile.ZipFile(deliver.make_zip(project, "demo", STAGES, [], "summary_report")) as z:
                self.assertRegex(z.read("demo/README.txt").decode("utf-8"), r"1 packaged file\(s\) differ from the hash .*: cpl\.csv\n")


if __name__ == "__main__":
    unittest.main()
