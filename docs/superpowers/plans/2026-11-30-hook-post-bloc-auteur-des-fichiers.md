# Hook post-bloc : auteur des fichiers — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Le hook Stop ne bloque plus une session pour les fichiers qu'une autre session vivante a écrits ; tout fichier sans auteur prouvé continue de bloquer.

**Architecture:** Une fonction d'attribution lit les entrées des appels d'outils dans le transcript de la session, ses sous-agents et les transcripts des autres sessions récentes du même dossier projet. Elle rend les fichiers à ignorer. `evaluer` retire ces fichiers de la liste avant de bloquer, et `main` les journalise. Toute erreur ou tout dépassement de budget rend un ensemble vide, donc le comportement actuel.

**Tech Stack:** Python 3 stdlib, pytest. Fichier unique `hooks/check-post-bloc.py`.

**Spec:** `docs/superpowers/specs/2026-11-30-hook-post-bloc-auteur-des-fichiers-design.md`

## Global Constraints

- Stdlib seulement, aucune dépendance.
- Le hook ne lève jamais d'exception visible et sort toujours en code 0.
- Il a 10 s de délai : budget d'attribution `BUDGET_ATTRIBUTION_S = 6`.
- Vie d'une autre session : `VIE_AUTEUR_H = 24`, mesurée sur la date du fichier transcript.
- Seules les entrées des appels d'outils valent attribution, jamais leurs résultats.
- Le doute bloque : erreur, budget dépassé ou auteur inconnu → le fichier compte.

## Review Focus

1. **Transcript de session énorme** (plus de 100 Mo, session ouverte depuis des jours) : le préfiltre en octets doit tenir le budget. S'il ne le tient pas, le hook revient au comportement actuel, sans exception.
2. **Chemin écrit relatif à un sous-dossier** (`cd services && … > finance/x.py`) : la session bloquée ne se le voit pas attribuer. Si une autre session le nomme aussi, il est ignoré. Risque accepté, à noter dans la docstring.
3. **Nom accentué** dans un transcript JSON : Claude Code écrit l'UTF-8 brut, donc le préfiltre en octets compare de l'UTF-8 à de l'UTF-8.
4. **Fichier nommé par les deux sessions** : il est à la session courante, il bloque.
5. **Toutes les cibles ignorées** : aucun blocage, mais une entrée `ignore` au journal, une seule fois par empreinte.

---

### Task 1: Attribution des fichiers et filtrage dans `evaluer`

**Files:**
- Modify: `hooks/check-post-bloc.py` (constantes en tête ; nouvelles fonctions après `_travail_hors_depot` ; filtrage dans `evaluer`)
- Test: `tests/test_check_post_bloc.py` (nouvelle section en fin de fichier)

