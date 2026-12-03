"""Garde-fous du SKILL.md de /documente (SOCLE 0.8.0) : noyau borné, règles d'exécution présentes, annexes citées.

Le SKILL.md est rechargé à chaque invocation de /documente : il était passé de 4 à 30 Ko par ajouts
successifs (mesure du 30/11/2026). Spec : docs/superpowers/specs/2026-11-30-documente-en-trois-appels-design.md.
"""
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "documente" / "SKILL.md"


def test_noyau_sous_le_plafond():
    assert len(SKILL.read_bytes()) <= 11_500        # ≈ 4 500 tokens (2,6 octets par token mesurés le 30/11)


def test_regles_d_execution_dans_le_noyau():
    noyau = SKILL.read_text(encoding="utf-8")
    for regle in ("Aucune question", "Idempotent", "Commit atomique", "Cascade horizontale = 1 niveau strict",
                  "Préserver les sections custom", "Propagation = proposition", "options_considerees", "mktemp",
                  "forge documente finalise", "@@@ discussion", "conflits", "borne", "quick_lies_manquants",
                  "okf-links", "decision_echue", "confirmation.verdict", "erreur_interne"):
        assert regle in noyau, regle


def test_annexes_presentes_et_citees():
    noyau = SKILL.read_text(encoding="utf-8")
    for a in ("phases-detaillees.md", "criteres-evaluation.md", "exemples.md"):
        assert (SKILL.parent / "references" / a).is_file() and f"references/{a}" in noyau


def test_etapes_de_finalise_non_affichees():
    """0.8.4 : les lignes `▸` de `finalise` restent dans le JSON mais ne s'affichent plus (Benjamin, 03/12 : « très perturbant »)."""
    noyau = SKILL.read_text(encoding="utf-8")
    assert "Afficher telles quelles les lignes `etapes`" not in noyau
    assert "Ne pas afficher les lignes `etapes`" in noyau
