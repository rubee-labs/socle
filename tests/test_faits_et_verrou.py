"""Tests de SOCLE 0.9.0 : fait remplacé et verrou de régénération (brique 13 du bureau des agents, SI-200).

- un nouveau fait (un IBAN) marque l'ancien « remplacé par », sans le supprimer ;
- MEMORY.md ne reprend que les faits en vigueur : section « ## Faits en vigueur » écrite par finalise, et arrêt
  « fait_remplace_cite » tant qu'une section cite encore la valeur remplacée ;
- `forge fait lire` rend la valeur en vigueur ; `forge fait contradictions` compte ce qui reste sans marque ;
- un seul /documente à la fois régénère un MEMORY.md : flock du clone, ou verrou du bureau (porte MCP) ;
- un sujet sans fait se régénère comme avant.

Aucune donnée réelle : les IBAN sont fictifs. Lancement : `pytest tests/test_faits_et_verrou.py -q`.
"""
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
BIN = RACINE / "bin"
ENGINE = BIN / "documente_engine.py"
FAIT = BIN / "fait_engine.py"
SUJET = "services/achats/subjects/supplier-fictif"
ANCIEN = "FR76 1111 2222 3333 4444 5555 666"
NOUVEAU = "FR76 9999 8888 7777 6666 5555 444"

sys.path.insert(0, str(BIN))
import faits_lib  # noqa: E402
import verrou_lib  # noqa: E402

MEMORY = """---
entite: supplier-fictif
type: supplier
forging_state: actif
derniere_maj: 2026-12-01
---

# État — supplier-fictif

## Quick
Fournisseur fictif des essais. IBAN : {iban}.

## Doctrine en vigueur
- payer sur l'IBAN en vigueur seulement
"""


def _git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True).stdout


def _fait_fichier(sujet, slug, date, valeur, cle="iban", source="fiche fictive"):
    (sujet / "events").mkdir(parents=True, exist_ok=True)
    (sujet / "events" / f"{slug}.md").write_text(
        f'---\ntype: fait\ndate: {date}\ncle: {cle}\nvaleur: "{valeur}"\nsource: {source}\n---\nFait d\'essai.\n',
        encoding="utf-8")


def _projet(racine, *, avec_fait=True, iban=ANCIEN):
    """Dépôt git avec un sujet fournisseur fictif (et son ancien IBAN), poussé sur une origine nue."""
    racine.mkdir(parents=True)
    origine = racine.parent / (racine.name + ".git")
    _git(racine.parent, "init", "-q", "--bare", "-b", "main", str(origine))
    _git(racine, "init", "-q", "-b", "main")
    for c in (["config", "user.email", "t@t"], ["config", "user.name", "t"], ["remote", "add", "origin", str(origine)]):
        _git(racine, *c)
    sujet = racine / SUJET
    sujet.mkdir(parents=True)
    (sujet / "MEMORY.md").write_text(MEMORY.format(iban=iban), encoding="utf-8")
    if avec_fait:
        _fait_fichier(sujet, "2026-12-01-iban", "2026-12-01", ANCIEN)
    _git(racine, "add", "-A")
    _git(racine, "commit", "-q", "-m", "init")
    _git(racine, "push", "-q", "-u", "origin", "main")
    return racine


def _clone(origine, chemin):
    subprocess.run(["git", "clone", "-q", str(origine), str(chemin)], check=True, capture_output=True)
    _git(chemin, "config", "user.email", "t@t")
    _git(chemin, "config", "user.name", "t")
    return chemin


@pytest.fixture
def projet(tmp_path):
    return _projet(tmp_path / "projet")


def _env(projet, **plus):
    env = {k: v for k, v in os.environ.items() if not k.startswith("SOCLE_VERROU")}
    env.update(CLAUDE_FORGE_PROJECT_DIR=str(projet), **plus)
    return env


def engine(projet, *args, **env):
    out = subprocess.run([sys.executable, str(ENGINE), *args], capture_output=True, text=True, cwd=projet,
                         env=_env(projet, **env))
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def fait(projet, *args):
    out = subprocess.run([sys.executable, str(FAIT), *args], capture_output=True, text=True, cwd=projet,
                         env=_env(projet))
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def paquet(tmp_path, *blocs, nom="paquet"):
    p = tmp_path / nom
    p.write_text("\n".join(blocs) + "\n", encoding="utf-8")
    return str(p)


def bloc_fait(slug="2027-01-01-iban", date="2027-01-01", valeur=NOUVEAU, **fm):
    entete = {"date": date, "cle": "iban", "valeur": valeur, "source": "mail fictif", **fm}
    return f"@@@ fait {slug}\nfrontmatter: {json.dumps(entete, ensure_ascii=False)}\nNouvel IBAN (essai)."


