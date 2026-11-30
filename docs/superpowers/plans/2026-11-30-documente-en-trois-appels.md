# `/documente` en trois appels — plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/documente` passe de 7 appels à Claude en moyenne à 2 dans le cas courant, avec un `SKILL.md` de 4 500 tokens au plus, sans changer ce qui est écrit ni décidé.

**Architecture:**
- `prepare` rend tout ce qu'il faut pour rédiger.
- Un module `paquet_lib.py` lit le paquet rédigé par Claude.
- Une commande `finalise` enchaîne les commandes unitaires existantes, appelées en fonctions, jusqu'au commit. Elle s'arrête avant le commit dès qu'il faut juger.
- `SKILL.md` est réduit à un noyau, avec des annexes dans `references/`.

**Tech Stack:** Python 3 stdlib, pytest, git.

**Spec:** `docs/superpowers/specs/2026-11-30-documente-en-trois-appels-design.md` (lire la section « Précisions après la vérification constructeur »).

## Global Constraints

- Stdlib seulement.
- Toute commande rend un JSON `{"ok": …, "version": 1, …}` et sort en code 0.
- Les commandes unitaires existantes gardent leur interface et leur comportement : `finalise` les appelle en fonctions, sans dupliquer leur logique.
- **Un arrêt ne committe rien.** Un paquet invalide n'écrit rien.
- **Python ne décide rien de ce que Claude décidait** : capture, rédaction, F.3, Quick des sujets liés, jugement des exécutants.
- `SKILL.md` : 4 500 tokens au plus à l'invocation (`claude plugin details socle@rubee-labs`).
- Version : SOCLE 0.8.0.

## Review Focus

1. **Paquet dont un corps contient une ligne commençant par `@@@`** (exemple de code dans une discussion) : le corps doit être coupé au mauvais endroit le moins souvent possible. Seules les lignes `@@@ <type connu>` ouvrent un bloc ; une ligne `@@@` suivie d'un type inconnu est une erreur, jamais un corps silencieusement tronqué.
2. **Relance après un arrêt avec le paquet entier** : les captures identiques sont sautées ; une capture du même slug au contenu différent rend `ok: false` (`code: exists`), sans écraser.
3. **Sujet sans capacité `links`** : pas de cascade, aucun `quick-lie` exigé, et un bloc `quick-lie` fourni est ignoré avec un avertissement.
4. **Push qui échoue** (remote absent ou refusé) : le commit local reste, `statut: commite`, avec un avertissement, comme `commit-atomic` aujourd'hui.
5. **Chemin de sujet relatif ou absolu** : `finalise` accepte les deux formes, comme `prepare`.

Le point 1 est couvert en Task 2, le 2 en Task 4, les 3 à 5 en Task 3.

---

### Task 1: `prepare` enrichi

**Files:**
- Modify: `bin/documente_engine.py` (`cmd_prepare`, lignes 84-121)
- Create: `tests/test_documente_finalise.py`. Fixture `projet(tmp_path)` :
  - dépôt git temporaire, avec un remote nu local `origin` pour le push ;
  - copie de `tests/fixtures/order-398` et `tests/fixtures/supplier-weifang` sous `services/achats/subjects/` ;
  - `monkeypatch.setenv("CLAUDE_FORGE_PROJECT_DIR", …)` ;
  - commit initial.
  Les tests appellent le moteur en sous-processus, comme `run_engine` dans `tests/test_documente_engine.py`.

**Interfaces:**
- Produces : `prepare` d'un sujet rend en plus :
  - `forge_result: dict | None` (`forge_engine.forge_subject(path)`) ;
  - `edges: list` (`autolink_engine.extract_typed_edges`, `[]` sans capacité links) ;
  - `memoire: dict` (sortie de `check-memory`, sans `ok` ni `version`) ;
  - `sections: dict[str, str]` (titre `## X` → corps actuel) ;
  - `cascade_quick: list[{"path": str, "quick": str}]` (Quick actuel de chaque cible de `forge_result.cascade`).

- [ ] **Step 1 : tests qui échouent.**

```python
def test_prepare_rend_tout_pour_rediger(projet):
    r = run(projet, "prepare", "services/achats/subjects/order-398")
    assert r["ok"] and r["is_subject"]
    assert r["forge_result"]["current_state"]
    assert "## Quick" in r["sections"]
    assert r["memoire"]["over"] is True            # fixture à 8,1 Ko, plafond 8
    assert any(c["path"].endswith("supplier-weifang") for c in r["cascade_quick"])

def test_prepare_dossier_neuf_inchange(projet):
    r = run(projet, "prepare", "services/achats/subjects/nouveau")
    assert r["needs_creation"] and "forge_result" not in r
```

