#!/usr/bin/env python3
"""fait_engine.py — lire les faits d'un sujet, compter les contradictions (SOCLE 0.9.0).

Usage :
  forge fait lire <sujet> <cle>            la valeur en vigueur (jamais un fait remplacé)
  forge fait liste <sujet> [--tous]        les faits en vigueur (--tous : les remplacés aussi)
  forge fait contradictions <racine>...    les faits contradictoires restés sans marque, pour le chien de garde

Un passage qui a besoin d'un fait (l'IBAN d'un fournisseur) le demande à `forge fait lire` plutôt qu'à grep :
grep trouve aussi les faits remplacés. Sortie JSON, code 0 toujours (le contrat des engines) ; `ok` dit si la
valeur est sûre. Format d'un fait : faits_lib.py.

Python 3 stdlib uniquement (compatible 3.9).
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import faits_lib  # noqa: E402
from forge_lib import get_project_dir  # noqa: E402

VERSION = 1
IGNORES = {".git", "node_modules", ".venv", "venv", "__pycache__", ".claude"}


def _ok(**k):
    return {"ok": True, "version": VERSION, **k}


def _err(message, code, **k):
    return {"ok": False, "version": VERSION, "error": message, "code": code, **k}


def _sujet(chemin):
    p = Path(chemin)
    return p if p.is_absolute() else get_project_dir() / p


def cmd_lire(args):
    sujet = _sujet(args.sujet)
    if not sujet.is_dir():
        return _err(f"sujet introuvable : {sujet}", "missing_subject")
    faits = faits_lib.lire_faits(sujet)
    vivants = [f for f in faits_lib.en_vigueur(faits) if f["cle"] == args.cle]
    remplaces = [faits_lib.pour_json(f) for f in faits if f["cle"] == args.cle and f["remplace_par"]]
    if not vivants:
        return _err(f"aucun fait en vigueur de cle « {args.cle} » dans {args.sujet}", "absent", remplaces=remplaces)
    valeurs = {faits_lib.normaliser(f["valeur"]) for f in vivants}
    if len(valeurs) > 1:
        return _err(f"« {args.cle} » : {len(vivants)} faits en vigueur se contredisent ; ne pas choisir, demander",
                    "contradiction", en_vigueur=[faits_lib.pour_json(f) for f in vivants], remplaces=remplaces)
    f = vivants[-1]  # même valeur : le plus récent
    return _ok(cle=args.cle, valeur=f["valeur"], fait=faits_lib.pour_json(f), remplaces=remplaces)


def cmd_liste(args):
    sujet = _sujet(args.sujet)
    if not sujet.is_dir():
        return _err(f"sujet introuvable : {sujet}", "missing_subject")
    faits = faits_lib.lire_faits(sujet)
    choisis = faits if args.tous else faits_lib.en_vigueur(faits)
    return _ok(faits=[faits_lib.pour_json(f) for f in choisis], contradictions=faits_lib.contradictions(faits))


def _sujets_avec_events(racine):
    for dossier, sous, fichiers in os.walk(racine):
        sous[:] = sorted(d for d in sous if d not in IGNORES)
        if "events" in sous and "MEMORY.md" in fichiers:
            yield Path(dossier)


def cmd_contradictions(args):
    total, sujets, nb_faits, lignes, absentes = 0, 0, 0, [], []
    for r in args.racines:
        racine = Path(r).resolve()
        if not racine.is_dir():
            absentes.append(str(racine))
            continue
        for sujet in _sujets_avec_events(racine):
            faits = faits_lib.lire_faits(sujet)
            if not faits:
                continue
            sujets += 1
            nb_faits += len(faits)
            for c in faits_lib.contradictions(faits):
                total += 1
                lignes.append({"racine": str(racine), "sujet": sujet.relative_to(racine).as_posix(), **c})
    return _ok(contradictions=total, sujets_avec_faits=sujets, faits=nb_faits, detail=lignes[:200],
               racines_absentes=absentes)


def main():
    parser = argparse.ArgumentParser(prog="forge fait")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("lire", help="La valeur en vigueur d'un fait")
    p.add_argument("sujet")
    p.add_argument("cle")
    p = sub.add_parser("liste", help="Les faits en vigueur d'un sujet")
    p.add_argument("sujet")
    p.add_argument("--tous", action="store_true", help="Avec les faits remplacés")
    p = sub.add_parser("contradictions", help="Faits contradictoires restés sans marque (chien de garde)")
    p.add_argument("racines", nargs="+")
    args = parser.parse_args()
    try:
        out = {"lire": cmd_lire, "liste": cmd_liste, "contradictions": cmd_contradictions}[args.cmd](args)
    except Exception as e:  # noqa: BLE001 — le contrat : du JSON, jamais une trace
        out = _err(f"{type(e).__name__}: {e}", "erreur_interne")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
