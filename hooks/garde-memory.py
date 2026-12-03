#!/usr/bin/env python3
"""garde-memory.py — hook PreToolUse de SOCLE (0.8.3) : un MEMORY.md ne s'écrit jamais à la main.

Pourquoi : la checklist post-bloc vérifie `derniere_maj` du jour. Ajouter une ligne au MEMORY.md
et changer la date suffit à la satisfaire, et c'est bien moins cher qu'un /documente : le MEMORY.md
devient un journal qui grossit à chaque bloc (Equipstore, 3 décembre 2026 : une mémoire personnelle
passée de 0,5 à 155 Ko en deux mois, 213 puces ajoutées ou allongées pour 43 raccourcies ou retirées).
Seul le moteur (`forge documente …`, Python) écrit un MEMORY.md existant ; ce hook ferme l'autre chemin.

Refuse (permissionDecision deny), dans un dépôt git dont la racine a un `.forge.yaml` :
- Write, Edit, MultiEdit ou NotebookEdit sur un MEMORY.md qui existe déjà ;
- une commande Bash qui écrit dans un MEMORY.md existant : redirection `>`/`>>`, `tee`, `sed -i`, `perl -i`.
Laisse passer : la création d'un MEMORY.md neuf (/subject-create), un MEMORY.md hors d'un dépôt SOCLE
(auto-mémoire de Claude Code), `memory_guard: false` dans le `.forge.yaml`, et toute erreur du hook
(un garde-fou qui plante ne doit jamais bloquer le travail).

Entrée : JSON hook Claude Code sur stdin (tool_name, tool_input, cwd). Python 3 stdlib uniquement.
"""
import json
import os
import re
import sys
from pathlib import Path

OUTILS_ECRITURE = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
CIBLE = r"""['"]?([^\s'";|&<>()]*MEMORY\.md)['"]?"""
RE_REDIRECTION = re.compile(r">{1,2}\s*" + CIBLE)
RE_TEE = re.compile(r"\btee\b(?:\s+-{1,2}[\w-]+)*\s+" + CIBLE)
RE_EN_PLACE = re.compile(r"\b(?:sed|perl)\b[^\n]*?\s-\w*i")
RE_TOKEN = re.compile(CIBLE)
RE_SEGMENTS = re.compile(r"\|\|?|;|&&|\n")
RE_COUPEE = re.compile(r"^\s*memory_guard\s*:\s*(false|no|off)\s*$", re.M | re.I)


def _racine_socle(chemin):
    """Racine du dépôt git qui contient `chemin` si la garde y est active, sinon None."""
    for d in chemin.parents:
        if (d / ".git").exists():
            fy = d / ".forge.yaml"
            if not fy.is_file() or RE_COUPEE.search(fy.read_text(encoding="utf-8", errors="replace")):
                return None
            return d
    return None


def _garde(brut, cwd):
    """Racine SOCLE si `brut` désigne un MEMORY.md existant d'un dépôt gardé, sinon None."""
    if not brut or Path(brut).name != "MEMORY.md":
        return None
    p = Path(os.path.expanduser(brut))
    if not p.is_absolute():
        p = Path(cwd) / p
    if not p.is_file():
        return None  # création d'un MEMORY.md neuf : /subject-create
    return _racine_socle(p.resolve())


def _cibles_bash(commande):
    cibles = RE_REDIRECTION.findall(commande) + RE_TEE.findall(commande)
    for segment in RE_SEGMENTS.split(commande):
        if RE_EN_PLACE.search(segment):
            cibles += RE_TOKEN.findall(segment)
    return cibles


def _refus(racine):
    forge = "bash .claude/socle/forge" if (racine / ".claude" / "socle" / "forge").is_file() else "forge"
    raison = (
        "SOCLE : un MEMORY.md existant ne s'écrit jamais à la main (ni Write/Edit, ni redirection shell), "
        "sinon il devient un journal qui grossit à chaque bloc. Passe par /documente <dossier du sujet> : "
        f"`{forge} documente prepare` puis `{forge} documente finalise`. Pour un seul champ d'en-tête : "
        f"`{forge} documente patch-frontmatter <dossier> --patch '{{\"cle\": …}}'` ; pour une section : "
        f"`{forge} documente patch-section <dossier> --section '## X' --body-file <fichier>`. "
        "Si le travail porte sur un client, un fournisseur ou une affaire, c'est le MEMORY.md de son sujet "
        "qu'il faut documenter (/documente le crée s'il n'existe pas)."
    )
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": raison}}


def evaluer(payload):
    outil = payload.get("tool_name") or ""
    entree = payload.get("tool_input") or {}
    cwd = payload.get("cwd") or os.getcwd()
    if outil in OUTILS_ECRITURE:
        cibles = [entree.get("file_path") or entree.get("notebook_path") or ""]
    elif outil == "Bash":
        cibles = _cibles_bash(str(entree.get("command") or ""))
    else:
        return None
    for brut in cibles:
        racine = _garde(brut, cwd)
        if racine is not None:
            return _refus(racine)
    return None


def main():
    try:
        sortie = evaluer(json.loads(sys.stdin.read()))
    except Exception:
        return 0
    if sortie:
        print(json.dumps(sortie, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
