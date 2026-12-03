from pypdf import PdfReader

from scripts.build_submission import build


def pages(path):
    return len(PdfReader(path).pages)


def text(path):
    return " ".join(" ".join(page.extract_text() for page in PdfReader(path).pages).split())


def test_page_limits(tmp_path):
    built = {p.name: p for p in build(tmp_path, None, None)}
    assert pages(built["architecture.pdf"]) == 1
    assert pages(built["solution-summary.pdf"]) <= 2
    assert pages(built["aws-services-summary.pdf"]) == 1
    assert pages(built["team.pdf"]) == 1
    assert not any(name.endswith("_artifact.pdf") for name in built)


def test_artifact_is_merged_and_named(tmp_path):
    built = {p.name: p for p in build(tmp_path, "asha", "12345")}
    merged = built["asha_12345_artifact.pdf"]
    assert pages(merged) == sum(
        pages(p) for name, p in built.items() if not name.endswith("_artifact.pdf"))


def test_claims_stay_honest_without_a_live_check(tmp_path):
    built = {p.name: p for p in build(tmp_path, None, None, bedrock_proof=tmp_path / "none.json")}
    aws = text(built["aws-services-summary.pdf"])
    assert "not yet verified" in aws and "Planned" in aws
    assert "Used by the proof of concept" not in aws and "Used whenever" not in aws
    summary = text(built["solution-summary.pdf"]).lower()
    assert "synthetic" in summary and "target" in summary
    assert "built-in rules in this replay" in summary
