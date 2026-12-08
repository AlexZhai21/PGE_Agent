from datetime import date
import json

import pytest

from pge_agent.application import conversation
from pge_agent.application.sessions import Sessions
from test_project_variation import pdf


def test_hosted_chat_is_opt_in_and_confirmed_edits_recalculate(
    tmp_path, rulebook, monkeypatch
):
    requests = []
    reply = {"answer": "Review the affected count.", "changes": []}

    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.openai.com"

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/v1/chat/completions"
            assert headers["Authorization"] == "Bearer synthetic-test"
            requests.append(json.loads(body))

        def getresponse(self):
            return self

        status = 200

        def read(self, limit):
            if self.status == 429:
                return b'{"error":{"code":"credit_balance_exhausted"}}'
            return json.dumps(
                {"choices": [{"message": {"content": json.dumps(reply)}}]}
            ).encode()

        def close(self):
            pass

    monkeypatch.setattr(conversation, "HTTPSConnection", Connection)
    svc = Sessions(
        tmp_path,
        rulebook,
        conversation=conversation.ForecastConversation("synthetic-test", "test"),
    )
    aa = pdf(["Project Type: T-Line rebuild", "Private page text sentinel"])
    inputs = dict(construction_start="2033-11-18", affected_locations=7)
    private = svc.upload(aa, "private-name.pdf", date(2030, 1, 1))
    svc.revise(private["id"], 1, "confirm", inputs)
    assert not requests
    v = svc.upload(aa, "private-name.pdf", date(2030, 1, 1), synthetic_chat=True)
    key = v["id"]
    v = svc.revise(key, 1, "confirm", inputs)
    assert v["chat_model"] == "test" and v["context"]["hours"]["baseline"] == 84
    body = requests[-1]
    serialized = json.dumps(body)
    assert body["store"] is False and body["response_format"]["json_schema"]["strict"]
    for private_value in (
        "private-name.pdf",
        "Private page text sentinel",
        "supplier-leads.json",
        "work_type_rates",
        "conductor-catalog",
    ):
        assert private_value not in serialized
    v = svc.revise(key, 2, "chat", {}, "How many sites are we using?")
    assert v["revision"] == 2 and v["pending_change"] is None
    reply["changes"] = [dict(field="affected_locations", value="11", material="")]
    v = svc.revise(key, 2, "chat", {}, "The crew recounted and found eleven sites.")
    assert v["context"]["hours"]["total"] == 84
    pending = v["pending_change"]["id"]
    v = svc.revise(key, 2, "confirm_change", dict(id=pending))
    assert v["revision"] == 3 and v["context"]["hours"]["total"] == 132
    Connection.status = 429
    with pytest.raises(conversation.ChatUnavailable, match="credits"):
        svc.revise(key, 3, "chat", {}, "Why did hours change?")
    assert svc.get(key)["revision"] == 3


def test_timing_request_preserves_other_design_preferences():
    from pge_agent.application.conversation import Change, proposed_patch

    def change(phase, preference):
        return Change(field=f"design_{phase}_timing", value=preference, material="")

    project = {"design_preferences": {"60%": "2034-09-11"}}
    assert proposed_patch(project, [change("30", "continue")]) == {
        "design_preferences": {"30%": "continue", "60%": "2034-09-11"}
    }
    assert proposed_patch(project, [change("30", "target"), change("60", "auto")]) == {
        "design_preferences": {"30%": "target"}
    }
    assert project["design_preferences"] == {"60%": "2034-09-11"}
