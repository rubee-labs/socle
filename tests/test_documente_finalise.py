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


# --- Task 2 : lecture du paquet ------------------------------------------------------------------

sys.path.insert(0, str(RACINE / "bin"))


def test_paquet_complet_lu():
    from paquet_lib import lire_paquet
    p = lire_paquet("@@@ discussion 2026-11-30-x\nfrontmatter: {\"date\": \"2026-11-30\", \"type\": \"discussion\", \"status\": \"open\"}\nCorps.\n"
                    "@@@ section ## Quick\nNouveau quick.\n@@@ message\ndocs: x\n")
    assert p["discussions"][0]["slug"] == "2026-11-30-x" and p["discussions"][0]["frontmatter"]["status"] == "open"
    assert p["discussions"][0]["body"] == "Corps."
    assert p["sections"] == {"## Quick": "Nouveau quick."} and p["message"] == "docs: x"
    assert p["decisions"] == [] and p["quick_lies"] == {} and p["rapports"] == [] and p["frontmatter"] is None


def test_paquet_tous_les_blocs():
    from paquet_lib import lire_paquet
    p = lire_paquet("@@@ decision 2026-11-30-y\nfrontmatter: {\"date\": \"2026-11-30\", \"type\": \"decision\", \"status\": \"active\"}\ncle: valeur\n"
                    "@@@ quick-lie services/a/b\nQuick lié.\n@@@ rapport 2026-11-30-r\n### Vieux\ntexte\n"
                    "@@@ frontmatter\n{\"active_decisions\": [\"-ancienne\"]}\n")
    assert p["decisions"][0]["body"] == "cle: valeur"
    assert p["quick_lies"] == {"services/a/b": "Quick lié."}
    assert p["rapports"] == [{"slug": "2026-11-30-r", "body": "### Vieux\ntexte"}]
    assert p["frontmatter"] == {"active_decisions": ["-ancienne"]}


def test_paquet_corps_avec_arobases_non_en_tete_conserve():
    from paquet_lib import lire_paquet
    p = lire_paquet("@@@ section ## Détails\nExemple :\n  @@@ indenté reste du corps\n@@@@ quatre aussi\n")
    assert "@@@ indenté" in p["sections"]["## Détails"] and "@@@@ quatre" in p["sections"]["## Détails"]


@pytest.mark.parametrize("texte", [
    "@@@ inconnu x\ncorps\n",                     # type inconnu
    "@@@ decision 2026-11-30-y\nfrontmatter: {pas du json}\ncorps\n",
    "@@@ discussion \nfrontmatter: {}\ncorps\n",  # slug vide
    "@@@ section Quick\ncorps\n",                 # titre sans ##
    "texte avant le premier bloc\n@@@ message\nm\n",
    "@@@ discussion 2026-11-30-x\npas de ligne frontmatter\n",
    "@@@ frontmatter\n[1, 2]\n",                  # pas un objet JSON
])
def test_paquet_mal_forme_refuse(texte):
    from paquet_lib import PaquetInvalide, lire_paquet
    with pytest.raises(PaquetInvalide):
        lire_paquet(texte)


# --- Task 3 : finalise, cas courant --------------------------------------------------------------

AUJ = dt.date.today().isoformat()
FM_DISC = '{"date": "2026-11-30", "type": "discussion", "produced_by": "human_and_claude", "participants": ["benjamin", "claude"], "status": "%s", "resulting_decision": null}'
FM_DEC = '{"date": "2026-11-30", "type": "decision", "produced_by": "human", "decided_by": "benjamin", "parameters": {"delai_paiement": "%s"}, "upstream_discussions": ["2026-11-30-x"], "status": "active"}'
CORPS_DEC = "options_considerees:\n  - {option: \"30j\", retenue: true, raison: \"test\"}\nconfirmation: {preuve: \"test\", echeance: \"2026-12-31\"}"