- [ ] **Step 2 :** `pytest tests/test_documente_finalise.py -q` → le premier test échoue (`KeyError: 'forge_result'`), le second passe.
- [ ] **Step 3 :** enrichir `cmd_prepare` seulement quand `is_subject` est vrai. Les erreurs de `forge_subject` ou d'autolink vont dans `warnings`, sans faire échouer `prepare`.
- [ ] **Step 4 :** `pytest tests/test_documente_finalise.py tests/test_documente_engine.py -q` → tout passe.
- [ ] **Step 5 :** commit `documente : prepare rend l'état, les sections, la borne et les Quick liés (0.8.0, 1/6)`.

### Task 2: lecture du paquet

**Files:**
- Create: `bin/paquet_lib.py`
- Test: `tests/test_documente_finalise.py`

**Interfaces:**
- Produces :
  - `class PaquetInvalide(ValueError)` ;
  - `lire_paquet(texte: str) -> dict`, avec les clés :
    - `discussions` et `decisions` : listes de `{"slug", "frontmatter": dict, "body": str}` ;
    - `sections` : `dict` ordonné `## Titre` → corps ;
    - `quick_lies` : `dict` chemin → corps ;
    - `rapports` : liste de `{"slug", "body"}` ;
    - `frontmatter` : `dict | None` ;
    - `message` : `str | None`.
- Format : une ligne d'en-tête `@@@ <type> <argument>`. Types : `discussion <slug>`, `decision <slug>`, `section ## <Titre>`, `quick-lie <chemin>`, `rapport <slug>`, `frontmatter`, `message`. Pour `discussion` et `decision`, la première ligne du corps est `frontmatter: {json}`. Les corps sont rognés des lignes vides de début et de fin.

- [ ] **Step 1 : tests qui échouent.**

```python
def test_paquet_complet_lu():
    p = lire_paquet("@@@ discussion 2026-11-30-x\nfrontmatter: {\"status\": \"open\"}\nCorps.\n"
                    "@@@ section ## Quick\nNouveau quick.\n@@@ message\ndocs: x\n")
    assert p["discussions"][0]["slug"] == "2026-11-30-x" and p["discussions"][0]["frontmatter"] == {"status": "open"}
    assert p["sections"] == {"## Quick": "Nouveau quick."} and p["message"] == "docs: x"

@pytest.mark.parametrize("texte", [
    "@@@ inconnu x\ncorps\n",                     # type inconnu
    "@@@ decision 2026-11-30-y\nfrontmatter: {pas du json}\ncorps\n",
    "@@@ discussion \nfrontmatter: {}\ncorps\n",  # slug vide
    "@@@ section Quick\ncorps\n",                 # titre sans ##
    "texte avant le premier bloc\n@@@ message\nm\n",
])
def test_paquet_mal_forme_refuse(texte):
    with pytest.raises(PaquetInvalide):
        lire_paquet(texte)
```

- [ ] **Step 2 :** `pytest tests/test_documente_finalise.py -q -k paquet` → échec à l'import (`ModuleNotFoundError: paquet_lib`).
- [ ] **Step 3 :** implémenter `lire_paquet` (lecture ligne à ligne, aucune dépendance).
- [ ] **Step 4 :** même commande → tout passe.
- [ ] **Step 5 :** commit `documente : lecture du paquet (0.8.0, 2/6)`.

### Task 3: `finalise`, cas courant

**Files:**
- Modify: `bin/documente_engine.py` (nouvelle `cmd_finalise`, aiguillage dans `main`, sous-commande `finalise <path> --paquet <f> [--push] [--paths-en-plus a,b]`)
- Test: `tests/test_documente_finalise.py`

**Interfaces:**
- Consumes : `lire_paquet` (Task 2) ; `cmd_write_capture`, `cmd_patch_section`, `cmd_check_memory`, `cmd_patch_frontmatter`, `cmd_cascade_last_event`, `cmd_scan_impacted`, `cmd_commit_atomic` appelées avec `types.SimpleNamespace` ; `forge_engine.forge_subject` ; `autolink_engine.extract_typed_edges`.
- Produces : `cmd_finalise(args) -> dict` avec les clés suivantes :
  - `statut` : `"commite"` | `"arret"` | `"noop"` ;
  - `arret` : `{"raison", "detail"}` ou `None` ;
  - `etapes` : `list[str]`, lignes `▸ <code> <phase> (<info>)` ;
  - `avertissements` : `list[str]` ;
  - `candidats` : `list` ;
  - `fichiers` : `list[str]` ;
  - `sha` : `str | None`.

  Ordre des étapes : spec, étapes 1 à 10. Le frontmatter se compose selon la précision n° 3, `derniere_maj` selon la n° 5.

