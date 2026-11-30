# `/documente` en trois appels — design

Approche validée par Benjamin le 30/11/2026 (option B, « Ça ne va pas diminuer les capacités de mémoire de SOCLE ? », puis « ok » sur deux garde-fous : arrêt avant commit dès qu'il faut juger, rejeu comparé sur 3 sujets réels). Périmètre : le plugin SOCLE. La copie embarquée chez Equipstore (0.5.0) est hors périmètre.

## Pourquoi

Mesure du 30/11 sur les sessions CE du 16 au 30/11 (`skills/documente/discussions/2026-11-30-cout-en-tokens-de-socle.md`) :

- 155 invocations de `/documente`, **7,1 appels à Claude par invocation** en moyenne (médiane 6, 90e centile 13) ;
- **209 k tokens de contexte** en médiane à chacun de ces appels ;
- 12 400 tokens de `SKILL.md` chargés à chaque invocation (`claude plugin details socle@rubee-labs`), dont 3,4 Ko de critères d'évaluation et 1,7 Ko d'exemples inutiles à l'exécution ;
- `/documente` pèse 2,9 % du coût de la période, plus son résidu relu ensuite.

Chaque appel relit tout le contexte. Le levier principal est donc le nombre d'appels ; la taille du texte vient en second.

Les phases mécaniques sont déjà en Python (`prepare`, `forge engine`, `autolink extract`, `check-coherence`, `write-capture`, `patch-section`, `check-memory`, `patch-frontmatter`, `cascade-last-event`, `scan-impacted`, `commit-atomic`). Claude les lance une par une, et compose lui-même les arguments de plusieurs d'entre elles.

## Objectifs, non-objectifs, anti-objectifs

**Objectifs** :

- 2 appels à Claude dans le cas courant (préparer, puis écrire et finaliser), 3 ou 4 quand il faut juger ;
- `SKILL.md` chargé à 4 500 tokens au plus ;
- mêmes fichiers produits qu'aujourd'hui, à contenu rédigé égal.

**Non-objectifs** :

- la fréquence de `/documente` (doctrine post-bloc) ;
- la copie Equipstore ;
- ce que `/documente` écrit et décide ;
- la suppression des commandes unitaires, qui restent pour l'usage manuel, les autres skills et la copie Equipstore.

**Anti-objectifs** :

- Python qui prend une décision que Claude prenait ;
- un commit fait alors qu'une étape demande un jugement ;
- une règle d'exécution qui n'est plus sous les yeux de Claude pendant le run.

## Approches

1. **Alléger seulement `SKILL.md`** : environ 8 000 tokens gagnés par invocation, mais les 7 appels restent. Écartée seule, car elle ne traite que le petit poste.
2. **Alléger, et regrouper les phases mécaniques derrière une commande `finalise`** (retenue) : environ 4 à 5 appels de moins par invocation, en plus du gain de l'approche 1.
3. **Confier `/documente` à un sous-agent léger** : écartée. Elle obligerait à transmettre la conversation pour la capture, la rédaction perdrait en qualité, et les sous-agents pèsent déjà 35 % du coût.

## Design

### Frontière

Python fait, Claude juge. Restent à Claude :

- la capture (discussion et décision) ;
- la rédaction des sections du `MEMORY.md` ;
- la borne F.3 : quels passages datés deviennent des pointeurs et lesquels partent dans `rapports/` ;
- le Quick des sujets liés ;
- le jugement des exécutants impactés ;
- le choix du type et du nom lors d'une création.

Tout le reste est enchaîné par Python, sans rien décider de nouveau.

### Appel 1 : `forge documente prepare <path>` enrichi

Quand `is_subject` est vrai, la sortie actuelle reçoit en plus :

- `forge_result` : la sortie de `forge engine` ;
- `edges` : `autolink extract`, avec la capacité links ;
- `memoire` : le diagnostic de `check-memory` (taille, titres datés, lignes de journal, `over`) ;
- `sections` : le texte actuel des sections du `MEMORY.md` (`## Quick`, `## Doctrine en vigueur`, `## Décisions actives`, `## Règles apprises`, `## Détails`) ;
- `cascade_quick` : le `## Quick` actuel de chaque sujet lié à mettre à jour, avec son chemin.

Claude a ainsi tout ce qu'il faut pour rédiger sans lancer `Read`.

Création et conversion (phase B) ne changent pas : `convert` (ou `/subject-create`) puis un nouveau `prepare`. Ce cas est rare.

### Appel 2 : un paquet, puis `forge documente finalise`

Claude écrit un seul fichier paquet (heredoc dans le même appel Bash), puis lance :

```bash
P=$(mktemp /tmp/documente-paquet.XXXXXX) && cat > "$P" <<'EOF'
...blocs...
EOF
forge documente finalise <path> --paquet "$P" --push; rm -f "$P"
```

**Format du paquet.** Une suite de blocs ; chaque bloc commence par une ligne d'en-tête qui démarre par `@@@`, et son corps va jusqu'au bloc suivant :

- `@@@ discussion <slug>`, puis une ligne `frontmatter: {json}`, puis le corps ;
- `@@@ decision <slug>`, puis une ligne `frontmatter: {json}`, puis le corps YAML ;
- `@@@ section ## <Titre>`, puis le corps de la section ;
- `@@@ quick-lie <chemin du sujet lié>`, puis le nouveau `## Quick` ;
- `@@@ rapport <slug>`, puis le contenu recopié tel quel (F.3) ;
- `@@@ message`, puis le message de commit.

Un paquet mal formé (en-tête inconnu, JSON invalide, slug vide) rend `ok: false` sans rien écrire.

**Étapes de `finalise`, dans l'ordre, avec ses arrêts.** Un arrêt rend `statut: "arret"` et ne committe rien.

1. Paquet analysé et validé en entier avant toute écriture.
2. Si le paquet contient une décision : `check-coherence`. En cas de conflit, arrêt `conflits` avant toute écriture : Benjamin tranche.
3. `write-capture` des discussions et décisions. Une capture déjà présente avec un contenu identique est sautée, pour qu'on puisse relancer après un arrêt. Un même slug avec un contenu différent rend `ok: false`, comme aujourd'hui (`code: exists`). Les avertissements MADR sont remontés.
4. `patch-section` de chaque bloc `section`, puis écriture des blocs `rapport` dans `rapports/`.
5. `check-memory`. Si `over` est vrai ou s'il reste des titres datés ou des lignes de journal, arrêt `borne` avec le diagnostic : Claude fait la F.3 et relance avec un paquet qui ne contient que le nouveau `## Détails` et les `rapport`.
6. Cascade, avec la capacité links : `cascade-last-event` pour chaque cible de `forge_result.cascade`, puis le `## Quick` de chaque bloc `quick-lie`. Une cible sans bloc `quick-lie` donne un arrêt `quick_lies_manquants`, avec la liste.
7. `patch-frontmatter`, composé par Python à partir de ce que `finalise` vient d'écrire et de `forge_result` : `last_event`, `+slug` des discussions et décisions écrites, normalisation d'un `forging_state` legacy. Aujourd'hui, c'est Claude qui composait ce patch.
8. `autolink extract` de validation : avertissements remontés, sans arrêt.
9. `scan-impacted` : candidats remontés, sans arrêt. Claude les juge dans sa réponse et propose ; rien n'est modifié sans validation, comme aujourd'hui.
10. `commit-atomic` de tous les chemins écrits par `finalise` (et par `convert` dans la même invocation, passés par `--paths-en-plus`), avec le message du paquet, puis push si `--push`. `noop` donne `statut: "noop"` (rien à re-synthétiser).

**Sortie** : JSON `{ok, version, statut, arret?, etapes, avertissements, candidats, fichiers, sha?}`.

- `etapes` : les lignes `▸ <code> <phase> (<info>)` du format actuel, que Claude affiche telles quelles après l'appel, suivies du récap `✓ /documente terminé — …`.
- `arret` : `{raison, detail}`.

### `SKILL.md` : un noyau et des annexes

**Noyau** (4 500 tokens au plus) :

- objectif en 5 lignes ;
- argument, et quand utiliser ;
- **toutes les règles qui servent pendant l'exécution** : la section Gotchas entière, moins ce qui ne concerne que les commandes unitaires ;
- workflow en deux appels ;
- format du paquet ;
- conduite à tenir pour chaque arrêt ;
- règles de rédaction des sections (F.2 et F.3) ;
- affichage, récap et hints post-commit.

**Annexes** dans `skills/documente/references/` :

- `phases-detaillees.md` : le texte actuel des phases A à J, pour la maintenance et l'usage manuel des commandes unitaires ;
- `criteres-evaluation.md` ;
- `exemples.md`.

Le noyau dit quand lire une annexe : jamais pendant un run normal.

## Validation

1. **Tests unitaires** de `finalise` dans `tests/test_documente_engine.py` :
   - chaque arrêt (`conflits`, `borne`, `quick_lies_manquants`) ;
   - relance après un arrêt ;
   - idempotence : un second `finalise` sans nouveau contenu donne `noop` ;
   - paquet mal formé : rien n'est écrit ;
   - frontmatter composé correctement : `last_event`, `+slug`, normalisation legacy.
2. **Équivalence** : sur des sujets de test (simple, avec liens, au-dessus de la borne), les mêmes contenus passés par la suite de commandes unitaires d'un côté et par `finalise` de l'autre donnent des fichiers identiques, aux dates et au sha près.
3. **Rejeu sur 3 sujets réels de CE**, dans une copie hors du dépôt (aucune écriture dans CE) :
   - un sujet simple ;
   - un sujet avec des liens ;
   - un sujet au-dessus du plafond de 8 Ko.

   Même comparaison qu'au point 2, mais sur des données réelles.
4. **Un `/documente` de bout en bout avec le nouveau `SKILL.md`**, sur une copie d'un sujet réel. On compte les appels (2 attendus sans arrêt) et on montre le diff du `MEMORY.md` à Benjamin.
5. **Taille** : `claude plugin details socle@rubee-labs` donne `documente` à 4 500 tokens au plus à l'invocation.
6. **Suite** : `pytest tests/` reste verte.

## Précisions après la vérification constructeur (choix de Claude, 30/11)

1. **Le paquet est toujours complet.** Après un arrêt, Claude relance avec le paquet entier, corrigé : captures, sections, `quick-lie`, message. `finalise` ne garde aucun état entre deux appels ; les captures identiques sont sautées (étape 3).
2. **Critère de l'arrêt `borne`** :
   - l'arrêt se déclenche si `over` est vrai ou si `journal_headings` n'est pas vide, mais **jamais sur les seules `journal_lines`**, car les pointeurs datés que la F.3 écrit sont légitimes ;
   - il ne se déclenche pas si le paquet contient déjà un bloc `section ## Détails` : Claude a déjà fait la F.3, un `over` restant est annoncé dans le récap, comme aujourd'hui, sans boucle ;
   - `check-memory` n'est pas modifié.
3. **Frontmatter** :
   - Python compose le patch :
     - `last_event` ;
     - `+slug` d'une discussion écrite avec `status: open` (une discussion `closed` n'entre pas dans `open_discussions`) ;
     - `+slug` d'une décision écrite avec `status: active` ;
     - la normalisation d'un `forging_state` legacy.
   - Un bloc facultatif `@@@ frontmatter`, suivi d'un JSON au format de `patch-frontmatter`, est appliqué ensuite. Il porte les retraits (`-slug`) et les ajustements décidés par Claude ou Benjamin : décision archivée après un arrêt `conflits`, discussion close.
   - L'archivage d'une ancienne décision (son fichier `decisions/…yaml`) reste un `Edit` de Claude après le choix de Benjamin, comme aujourd'hui. Ce chemin est passé à `--paths-en-plus` pour être committé.
   - `check-coherence` reçoit `frontmatter.parameters` du bloc décision, comme aujourd'hui `--decision-yaml`.
