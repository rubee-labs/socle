"""Tests du hook PreToolUse hooks/garde-memory.py (SOCLE 0.8.3).

Un MEMORY.md existant d'un dépôt SOCLE ne s'écrit jamais à la main : ni Write/Edit/MultiEdit,
ni redirection shell. Seul le moteur (`forge documente …`, Python) l'écrit. La création d'un
MEMORY.md neuf (/subject-create) reste permise, comme tout MEMORY.md hors dépôt SOCLE
(auto-mémoire de Claude Code, dépôt sans .forge.yaml).
Lancement : `python3 -m pytest tests/test_garde_memory.py -q`.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "garde-memory.py"


def _lancer(payload, brut=None):
    r = subprocess.run([sys.executable, str(HOOK)], input=brut if brut is not None else json.dumps(payload),
                       capture_output=True, text=True, timeout=10)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


def _refus(sortie):
    return bool(sortie) and sortie["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.fixture
def depot(tmp_path):
    r = tmp_path / "depot"
    (r / "subjects" / "client-a").mkdir(parents=True)
    (r / ".git").mkdir()
    (r / ".forge.yaml").write_text("post_bloc: true\n", encoding="utf-8")
    (r / "subjects" / "client-a" / "MEMORY.md").write_text("---\ntype: client\n---\n## Quick\nx\n", encoding="utf-8")
    return r


def _ecriture(outil, chemin, cwd):
    return {"hook_event_name": "PreToolUse", "tool_name": outil, "cwd": str(cwd),
            "tool_input": {"file_path": str(chemin), "old_string": "x", "new_string": "y", "content": "y"}}


def _bash(commande, cwd):
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(cwd),
            "tool_input": {"command": commande}}


@pytest.mark.parametrize("outil", ["Edit", "Write", "MultiEdit"])
def test_ecriture_directe_d_un_memory_existant_refusee(depot, outil):
    sortie = _lancer(_ecriture(outil, depot / "subjects/client-a/MEMORY.md", depot))
    assert _refus(sortie)
    raison = sortie["hookSpecificOutput"]["permissionDecisionReason"]
    assert "/documente" in raison and "forge documente" in raison


def test_creation_d_un_memory_neuf_permise(depot):
    assert _lancer(_ecriture("Write", depot / "subjects/client-b/MEMORY.md", depot)) is None


def test_autre_fichier_permis(depot):
    assert _lancer(_ecriture("Edit", depot / "subjects/client-a/notes.md", depot)) is None


def test_memory_hors_depot_permis(tmp_path):
    auto = tmp_path / ".claude" / "projects" / "x" / "memory"
    auto.mkdir(parents=True)
    (auto / "MEMORY.md").write_text("- index\n", encoding="utf-8")
    assert _lancer(_ecriture("Edit", auto / "MEMORY.md", tmp_path)) is None


def test_depot_sans_forge_yaml_permis(depot):
    (depot / ".forge.yaml").unlink()
    assert _lancer(_ecriture("Edit", depot / "subjects/client-a/MEMORY.md", depot)) is None


def test_garde_coupee_par_forge_yaml(depot):
    (depot / ".forge.yaml").write_text("post_bloc: true\nmemory_guard: false\n", encoding="utf-8")
    assert _lancer(_ecriture("Edit", depot / "subjects/client-a/MEMORY.md", depot)) is None


def test_chemin_relatif_resolu_depuis_cwd(depot):
    assert _refus(_lancer(_ecriture("Edit", "subjects/client-a/MEMORY.md", depot)))


@pytest.mark.parametrize("commande", [
    "echo '- note' >> subjects/client-a/MEMORY.md",
    "printf x > subjects/client-a/MEMORY.md",
    "echo x | tee -a subjects/client-a/MEMORY.md",
    "sed -i '' 's/x/y/' subjects/client-a/MEMORY.md",
    "perl -pi -e 's/x/y/' subjects/client-a/MEMORY.md",
])
def test_ecriture_shell_refusee(depot, commande):
    assert _refus(_lancer(_bash(commande, depot)))


@pytest.mark.parametrize("commande", [
    "cat subjects/client-a/MEMORY.md",
    "grep -n Quick subjects/client-a/MEMORY.md > /tmp/sortie.txt",
    "wc -c < subjects/client-a/MEMORY.md 2>/dev/null",
    "forge documente finalise subjects/client-a --paquet /tmp/p",
    "git add subjects/client-a/MEMORY.md && git commit -m x",
    "echo x > subjects/client-b/MEMORY.md",
])
def test_commande_shell_permise(depot, commande):
    assert _lancer(_bash(commande, depot)) is None


def test_copie_embarquee_donne_la_bonne_commande(depot):
    (depot / ".claude" / "socle").mkdir(parents=True)
    (depot / ".claude" / "socle" / "forge").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    raison = _lancer(_ecriture("Edit", depot / "subjects/client-a/MEMORY.md", depot))["hookSpecificOutput"][
        "permissionDecisionReason"]
    assert "bash .claude/socle/forge documente" in raison


def test_entree_illisible_laisse_passer():
    assert _lancer(None, brut="pas du json") is None
