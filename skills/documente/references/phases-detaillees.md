# /documente — phases détaillées A à J (annexe)

Déplacé tel quel du SKILL.md 0.7 lors du passage en 0.8.0 (/documente en deux appels). À ne pas lire pendant un run normal : `prepare` puis `finalise` font ces étapes. Sert à la maintenance et à l'usage manuel des commandes unitaires, qui restent disponibles.

## Communication en temps réel (v2.5)

**Abandonné en 0.8.4 (03/12/2026)** : les lignes `▸` ne s'affichent plus, seul le récap final `✓ /documente terminé` reste (jugées « très perturbantes » par Benjamin). La suite est conservée pour l'historique.

**Règle : émettre une ligne de status AVANT chaque phase**, pas après. Benjamin a besoin de voir où ça en est sans attendre la fin (sinon `/documente` est une boîte noire de 30-60s).

Format strict, une seule ligne par phase :
```
▸ <code> <nom-phase>  (<info brève — état parsé, count, ou décision prise>)
```

Codes par phase (subject pool) :
- `▸ A prepare` — résultat de `prepare` (subject pool oui/non, exists oui/non)
- `▸ B convert` — type retenu et sa source (en-tête / `type_by_path` / Claude), nom, action (`converted` / `created`) — jamais de question
- `▸ C capture` — décision tranchée détectée / discussion seule / rien à capturer
- `▸ D write-capture` — fichiers écrits (`1 discussion`, `1 discussion + 1 décision`, ou `skip`)
- `▸ E forge_engine` — `current_state`, transitions appliquées, count events
- `▸ F quick+détails` — count mots Quick, sections custom préservées
- `▸ G patch-frontmatter` — patches appliqués (last_event, +decision, normalisation forging_state)
- `▸ H cascade` — count linked_subjects traités (ou « aucun »)
- `▸ I scan-impacted` — count candidats / count pertinents proposés
- `▸ J commit+push` — count fichiers, succès push


**Ne pas afficher si phase skip** (ex: pas de cascade, aucune décision capturée). Préférer un silence à un `▸ X skip` redondant.

**Récap final obligatoire** après Phase J : 1 ligne `✓ /documente terminé — <count phases> phases, <count fichiers> fichiers, <commit-sha-court>`.

## Workflow (unique depuis 0.7.0, via `forge documente`)

Toutes les phases déterministes sont déléguées au binaire `forge documente` (engine Python du plugin socle). Le LLM intervient uniquement pour : capture conversationnelle (Phase C), rédaction du contenu narratif des captures (Phase D body), synthèse Quick/Détails (Phase F), jugement de pertinence des fichiers impactés (Phase I).

Convention CLI : chaque commande retourne un JSON sur stdout au format `{"ok": true|false, "version": 1, ...}`. Le skill teste `ok` du JSON, pas l'exit code.

### Phase A — Préparer le contexte (Python)

```bash
forge documente prepare <subject-path>
```

Parser le JSON retourné :
- `needs_creation: true` ou `needs_conversion: true` → **Phase B**.
- `is_subject: true` → **Phase C**.

Garder `capabilities` pour la suite : chaque phase marquée « (capacité X) » n'est exécutée que si X y figure.

### Phase B — Création ou conversion (Python, sans question)

1. Type : `prepare.type`, sinon (`type_source: claude`) le type le plus juste parmi `prepare.known_types`, choisi par Claude d'après le contenu du dossier.
2. Nom : `prepare.default_name` pour un dossier existant ; pour un nouveau dossier, appliquer `prepare.name_pattern` (ou, à défaut, un slug kebab-case court tiré du contexte).
3. Si le type a un `TEMPLATE.md` à côté de son `REFERENCE.md` et que le dossier est neuf → `/subject-create <type> <name>` (Skill tool, silencieux). Sinon :

```bash
forge documente convert <path> --type <type> [--name <name>]
```

4. Repasser par Phase A (`is_subject: true` attendu), puis Phase C. Une conversion est committée avec le reste du bloc en Phase J.

### Phase C — Capture conversation (LLM, irréductible)

Examiner la conversation récente. Trois cas :
- **Décision tranchée détectée** (Benjamin a clairement validé un choix) → préparer body discussion + body decision (rédaction LLM)
- **Discussion en cours détectée** (échange enregistré mais pas encore tranché) → préparer body discussion seul (`status: open`)
- **Rien à capturer** (invocation post-/control-tower juste pour re-synth) → skip à **Phase E**

Pour chaque body, écrire le contenu narratif dans un fichier temporaire UNIQUE par invocation (utiliser `mktemp` pour éviter race condition entre 2 `/documente` parallèles — sinon le 2ᵉ écraserait le body du 1er) :