def paquet_simple(statut="open", delai="30j", quick_lie=True, extra=""):
    p = (f"@@@ discussion 2026-11-30-x\nfrontmatter: {FM_DISC % statut}\nDiscussion de test.\n"
         f"@@@ decision 2026-11-30-y\nfrontmatter: {FM_DEC % delai}\n{CORPS_DEC}\n"
         "@@@ section ## Quick\nQuick réécrit par le test.\n")
    if quick_lie:
        p += f"@@@ quick-lie {ORDER}\nQuick lié réécrit.\n"
    return p + extra + "@@@ message\ndocs: x\n"


def finalise(projet, sujet, texte, *options):
    f = projet.parent / "paquet.txt"
    f.write_text(texte, encoding="utf-8")
    return run(projet, "finalise", sujet, "--paquet", str(f), "--push", *options)


def frontmatter(projet, sujet):
    from forge_lib import parse_frontmatter
    return parse_frontmatter(projet / sujet / "MEMORY.md") or {}


def git_log(projet):
    return _git(projet, "log", "--format=%s").splitlines()


def test_finalise_ecrit_tout_et_committe(projet):
    r = finalise(projet, WEIFANG, paquet_simple())
    assert r["ok"] and r["statut"] == "commite" and r["sha"], r
    s = projet / WEIFANG
    assert (s / "discussions/2026-11-30-x.md").is_file() and (s / "decisions/2026-11-30-y.yaml").is_file()
    fm = frontmatter(projet, WEIFANG)
    assert "2026-11-30-x" in fm["open_discussions"] and "2026-11-30-y" in fm["active_decisions"]
    assert fm["forging_state"] == "actif" and str(fm["derniere_maj"]) == AUJ
    assert "Quick réécrit par le test." in (s / "MEMORY.md").read_text(encoding="utf-8")
    assert "Quick lié réécrit." in (projet / ORDER / "MEMORY.md").read_text(encoding="utf-8")
    assert git_log(projet)[0] == "docs: x"
    assert _git(projet, "status", "--porcelain") == ""
    assert any(l.startswith("▸ J commit+push") and "poussé" in l for l in r["etapes"])


def test_etape_sans_push_ne_dit_pas_push(projet):
    f = projet.parent / "paquet.txt"
    f.write_text(paquet_simple(), encoding="utf-8")
    r = run(projet, "finalise", WEIFANG, "--paquet", str(f))
    assert any(l.startswith("▸ J commit  (") for l in r["etapes"]) and not any("push" in l for l in r["etapes"])


def test_finalise_deux_fois_donne_noop(projet):
    assert finalise(projet, WEIFANG, paquet_simple())["statut"] == "commite"
    n = len(git_log(projet))
    r = finalise(projet, WEIFANG, paquet_simple())
    assert r["statut"] == "noop" and len(git_log(projet)) == n


def test_discussion_close_hors_open_discussions(projet):
    finalise(projet, WEIFANG, paquet_simple(statut="closed"))
    assert "2026-11-30-x" not in (frontmatter(projet, WEIFANG).get("open_discussions") or [])


def test_sans_capacite_links_quick_lie_ignore_avec_avertissement(projet):
    ref = projet / "services/achats/types/supplier/REFERENCE.md"
    ref.write_text("---\ntype: supplier\ncapabilities: [memory, decisions, lifecycle]\n---\n", encoding="utf-8")
    _git(projet, "commit", "-qam", "supplier sans links")
    avant = (projet / ORDER / "MEMORY.md").read_text(encoding="utf-8")
    r = finalise(projet, WEIFANG, paquet_simple())
    assert r["statut"] == "commite" and any("quick-lie" in a for a in r["avertissements"])
    assert (projet / ORDER / "MEMORY.md").read_text(encoding="utf-8") == avant


def test_push_refuse_garde_le_commit(projet):
    _git(projet, "remote", "set-url", "origin", str(projet.parent / "absent.git"))
    r = finalise(projet, WEIFANG, paquet_simple())
    assert r["statut"] == "commite" and r["sha"] and any("push" in a for a in r["avertissements"])


