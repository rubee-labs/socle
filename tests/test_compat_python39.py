#!/usr/bin/env python3
"""SOCLE tourne sur Python 3.9, le Python fourni par Apple sur un Mac neuf.

Pourquoi (08/12/2026) : le harnais Equipstore accepte Python ≥ 3.9 et l'embarque tel quel.
Sur un Mac neuf, /documente plantait à finalise (forge_engine : `str | None` évalué au
chargement, TypeError avant 3.10) et /skillify ne se chargeait pas (f-string avec antislash
dans une expression, SyntaxError avant 3.12). Claude disait au salarié « votre Python n'est
pas à jour ».

Deux contrôles portables (lecture de l'AST, quel que soit le Python qui lance les tests) et
un contrôle réel avec un interpréteur 3.9 quand le poste en a un (/usr/bin/python3 sur macOS).
"""

import ast
import subprocess
import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
BIN = RACINE / "bin"
SCRIPTS = sorted(list(BIN.glob("*.py")) + list((RACINE / "hooks").glob("*.py")))


def _a_future_annotations(arbre: ast.Module) -> bool:
    for noeud in arbre.body:
        if isinstance(noeud, ast.ImportFrom) and noeud.module == "__future__":
            if any(alias.name == "annotations" for alias in noeud.names):
                return True
    return False


def _contient_union(annotation) -> bool:
    if annotation is None:
        return False
    return any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) for n in ast.walk(annotation))


def _annotations(arbre: ast.Module):
    for n in ast.walk(arbre):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield n.returns
            tous = n.args.posonlyargs + n.args.args + n.args.kwonlyargs
            tous += [a for a in (n.args.vararg, n.args.kwarg) if a]
            for arg in tous:
                yield arg.annotation
        elif isinstance(n, ast.AnnAssign):
            yield n.annotation


def _interpreteur_39():
    """Chemin d'un Python 3.9 réellement exécutable, ou None."""
    for candidat in ("/usr/bin/python3", "python3.9"):
        try:
            sortie = subprocess.run(
                [candidat, "-c", "import sys; print(sys.version_info[:2] == (3, 9))"],
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if sortie.returncode == 0 and sortie.stdout.strip() == "True":
            return candidat
    return None


class TestCompatPython39(unittest.TestCase):
    def test_il_y_a_des_scripts_a_controler(self):
        self.assertGreater(len(SCRIPTS), 10)

    def test_annotation_avec_barre_exige_from_future(self):
        fautifs = []
        for script in SCRIPTS:
            arbre = ast.parse(script.read_text(encoding="utf-8"))
            if _a_future_annotations(arbre):
                continue
            if any(_contient_union(a) for a in _annotations(arbre)):
                fautifs.append(script.name)
        self.assertEqual(fautifs, [], "`X | Y` dans une annotation sans "
                         "`from __future__ import annotations` : TypeError au chargement sous Python 3.9")

    @unittest.skipIf(sys.version_info < (3, 12), "positions de l'AST exactes dans les f-strings à partir de 3.12 ; "
                     "avant, l'analyseur refuse déjà l'antislash et test_chaque_script_se_charge_sous_python_39 le voit")
    def test_pas_d_antislash_dans_une_expression_de_f_string(self):
        fautifs = []
        for script in SCRIPTS:
            source = script.read_text(encoding="utf-8")
            for n in ast.walk(ast.parse(source)):
                if not isinstance(n, ast.JoinedStr):
                    continue
                for valeur in n.values:
                    if isinstance(valeur, ast.FormattedValue):
                        segment = ast.get_source_segment(source, valeur.value) or ""
                        if "\\" in segment:
                            fautifs.append(f"{script.name}:{valeur.value.lineno}")
        self.assertEqual(fautifs, [], "antislash dans une expression de f-string : SyntaxError avant Python 3.12")

    def test_chaque_script_se_charge_sous_python_39(self):
        python39 = _interpreteur_39()
        if python39 is None:
            self.skipTest("aucun Python 3.9 sur ce poste")
        code = (
            "import runpy, sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "for chemin in sys.argv[2:]:\n"
            "    runpy.run_path(chemin, run_name='verification_python39')\n"
        )
        sortie = subprocess.run(
            [python39, "-B", "-I", "-c", code, str(BIN)] + [str(s) for s in SCRIPTS],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(sortie.returncode, 0, sortie.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
