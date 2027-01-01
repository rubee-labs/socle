---
name: documente
description: >-
  When the user asks to document a subject (decision, discussion, or session
  outcome) OR to re-synthesize a subject after new external events. Single
  orchestrator entry point for the subject pool: any folder with a MEMORY.md is
  a subject; creates or converts silently, never asks a question, captures the
  discussion and decision of the conversation, regenerates the MEMORY.md,
  propagates to linked_subjects (1 level). Two tool calls: `forge documente
  prepare`, then one paquet passed to `forge documente finalise`. Optional
  --type argument for skills callers. Trigger on "documente", "enregistre la
  décision", "sauvegarde", "log la décision", "mets à jour le memoire",
  "re-synthétise", "compile le subject".
type_anthropic: 4
visibilite: entreprise
auteur: Benjamin
date_creation: 2026-03-31
version: 5.0
tags: [documentation, decision, discussion, memory, subject-pool, forge, orchestrator, workflow]
effort: medium
outils_requis: []
securite_externe: false
---

# Documente

## Objectif

Point d'entrée unique du subject pool. Tout dossier qui a un `MEMORY.md` est un subject : son type vient de l'en-tête, sinon de `type_by_path`, sinon de Claude. `/documente` capture la discussion et la décision de la conversation, réécrit le `MEMORY.md` (Quick, doctrine, décisions, règles, détails) et propage aux sujets liés. Il tourne aussi en fin de cycle d'agents autonomes, qui ne peuvent pas répondre.

**Deux appels** (0.8.0) : `prepare`, puis un paquet donné à `finalise`. Python fait, Claude juge : Claude rédige, Python écrit, contrôle et committe.

## Argument

`/documente [<subject-path>] [--type <type>]`. Sans chemin, Claude choisit seul le dossier d'après la conversation : le dossier d'un fichier identifiable (skill, outil, agent), le subject existant d'un objet métier (`forge documente list-subjects`), sinon un nouveau dossier nommé selon le `name_pattern` du type.

## Quand utiliser

Après une décision ou une discussion aboutie ; après qu'un flux a ajouté un event à un subject ; pour rafraîchir la vue d'un subject ; quand Claude détecte un signal de décision.

## Gotchas

- **Aucune question** pour nommer, typer ou classer : jamais d'`AskUserQuestion`. Seul un arrêt `conflits` va à l'utilisateur.
- **Capacités du type** (`prepare.capabilities`) : sans `links`, pas de cascade ni de `quick-lie` ; sans `events`, pas de `last_event`.
- **Pas de décision si la discussion n'est pas aboutie** : discussion seule, `status: open`.
- **Une décision porte ses options écartées et sa preuve** : clés `options_considerees` (liste `{option, retenue, raison}`) et `confirmation` (`{preuve, echeance}`) à la racine du corps YAML. Sinon `finalise` avertit ; compléter si la conversation le permet.
- **Préserver les sections custom** du `## Détails` (`### Notes libres`, `### Stress tests à prévoir`, sections versées par une conversion), sauf les sous-sections de journal (titre qui commence par une date, ou `### Décision du …`, `### Exécution du …`, `### Checkpoint du …`, `### Bilan du …`).
- **Balises `okf-links`** : `<!-- okf-links:start -->` et `<!-- okf-links:end -->` encadrent `## Liens` ; une section qui les contient les garde telles quelles (sinon `finalise` refuse : `okf_links`).
- **Décision échue** : si une alerte `decision_echue` est visible sur le subject, proposer de rendre le verdict (`confirmation.verdict: {date, resultat, note}` dans le fichier de la décision, passé en `--paths-en-plus`) dans la même invocation.
- **Cascade horizontale = 1 niveau strict** : sur un sujet lié, seul son `## Quick` est réécrit, jamais son `## Détails`.
- **Aucune transition d'état automatique** : `actif → archived` et retour seulement à la demande de l'utilisateur. `finalise` normalise seul un `forging_state` legacy (`seed`, `tentative`…) en `actif`.
- **Idempotent** : sans nouvel input, aucune section n'est réécrite ; `finalise` rend `noop`.
- **Commit atomique** : `finalise` committe en un seul commit tout ce qu'il a écrit (captures, MEMORY.md, rapports, sujets liés, `--paths-en-plus`).
- **Propagation = proposition** : les exécutants impactés (`candidats`) sont proposés à l'utilisateur, jamais modifiés sans validation.
- **Faits (0.9.0)** : un fait nouveau (un IBAN, un contact, un délai) va dans un bloc `@@@ fait <slug>`, jamais dans une section seule. `finalise` l'écrit dans `events/` et marque « remplacé par » le fait qu'il remplace. Dans les sections, ne citer que les faits en vigueur (`prepare.faits.en_vigueur`) ; `## Faits en vigueur` est écrite par `finalise`, jamais par le paquet.
- **Verrou (0.9.0)** : `finalise` tient seul le verrou de régénération du MEMORY.md (bureau dans un passage, clone ailleurs) ; rien à faire, sauf relancer après un arrêt `verrou`.
- **Paquet unique par invocation** : `mktemp` (suffixe `XXXXXX` en fin de nom, syntaxe BSD), sinon deux `/documente` parallèles s'écrasent.