```bash
DOC_BODY=$(mktemp /tmp/documente-discussion-body.XXXXXX)
cat > "$DOC_BODY" << 'EOF'
[Contenu narratif rédigé par le LLM : cheminement, alternatives, conclusion]
EOF
# Garder $DOC_BODY en mémoire pour Phase D, ou le passer directement
```

Si la phase produit une décision, vérifier la cohérence avec les décisions actives :

```bash
forge documente check-coherence <subject-path> \
  --decision-yaml '{"<param>": <value>, ...}'
```

Si `conflicts` non-vide → alerter Benjamin avant de poursuivre Phase D (il décide d'archiver l'ancienne décision, de modifier la nouvelle, ou d'annuler).

### Phase D — Écrire les captures (Python)

```bash
# Discussion ($DOC_BODY = fichier temp unique créé en Phase C)
forge documente write-capture <subject-path> \
  --kind discussion --slug YYYY-MM-DD-<slug> \
  --body-file "$DOC_BODY" \
  --frontmatter '{"date": "YYYY-MM-DD", "type": "discussion", "produced_by": "human_and_claude", "participants": ["<prénom>", "claude"], "status": "open|closed", "resulting_decision": "<slug-or-null>"}'

# Decision (si applicable — créer DOC_DECISION via mktemp aussi)
DOC_DECISION=$(mktemp /tmp/documente-decision-body.XXXXXX)
cat > "$DOC_DECISION" << 'EOF'
[Contenu YAML/markdown du body décision]
EOF

forge documente write-capture <subject-path> \
  --kind decision --slug YYYY-MM-DD-<slug> \
  --body-file "$DOC_DECISION" \
  --frontmatter '{"date": "YYYY-MM-DD", "type": "decision", "produced_by": "human", "decided_by": "benjamin", "parameters": {...}, "upstream_discussions": ["<slug>"], "status": "active"}'

# Cleanup post-écriture (les fichiers sont copiés dans le subject path par write-capture)
rm -f "$DOC_BODY" "$DOC_DECISION"
```

**Corps d'une décision — champs MADR (v2.9, décision CE 2026-09-07)** : structure YAML libre, mais deux clés attendues à la racine, modèle dans `templates/decision.body.yaml` :
- `options_considerees` : liste `{option, retenue: true|false, raison}` — les alternatives écartées et pourquoi (une décision sans alternative écartée n'est pas une décision, c'est un constat).
- `confirmation` : `{preuve, echeance}` — comment on saura qu'elle est appliquée (test, EVAL, hook, métrique, fichier attendu), jamais « on verra ». À l'échéance, le scanner alerte (`decision_echue`) tant que `confirmation.verdict: {date, resultat, note}` n'est pas écrit ou la décision archivée — si une alerte de ce type est visible en début de session sur le subject traité, proposer de rendre le verdict dans la même invocation.
`write-capture` retourne `madr_missing` + `warnings` si l'une manque : écriture acceptée, mais **afficher l'avertissement dans le récap** et compléter dans la même invocation si l'information est dans la conversation.

Le frontmatter est entièrement composé par Python (pas de risque de corruption YAML par le LLM). Si l'écriture échoue avec `code: exists`, c'est qu'un fichier du même slug existe déjà — choisir un autre slug ou archiver l'ancien.

### Phase E — Calcul d'état (Python, déjà existant)

```bash
forge engine <subject-path>
```

Stocker `forge_result` en mémoire. Vérifier `error` puis utiliser pour Phases F, G, H.

Le JSON contient : `current_state`, `current_conviction`, `last_event`, `stats`, `transition_proposal`, `events_summary`, `active_decisions_summary`, `open_discussions_summary`, `cascade`, `warnings`.

### Phase F — Régénérer Quick + Détails (LLM)

**F.1 — Extraire les typed edges (Python autolink, capacité links)**

Avant de rédiger le Quick, invoquer l'engine autolink pour récupérer les relations typées sortantes du subject (extraction déterministe, zéro LLM, basée sur les `linked_subjects` du frontmatter croisés avec `typical_linked_types` du type) :

```bash
forge autolink extract <subject-path>
```

Sortie JSON `{ok, subject_name, subject_type, edges: [{name, target_slug, target_type, target_name}, ...], warnings}`. Stocker pour Phase F.2 et Phase H.5.

**F.2 — Rédiger Quick + Détails**

À partir de `forge_result.current_state`, `events_summary`, `active_decisions_summary`, et des `edges` extraits en F.1, rédiger :

- `## Quick` (<100 mots, ton synthétique factuel). Avec la capacité links, inclure une ligne **`Liens forts`** listant les typed edges, format `<relation> <target_slug>` séparés par ` ; `. Exemple :
  ```
  Liens forts : ordered_from supplier:weifang ; contains product-line:guirlande-guinguette ; shipped_via freight-forwarder:dhl
  ```
  Si aucun edge typé n'existe (subject sans `linked_subjects`), omettre la ligne. Si seulement des edges génériques (`name: linked` faute de `typical_linked_types` enrichi), les lister quand même mais Benjamin saura que la doctrine du type mérite d'être enrichie.
- `## Doctrine en vigueur` : une ligne par règle.
- `## Décisions actives` : au plus 10, chacune en pointeur vers son fichier `decisions/`.
- `## Règles apprises`.
- `## Détails` : contexte et paramètres en cours, **préserver les sous-sections custom** (`### Notes libres`, `### Stress tests à prévoir`, sections versées par une conversion), **sauf les sous-sections de journal** — titre qui commence par une date (`### 2026-08-04 — …`) ou par un mot de journal suivi d'une date (`### Décision du …`, `### Exécution du …`, `### Checkpoint du …`, `### Bilan du …`) — traitées en F.3. Un titre thématique qui contient une date (`### Vague 3 — bench (2026-05-24)`) n'est pas un journal : il est préservé.

Écrire ces sections dans le `MEMORY.md` via `forge documente patch-section` (une section par appel) (le frontmatter sera patché en Phase G séparément). Le `## Détails` n'est **réécrit en entier** que si F.3 l'exige (`over` vrai, `journal_headings` ou `journal_lines` non vide) ou si une conversion vient d'y verser du contenu ; sinon, mise à jour ciblée des seuls passages que la session change. Sans nouvel élément, aucune section n'est réécrite (règle d'idempotence, cf. Gotchas).

**F.3 — Borne du MEMORY.md (Python pour le diagnostic, LLM pour la rédaction)** — borne commune à tous les subjects (incident 2026-10-10 : un subject à 66 Ko, 25 sections `### Décision du …` recopiées dans le `## Détails`, jamais signalé):

```bash
forge documente check-memory <subject-path>
```

Afficher `▸ F.3 check-memory (<size_kb>/<max_kb> Ko, <n> titres datés, <m> lignes de journal)`. Si `over` est vrai ou si `journal_headings` / `journal_lines` est non vide :
1. Pour chaque sous-section datée dont le contenu existe déjà dans `decisions/` ou `discussions/` (même date, même objet), la **remplacer par une ligne de pointeur** (`- AAAA-MM-JJ — <objet> → decisions/<fichier>.yaml`). Aucun contenu n'est perdu : pas de validation requise.
2. Ce qui n'existe nulle part ailleurs (exécution, checkpoint, ancien Quick, tableau d'inventaire) part **tel quel** dans `rapports/AAAA-MM-JJ-<slug>.md` (Write), puis pointeur. Aucune validation : le contenu est recopié à l'identique, rien n'est perdu (0.7.0 — `/documente` tourne sans question, y compris en fin de cycle d'agents autonomes).
3. Format borné : `## Doctrine en vigueur` (1 ligne par règle), `## Décisions actives` (**≤ 10, en pointeurs**), `## Détails` (contexte, paramètres en cours, stress tests, notes libres). Plafond `memory_max_kb` (défaut 8 Ko).
4. Écrire via `forge documente patch-section <subject-path> --section "## Détails" --body-file <f>` (préserve le reste octet pour octet) ; vérifier que les balises `<!-- okf-links:start -->` / `<!-- okf-links:end -->` qui encadrent `## Liens` sont intactes après le patch. Si `over` reste vrai, l'annoncer dans le récap.

### Phase G — Patch frontmatter (Python)

Construire le patch JSON à partir de `forge_result` :

```bash
forge documente patch-frontmatter <subject-path> \
  --patch '{
    "last_event": {"date": "...", "type": "...", "ref": "..."},
    "open_discussions": ["+<slug-discussion>"],
    "active_decisions": ["+<slug-decision>", "-<slug-archived>"],
    "forging_state": "<normalisation legacy, ou clôture/réouverture validée>"
  }'
```

Conventions de patch :
- Scalaire (`"forging_state": "tentative"`) → remplace
- Dict (`"last_event": {...}`) → remplace tout le bloc
- Liste avec `+slug` / `-slug` → append/remove (préserve les autres items)

Si `current_state_was_legacy: true` dans `forge_result` :
- Inclure `"forging_state": "<current_state>"` dans le patch (normalisation en écriture, refonte 2026-09-14 — la valeur normalisée est `actif` ou `archived`, sans changement sémantique)
- Le mentionner dans le récap (`▸ G patch-frontmatter (forging_state normalisé <legacy> → <normalisé>)`)

`transition_proposal` est toujours `null` depuis 2026-05-10 (aucune transition automatique) — une clôture `actif → archived` passe par une demande explicite de l'utilisateur, jamais par le moteur.

### Phase H — Cascade horizontale (Python pour mécanique, LLM pour Quick, capacité links)

Pour chaque entry de `forge_result.cascade` :

```bash
forge documente cascade-last-event \
  <root-subject-path> <linked-subject-path> \
  --event-ref "events/<filename> du subject <root>"
```

Puis le LLM régénère le `## Quick` du linked subject (Edit), **PAS** le `## Détails` (réservé à l'invocation directe sur ce subject).

### Phase H.5 — Validation typed graph (Python autolink, non bloquante, capacité links)

Après cascade, ré-invoquer autolink sur le subject racine pour valider la cohérence du typed graph **après** les éventuelles modifications de `linked_subjects` :

```bash
forge autolink extract <subject-path>
```

Inspecter le champ `warnings` du JSON :

- `slug "<X>" non résolu (préfixe de type inconnu)` → un `linked_subjects` pointe vers un slug dont le type ne se déduit pas. À mentionner à Benjamin (probable typo ou type futur non encore créé).
- `type cible "<X>" absent de typical_linked_types pour type "<Y>"` → un linked_subject est valide mais sa relation n'est pas déclarée dans `typical_linked_types` du type courant. Suggérer à Benjamin d'enrichir le type.

**Affichage** : si warnings, les lister dans la conversation avec un bullet `⚠️`. **Ne pas bloquer Phase J** — c'est un signal pédagogique, pas une erreur. Si zéro warning, ne rien afficher (silence positif).

### Phase I — Scanner les exécutants impactés (Python pour scan, LLM pour jugement)

```bash
forge documente scan-impacted <subject-path>
```

Le scanner remonte les parents du subject jusqu'à la racine du repo et liste tous les `SKILL.md`, `agent.yaml`, `brief.yaml`, `config.yaml` rencontrés. Le LLM lit la liste `candidates` et juge la pertinence de chaque candidat vis-à-vis de la décision capturée. Pour chaque fichier jugé pertinent, **proposer** la modification à Benjamin (ne pas modifier sans validation).

### Phase J — Commit atomique + push (Python)

```bash
forge documente commit-atomic \
  --paths "<subject-path>/MEMORY.md,<subject-path>/discussions/<file>,<subject-path>/decisions/<file>,<subject-path>/rapports/<file>,<linked1>/MEMORY.md,..." \
  --message "docs: <type> — <sujet court>

- subject racine : <subject-path>
- cascade : <linked_subjects affectés>" \
  --push
```

Si la commande retourne `noop: true` (idempotent — 2ᵉ invocation sans nouvel input) → afficher « rien à re-synthétiser », pas de commit vide.

`--paths` liste **tout** ce que le bloc a écrit : `MEMORY.md` (y compris converti en Phase B), discussion, décision, fichiers `rapports/` créés en F.3, `MEMORY.md` des subjects liés. Chemins relatifs au même dossier projet que les autres commandes (`CLAUDE_FORGE_PROJECT_DIR`, sinon la racine git) ; seuls ces chemins entrent dans le commit, même si d'autres fichiers sont indexés. Le message est committé tel quel : y mettre soi-même les trailers (Co-Authored-By…).

### Hints post-commit (suggestions humaines, non-bloquantes)

À la fin de Phase J, après le commit réussi, **suggérer à Benjamin** ces deux pistes si elles s'appliquent — sans rien exécuter automatiquement :

1. **`/skillify`** — Si la session a fait émerger un **workflow ad hoc répété** que Benjamin a exécuté à la main (suite de commandes, raisonnement reproductible, séquence de validation) qui mérite d'être réifié en skill. Détecter ce pattern revient à se poser la question : *« si je devais refaire la même chose la semaine prochaine, est-ce qu'un skill me ferait gagner du temps ? »*. Si oui, suggérer : *« Considère `/skillify <pattern>` avant la prochaine session pour éviter de refaire ce raisonnement à la main »*. Pas de déclenchement auto — Benjamin décide.

2. **`/cross-modal-review`** — Si la session s'apprête à s'appuyer durablement sur la synthèse du subject (référence pour d'autres décisions, base d'un skill, doctrine), suggérer d'invoquer `/cross-modal-review` pour vérifier que le Quick + Détails tiennent la route. Pas de déclenchement auto — pure suggestion.

Ces hints sont des signaux pédagogiques — la décision reste humaine. Le pattern Garry Tan repose volontairement sur l'humain qui dit « skillify it » plutôt que sur une détection automatique (qui produirait du bruit sur des workflows non répétés ou trop vagues).
