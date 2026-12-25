"""The page's own calls, from an empty start to an answer."""

import pytest
from fastapi.testclient import TestClient

from semlayer.context.ask import MISREAD
from semlayer.web.app import app


@pytest.fixture(scope="module")
def web(signed):
    return TestClient(app)


def test_the_page_opens(web):
    page = web.get("/").text
    assert "Semantic layer playground" in page and f'"{MISREAD}"' in page  # it words this reason in its own way


def test_both_sources_are_signed_and_every_file_is_read(web):
    state = web.get("/api/state").json()
    assert [s["stage"] for s in state["sources"]] == ["signed", "signed"]
    assert {f["status"] for f in state["files"]} == {"read"}


def test_the_ontology_shows_where_each_word_lives_in_each_source(web):
    out = web.get("/api/ontology").json()
    words = [w for c in out["classes"] for w in c["words"] if "at" in w]
    assert any(all(w["at"].values()) for w in words)
    assert any(w["at"]["client-db"] is None for w in words) and any(w["at"]["paper-bills"] is None for w in words)
    assert all(w["at"] != {"client-db": None, "paper-bills": None} for w in words)


def test_a_question_comes_back_with_every_step(web):
    out = web.post("/api/ask", json={"question": "How much is still due to Nimbus Fibernet?"}).json()
    assert out["status"] == "not_enough" and out["conflict"] and out["sql"] and out["places"] and out["rule"]
    assert any(p.get("quotes") for r in out["rows"] for p in r["from"])


def test_a_page_and_its_marks(web):
    file = "kaveri-9118-2026-11.pdf"
    marks = web.get(f"/api/documents/{file}").json()
    assert len(marks["found"]) >= 8 and all(len(f["box"]) == 4 for f in marks["found"])
    assert web.get(f"/api/documents/{file}/page.png").content.startswith(b"\x89PNG")
    assert web.get("/api/documents/..%2F..%2F.env").status_code == 404


def test_a_signed_source_cannot_be_changed(web):
    assert web.post("/api/sources/client-db/answers", json={"access": "all"}).status_code == 409


def test_a_question_nobody_recorded_needs_a_model(web):
    out = web.post("/api/ask", json={"question": "Something new?"})
    assert out.status_code == 409 and "no model is set" in out.json()["error"]
