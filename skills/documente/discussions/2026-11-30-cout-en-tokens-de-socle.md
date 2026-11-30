# Coût en tokens de SOCLE, mesuré sur les sessions de Benjamin (16 au 30/11/2026)

## Pourquoi

Romane Lance (Equipstore) bute sur son quota Claude. Son rapport du 27/11 (`equipstore-ia-entreprise/utilisateurs/romane-lance/conso-claude/`) attribue 32,3 % des tokens au « socle » et 14,6 % aux « fins de bloc ». Benjamin : « Tu n'as qu'à analyser mon propre SOCLE pour voir d'où vient le souci et comment l'optimiser. »

## Méthode

- Journaux `~/.claude/projects/-Users-bhamon-git-claude-enterprise` du 16 au 30/11 : 249 sessions principales, 441 sous-agents, appels dédoublonnés par identifiant de message.
- Coût équivalent API aux tarifs publiés (par million de tokens, Opus 5.5 : entrée 4 $, écriture en cache 1 h 8 $, relecture en cache 0,20 $, sortie 20 $ ; Sonnet 5.5 à moitié prix, relecture 0,10 $).
- Composition de l'ouverture : lignes `api-request-shape` et `api-request-blob` du transcript, qui contiennent la requête exacte envoyée. Conversion caractères → tokens calée sur le premier appel mesuré (86 314 tokens pour 222 000 caractères, soit 2,6 caractères par token ; estimation, le ratio varie entre JSON et français).
- Blocages du hook Stop : journal `.git/socle/post_bloc_hook.log`, croisé avec les fichiers écrits par chaque session (Write, Edit, chemins cités dans ses commandes Bash).
- Scripts : scratchpad de la session `31059f3f` (`conso-socle/analyse.py`, `couts.py`, `blocages.py`, `cache.py`).

## Le « socle » du rapport de Romane n'est pas le plugin SOCLE

Son script appelle « socle » le contexte du premier appel de chaque session, relu à chaque appel suivant. Ouverture d'une session CE du 13/11 (86 k tokens) :

| Élément | Caractères | Tokens estimés |
|---|---|---|
| Schémas des outils intégrés (dont Artifact 37 000) | 79 900 | 31 000 (Artifact 14 400) |
| Liste des skills | 30 700 | 11 900 |
| Liste des outils différés | 25 800 | 10 000 |
| MEMORY.md de l'auto-mémoire | 20 200 | 7 900 |
| Prompt système Claude Code | 13 400 | 5 200 |
| CLAUDE.md global | 11 300 | 4 400 |
| Instructions des serveurs MCP | 10 900 | 4 300 |
| Hook superpowers et nommage de session | 6 900 | 2 700 |
| Types d'agents | 6 600 | 2 600 |
| CLAUDE.md de CE | 4 300 | 1 700 |
| **Règle post-bloc de SOCLE** | 3 200 | **1 200** |
| Aperçu du health-check | 2 300 | 900 |

SOCLE pèse 1,5 % de l'ouverture.

## Où part l'argent (≈ 3 150 $ équivalent API sur 15 jours, dépôt CE seul)

Par origine :

- travail en session principale : 60 % ;
- sous-agents : 35 %, presque tout en `general-purpose` sur Opus (implémenteurs et relecteurs des plans superpowers : « Implement Task 9 », « Vague de correction », etc.) ;
- tours `/documente` : 2,9 % ;
- tours relancés par le hook Stop : 2,1 %.

Par nature (les deux découpages se recoupent) :

- relectures en cache : 45 % ;
- écritures en cache : 35 %, dont 12 % de réécritures complètes : 123 compactions, 110 reprises après plus d'une heure de pause (cache expiré) ;
- sorties, réflexion comprise : 21 %.

En tokens bruts, les relectures font 58 % du total, mais seulement 19 % du coût : une relecture coûte 1/20 d'une entrée et 1/100 d'une sortie. Anthropic ne publie pas la formule du quota d'abonnement ; les deux lectures encadrent la réalité.

## Ce que coûte SOCLE

5 % du coût (13 % des tokens bruts), en deux postes.

**Hook Stop** : 311 blocages dans 54 sessions, jusqu'à 49 dans une seule session.

- 71 % sont des faux positifs : aucun des fichiers signalés n'a été écrit par la session bloquée. Le hook retient tout fichier de `git status` dont la date de modification est postérieure au début de la session, ce qui inclut les fichiers des autres sessions ouvertes sur le dépôt. Le garde-fou « même ensemble de fichiers → silence » ne tient pas quand l'ensemble grossit.
- 14 % sont mixtes : une partie des fichiers vient de la session.
- 8 % sont de vrais oublis.
- 7 % relèvent d'autres causes : travail hors dépôt, plafond de MEMORY.md.

**`/documente`** : 309 invocations dans 68 sessions, soit 4,5 par session qui l'utilise.

- Chaque invocation recharge `SKILL.md` : 30 Ko, environ 12 000 tokens, qui restent ensuite dans le contexte jusqu'à la compaction.
- Le skill demande de lire tous les sous-fichiers du subject.

## Pistes (non tranchées au 30/11)

1. **Hook Stop** : ne retenir que les fichiers écrits par la session. Le hook lit déjà le transcript depuis la 0.7.4 pour le travail hors dépôt. Attendu : environ 70 % de blocages en moins. Risque à couvrir : un fichier écrit par un script Bash.
2. **`/documente` plus léger** : un noyau court, avec les annexes lues à la demande, et la lecture des sous-fichiers confiée au moteur Python, qui rend un condensé.
3. **Fréquence** : `/documente` une fois en fin de session plutôt qu'à chaque bloc. C'est un changement de doctrine.
4. **Hors SOCLE**, plus gros :
   - sous-agents d'implémentation sur Sonnet ;
   - plugins inutilisés (liste de skills, instructions MCP) ;
   - MEMORY.md de l'auto-mémoire à 20 Ko ;
   - reprises après une pause de plus d'une heure.

Pour Romane : mesurer la composition de son ouverture (97 k) avec la même méthode, sur son poste.
