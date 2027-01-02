"""Create three synthetic one-page documents for a normal integration test."""
import json
from pathlib import Path
import sys

from pypdf import PdfReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


SAMPLES = {
    "specification": [
        "매각대상: 호실 전부", "용도: 아파트", "전유면적 84.00㎡", "최선순위 설정 2021.06.01. 근저당권",
    ],
    "status_report": ["폐문부재", "점유관계 미상"],
    "appraisal": ["용도: 아파트", "전유면적 84.00㎡", "내부 확인이 불가능"],
}


def create_demo(out):
    out.mkdir(parents=True, exist_ok=False)
    pdfmetrics.registerFont(TTFont("KR", "C:/Windows/Fonts/malgun.ttf"))
    meta = {"state": "complete", "documents": {}}
    for kind, lines in SAMPLES.items():
        path = out / (kind + ".pdf")
        doc = canvas.Canvas(str(path), invariant=1)
        doc.setTitle("Synthetic test fixture")
        doc.setFont("KR", 16)
        doc.drawString(60, 760, "모의 자료  /  실제 사건과 무관한 연동 시험용")
        for i, line in enumerate(lines):
            doc.drawString(60, 700 - i * 32, line)
        doc.save()
        content = PdfReader(path).pages[0].extract_text()
        if not all(line in content for line in lines):
            raise ValueError(f"Text extraction failed for {path.name}")
        meta["documents"][kind] = {"status": "saved", "artifacts": [{"pdf": path.name}]}
    (out / "manifest.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python make_demo.py NEW_DIRECTORY")
    create_demo(Path(sys.argv[1]))