QUICK_PROPRE = "@@@ section ## Quick\nFournisseur fictif des essais. IBAN : voir « Faits en vigueur »."
MESSAGE = "@@@ message\ndocs(supplier-fictif): essai"


# ---------------------------------------------------------------- règles (faits_lib)

def test_valeur_lue_telle_quelle_zeros_compris(tmp_path):
    _fait_fichier(tmp_path, "2027-01-01-tel", "2027-01-01", "0612345678", cle="telephone")
    f = faits_lib.lire_fait(tmp_path / "events" / "2027-01-01-tel.md")
    assert f["valeur"] == "0612345678" and f["cle"] == "telephone"


def test_un_event_qui_n_est_pas_un_fait_est_ignore(tmp_path):
    (tmp_path / "events").mkdir()
    (tmp_path / "events" / "2027-01-01-note.md").write_text("---\ndate: 2027-01-01\ntype: mail\n---\nx\n")
    assert faits_lib.lire_faits(tmp_path) == []


def _scenario(dossier, *faits):
    for slug, date, valeur in faits:
        _fait_fichier(dossier, slug, date, valeur)
    return faits_lib.lire_faits(dossier)


def test_plus_recent_ou_du_meme_jour_remplace(tmp_path):
    faits = _scenario(tmp_path, ("a", "2026-12-01", ANCIEN), ("b", "2027-01-01", NOUVEAU))
    marques, contra, _ = faits_lib.a_marquer(faits, ["b"])
    assert [(a["slug"], n["slug"]) for a, n in marques] == [("a", "b")] and contra == []
    faits = _scenario(tmp_path / "jour", ("a", "2027-01-01", ANCIEN), ("b", "2027-01-01", NOUVEAU))
    assert [(a["slug"], n["slug"]) for a, n in faits_lib.a_marquer(faits, ["b"])[0]] == [("a", "b")]


def test_plus_ancien_que_celui_en_vigueur_est_une_contradiction(tmp_path):
    faits = _scenario(tmp_path, ("a", "2026-12-01", ANCIEN), ("c", "2026-11-01", NOUVEAU))
    marques, contra, _ = faits_lib.a_marquer(faits, ["c"])
    assert marques == [] and [(c["en_vigueur"]["slug"], c["nouveau"]["slug"]) for c in contra] == [("a", "c")]
    assert [c["cle"] for c in faits_lib.contradictions(faits)] == ["iban"]


def test_meme_valeur_ne_remplace_rien(tmp_path):
    # Espaces et casse ignorés : « fr7611… » est la même valeur que « FR76 11… ».
    faits = _scenario(tmp_path, ("a", "2026-12-01", ANCIEN), ("d", "2027-01-01", "fr76111122223333444455556 66"))
    marques, contra, avert = faits_lib.a_marquer(faits, ["d"])
    assert marques == [] and contra == [] and any("même valeur" in a for a in avert)
    assert faits_lib.contradictions(faits) == []


def test_remplace_explicite(tmp_path):
    _fait_fichier(tmp_path, "a", "2027-01-05", ANCIEN)
    _fait_fichier(tmp_path, "b", "2027-01-01", NOUVEAU)
    (tmp_path / "events" / "b.md").write_text(
        (tmp_path / "events" / "b.md").read_text().replace("source:", "remplace:\n  - a\nsource:"))
    marques, contra, _ = faits_lib.a_marquer(faits_lib.lire_faits(tmp_path), ["b"])
    assert [(a["slug"], n["slug"]) for a, n in marques] == [("a", "b")] and contra == []


def test_identifiant_ignore_l_hote_et_les_alias_ssh():
    for o in ("git@github.com:rubee-labs/claude-enterprise.git", "https://github.com/rubee-labs/claude-enterprise",
              "git@github-claude-enterprise:rubee-labs/claude-enterprise.git"):
        assert verrou_lib._depot(o, "/x") == "rubee-labs/claude-enterprise"
    assert verrou_lib._depot("../o.git", "/x/p") == "/x/o"


# ---------------------------------------------------------------- finalise : un nouvel IBAN