def test_chemin_absolu_accepte(projet):
    assert finalise(projet, str(projet / WEIFANG), paquet_simple())["statut"] == "commite"


# --- Task 4 : arrêts et relance ------------------------------------------------------------------

def paquet_order(details=False, quick_lie=True):
    # Pas de réécriture du Quick : order-398 (8,1 Ko) doit rester au-dessus du plafond de 8 Ko.
    p = f"@@@ discussion 2026-11-30-x\nfrontmatter: {FM_DISC % 'open'}\nDiscussion de test.\n"
    if details:
        p += "@@@ section ## Détails\nDétails réduits par la F.3.\n"
    if quick_lie:
        p += f"@@@ quick-lie {WEIFANG}\nQuick weifang réécrit.\n"
    return p + "@@@ message\ndocs: order\n"


def test_conflit_arrete_sans_rien_ecrire(projet):
    s = projet / WEIFANG
    (s / "decisions").mkdir(exist_ok=True)
    (s / "decisions/2026-11-01-ancienne.yaml").write_text(
        "---\ndate: 2026-11-01\ntype: decision\nparameters:\n  delai_paiement: 60j\nstatus: active\n---\nx: 1\n", encoding="utf-8")
    run(projet, "patch-frontmatter", WEIFANG, "--patch", '{"active_decisions": ["+2026-11-01-ancienne"]}')
    _git(projet, "add", "-A"); _git(projet, "commit", "-qm", "ancienne décision")
    n = len(git_log(projet))
    r = finalise(projet, WEIFANG, paquet_simple(delai="30j"))
    assert r["statut"] == "arret" and r["arret"]["raison"] == "conflits"
    assert r["arret"]["detail"][0]["old_decision"] == "2026-11-01-ancienne"
    assert not (s / "discussions/2026-11-30-x.md").exists() and len(git_log(projet)) == n
    assert _git(projet, "status", "--porcelain") == ""


def test_borne_arrete_avant_commit(projet):
    n = len(git_log(projet))
    r = finalise(projet, ORDER, paquet_order())
    assert r["statut"] == "arret" and r["arret"]["raison"] == "borne" and r["arret"]["detail"]["over"] is True
    assert (projet / ORDER / "discussions/2026-11-30-x.md").is_file() and len(git_log(projet)) == n


def test_borne_ne_rearrete_pas_si_details_fourni(projet):
    r = finalise(projet, ORDER, paquet_order(details=True))
    assert r["statut"] == "commite", r


def test_details_fourni_encore_trop_gros_committe_avec_avertissement(projet):
    gros = paquet_order(details=True).replace("Détails réduits par la F.3.", "Ligne de détail conservée.\n" * 400)
    r = finalise(projet, ORDER, gros)
    assert r["statut"] == "commite" and any("Ko >" in a for a in r["avertissements"]), r


def test_lignes_de_pointeur_datees_n_arretent_pas(projet):
    f = projet.parent / "decisions-actives.md"
    f.write_text("\n".join(f"- 2026-11-{i:02d} — objet {i} → decisions/2026-11-{i:02d}-x.yaml" for i in range(1, 11)), encoding="utf-8")
    run(projet, "patch-section", WEIFANG, "--section", "## Décisions actives", "--body-file", str(f))
    _git(projet, "commit", "-qam", "pointeurs")
    assert finalise(projet, WEIFANG, paquet_simple())["statut"] == "commite"


def test_quick_lie_manquant_arrete(projet):
    r = finalise(projet, WEIFANG, paquet_simple(quick_lie=False))
    assert r["statut"] == "arret" and r["arret"]["raison"] == "quick_lies_manquants"
    assert r["arret"]["detail"] == [ORDER]