- [ ] **Step 1 : tests qui échouent.** Un helper `paquet(projet, texte)` écrit le paquet dans un fichier temporaire. Le sujet `supplier-weifang` (4 Ko) sert de sujet simple.

```python
def test_finalise_ecrit_tout_et_committe(projet):
    r = finalise(projet, "services/achats/subjects/supplier-weifang", PAQUET_SIMPLE)   # discussion open + décision active + ## Quick + quick-lie order-398 + message
    assert r["statut"] == "commite" and r["sha"]
    s = projet / "services/achats/subjects/supplier-weifang"
    assert (s / "discussions/2026-11-30-x.md").is_file() and (s / "decisions/2026-11-30-y.yaml").is_file()
    fm = (s / "MEMORY.md").read_text()
    assert "+2026-11-30-x" not in fm and "2026-11-30-x" in fm and "2026-11-30-y" in fm
    assert "forging_state: actif" in fm and f"derniere_maj: {date.today()}" in fm
    assert git_log(projet)[0] == "docs: x"

def test_finalise_deux_fois_donne_noop(projet): ...      # second appel, même paquet → statut "noop", aucun nouveau commit
def test_discussion_close_hors_open_discussions(projet): ...
def test_sans_capacite_links_quick_lie_ignore_avec_avertissement(projet): ...
def test_push_refuse_garde_le_commit(projet): ...         # remote supprimé → statut "commite", avertissement push
def test_chemin_absolu_accepte(projet): ...
```

- [ ] **Step 2 :** `pytest tests/test_documente_finalise.py -q -k finalise` → échec (`invalid choice: 'finalise'`).
- [ ] **Step 3 :** implémenter `cmd_finalise`. Le paquet est validé en entier avant toute écriture. `forge_subject` est relancé après les écritures, et le résultat frais sert à la cascade et au frontmatter. Les lignes `etapes` suivent les codes A à J de l'actuel `SKILL.md`.
- [ ] **Step 4 :** `pytest tests/ -q` → tout passe.
- [ ] **Step 5 :** commit `documente : forge documente finalise — du paquet au commit en un appel (0.8.0, 3/6)`.

### Task 4: `finalise`, arrêts et relance

**Files:**
- Modify: `bin/documente_engine.py` (`cmd_finalise`)
- Test: `tests/test_documente_finalise.py`

**Interfaces:**
- Consumes : `cmd_finalise` (Task 3), `cmd_check_coherence`.

- [ ] **Step 1 : tests qui échouent.**

```python
def test_conflit_arrete_sans_rien_ecrire(projet): ...             # décision dont parameters contredit une décision active → arret "conflits", aucun fichier nouveau, aucun commit
def test_borne_arrete_avant_commit(projet): ...                   # order-398 (8,1 Ko), paquet sans section ## Détails → arret "borne", captures écrites, aucun commit
def test_borne_ne_rearrete_pas_si_details_fourni(projet): ...     # même paquet + section ## Détails → statut "commite", avertissement si over reste vrai
def test_lignes_de_pointeur_datees_n_arretent_pas(projet): ...    # MEMORY.md sous le plafond avec 10 puces « - 2026-… → decisions/… » → pas d'arret
def test_quick_lie_manquant_arrete(projet): ...                   # order-398 sans bloc quick-lie supplier-weifang → arret "quick_lies_manquants", detail = [chemin]
def test_relance_paquet_complet_saute_captures_identiques(projet): ...  # arret borne, puis relance avec + ## Détails → commite, une seule discussion
def test_meme_slug_contenu_different_refuse(projet): ...          # → ok False, code "exists", fichier d'origine intact
def test_bloc_frontmatter_applique_apres_le_patch_calcule(projet): ...  # "-2026-04-27-…" retiré de active_decisions
def test_paths_en_plus_committes(projet): ...
```

- [ ] **Step 2 :** `pytest tests/test_documente_finalise.py -q` → les nouveaux tests échouent, sur l'arrêt attendu ou le champ manquant.
- [ ] **Step 3 :** implémenter les arrêts selon la spec (étapes 2, 5 et 6, précisions n° 1, 2 et 4) : sauter les captures identiques, et appliquer le bloc `frontmatter` après le patch calculé.
- [ ] **Step 4 :** `pytest tests/ -q` → tout passe.
- [ ] **Step 5 :** commit `documente : arrêts de finalise avant commit (conflits, borne, Quick liés) et relance (0.8.0, 4/6)`.

### Task 5: équivalence avec les commandes unitaires

