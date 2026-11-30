"""Tests de /documente en trois appels (SOCLE 0.8.0) : prepare enrichi, paquet, finalise.

Spec : docs/superpowers/specs/2026-11-30-documente-en-trois-appels-design.md.
Lancement : `pytest tests/test_documente_finalise.py -q`.
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
ENGINE = RACINE / "bin" / "documente_engine.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SUJETS = "services/achats/subjects"
ORDER = f"{SUJETS}/order-398"
WEIFANG = f"{SUJETS}/supplier-weifang"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _creer_projet(racine):
    """Dépôt git avec order-398 et supplier-weifang, leurs types (toutes capacités) et un remote nu."""
    racine.mkdir(parents=True)
    for nom in ("order-398", "supplier-weifang"):
        shutil.copytree(FIXTURES / nom, racine / SUJETS / nom)
    for t in ("supplier-order", "supplier"):
        ref = racine / "services/achats/types" / t / "REFERENCE.md"
        ref.parent.mkdir(parents=True)
        ref.write_text(f"---\ntype: {t}\n---\n# {t}\n", encoding="utf-8")
    _git(racine.parent, "init", "-q", "--bare", str(racine.parent / (racine.name + ".git")))
    _git(racine, "init", "-q", "-b", "main")
    _git(racine, "config", "user.email", "t@t")
    _git(racine, "config", "user.name", "t")
    _git(racine, "remote", "add", "origin", str(racine.parent / (racine.name + ".git")))
    _git(racine, "add", "-A")
    _git(racine, "commit", "-q", "-m", "init")
    _git(racine, "push", "-q", "-u", "origin", "main")
    return racine


@pytest.fixture
def projet(tmp_path):
    return _creer_projet(tmp_path / "projet")


def run(projet, *args):
    env = dict(os.environ, CLAUDE_FORGE_PROJECT_DIR=str(projet))
    out = subprocess.run([sys.executable, str(ENGINE), *args], capture_output=True, text=True, cwd=projet, env=env)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# --- Task 1 : prepare enrichi -------------------------------------------------------------------

def test_prepare_rend_tout_pour_rediger(projet):
    r = run(projet, "prepare", ORDER)
    assert r["ok"] and r["is_subject"]
    assert r["forge_result"]["current_state"]
    assert "## Quick" in r["sections"]
    assert r["memoire"]["over"] is True            # fixture à 8,1 Ko, plafond 8
    assert any(c["path"].endswith("supplier-weifang") for c in r["cascade_quick"])


def test_prepare_dossier_neuf_inchange(projet):
    r = run(projet, "prepare", f"{SUJETS}/nouveau")
    assert r["needs_creation"] and "forge_result" not in r