def test_relance_paquet_complet_committe_les_captures_deja_ecrites(projet):
    assert finalise(projet, ORDER, paquet_order())["arret"]["raison"] == "borne"
    r = finalise(projet, ORDER, paquet_order(details=True))
    assert r["statut"] == "commite"
    assert f"{ORDER}/discussions/2026-11-30-x.md" in _git(projet, "show", "--name-only", "--format=", "HEAD")
    assert _git(projet, "status", "--porcelain") == ""


def test_meme_slug_contenu_different_refuse(projet):
    assert finalise(projet, WEIFANG, paquet_simple())["statut"] == "commite"
    f = projet / WEIFANG / "discussions/2026-11-30-x.md"
    avant = f.read_text(encoding="utf-8")
    r = finalise(projet, WEIFANG, paquet_simple().replace("Discussion de test.", "Autre texte."))
    assert r["ok"] is False and r["code"] == "exists" and f.read_text(encoding="utf-8") == avant


def test_bloc_frontmatter_applique_apres_le_patch_calcule(projet):
    finalise(projet, WEIFANG, paquet_simple(extra='@@@ frontmatter\n{"active_decisions": ["-2026-11-30-y"]}\n'))
    assert "2026-11-30-y" not in (frontmatter(projet, WEIFANG).get("active_decisions") or [])


def test_paths_en_plus_committes(projet):
    autre = projet / WEIFANG / "notes.md"
    autre.write_text("archivage d'une ancienne décision\n", encoding="utf-8")
    r = finalise(projet, WEIFANG, paquet_simple(), "--paths-en-plus", f"{WEIFANG}/notes.md")
    assert r["statut"] == "commite" and f"{WEIFANG}/notes.md" in _git(projet, "show", "--name-only", "--format=", "HEAD")


# --- Task 5 : équivalence finalise ↔ commandes unitaires du SKILL.md 0.7 -------------------------

CAS = {
    # cas : (sujet, paquet) — même rédaction pour les deux chemins
    "simple": (WEIFANG, lambda: paquet_simple(statut="closed").replace(
        f"@@@ decision 2026-11-30-y\nfrontmatter: {FM_DEC % '30j'}\n{CORPS_DEC}\n", "")),
    "liens": (WEIFANG, lambda: paquet_simple()),
    "borne": (ORDER, lambda: paquet_order(details=True) .replace("@@@ message", "@@@ rapport 2026-11-30-journal\n### Vieux journal\ntexte recopié\n@@@ message")),
}


def sequence_unitaire(racine, cas):
    """Le déroulé du SKILL.md 0.7 (phases D, F, F.3, E, H, G, J), commande par commande."""
    from paquet_lib import lire_paquet
    projet = _creer_projet(racine)
    sujet, texte = CAS[cas]
    pq = lire_paquet(texte())
    tmp = racine.parent / f"corps-{cas}"
    ecrits = [f"{sujet}/MEMORY.md"]
    for kind, lst in (("discussion", pq["discussions"]), ("decision", pq["decisions"])):
        for c in lst:
            tmp.write_text(c["body"], encoding="utf-8")
            ecrits.append(run(projet, "write-capture", sujet, "--kind", kind, "--slug", c["slug"], "--body-file", str(tmp),
                              "--frontmatter", json.dumps(c["frontmatter"], ensure_ascii=False))["written"])
    for titre, corps in pq["sections"].items():
        tmp.write_text(corps, encoding="utf-8")
        run(projet, "patch-section", sujet, "--section", titre, "--body-file", str(tmp))
    for r in pq["rapports"]:
        (projet / sujet / "rapports").mkdir(exist_ok=True)
        (projet / sujet / "rapports" / f"{r['slug']}.md").write_text(r["body"] + "\n", encoding="utf-8")
        ecrits.append(f"{sujet}/rapports/{r['slug']}.md")
    env = dict(os.environ, CLAUDE_FORGE_PROJECT_DIR=str(projet))
    fr = json.loads(subprocess.run([sys.executable, str(RACINE / "bin/forge_engine.py"), str(projet / sujet)],
                                   capture_output=True, text=True, cwd=projet, env=env).stdout)
    le = fr.get("last_event") or {}
    for c in fr.get("cascade") or []:
        lie = c["subject_path"] if not Path(c["subject_path"]).is_absolute() else str(Path(c["subject_path"]).resolve().relative_to(projet.resolve()))
        run(projet, "cascade-last-event", sujet, lie, "--event-ref", f"{le.get('ref') or 'documente'} du subject {Path(sujet).name}")
        tmp.write_text(pq["quick_lies"][lie], encoding="utf-8")
        run(projet, "patch-section", lie, "--section", "## Quick", "--body-file", str(tmp))
        ecrits.append(f"{lie}/MEMORY.md")
    patch = {"last_event": fr["last_event"]} if fr.get("last_event") else {}
    od = [f"+{c['slug']}" for c in pq["discussions"] if c["frontmatter"]["status"] == "open"]
    ad = [f"+{c['slug']}" for c in pq["decisions"] if c["frontmatter"]["status"] == "active"]
    patch.update({k: v for k, v in (("open_discussions", od), ("active_decisions", ad)) if v})
    if fr.get("current_state_was_legacy"):
        patch["forging_state"] = fr["current_state"]
    run(projet, "patch-frontmatter", sujet, "--patch", json.dumps(patch))
    run(projet, "patch-frontmatter", sujet, "--patch", json.dumps({"derniere_maj": AUJ}))
    run(projet, "commit-atomic", "--paths", ",".join(ecrits), "--message", pq["message"], "--push")
    return projet