**Interfaces:**
- Produces :
  - `_nommes(chemin_transcript: str, cibles: list[str], echeance: float) -> set[str]` : cibles écrites (Write, Edit, NotebookEdit dont le `file_path` finit par `/<cible>`) ou nommées (cible contenue dans `command` d'un appel Bash) par les appels d'outils du transcript. Lève `TimeoutError` si `time.monotonic() > echeance`. Préfiltre : lire le fichier en octets, et rendre `set()` si aucune `cible.encode()` n'y figure.
  - `_attribuer(payload: dict, debut: float, cibles: list[str]) -> dict[str, str]` : `{cible: session_id auteur}` des cibles à ignorer. Rend `{}` sur toute exception, y compris `TimeoutError`.
  - `evaluer(...)` rend en plus la clé `"ignores": dict[str, str]`.

- [ ] **Step 1 : écrire les tests qui échouent.** Ajouter un fixture `autre_session(tmp_path)`. Il écrit `tmp_path / f"{sid}.jsonl"` avec les lignes données (format `_outil`) et accepte `age_h` pour reculer la date du fichier avec `os.utime`. Les tests :

```python
def test_fichier_d_une_autre_session_active_ignore(repo, transcript, autre_session, run_hook):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    autre_session("s2", _outil("Write", file_path=str(repo / ENTITE / "cli.py"), content="x"))
    assert run_hook(repo, {"transcript_path": transcript()}) is None

def test_fichier_sans_auteur_connu_bloque(repo, transcript, run_hook):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    assert run_hook(repo, {"transcript_path": transcript()})["decision"] == "block"

def test_fichier_nomme_par_bash_de_la_session_bloque(repo, transcript_outils, autre_session, run_hook):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    autre_session("s2", _outil("Edit", file_path=str(repo / ENTITE / "cli.py"), old_string="a", new_string="b"))
    t = transcript_outils(_outil("Bash", command=f"python3 gen.py > {ENTITE}/cli.py"))
    assert run_hook(repo, {"transcript_path": t})["decision"] == "block"

def test_fichier_d_un_sous_agent_de_la_session_bloque(repo, transcript, autre_session, run_hook, tmp_path):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    t = transcript()
    sous = tmp_path / "transcript" / "subagents"; sous.mkdir(parents=True)
    (sous / "agent-a.jsonl").write_text(json.dumps(_outil("Write", file_path=str(repo / ENTITE / "cli.py"), content="x")) + "\n", encoding="utf-8")
    autre_session("s2", _outil("Write", file_path=str(repo / ENTITE / "cli.py"), content="x"))
    assert run_hook(repo, {"transcript_path": t})["decision"] == "block"

def test_fichier_d_une_session_inactive_bloque(repo, transcript, autre_session, run_hook):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    autre_session("s2", _outil("Write", file_path=str(repo / ENTITE / "cli.py"), content="x"), age_h=25)
    assert run_hook(repo, {"transcript_path": transcript()})["decision"] == "block"

def test_nom_vu_seulement_dans_un_resultat_ne_vaut_pas_attribution(repo, transcript, autre_session, run_hook):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    resultat = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": f"?? {ENTITE}/cli.py"}]}}
    autre_session("s2", resultat)
    assert run_hook(repo, {"transcript_path": transcript()})["decision"] == "block"

def test_transcript_illisible_bloque(repo, transcript, autre_session, run_hook, tmp_path):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    autre_session("s2", _outil("Write", file_path=str(repo / ENTITE / "cli.py"), content="x"))
    (tmp_path / "s2.jsonl").chmod(0)
    try:
        assert run_hook(repo, {"transcript_path": transcript()})["decision"] == "block"
    finally:
        (tmp_path / "s2.jsonl").chmod(0o644)
```

- [ ] **Step 2 : lancer les tests et vérifier l'échec.** Commande : `python3 -m pytest tests/test_check_post_bloc.py -q`. Attendu : `test_fichier_d_une_autre_session_active_ignore` échoue (le hook bloque) ; les six autres passent déjà, puisqu'ils décrivent le comportement protégé.

- [ ] **Step 3 : implémenter `_nommes`, `_attribuer` et le filtrage.** Les choix non dictés par les tests :
  - **Transcripts de la session** : `transcript_path`, plus `Path(transcript_path).with_suffix("") / "subagents" / "*.jsonl"`.
  - **Autres transcripts** : `dossier/*.jsonl` et `dossier/*/subagents/*.jsonl`, sauf ceux de la session. Ils doivent avoir `mtime >= max(debut, time.time() - VIE_AUTEUR_H * 3600)`. L'auteur est le nom du `.jsonl` principal, ou celui du dossier parent de `subagents`.
  - **Décodage** : ne décoder que les lignes qui contiennent `'"tool_use"'` ou `'"type": "tool_use"'`, puis réutiliser la logique de `_appels_outils`.
  - **Ordre** : d'abord les cibles de la session, retirées des candidats ; ensuite seulement les autres transcripts, sur les cibles restantes ; s'arrêter dès qu'il n'en reste plus.
  - **Dans `evaluer`** : appeler `_attribuer` une fois sur `touches`, retirer de `touches` les clés rendues, et ajouter `"ignores"` au dict renvoyé.
  - **Cas où tout est ignoré** : si `touches` et `hors_depot` sont vides mais `ignores` ne l'est pas, rendre `{"decision": None, "ignores": ignores, "empreinte": <sha1 des ignorés>, "fichiers": [], "root": root}`.

- [ ] **Step 4 : lancer toute la suite et vérifier qu'elle passe.** Commande : `python3 -m pytest tests/test_check_post_bloc.py -q`. Attendu : tous les tests passent, les 24 existants et les 7 nouveaux.

- [ ] **Step 5 : commit.**

```bash
git add hooks/check-post-bloc.py tests/test_check_post_bloc.py
git commit -m "hook post-bloc : un fichier d'une autre session vivante ne bloque plus — le doute bloque toujours"
```

### Task 2: Journal des fichiers ignorés, version 0.7.5, documentation

**Files:**
- Modify: `hooks/check-post-bloc.py` (`main`, docstring)
- Modify: `VERSION`, `.claude-plugin/plugin.json` (et `marketplace.json` s'il porte la version), `README.md` (section du hook)
- Test: `tests/test_check_post_bloc.py`

**Interfaces:**
- Consumes : la clé `"ignores"` et le cas `"decision": None` produits par `evaluer` (Task 1).

- [ ] **Step 1 : écrire les tests qui échouent.**

```python
def test_journal_note_les_ignores_une_seule_fois(repo, transcript, autre_session, run_hook, tmp_path):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    autre_session("s2", _outil("Write", file_path=str(repo / ENTITE / "cli.py"), content="x"))
    t = transcript()
    assert run_hook(repo, {"transcript_path": t}) is None
    assert run_hook(repo, {"transcript_path": t}) is None
    lignes = [json.loads(l) for l in (tmp_path / "post_bloc_hook.log").read_text(encoding="utf-8").splitlines()]
    assert [l["event"] for l in lignes] == ["ignore"]
    assert lignes[0]["ignores"] == {f"{ENTITE}/cli.py": "s2"}

def test_block_journalise_aussi_les_ignores(repo, transcript, autre_session, run_hook, tmp_path):
    (repo / ENTITE / "cli.py").write_text("x", encoding="utf-8")
    (repo / ENTITE / "autre.py").write_text("y", encoding="utf-8")
    autre_session("s2", _outil("Write", file_path=str(repo / ENTITE / "cli.py"), content="x"))
    res = run_hook(repo, {"transcript_path": transcript()})
    assert res["decision"] == "block" and "1 fichier(s) non committé(s)" in res["reason"]
    entree = json.loads((tmp_path / "post_bloc_hook.log").read_text(encoding="utf-8").splitlines()[-1])
    assert entree["event"] == "block" and entree["ignores"] == {f"{ENTITE}/cli.py": "s2"}
```

- [ ] **Step 2 : lancer les tests et vérifier l'échec.** Commande : `python3 -m pytest tests/test_check_post_bloc.py -q -k journal`. Attendu : 2 échecs (pas d'entrée `ignore`, pas de champ `ignores`).

- [ ] **Step 3 : implémenter dans `main`.**
  - Si `decision` vaut `None` : écrire une entrée `ignore` (`session_id`, `empreinte`, `ignores`, `cwd`), sauf si `_deja_signale` la trouve déjà pour cet événement. Généraliser `_deja_signale` avec un paramètre `event="block"`. Ne rien écrire sur stdout.
  - Sinon : ajouter `ignores` à l'entrée `block`.
  - Docstring : nouveau paragraphe « Auteur des fichiers (0.7.5) », qui reprend la règle de la spec et le risque n° 2 du Review Focus.
  - Passer `VERSION` et la version de `plugin.json` à `0.7.5`.
  - README : ajouter une phrase dans la section du hook.

- [ ] **Step 4 : lancer toute la suite et vérifier qu'elle passe.** Commande : `python3 -m pytest tests/ -q`. Attendu : tout passe.

- [ ] **Step 5 : commit.**

```bash
git add hooks/check-post-bloc.py tests/test_check_post_bloc.py VERSION .claude-plugin/ README.md
git commit -m "socle 0.7.5 : le journal du hook post-bloc note les fichiers ignorés et leur auteur"
```

### Task 3: Vérification sur CE réel

**Files:** aucun dans le dépôt (script jetable dans le scratchpad).

- [ ] **Step 1 : rejouer la session en cours.** Importer `evaluer` depuis `hooks/check-post-bloc.py` (`importlib`). L'appeler avec le payload de la session en cours : `transcript_path` du jsonl, `cwd` = claude-enterprise. Attendu :
  - les fichiers `services/finance/rapprochement` et `tresorerie` (autres sessions) sont dans `ignores` ;
  - aucun blocage sur ces fichiers ;
  - temps d'exécution inférieur à 6 s.
- [ ] **Step 2 : pousser.** Commande : `git push origin main`. Ensuite, mettre à jour le plugin installé avec `/plugin`, mise à jour de la marketplace `rubee-labs/socle`, et vérifier que `~/.claude/plugins/cache/rubee-labs/socle/0.7.5/` existe.
