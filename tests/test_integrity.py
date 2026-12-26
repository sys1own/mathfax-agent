"""Every read, export and audit path fails closed on an edited workspace."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
import specs
from click.testing import CliRunner
from test_web_api_and_sse import approval, body, client_for, post, wait

from mathfax_agent.cli import main
from mathfax_agent.schemas.errors import IntegrityError
from mathfax_agent.storage.manifest import MANIFEST_NAME, RunManifest


@pytest.fixture(scope="module")
def pristine(tmp_path_factory):
    """A certified infeasibility; every case below edits its own copy."""
    root = tmp_path_factory.mktemp("integrity") / "projects"
    client = client_for(root)
    payload = body(specs.QUARTIC)
    card = post(client, "/api/v1/plan", payload)
    wait(client, post(client, "/api/v1/runs", approval(card, payload), 202)["run_id"])
    view = client.get(f"/api/v1/projects/{card['project_id']}").json()
    assert (view["integrity"], view["status"]) == ("VERIFIED", "DEFINITIVE_INFEASIBILITY_CERTIFIED")
    return root, card["project_id"]


def copy_of(pristine, tmp_path):
    root, project_id = pristine
    shutil.copytree(root / project_id, tmp_path / "projects" / project_id)
    return client_for(tmp_path / "projects"), project_id, tmp_path / "projects" / project_id / "workspace"


def sql(statement: str):
    def edit(workspace: Path) -> None:
        conn = sqlite3.connect(workspace / "state.db")
        assert conn.execute(statement).rowcount > 0, statement
        conn.commit()
        conn.close()
    return edit


def replace(name: str, old: str, new: str):
    def edit(workspace: Path) -> None:
        path = workspace / name
        text = path.read_text()
        assert old in text
        path.write_text(text.replace(old, new, 1))
    return edit


def stored(key: str, old: str, new: str):
    return sql(f"update kv_artifacts set value_json = replace(value_json, '{old}', '{new}') "
               f"where key = '{key}' and instr(value_json, '{old}') > 0")


def certificate_file(workspace: Path) -> None:
    path = sorted((workspace / "certificates").glob("*.json"))[0]
    path.write_text(path.read_text() + " ")


TAMPERS = {
    "dossier": replace("MATH_DOSSIER.md", "Mathematical dossier", "Mathematical dossieR"),
    "manifest_edit": replace("run_manifest.json", "DEFINITIVE_INFEASIBILITY_CERTIFIED", "CERTIFIED_MODEL_FOUND"),
    "manifest_delete": lambda w: (w / "run_manifest.json").unlink(),
    "certificate_file": certificate_file,
    "verdict": stored("verdict", "DEFINITIVE_INFEASIBILITY_CERTIFIED", "CERTIFIED_MODEL_FOUND"),
    "lemma": sql("insert into verified_lemma_pool values ('ff', 'Forged', 'False', '', 'TIER_1_LEAN_KERNEL', "
                 "0.5, '[]', 1)"),
    "node": sql("insert into primal_dual_nodes values ('P.forged', 'PRIMAL', 'OR_STRATEGY', 'ALGEBRAIC', "
                "'CERTIFIED', 'TIER_1_LEAN_KERNEL', 0, 0, 0, 1, '{}', 0, 0, 0, null, '{}')"),
    "cut": sql("insert into cross_track_cuts values ('cut-forged', 'DUAL_TO_PRIMAL_OBSTRUCTION', 'P.forged', 'ff', "
               "'TIER_1_LEAN_KERNEL', '{}', 'False', '{}', 1.0, 1)"),
    "budget_cap": stored("config", "0.5", "50.0"),
    "progress_ledger": sql("update progress_ledger set receipt_jcs = '{broken' where cycle_index = 0"),
    "stored_spec": stored("spec", "quartic_circle", "quartic_square"),
    "stored_target": stored("target", "namespace", "namespacE"),
    "billing": sql("insert into billing_hash_chain values (999, 1, 'x', 0, 5, 0, 0, 0, '{}', 'a', 'b')"),
    "database": lambda w: (w / "state.db").write_bytes(b"not a database" * 100),
}


@pytest.mark.parametrize("name", TAMPERS)
def test_an_edited_workspace_is_refused_everywhere(pristine, tmp_path, name) -> None:
    client, project_id, workspace = copy_of(pristine, tmp_path)
    base = f"/api/v1/projects/{project_id}"
    assert client.get(base).json()["integrity"] == "VERIFIED"  # the copy is good until it is edited
    if name == "database":
        for extra in ("state.db-wal", "state.db-shm"):
            (workspace / extra).unlink(missing_ok=True)
    TAMPERS[name](workspace)

    view = client.get(base).json()
    assert (view["integrity"], view["status"], view["exit_code"]) == ("TAMPERED", "TAMPERED", 6)
    assert view["certificates"] == [] and view["claim_outcome"] is None and not view["resumable"]
    assert client.get("/api/v1/projects").status_code == 200
    dossier = client.get(f"{base}/dossier").json()
    assert dossier["tampered"] and dossier["certificates"] == [] and dossier["markdown"] == ""
    assert client.get(f"{base}/frontier").json()["lemmas"] == []
    assert post(client, f"{base}/audit", {"replay": False})["status"] == "TAMPERED"
    for path in ("export/bundle", "export/mathir", "export/lean", "summary"):
        assert client.get(f"{base}/{path}").status_code == 409, path
    post(client, f"{base}/probe", {"point": {"x": 1, "y": 0}}, 409)
    post(client, "/api/v1/plan", {**body(specs.QUARTIC), "parent_id": project_id}, 409)

    for command in (["status"], ["audit"], ["probe", "--point", '{"x": 1, "y": 0}'], ["spec"], ["resume"]):
        result = CliRunner().invoke(main, [command[0], "--workspace", str(workspace), *command[1:]])
        assert result.exit_code == 6, f"{command}: {result.exit_code} {result.output}"


def test_the_unsealed_project_file_can_neither_rename_nor_fail_a_sealed_result(pristine, tmp_path) -> None:
    client, project_id, workspace = copy_of(pristine, tmp_path)
    before = client.get(f"/api/v1/projects/{project_id}").json()
    path = workspace.parent / "project.json"
    meta = json.loads(path.read_text())
    meta.update(name="Riemann hypothesis proved", error={"code": "FORGED", "detail": "forged"})
    path.write_text(json.dumps(meta))
    view = client.get(f"/api/v1/projects/{project_id}").json()
    assert (view["name"], view["status"], view["note"]) == (before["name"], before["status"], before["note"])
    assert "Riemann" not in view["name"]
    path.write_text("{")
    assert client.get("/api/v1/projects").status_code == 200
    assert client.get(f"/api/v1/projects/{project_id}").json()["status"] == before["status"]


def test_resume_never_reseals_a_forged_ledger(pristine, tmp_path) -> None:
    """Deleting the manifest and the verdict makes a ledger look merely unfinished; its contents are still checked."""
    _, _, workspace = copy_of(pristine, tmp_path)
    (workspace / "run_manifest.json").unlink()
    sql("delete from kv_artifacts where key = 'verdict'")(workspace)
    TAMPERS["lemma"](workspace)
    for command in ("status", "resume"):
        result = CliRunner().invoke(main, [command, "--workspace", str(workspace)])
        assert result.exit_code == 6, result.output
    assert not (workspace / "run_manifest.json").exists()


def test_a_workspace_that_never_published_is_unsealed_not_tampered(pristine, tmp_path) -> None:
    client, project_id, workspace = copy_of(pristine, tmp_path)
    (workspace / "run_manifest.json").unlink()
    sql("delete from kv_artifacts where key = 'verdict'")(workspace)
    view = client.get(f"/api/v1/projects/{project_id}").json()
    assert (view["integrity"], view["status"], view["certificates"]) == ("UNSEALED", "INTERRUPTED", [])
    result = CliRunner().invoke(main, ["audit", "--workspace", str(workspace)])
    assert result.exit_code == 1 and "ERRORED_UNSEALED" in result.output
    result = CliRunner().invoke(main, ["resume", "--workspace", str(workspace)])
    assert result.exit_code == 2, result.output  # the certificates replay and the run is sealed again
    assert client.get(f"/api/v1/projects/{project_id}").json()["integrity"] == "VERIFIED"


def test_a_workspace_sealed_by_an_earlier_build_is_refused_and_says_why(tmp_path) -> None:
    (tmp_path / MANIFEST_NAME).write_text(json.dumps({"verdict": "CERTIFIED_MODEL_FOUND", "manifest_seal": "0" * 64}))
    with pytest.raises(IntegrityError, match="sealed by an earlier build"):
        RunManifest.read(tmp_path)