def test_nouvel_iban_marque_l_ancien_et_memory_ne_cite_que_le_nouveau(projet, tmp_path):
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), QUICK_PROPRE, MESSAGE), "--push")
    assert r["statut"] == "commite", r
    assert r["faits"]["marques"] == [{"ancien": "2026-12-01-iban", "remplace_par": "2027-01-01-iban", "cle": "iban"}]
    sujet = projet / SUJET
    ancien = faits_lib.lire_fait(sujet / "events" / "2026-12-01-iban.md")
    assert ancien["remplace_par"] == "2027-01-01-iban" and ancien["valeur"] == ANCIEN     # marqué, pas supprimé
    assert faits_lib.lire_fait(sujet / "events" / "2027-01-01-iban.md")["remplace"] == ["2026-12-01-iban"]
    memory = (sujet / "MEMORY.md").read_text()
    assert NOUVEAU in memory and "## Faits en vigueur" in memory
    assert faits_lib.normaliser(ANCIEN) not in faits_lib.normaliser(memory)
    assert _git(projet, "status", "--porcelain") == ""                     # tout est committé…
    assert _git(projet, "rev-parse", "HEAD") == _git(projet, "rev-parse", "origin/main")   # … et poussé
    lu = fait(projet, "lire", SUJET, "iban")
    assert lu["ok"] and lu["valeur"] == NOUVEAU and lu["remplaces"][0]["slug"] == "2026-12-01-iban"


def test_fait_remplace_encore_cite_arrete_sans_commit_puis_relance(projet, tmp_path):
    tete = _git(projet, "rev-parse", "HEAD")
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), MESSAGE))
    assert r["statut"] == "arret" and r["arret"]["raison"] == "fait_remplace_cite"
    assert r["arret"]["detail"][0]["sections"] == ["## Quick"] and r["arret"]["detail"][0]["valeur"] == ANCIEN
    assert _git(projet, "rev-parse", "HEAD") == tete                        # rien n'est committé
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), QUICK_PROPRE, MESSAGE))
    assert r["statut"] == "commite", r
    assert not [a for a in r["avertissements"] if "déjà remplacé" in a]
    montre = _git(projet, "show", "--name-only", "--format=", "HEAD").split()
    assert f"{SUJET}/events/2026-12-01-iban.md" in montre and f"{SUJET}/events/2027-01-01-iban.md" in montre
    assert "remplace_par: 2027-01-01-iban" in _git(projet, "show", f"HEAD:{SUJET}/events/2026-12-01-iban.md")


def test_relance_apres_arret_declare_les_marques_qu_elle_committe(projet, tmp_path):
    # 0.9.1 : la marque posée avant l'arrêt n'est committée qu'à la relance ; la sortie de la relance la déclare.
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), MESSAGE))
    assert r["statut"] == "arret" and r["faits"]["marques"]
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), QUICK_PROPRE, MESSAGE))
    assert r["statut"] == "commite", r
    assert r["faits"]["marques"] == [{"ancien": "2026-12-01-iban", "remplace_par": "2027-01-01-iban", "cle": "iban"}]
    assert r["faits"]["ecrits"] == [f"{SUJET}/events/2027-01-01-iban.md"]


def test_fait_ecrit_a_la_main_est_marque_par_documente(projet, tmp_path):
    _fait_fichier(projet / SUJET, "2027-01-02-iban", "2027-01-02", NOUVEAU)
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, QUICK_PROPRE, MESSAGE))
    assert r["statut"] == "commite", r
    assert faits_lib.lire_fait(projet / SUJET / "events" / "2026-12-01-iban.md")["remplace_par"] == "2027-01-02-iban"
    assert f"{SUJET}/events/2027-01-02-iban.md" in _git(projet, "show", "--name-only", "--format=", "HEAD").split()


def test_contradiction_non_tranchee_rendue_et_comptee(projet, tmp_path):
    # Un mail daté du 20/11 annonce un autre IBAN, alors que celui du 01/12 est en vigueur : rien n'est marqué.
    autre = "FR76 0000 1111 0000 1111 0000 111"
    r = engine(projet, "finalise", SUJET, "--paquet",
               paquet(tmp_path, bloc_fait("2026-11-20-iban", "2026-11-20", autre), MESSAGE))
    assert r["statut"] == "commite", r
    assert r["faits"]["marques"] == [] and r["faits"]["contradictions"][0]["cle"] == "iban"
    assert any("contradiction non tranchée" in a for a in r["avertissements"])
    lu = fait(projet, "lire", SUJET, "iban")
    assert lu["ok"] is False and lu["code"] == "contradiction"              # un passage ne choisit pas au hasard
    compte = fait(projet, "contradictions", str(projet))
    assert compte["contradictions"] == 1 and compte["detail"][0]["sujet"] == SUJET
    memory = (projet / SUJET / "MEMORY.md").read_text()
    assert "contradiction non tranchée" in memory