def finalise_cas(racine, cas):
    projet = _creer_projet(racine)
    sujet, texte = CAS[cas]
    assert finalise(projet, sujet, texte())["statut"] == "commite"
    return projet


def arbre(projet):
    return {str(f.relative_to(projet)): f.read_bytes()
            for f in sorted(projet.rglob("*")) if f.is_file() and ".git" not in f.relative_to(projet).parts}


@pytest.mark.parametrize("cas", sorted(CAS))
def test_finalise_equivaut_aux_commandes_unitaires(tmp_path, cas):
    a = sequence_unitaire(tmp_path / "a" / "projet", cas)
    b = finalise_cas(tmp_path / "b" / "projet", cas)
    assert arbre(a) == arbre(b)
    assert _git(a, "show", "--name-only", "--format=%s", "HEAD") == _git(b, "show", "--name-only", "--format=%s", "HEAD")


# --- Correctifs de la relecture finale ---------------------------------------------------------------

def _ancienne_decision_active(projet):
    s = projet / WEIFANG
    (s / "decisions").mkdir(exist_ok=True)
    (s / "decisions/2026-11-01-ancienne.yaml").write_text(
        "---\ndate: 2026-11-01\ntype: decision\nparameters:\n  delai_paiement: 60j\nstatus: active\n---\nx: 1\n", encoding="utf-8")
    run(projet, "patch-frontmatter", WEIFANG, "--patch", '{"active_decisions": ["+2026-11-01-ancienne"]}')
    _git(projet, "add", "-A"); _git(projet, "commit", "-qm", "ancienne décision")
    return s / "decisions/2026-11-01-ancienne.yaml"


def test_conflit_leve_en_archivant_l_ancienne_decision(projet):
    ancienne = _ancienne_decision_active(projet)
    ancienne.write_text(ancienne.read_text(encoding="utf-8").replace("status: active", "status: archived"), encoding="utf-8")
    r = finalise(projet, WEIFANG, paquet_simple(delai="30j", extra='@@@ frontmatter\n{"active_decisions": ["-2026-11-01-ancienne"]}\n'),
                 "--paths-en-plus", f"{WEIFANG}/decisions/2026-11-01-ancienne.yaml")
    assert r["statut"] == "commite", r
    assert "2026-11-01-ancienne" not in (frontmatter(projet, WEIFANG).get("active_decisions") or [])