4. **Fraîcheur de `forge_result`** :
   - celui de `prepare` sert à la rédaction ; Claude connaît la capture qu'il écrit dans le même paquet ;
   - `finalise` relance `forge engine` après les écritures (étapes 3-4) et utilise ce résultat frais pour la cascade (étape 6) et le frontmatter (étape 7) ;
   - les cibles de cascade sont celles du résultat frais. `prepare.cascade_quick` les annonce d'avance, et une cible absente du paquet ne fait arrêter que si l'ensemble des liens a changé entre-temps ;
   - un Quick soumis à l'identique est accepté, sans écriture.
5. **`derniere_maj`** : `finalise` la met à jour seulement si le `MEMORY.md` du sujet change réellement, que ce soit une section, le frontmatter ou une capture qui le fait bouger. Un run sans changement reste `noop`, et le hook Stop est satisfait dès qu'il y a eu du travail.

## Laissé au constructeur

- La syntaxe exacte du paquet, si `@@@` gêne en pratique : la règle est « une ligne d'en-tête reconnaissable, un corps libre ».
- L'organisation interne du code : `finalise` réutilise les fonctions des commandes unitaires, sans dupliquer leur logique.
- La version : SOCLE 0.8.0, puisque le flux du skill change. README et table des versions à jour.
