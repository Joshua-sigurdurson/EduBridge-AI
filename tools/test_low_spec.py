"""Offline integration checks with synthetic data and no actual model."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run(tmp):
    os.environ.update(EDUBRIDGE_LITE="1", EDUBRIDGE_CHAT="0", LLAMA_URL="",
                      EDUBRIDGE_PROFILE_PATH=str(Path(tmp) / "edubridge"))
    import server

    c = server.app.test_client()
    assert server.summarizer is None
    assert c.get("/").status_code == 200
    assert c.get("/api/health").json["mode"] == "rules"
    assert c.post("/api/usb_init", json={"student_id": "test_a", "mount_root": tmp}).status_code == 200
    nodes = c.get("/api/course").json["nodes"]
    for n in nodes:
        assert not any(v["present"] for v in n["videos"])
        assert n["teach"].get("example") or n["teach"].get("examples")
    pid = "g6-u6-l4-eq-03"

    def step(s, problem=pid):
        return c.post("/api/step", json={"problem_id": problem, "steps": [s]}).json

    def ask(message, problem=pid, **extra):
        return c.post("/api/chat", json={"problem_id": problem, "message": message, **extra}).json

    for key, problem in server._curriculum_index().items():
        chk = problem["check"]
        assert step(f"{chk['var']}={chk['answer']}", key)["solved"]
        assert ask("Help", key, hint_only=True)["reply"]
    assert not step("x=2x-7")["solved"]
    assert not step("8x=56")["solved"]
    assert step("7=x")["solved"]
    for s in ("x=7/0", "x=7/(1-1)", "x=(", "x=1+"):
        assert step(s)["steps"][0]["status"] == "cant_parse"
    assert step("x=48")["diagnosis"]["kp"] == "INV_MULT"
    assert c.get("/api/review").json["due"]
    assert c.get("/api/profile").json["recent_mistakes"]
    assert "multiplied by 8" in ask("Should I subtract 8?")["reply"]
    assert "multiplied by 4" in ask("stuck", last_step="4x=28")["reply"]
    with patch.object(server, "LLAMA_URL", "http://127.0.0.1:1"), patch("requests.post") as post:
        ask("Help", hint_only=True)
        post.assert_not_called()
        post.return_value.json.return_value = {"choices": [{"message": {"content": "C"}}]}
        assert ask("number before x?")["mode"] == "selector"
        post.return_value.json.return_value = {"choices": [{"message": {"content": "x=7"}}]}
        assert ask("Explain?")["mode"] == "rule"
        post.side_effect = requests.ConnectionError()
        assert ask("Explain?")["mode"] == "rule"
        with patch.object(server, "GUIDED", False):
            assert ask("Explain?")["mode"] == "rule"
    print("PASS:", len(nodes), "topics,", len(server._curriculum_index()),
          "answers and hints, invalid steps, profile, selector and offline fallback")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(tmp)