**Files:**
- Test: `tests/test_documente_finalise.py`

- [ ] **Step 1 : test d'équivalence.** Le même contenu, sur deux copies du `projet`, passe :
  - d'un côté par la suite de commandes unitaires du `SKILL.md` actuel (`write-capture` ×2, `patch-section`, `patch-frontmatter` avec le patch que Claude composait, `cascade-last-event`, `commit-atomic`) ;
  - de l'autre par `finalise`.

  Puis on compare les arbres, hors `.git`, en remplaçant dates et sha par des marqueurs. Trois cas :
  - `supplier-weifang` (simple) ;
  - `order-398` avec la cascade (liens) ;
  - `order-398` avec `## Détails` réduit (borne).

```python
@pytest.mark.parametrize("cas", ["simple", "liens", "borne"])
def test_finalise_equivaut_aux_commandes_unitaires(tmp_path, cas):
    assert arbre(sequence_unitaire(tmp_path / "a", cas)) == arbre(finalise_cas(tmp_path / "b", cas))
```

- [ ] **Step 2 :** `pytest tests/test_documente_finalise.py -q -k equivaut` → doit passer avec le code des Tasks 3-4. S'il échoue, c'est un écart de `finalise` à corriger, sauf s'il vient d'un choix de la spec (précisions n° 3 et n° 5) : ce choix est alors consigné dans le registre.
- [ ] **Step 3 :** commit `documente : test d'équivalence finalise ↔ commandes unitaires (0.8.0, 5/6)`.

### Task 6: `SKILL.md` en noyau et annexes, version 0.8.0

**Files:**
- Modify: `skills/documente/SKILL.md`
- Create: `skills/documente/references/phases-detaillees.md`, `references/criteres-evaluation.md`, `references/exemples.md`
- Modify: `VERSION`, `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, `README.md` (section `/documente` et table des versions)
- Test: `tests/test_documente_skill.py`

- [ ] **Step 1 : tests qui échouent.**

```python
def test_noyau_sous_le_plafond():
    assert len(SKILL.read_bytes()) <= 11_500        # ≈ 4 500 tokens (2,6 octets par token mesurés le 30/11)

def test_regles_d_execution_dans_le_noyau():
    noyau = SKILL.read_text()
    for regle in ("Aucune question", "Idempotent", "Commit atomique", "Cascade horizontale = 1 niveau strict",
                  "Préserver les sections custom", "Propagation = proposition", "options_considerees", "mktemp"):
        assert regle in noyau

def test_annexes_presentes_et_citees():
    for a in ("phases-detaillees.md", "criteres-evaluation.md", "exemples.md"):
        assert (SKILL.parent / "references" / a).is_file() and f"references/{a}" in SKILL.read_text()
```

- [ ] **Step 2 :** `pytest tests/test_documente_skill.py -q` → échec, le noyau fait 30 Ko.
- [ ] **Step 3 :** réécrire le noyau selon la spec (section « `SKILL.md` : un noyau et des annexes »), et déplacer le texte actuel des phases A à J, les critères et les exemples dans les annexes, sans les modifier. Passer à 0.8.0 partout, mettre à jour le README.
- [ ] **Step 4 :** `pytest tests/ -q` → tout passe. Puis `claude plugin details socle@rubee-labs` après `claude plugin marketplace update rubee-labs && claude plugin update socle@rubee-labs` → `documente` à 4 500 tokens au plus à l'invocation.
- [ ] **Step 5 :** commit `socle 0.8.0 : /documente en deux appels — SKILL.md noyau + annexes (6/6)`, puis push.

### Task 7: rejeu sur 3 sujets réels et bout en bout

**Files:** aucun dans le dépôt. Copie de CE dans le scratchpad (`git clone --local --no-hardlinks /Users/bhamon/git/claude-enterprise <scratchpad>/ce-copie`), sans aucune écriture dans CE.

- [ ] **Step 1 : rejeu comparé.** Dans la copie, choisir 3 sujets avec `forge documente check-memory` et `prepare` :
  - un sujet simple ;
  - un sujet avec capacité links et au moins une cible de cascade ;
  - un sujet `over`.

  Appliquer la comparaison de la Task 5 à ces sujets réels. Attendu : arbres identiques, aux marqueurs près.
- [ ] **Step 2 : bout en bout.** Dans la copie, un `/documente` sur un sujet réel en suivant le nouveau `SKILL.md`, avec une vraie capture tirée de cette conversation. Attendu :
  - 2 appels d'outils sans arrêt, ou 3 avec un arrêt ;
  - diff du `MEMORY.md` montré à Benjamin.
- [ ] **Step 3 :** consigner les résultats dans le registre.