## Workflow

### Appel 1 — préparer

```bash
forge documente prepare <subject-path>
```

- `needs_creation` ou `needs_conversion` : type = `prepare.type`, sinon le plus juste parmi `known_types` ; nom = `default_name` ou `name_pattern`. Puis `forge documente convert <path> --type <type> [--name <nom>]` (ou `/subject-create` si le type a un `TEMPLATE.md` et que le dossier est neuf), et refaire `prepare`.
- `is_subject` : la sortie contient `forge_result` (état, events, décisions et discussions actives), `edges`, `memoire` (taille, `over`, titres datés), `sections` (texte actuel du MEMORY.md) et `cascade_quick` (Quick actuel de chaque sujet lié). Rien d'autre à lire.
- Sujet qui a des faits : `faits` (`en_vigueur`, `remplaces`, `contradictions`, `cites_dans_memory` : valeurs remplacées encore citées, à réécrire).

### Rédiger (Claude)

1. **Capture** : décision tranchée (l'utilisateur a validé un choix) → discussion + décision ; échange non tranché → discussion seule ; rien → pas de capture.
2. **Sections**, à partir de `forge_result`, des `sections` actuelles et de la capture :
   - `## Quick` : moins de 100 mots, factuel. Avec `links`, une ligne `Liens forts : <relation> <slug> ; …` tirée des `edges`.
   - `## Doctrine en vigueur` : une ligne par règle.
   - `## Décisions actives` : 10 au plus, en pointeurs vers `decisions/`.
   - `## Règles apprises`.
   - `## Détails` : contexte et paramètres en cours, sections custom préservées. Ne le réécrire que s'il change ou si la borne l'exige.
   - Ne mettre dans le paquet que les sections qui changent.
3. **Borne (F.3)**, si `memoire.over` ou des titres datés : chaque sous-section datée déjà présente dans `decisions/` ou `discussions/` devient une ligne `- AAAA-MM-JJ — <objet> → decisions/<fichier>` ; le reste part tel quel dans un bloc `rapport`, puis pointeur. Rien n'est perdu, rien n'est demandé.
4. **Sujets liés** (`links`) : pour chaque entrée de `cascade_quick`, un nouveau `## Quick` qui tient compte de la décision.

### Appel 2 — paquet et finalise

```bash
P=$(mktemp /tmp/documente-paquet.XXXXXX) && cat > "$P" <<'EOF'
@@@ discussion AAAA-MM-JJ-<slug>
frontmatter: {"date": "AAAA-MM-JJ", "type": "discussion", "produced_by": "human_and_claude", "participants": ["<prénom>", "claude"], "status": "open|closed", "resulting_decision": "<slug>|null"}
<cheminement, alternatives, conclusion>
@@@ decision AAAA-MM-JJ-<slug>
frontmatter: {"date": "AAAA-MM-JJ", "type": "decision", "produced_by": "human", "decided_by": "<prénom>", "parameters": {...}, "upstream_discussions": ["<slug>"], "status": "active"}
<corps YAML avec options_considerees et confirmation>
@@@ section ## Quick
<texte>
@@@ quick-lie <chemin du sujet lié>
<nouveau Quick>
@@@ rapport AAAA-MM-JJ-<slug>
<contenu recopié tel quel>
@@@ fait AAAA-MM-JJ-<slug>
frontmatter: {"date": "AAAA-MM-JJ", "cle": "iban", "valeur": "<valeur sur une ligne>", "source": "<d'où il vient>"}
<une ligne de contexte>
@@@ frontmatter
{"active_decisions": ["-<slug archivé>"]}
@@@ message
docs(<sujet>): <objet court>
EOF
forge documente finalise <subject-path> --paquet "$P" --push; rm -f "$P"
```

Chaque bloc est facultatif ; un bloc s'ouvre sur une ligne `@@@ <type>` en colonne 0. `finalise` compose seul le frontmatter : `last_event`, discussions ouvertes, décisions actives, normalisation, `derniere_maj`. Le bloc `frontmatter` ne sert qu'aux retraits et ajustements décidés.

### Arrêts (rien n'est committé)

- **`conflits`** : la décision contredit une décision active (`arret.detail`). Montrer le conflit à l'utilisateur : archiver l'ancienne (`Edit` de son fichier, bloc `frontmatter` avec `-<slug>`, chemin passé en `--paths-en-plus`), modifier la nouvelle, ou annuler. Puis relancer.
- **`borne`** : faire la F.3 et relancer avec le **paquet complet**, plus le `## Détails` réduit et les `rapport`. Les captures déjà écrites et identiques sont sautées, puis committées.
- **`quick_lies_manquants`** : ajouter les blocs `quick-lie` des chemins listés et relancer avec le paquet complet.
- **`fait_remplace_cite`** : une section cite encore la valeur d'un fait remplacé (`arret.detail` : le fait, sa valeur, les sections). Réécrire ces sections sans elle et relancer avec le paquet complet.
- **`verrou`** : un autre agent régénère ce MEMORY.md (ou la porte du bureau ne répond pas). Relancer `finalise` plus tard, paquet inchangé. **`synchro`** : la remise à jour de l'origine sous le verrou a échoué (conflit) ; la régler, puis relancer.
- `ok: false` avec `paquet_invalide`, `okf_links` ou `exists` (slug déjà committé avec un autre contenu) : rien n'est écrit ; corriger le paquet (nouveau slug pour `exists`). Une capture non committée d'un passage précédent est simplement remplacée.
- `ok: false` avec `erreur_interne` ou une erreur git : l'état peut être partiel ; lire l'erreur, corriger, relancer le paquet complet.

### Après finalise

- Afficher une seule ligne : `✓ /documente terminé — <n> fichiers, <sha court>` (`noop` : « rien à re-synthétiser »). Ne pas afficher les lignes `etapes` (`▸ …`) : elles servent au débogage, pas à l'utilisateur.
- `avertissements` : les lister avec `⚠️` (MADR manquant, lien non résolu, type à enrichir, borne encore dépassée, push en échec).
- `faits.contradictions` : un fait nouveau contredit un fait en vigueur plus récent, rien n'est marqué. Le dire, et l'écrire dans la trace du passage (agent autonome) : c'est un conflit à trancher par qui connaît la source.
- `candidats` (skills, agents, configs au-dessus du subject) : juger lesquels la décision touche et **proposer** les modifications, sans les faire.
- Suggérer, sans rien lancer, `/skillify` si un workflow répété mérite un skill, `/cross-modal-review` si la synthèse va servir de référence durable.

## Annexes

À ne pas lire pendant un run normal. Pour la maintenance ou l'usage manuel des commandes unitaires (`write-capture`, `patch-section`, `patch-frontmatter`, `cascade-last-event`, `commit-atomic`…) :

- `references/phases-detaillees.md` : les phases A à J du déroulé 0.7 ;
- `references/criteres-evaluation.md` : critères d'évaluation du skill ;
- `references/exemples.md` : exemples commentés.
