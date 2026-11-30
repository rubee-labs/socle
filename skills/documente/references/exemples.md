# /documente — exemples (annexe)

Déplacé tel quel du SKILL.md 0.7 lors du passage en 0.8.0 (/documente en deux appels). À ne pas lire pendant un run normal : `prepare` puis `finalise` font ces étapes. Sert à la maintenance et à l'usage manuel des commandes unitaires, qui restent disponibles.

## Exemples

### Exemple 1 — Re-synthèse pure (post-/control-tower)

Input :
```
/documente services/achats/subjects/order-398/
```

(Aucune décision dans la conversation préalable — un event a déjà été ajouté par /control-tower.)

Output (résumé) :
```
✓ forge_engine.py invoqué — 6 events, 1 discussion ouverte, 1 décision active (frontmatter)
✓ forging_state normalisé : seed → actif (legacy, refonte 2026-09-14)
✓ ## Quick régénéré (8 lignes, état actif, négo Weifang en cours, payment terms 10j accepté)
✓ ## Détails régénéré (sections custom préservées : ### Notes libres)
✓ Cascade : supplier-weifang
  - last_event ← cascaded_from_order-398 (events/2026-05-04-reply-v3-sent-fancy-quantity-list.md)
  - ## Quick régénéré (1 commande active 16943 USD, négo en cours)
  - ## Détails inchangé
✓ Hint : /stress-test invocable à la demande si tu doutes de la conclusion
Commit : docs: re-synthèse — order-398 + cascade weifang
Push : OK
```

### Exemple 2 — Capture décision puis re-synthèse

Input :
```
[après échange où Benjamin a tranché : "on accepte les payment terms 10j post-loading proposés par Weifang"]
/documente services/achats/subjects/order-398/
```

Output (résumé) :
```
Phase C — Décision détectée :
  Sujet : payment terms 10j post-loading acceptés (Weifang, order-398)
  Confirmer ? [oui]
✓ discussions/2026-05-04-payment-terms-acceptes.md créé (status: closed)
✓ decisions/2026-05-04-payment-terms-acceptes.yaml créé (status: active)
✓ forge_engine.py invoqué
✓ active_decisions ← +"2026-05-04-payment-terms-acceptes" dans MEMORY.md
✓ ## Quick + ## Détails régénérés
✓ Cascade : supplier-weifang
✓ Phase I — Propagation : aucun exécutant impacté
Commit : docs: décision + memory — payment terms order-398
Push : OK
```
