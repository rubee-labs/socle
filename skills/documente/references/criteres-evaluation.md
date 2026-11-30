# /documente — critères d'évaluation (annexe)

Déplacé tel quel du SKILL.md 0.7 lors du passage en 0.8.0 (/documente en deux appels). À ne pas lire pendant un run normal : `prepare` puis `finalise` font ces étapes. Sert à la maintenance et à l'usage manuel des commandes unitaires, qui restent disponibles.

## Critères d'évaluation

EVAL 1 : Bon dossier
Question: La discussion/décision est-elle créée dans le `discussions/` ou `decisions/` du dossier du subject concerné ?
Pass: Fichier au bon endroit
Fail: Au mauvais endroit ou absent

EVAL 2 : Décision si aboutie
Question: La décision a-t-elle été créée si la discussion est aboutie ?
Pass: decisions/*.yaml présent avec paramètres exacts, `options_considerees` et `confirmation` à la racine
Fail: Discussion aboutie mais pas de décision

EVAL 3 : Couche 1 invoquée (subject pool)
Question: forge_engine.py a-t-il été appelé et son JSON parsé sans erreur ?
Pass: Bash invocation + parsing OK
Fail: Saut direct de Phase D à Phase J sans appeler le moteur

EVAL 4 : Verticale complète (subject pool)
Question: Le ## Quick reflète-t-il l'état réel (events, décisions, discussions actuels) et pas une snapshot figée ?
Pass: Quick mentionne le dernier event + l'état post-transition
Fail: Quick reste sur "État: seed, conviction 0" alors que le subject a évolué

EVAL 5 : Horizontale 1 niveau (subject pool)
Question: Tous les linked_subjects résolus voient-ils leur last_event + ## Quick MAJ ?
Pass: Cascade complète sur 1 niveau, pas de récursion plus loin
Fail: Linked_subjects non touchés OU cascade récursive multi-niveau

EVAL 6 : Pas de transition d'état non validée (subject pool)
Question: le forging_state n'a-t-il changé que par normalisation legacy (→ actif/archived, signalée au récap) ou par clôture/réouverture explicitement validée par l'utilisateur ?
Pass: Comportement strict respecté
Fail: forging_state muté sans validation (hors normalisation legacy), ou normalisation silencieuse non signalée

EVAL 7 : Propagation proposée
Question: Les fichiers exécutants impactés ont-ils été identifiés et la modification proposée ?
Pass: Au moins un fichier identifié et modification proposée (ou aucun impacté documenté)
Fail: Décision impacte un exécutant évident mais aucune propagation proposée

EVAL 8 : Commit et push
Question: Le commit et push ont-ils été effectués (sauf si idempotent → diff vide) ?
Pass: Commit avec message descriptif + push réussi
Fail: Fichiers non committés

EVAL 9 : Subject Pool format
Question: Si subject pool, frontmatters étendus présents (type, produced_by, status, resulting_decision) ET MEMORY.md du subject re-synthétisé en Phases 5-6 (format unique : Quick, Doctrine en vigueur, Décisions actives, Règles apprises, Détails) ?
Pass: Format respecté
Fail: Format classique appliqué dans un contexte subject pool

EVAL 10 : Idempotent
Question: Une 2ᵉ invocation consécutive sans nouvel input produit-elle un diff vide ?
Pass: Aucun fichier modifié, pas de commit
Fail: Diff non-vide alors que rien n'a changé en amont

EVAL 11 : Zéro question (0.7.0)
Question: /documente a-t-il nommé, typé, converti ou créé le subject sans aucune AskUserQuestion ?
Pass: Type et nom fixés depuis prepare (en-tête, type_by_path, name_pattern) ou choisis par Claude, conversion faite et committée
Fail: Question posée à l'utilisateur, ou bloc arrêté faute de réponse

EVAL 12 : Création paresseuse instance (v2.1)
Question: Si le subject path n'existe pas mais le type oui, /subject-create a-t-il été invoqué silencieusement (0 intervention utilisateur) ?
Pass: Subject créé sans prompt sur linked_subjects, valeurs par défaut appliquées
Fail: Prompt utilisateur affiché alors que c'est un appel automatique depuis /documente
