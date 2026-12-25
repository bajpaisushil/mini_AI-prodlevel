import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from lab import cli
from lab.cli import common
from lab.core.errors import InferenceFailed

ALICE, BRUNO, MALLORY = ({"X-Lab-User": name} for name in ("alice", "bruno", "mallory"))


def upload(client: TestClient, text="The office opens at eight.", headers=ALICE, name="hours.txt", **form):
    return client.post("/api/documents", files={"file": (name, text.encode())}, data=form, headers=headers)


def events(response) -> list[tuple[str, dict]]:
    blocks = [block.split("\n") for block in response.text.strip().split("\n\n")]
    return [(name.removeprefix("event: "), json.loads(data.removeprefix("data: "))) for name, data in blocks]


def test_upload_ask_and_inspect(client):
    uploaded = upload(client)
    assert uploaded.status_code == 201
    document_id = uploaded.json()["document"]["id"]
    assert upload(client).status_code == 200, "the same file again is not created twice"

    answer = client.post("/api/ask", json={"question": "When does the office open?"}, headers=ALICE).json()
    assert answer["sources"][0]["chunk"]["text"] == "The office opens at eight."
    trace = client.get(f"/api/traces/{answer['trace_id']}", headers=ALICE).json()
    assert trace["spans"][0]["name"] == "retrieve"

    chunks = client.get(f"/api/documents/{document_id}/chunks", headers=ALICE).json()
    assert [chunk["ordinal"] for chunk in chunks] == [0]
    assert client.delete(f"/api/documents/{document_id}", headers=ALICE).status_code == 204
    assert client.get("/api/documents", headers=ALICE).json() == []


def test_other_people_get_404_and_not_403(client):
    """403 would confirm that the document exists."""
    document_id = upload(client).json()["document"]["id"]
    for path in (f"/api/documents/{document_id}", f"/api/documents/{document_id}/chunks"):
        assert client.get(path, headers=BRUNO).status_code == 404
    missing = client.get("/api/documents/doc_nothing", headers=BRUNO)
    hidden = client.get(f"/api/documents/{document_id}", headers=BRUNO)
    assert missing.json() == hidden.json()


def test_sharing_with_everyone_stays_inside_the_company(client):
    upload(client, readers=["everyone"])
    assert len(client.get("/api/documents", headers=BRUNO).json()) == 1
    assert client.get("/api/documents", headers=MALLORY).json() == []


def test_streaming(client):
    upload(client)
    response = client.post("/api/ask/stream", json={"question": "When?"}, headers=ALICE)
    assert response.headers["content-type"].startswith("text/event-stream")
    received = events(response)
    assert received[0][0] == "retrieved" and received[-1][0] == "completed"
    text = "".join(data["text"] for name, data in received if name == "text")
    assert text == received[-1][1]["answer"]["text"]


def test_a_failure_while_streaming_becomes_an_event(client, chat):
    upload(client)

    def fail(_):
        raise InferenceFailed("out of memory")

    chat.reply = fail
    name, data = events(client.post("/api/ask/stream", json={"question": "When?"}, headers=ALICE))[-1]
    assert (name, data["code"]) == ("error", "inference_failed")
    assert client.get(f"/api/traces/{data['trace_id']}", headers=ALICE).json()["status"] == "error"


@pytest.mark.parametrize(
    ("request_", "status", "code"),
    [
        ({"json": {"question": "x"}, "headers": {"X-Lab-User": "nobody"}}, 401, "unknown_user"),
        ({"json": {"question": "x", "pipeline": "../secrets"}}, 422, "invalid_request"),
        ({"json": {"question": "x", "pipeline": "missing"}}, 422, "invalid_request"),
        ({"json": {"question": "   "}}, 422, "invalid_request"),
    ],
)
def test_bad_requests(client, request_, status, code):
    for path in ("/api/ask", "/api/ask/stream", "/api/retrieve"):
        response = client.post(path, **request_)
        assert (response.status_code, response.json()["error"]["code"]) == (status, code), path


def test_half_a_unicode_pair_is_no_internal_error(client):
    """The browser cannot send this, but a script can. The error message must not repeat it."""
    for path in ("/api/ask", "/api/ask/stream", "/api/retrieve"):
        response = client.post(
            path, content=b'{"question": "\\ud835 what?"}', headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["body", "question"], path


def test_rejected_uploads(client, services):
    assert upload(client, name="a.exe").json()["error"]["code"] == "document_rejected"
    assert upload(client, readers=["admins"]).status_code == 422
    too_big = "x" * (services.settings.max_upload_mb * 2**20 + 1)
    assert upload(client, too_big).status_code == 413


def test_a_missing_model_is_reported_with_the_fix(client, models):
    models.missing.add("mimo-v2.6:9b-q4_K_M")
    response = client.post("/api/ask", json={"question": "x"})
    assert response.status_code == 503
    assert "ollama pull mimo-v2.6:9b-q4_K_M" in response.json()["error"]["message"]
    assert client.post("/api/ask/stream", json={"question": "y"}).status_code == 503
    failed = client.get("/api/traces").json()
    assert [(trace["question"], trace["status"], trace["error_code"]) for trace in failed] == [
        ("y", "error", "model_not_installed"),
        ("x", "error", "model_not_installed"),
    ], "requests that fail this early are recorded too"
    health = client.get("/api/health").json()
    assert health["status"] == "degraded"
    assert [model["ready"] for model in health["models"]] == [False, True]

    # Whatever only searches still works, because it does not need the model that is missing.
    document = upload(client).json()["document"]["id"]
    assert client.post("/api/retrieve", json={"question": "x"}).status_code == 200
    assert client.get(f"/api/documents/{document}/chunks").json()


def test_other_websites_cannot_use_the_api(client):
    planted = {"files": {"file": ("a.txt", b"poison")}}
    assert client.post("/api/documents", headers={"Sec-Fetch-Site": "cross-site"}, **planted).status_code == 403
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.post("/api/documents", headers={"Sec-Fetch-Site": "same-origin"}, **planted).status_code == 201


def test_every_response_has_a_request_id(client):
    ids = {client.get("/api/health").headers["X-Request-ID"] for _ in range(3)}
    assert len(ids) == 3


def test_command_line(company, monkeypatch):
    monkeypatch.setattr(common, "Services", lambda settings: company)
    run = CliRunner().invoke

    result = run(cli.app, ["ask", "What does error E-1042 mean?", "--sources"])
    assert result.exit_code == 0, result.output
    assert "It is in the first source [1]." in result.output
    assert "lab trace trc_" in result.output
    trace_id = result.output.rsplit("lab trace ", 1)[1].split()[0]
    assert "search_dense" in run(cli.app, ["trace", trace_id]).output

    failed = run(cli.app, ["ask", "x", "--user", "nobody"])
    assert failed.exit_code == 1 and "unknown_user" in failed.output