@pytest.mark.parametrize("texte", [
    "@@@ message\nm1\n@@@ message\nm2\n",                                                   # bloc unique en double
    "@@@ section ## Quick\na\n@@@ section ## Quick\nb\n",
    "@@@ discussion 2026-11-30-f\nfrontmatter: {}\ncorps\n",                               # capture sans date/type/status
    f"@@@ discussion 2026-11-30-x\nfrontmatter: {FM_DISC % 'open'}\na\n@@@ discussion 2026-11-30-x\nfrontmatter: {FM_DISC % 'open'}\nb\n",
])
def test_paquet_ambigu_refuse(texte):
    from paquet_lib import PaquetInvalide, lire_paquet
    with pytest.raises(PaquetInvalide):
        lire_paquet(texte)


def test_derniere_maj_a_jour_apres_relance(projet):
    # Scénario de la relecture : sujet déjà documenté, puis une relance qui ne change que le Quick.
    assert finalise(projet, WEIFANG, paquet_simple())["statut"] == "commite"
    run(projet, "patch-frontmatter", WEIFANG, "--patch", '{"derniere_maj": "2026-01-01"}')
    _git(projet, "commit", "-qam", "vieille date")
    assert finalise(projet, WEIFANG, "@@@ section ## Quick\nQuick v2.\n@@@ message\ndocs: q\n")["statut"] == "arret"
    assert finalise(projet, WEIFANG, f"@@@ section ## Quick\nQuick v2.\n@@@ quick-lie {ORDER}\nQL2\n@@@ message\ndocs: q\n")["statut"] == "commite"
    assert str(frontmatter(projet, WEIFANG)["derniere_maj"]) == AUJ


def test_scan_impacted_aussi_a_la_relance(projet):
    assert finalise(projet, WEIFANG, paquet_simple(quick_lie=False))["statut"] == "arret"
    r = finalise(projet, WEIFANG, paquet_simple())
    assert any(l.startswith("▸ I scan-impacted") for l in r["etapes"]), r["etapes"]


def test_balises_okf_perdues_refusees_sans_rien_ecrire(projet):
    md = projet / WEIFANG / "MEMORY.md"
    md.write_text(md.read_text(encoding="utf-8").rstrip("\n")
                  + "\n\n## Détails\n\nTexte.\n\n<!-- okf-links:start -->\n## Liens\n- x\n<!-- okf-links:end -->\n", encoding="utf-8")
    _git(projet, "commit", "-qam", "liens okf")
    r = finalise(projet, WEIFANG, paquet_simple(extra="@@@ section ## Détails\nTexte réécrit sans les balises.\n"))
    assert r["ok"] is False and r["code"] == "okf_links"
    assert not (projet / WEIFANG / "discussions/2026-11-30-x.md").exists()


def test_capture_corrigee_apres_arret_remplace_la_version_non_committee(projet):
    assert finalise(projet, WEIFANG, paquet_simple(quick_lie=False))["statut"] == "arret"
    r = finalise(projet, WEIFANG, paquet_simple().replace("Discussion de test.", "Discussion corrigée."))
    assert r["statut"] == "commite", r
    assert "Discussion corrigée." in (projet / WEIFANG / "discussions/2026-11-30-x.md").read_text(encoding="utf-8")
    assert _git(projet, "status", "--porcelain") == ""


def test_erreur_interne_rend_du_json(projet):
    (projet / WEIFANG / "MEMORY.md").chmod(0o444)
    try:
        r = finalise(projet, WEIFANG, paquet_simple())
    finally:
        (projet / WEIFANG / "MEMORY.md").chmod(0o644)
    assert r["ok"] is False and r["code"] == "erreur_interne"


def test_relance_identique_un_autre_jour_reste_noop(projet):
    assert finalise(projet, WEIFANG, paquet_simple())["statut"] == "commite"
    run(projet, "patch-frontmatter", WEIFANG, "--patch", '{"derniere_maj": "2026-01-01"}')
    _git(projet, "commit", "-qam", "la veille")
    assert finalise(projet, WEIFANG, paquet_simple())["statut"] == "noop"
