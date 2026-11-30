# Hook post-bloc : ne bloquer une session que sur ce qui peut être à elle — design court

Validé par Benjamin le 30/11/2026 (« ok si ça ne détruit pas la protection des git », puis « ok pour chez moi »). Le périmètre est le plugin SOCLE. La copie embarquée chez Equipstore, figée en 0.5.0, est hors périmètre : on en reparlera ensuite.

## Pourquoi

Mesure du 30/11 (`skills/documente/discussions/2026-11-30-cout-en-tokens-de-socle.md`) : 311 blocages du hook Stop dans les sessions CE du 16 au 30/11, jusqu'à 49 dans une seule session. **71 % sont des faux positifs** : aucun fichier signalé n'avait été écrit par la session bloquée.

La cause : le hook retient tout fichier de `git status` modifié depuis le début de la session, donc aussi ceux des autres sessions ouvertes sur le même dépôt. L'empreinte « même ensemble → silence » ne tient pas, parce que l'ensemble grossit au fil du travail des autres sessions.

Chaque blocage relance un tour complet. C'est 2,1 % du coût de la période, plus la friction des ⏭️ à justifier.

## Objectif, non-objectif, anti-objectif

- **Objectif** : ne plus bloquer une session pour les fichiers d'une autre session active.
- **Non-objectif** : changer la doctrine post-bloc, le volet hors dépôt (0.7.4), l'empreinte ou le journal existants.
- **Anti-objectif** : un fichier qui reste non committé sans que personne ne soit prévenu. La protection git prime sur la réduction du bruit.

## Approches

1. **Liste blanche Write/Edit** : ne retenir que les fichiers écrits par la session avec ces outils. Écartée : elle perd les fichiers écrits par des scripts. Au rejeu, 25 % des blocages contiennent un tel fichier (`compteurs.yaml` H2B, rapports de trésorerie, CSV ManoMano).
2. **Photo du `git status` au démarrage** : écartée, elle ne distingue pas ce que font les sessions parallèles après le démarrage.
3. **Exclusion sur preuve d'un autre auteur** (retenue) : un fichier n'est ignoré que si une autre session vivante l'a écrit ou nommé, et pas la session bloquée. Le doute bloque.

## Règle

Pour chaque fichier non committé modifié depuis le début de la session (règle actuelle), on regarde à qui il est attribué.

- **Attribué à la session** : un appel d'outil de la session l'a écrit (Write, Edit, NotebookEdit, sur un `file_path` qui finit par `/<chemin relatif>`) ou nommé (le chemin relatif apparaît dans une commande Bash).
  - Les sous-agents de la session comptent avec elle (`<dossier du transcript>/<session_id>/subagents/*.jsonl`).
  - Seules les entrées des appels d'outils comptent, jamais leurs résultats : un `git status` ne vaut pas attribution.
- **Attribué à une autre session vivante** : la même lecture, appliquée aux autres transcripts du dossier projet et à leurs sous-agents. Une session est vivante si son transcript a bougé depuis moins de 24 h. C'est un choix du constructeur : la date du fichier mesure la dernière activité de la session et évite de dater chaque appel. Elle borne aussi la lecture aux transcripts du dernier jour, même pour une session ouverte depuis plusieurs jours.
- **Décision** :
  - fichier attribué à la session → il compte ;
  - sinon, fichier attribué à une autre session vivante → il est ignoré (son auteur reste bloqué par son propre hook) ;
  - sinon (auteur inconnu : script, routine, autre outil ; ou auteur inactif depuis plus de 24 h) → il compte, comme aujourd'hui.
- **Sûreté** :
  - toute erreur pendant l'attribution → aucun fichier ignoré ;
  - budget de lecture de 6 s (le hook a 10 s) → au-delà, aucun fichier ignoré ;
  - pour les autres sessions, ne sont lus que les transcripts modifiés depuis le début de la session et depuis moins de 24 h ;
  - préfiltre en octets : un transcript dont le contenu ne contient aucun des chemins candidats n'est pas analysé ligne à ligne ;
  - pour les autres, seules les lignes d'appels d'outils sont décodées.
- **Journal** : l'entrée `block` gagne un champ `ignores` (chemin → session auteur). Quand tous les fichiers sont ignorés et qu'il n'y a rien d'autre à signaler, aucun blocage n'a lieu ; une entrée `ignore` est écrite une fois par empreinte, pour l'audit.

## Validation

- **Tests** (`tests/test_check_post_bloc.py`), un cas par règle :
  - fichier d'une autre session active : ignoré ;
  - fichier sans auteur connu : bloque ;
  - fichier nommé par une commande Bash de la session : bloque ;
  - fichier d'un sous-agent de la session : bloque ;
  - fichier d'une autre session inactive depuis plus de 24 h : bloque ;
  - nom vu seulement dans un résultat d'outil : ne vaut pas attribution ;
  - transcript illisible : bloque.
- **Rejeu du journal** : les 316 blocages du 16 au 30/11 doivent donner des chiffres proches de la simulation, soit environ 51 % de blocages en moins.

## Laissé au constructeur

- Le seuil de 24 h et le budget de 6 s, en constantes nommées en tête du fichier.
- SOCLE passe en 0.7.5 ; mise à jour de la docstring du hook et du README.