def test_section_des_faits_refusee_dans_le_paquet(projet, tmp_path):
    r = engine(projet, "finalise", SUJET, "--paquet",
               paquet(tmp_path, "@@@ section ## Faits en vigueur\n- iban : x", MESSAGE))
    assert r["ok"] is False and r["code"] == "paquet_invalide"


def test_fait_sans_valeur_refuse(projet, tmp_path):
    r = engine(projet, "finalise", SUJET, "--paquet",
               paquet(tmp_path, '@@@ fait x\nfrontmatter: {"date": "2027-01-01", "cle": "iban"}', MESSAGE))
    assert r["ok"] is False and r["code"] == "paquet_invalide" and "valeur" in r["error"]
    assert not (projet / SUJET / "events" / "x.md").exists()


def test_prepare_rend_les_faits_en_vigueur_et_remplaces(projet, tmp_path):
    engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), QUICK_PROPRE, MESSAGE))
    r = engine(projet, "prepare", SUJET)
    assert [f["valeur"] for f in r["faits"]["en_vigueur"]] == [NOUVEAU]
    assert [f["slug"] for f in r["faits"]["remplaces"]] == ["2026-12-01-iban"]
    assert r["faits"]["cites_dans_memory"] == []
    ev = {e["filename"]: e for e in r["forge_result"]["events_summary"]}
    assert ev["2026-12-01-iban.md"]["remplace_par"] == "2027-01-01-iban"


def test_sujet_sans_fait_se_regenere_comme_avant(tmp_path):
    projet = _projet(tmp_path / "sans", avec_fait=False)
    r = engine(projet, "prepare", SUJET)
    assert "faits" not in r
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, "@@@ section ## Quick\nNouveau quick.", MESSAGE))
    assert r["statut"] == "commite" and "faits" not in r and r["verrou"]["mode"] == "local"
    memory = (projet / SUJET / "MEMORY.md").read_text()
    assert "## Faits en vigueur" not in memory and "Nouveau quick." in memory


# ---------------------------------------------------------------- verrou local (flock du clone)

def _crochet_lent(depot, secondes):
    crochet = Path(depot) / ".git" / "hooks" / "pre-commit"
    crochet.write_text(f"#!/bin/sh\nsleep {secondes}\n")
    crochet.chmod(0o755)


def _lancer(projet, *args, **env):
    return subprocess.Popen([sys.executable, str(ENGINE), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, cwd=projet, env=_env(projet, **env))


def _fin(proc):
    sortie, erreurs = proc.communicate(timeout=120)
    assert proc.returncode == 0, erreurs
    return json.loads(sortie)


def test_verrou_local_deux_regenerations_l_une_apres_l_autre(projet, tmp_path):
    _crochet_lent(projet, 3)
    a = _lancer(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), QUICK_PROPRE, MESSAGE, nom="a"))
    time.sleep(1)
    b = _lancer(projet, "finalise", SUJET, "--paquet",
                paquet(tmp_path, "@@@ section ## Doctrine en vigueur\n- une seule règle", MESSAGE, nom="b"))
    ra, rb = _fin(a), _fin(b)
    assert ra["statut"] == rb["statut"] == "commite", (ra, rb)
    assert ra["verrou"]["attendu"] is False and rb["verrou"]["attendu"] is True
    assert len(_git(projet, "log", "--format=%H").split()) == 3               # init, a, puis b


def test_verrou_local_non_obtenu_arrete_sans_rien_ecrire(projet, tmp_path):
    _crochet_lent(projet, 4)
    a = _lancer(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, QUICK_PROPRE, MESSAGE, nom="a"))
    time.sleep(1)
    rb = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), MESSAGE, nom="b"),
                SOCLE_VERROU_ATTENTE_S="0.5")
    assert rb["statut"] == "arret" and rb["arret"]["raison"] == "verrou", rb
    assert not (projet / SUJET / "events" / "2027-01-01-iban.md").exists()
    assert _fin(a)["statut"] == "commite"


# ---------------------------------------------------------------- verrou du bureau (porte MCP imitée)

