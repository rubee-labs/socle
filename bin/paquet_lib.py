#!/usr/bin/env python3
"""paquet_lib.py — lecture du paquet de /documente (SOCLE 0.8.0).

Le paquet est le seul fichier que Claude rédige pour un /documente : captures, sections du
MEMORY.md, Quick des sujets liés, rapports, ajustements de frontmatter, message de commit.
`forge documente finalise` le lit ici, le valide en entier, puis enchaîne les écritures.

Format : une suite de blocs. Un bloc s'ouvre sur une ligne qui commence par `@@@ ` (trois
arobases puis une espace, en colonne 0) suivie d'un type connu ; son corps va jusqu'au bloc
suivant. Une ligne `@@@ ` suivie d'un type inconnu est une erreur, jamais un corps tronqué.

    @@@ discussion <slug>        puis `frontmatter: {json}`, puis le corps
    @@@ decision <slug>          puis `frontmatter: {json}`, puis le corps YAML
    @@@ section ## <Titre>       corps de la section
    @@@ quick-lie <chemin>       nouveau ## Quick du sujet lié
    @@@ rapport <slug>           contenu recopié tel quel dans rapports/ (F.3)
    @@@ fait <slug>              puis `frontmatter: {json}` (date, cle, valeur, source), puis le corps :
                                 un fait daté, écrit dans events/<slug>.md (0.9.0)
    @@@ frontmatter              objet JSON au format de patch-frontmatter
    @@@ message                  message de commit

Python 3 stdlib uniquement.
"""
import json

TYPES = ("discussion", "decision", "section", "quick-lie", "rapport", "fait", "frontmatter", "message")


class PaquetInvalide(ValueError):
    """Paquet mal formé : rien ne doit être écrit."""


def _blocs(texte):
    """[(type, argument, lignes du corps)] ; refuse le texte hors bloc et les types inconnus."""
    blocs = []
    for n, ligne in enumerate(texte.splitlines(), 1):
        if ligne.startswith("@@@ "):
            entete = ligne[4:].strip()
            typ, _, arg = entete.partition(" ")
            if typ not in TYPES:
                raise PaquetInvalide(f"ligne {n} : type de bloc inconnu « {typ} »")
            blocs.append((typ, arg.strip(), []))
        elif blocs:
            blocs[-1][2].append(ligne)
        elif ligne.strip():
            raise PaquetInvalide(f"ligne {n} : texte avant le premier bloc")
    return blocs


def _capture(typ, slug, lignes):
    if not slug:
        raise PaquetInvalide(f"bloc {typ} sans slug")
    while lignes and not lignes[0].strip():
        lignes = lignes[1:]
    if not lignes or not lignes[0].startswith("frontmatter:"):
        raise PaquetInvalide(f"bloc {typ} {slug} : la première ligne doit être `frontmatter: {{json}}`")
    try:
        fm = json.loads(lignes[0][len("frontmatter:"):].strip())
    except ValueError as e:
        raise PaquetInvalide(f"bloc {typ} {slug} : frontmatter JSON invalide ({e})") from None
    if not isinstance(fm, dict):
        raise PaquetInvalide(f"bloc {typ} {slug} : le frontmatter doit être un objet JSON")
    manquants = [k for k in ("date", "type", "status") if not fm.get(k)]
    if manquants:
        raise PaquetInvalide(f"bloc {typ} {slug} : frontmatter sans {', '.join(manquants)}")
    return {"slug": slug, "frontmatter": fm, "body": "\n".join(lignes[1:]).strip("\n")}


def _fait(slug, lignes):
    """Un fait : pas de status, mais date, cle et valeur (contrôlés par faits_lib.valider)."""
    if not slug:
        raise PaquetInvalide("bloc fait sans slug")
    while lignes and not lignes[0].strip():
        lignes = lignes[1:]
    if not lignes or not lignes[0].startswith("frontmatter:"):
        raise PaquetInvalide(f"bloc fait {slug} : la première ligne doit être `frontmatter: {{json}}`")
    try:
        fm = json.loads(lignes[0][len("frontmatter:"):].strip())
    except ValueError as e:
        raise PaquetInvalide(f"bloc fait {slug} : frontmatter JSON invalide ({e})") from None
    if not isinstance(fm, dict):
        raise PaquetInvalide(f"bloc fait {slug} : le frontmatter doit être un objet JSON")
    return {"slug": slug, "frontmatter": fm, "body": "\n".join(lignes[1:]).strip("\n")}


def lire_paquet(texte):
    """Analyse le paquet et rend un dict ; lève PaquetInvalide au moindre défaut."""
    p = {"discussions": [], "decisions": [], "sections": {}, "quick_lies": {}, "rapports": [], "faits": [],
         "frontmatter": None, "message": None}
    vus = set()
    for typ, arg, lignes in _blocs(texte):
        # Un bloc en double trahit presque toujours une ligne `@@@` glissée dans un corps : refus.
        cle = (typ, arg if typ not in ("message", "frontmatter") else "")
        if cle in vus:
            raise PaquetInvalide(f"bloc en double : @@@ {typ} {arg}".rstrip())
        vus.add(cle)
        corps = "\n".join(lignes).strip("\n")
        if typ in ("discussion", "decision"):
            p[typ + "s"].append(_capture(typ, arg, lignes))
        elif typ == "section":
            if not arg.startswith("## ") or not arg[3:].strip():
                raise PaquetInvalide(f"bloc section : titre attendu sous la forme « ## Titre », reçu « {arg} »")
            p["sections"][arg] = corps
        elif typ == "quick-lie":
            if not arg:
                raise PaquetInvalide("bloc quick-lie sans chemin")
            p["quick_lies"][arg] = corps
        elif typ == "fait":
            p["faits"].append(_fait(arg, lignes))
        elif typ == "rapport":
            if not arg:
                raise PaquetInvalide("bloc rapport sans slug")
            p["rapports"].append({"slug": arg, "body": corps})
        elif typ == "frontmatter":
            try:
                fm = json.loads(corps)
            except ValueError as e:
                raise PaquetInvalide(f"bloc frontmatter : JSON invalide ({e})") from None
            if not isinstance(fm, dict):
                raise PaquetInvalide("bloc frontmatter : objet JSON attendu")
            p["frontmatter"] = fm
        else:
            p["message"] = corps
    return p
