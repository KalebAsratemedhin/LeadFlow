"""Static checks on the generated n8n workflows (n8n/build_workflows.py)."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]  # repo root
spec = importlib.util.spec_from_file_location("build_workflows", ROOT / "n8n" / "build_workflows.py")
bw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bw)

WORKFLOWS = {
    "webform": bw.intake_webform("http://svc"),
    "gmail": bw.intake_gmail("http://svc"),
    "whatsapp": bw.intake_whatsapp("http://svc"),
    "route": bw.route_inquiry("#sales"),
    "send": bw.send_reply("Recruitment Team", "123"),
    "error": bw.error_handler("http://svc", "#ops"),
}
NODE_REF = re.compile(r"\$\('([^']+)'\)")


@pytest.mark.parametrize("key", WORKFLOWS)
def test_references_resolve(key):
    wf = WORKFLOWS[key].json()
    names = {n["name"] for n in wf["nodes"]}
    assert len(names) == len(wf["nodes"]), "duplicate node names"
    for src, outs in wf["connections"].items():
        assert src in names
        for branch in outs["main"]:
            for target in branch:
                assert target["node"] in names, f"{src} -> {target['node']}"
    referenced = set(NODE_REF.findall(json.dumps(wf)))
    assert referenced <= names, f"$('...') references unknown nodes: {referenced - names}"


@pytest.mark.parametrize("key", WORKFLOWS)
def test_credentials_are_known(key):
    known = {ref["id"] for c in bw.CRED.values() for ref in c.values()}
    for node in WORKFLOWS[key].json()["nodes"]:
        for ref in (node.get("credentials") or {}).values():
            assert ref["id"] in known, node["name"]


def test_every_node_is_connected():
    for key, wf in WORKFLOWS.items():
        data = wf.json()
        targets = {t["node"] for outs in data["connections"].values() for b in outs["main"] for t in b}
        for node in data["nodes"]:
            is_trigger = node["type"].endswith(("Trigger", "webhook"))
            assert is_trigger or node["name"] in targets, f"{key}: '{node['name']}' has no input"


def test_committed_json_is_up_to_date(tmp_path):
    """n8n/workflows/*.json must be regenerated after editing build_workflows.py (default args)."""
    import subprocess
    import sys

    subprocess.run(
        [sys.executable, str(ROOT / "n8n" / "build_workflows.py"), "--out", str(tmp_path)],
        check=True,
        capture_output=True,
    )
    for generated in tmp_path.glob("*.json"):
        committed = ROOT / "n8n" / "workflows" / generated.name
        assert committed.read_text() == generated.read_text(), (
            f"{generated.name} is stale: run n8n/build_workflows.py"
        )