class _PorteImitee:
    """Une porte MCP minimale : memoire__verrouiller / memoire__liberer, un verrou par sujet, et le journal des
    prises et des libérations, pour constater qu'elles ne se chevauchent pas."""

    def __init__(self):
        self.tenus, self.journal, self.refus = {}, [], 0
        self.verrou = threading.Lock()
        porte = self

        class Gestion(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                corps = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                p = corps["params"]
                if self.headers.get("Authorization") != "Bearer jeton-fictif":
                    resultat = {"ok": False, "statut_http": 401, "erreur": "identité absente"}
                else:
                    resultat = porte.appeler(p["name"], p["arguments"])
                texte = json.dumps({"jsonrpc": "2.0", "id": corps["id"], "result": {
                    "content": [{"type": "text", "text": json.dumps(resultat)}]}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(texte)))
                self.end_headers()
                self.wfile.write(texte)

        self.serveur = ThreadingHTTPServer(("127.0.0.1", 0), Gestion)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.serveur.server_address[1]}/mcp"

    def appeler(self, nom, a):
        with self.verrou:
            if nom == "memoire__verrouiller":
                if a["sujet"] in self.tenus:
                    self.refus += 1
                    return {"ok": False, "statut_http": 423, "tenu_par": "agent:autre", "expire_le": "plus tard"}
                jeton = f"v{len(self.journal)}"
                self.tenus[a["sujet"]] = jeton
                self.journal.append(("pris", a["sujet"], jeton, time.monotonic()))
                return {"ok": True, "verrou": jeton, "expire_le": "plus tard"}
            if nom == "memoire__liberer":
                if self.tenus.get(a["sujet"]) != a["verrou"]:
                    return {"ok": False, "erreur": "pas ce verrou"}
                del self.tenus[a["sujet"]]
                self.journal.append(("rendu", a["sujet"], a["verrou"], time.monotonic()))
                return {"ok": True, "libere": True}
        return {"ok": False, "erreur": f"outil inconnu : {nom}"}

    def mcp_json(self, dossier):
        chemin = Path(dossier) / "mcp.json"
        chemin.write_text(json.dumps({"mcpServers": {"eaisy": {
            "type": "http", "url": self.url, "headers": {"Authorization": "Bearer jeton-fictif"}}}}))
        return str(chemin)


@pytest.fixture
def porte():
    p = _PorteImitee()
    yield p
    p.serveur.shutdown()


def test_verrou_du_bureau_deux_clones_une_seule_regeneration_a_la_fois(tmp_path, porte):
    projet = _projet(tmp_path / "projet")
    origine = tmp_path / "projet.git"
    a, b = _clone(origine, tmp_path / "poste-a"), _clone(origine, tmp_path / "poste-b")
    _crochet_lent(a, 3)
    mcp = porte.mcp_json(tmp_path)
    pa = _lancer(a, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), QUICK_PROPRE, MESSAGE, nom="a"),
                 "--push", SOCLE_VERROU_MCP=mcp)
    time.sleep(1.5)
    pb = _lancer(b, "finalise", SUJET, "--paquet",
                 paquet(tmp_path, "@@@ section ## Doctrine en vigueur\n- une seule règle", MESSAGE, nom="b"),
                 "--push", SOCLE_VERROU_MCP=mcp)
    ra, rb = _fin(pa), _fin(pb)
    assert ra["statut"] == rb["statut"] == "commite", (ra, rb)
    assert ra["verrou"]["mode"] == "bureau" and rb["verrou"]["attendu"] is True and porte.refus >= 1
    assert ra["verrou"]["sujet"] == rb["verrou"]["sujet"] == f"{origine.with_suffix('')}:{SUJET}"
    prises = [(e, t) for e, s, _, t in porte.journal]
    assert [e for e, _ in prises] == ["pris", "rendu", "pris", "rendu"]       # jamais deux à la fois
    # b s'est remis à jour sous le verrou : son commit suit celui de a, et son MEMORY.md garde le nouvel IBAN.
    _git(projet, "pull", "-q")
    journal = _git(projet, "log", "--format=%s", "-3").splitlines()
    assert len(journal) == 3 and _git(projet, "status", "--porcelain") == ""
    memory = (projet / SUJET / "MEMORY.md").read_text()
    assert NOUVEAU in memory and "une seule règle" in memory and porte.tenus == {}


def test_verrou_du_bureau_injoignable_arrete_sans_rien_ecrire(projet, tmp_path):
    mcp = tmp_path / "mcp.json"
    mcp.write_text(json.dumps({"mcpServers": {"eaisy": {"url": "http://127.0.0.1:9/mcp", "headers": {}}}}))
    r = engine(projet, "finalise", SUJET, "--paquet", paquet(tmp_path, bloc_fait(), QUICK_PROPRE, MESSAGE),
               SOCLE_VERROU_MCP=str(mcp))
    assert r["statut"] == "arret" and r["arret"]["raison"] == "verrou" and "injoignable" in r["arret"]["detail"]
    assert not (projet / SUJET / "events" / "2027-01-01-iban.md").exists()
