#!/usr/bin/env python3
"""faits_lib.py — les faits d'un sujet et leur marque « remplacé par » (SOCLE 0.9.0).

Pourquoi (brique 13 du bureau des agents, ARCHITECTURE-CIBLE 4.8) : tous les agents écrivent dans la
même mémoire et un fait n'est jamais réécrit. Sans marque, l'ancien IBAN d'un fournisseur et le nouveau
cohabitent, et un passage peut reprendre l'ancien.

Un fait est un fichier `events/<slug>.md` dont le frontmatter porte :

    type: fait
    date: AAAA-MM-JJ          le jour où le fait est vrai (ou appris)
    cle: iban                 ce dont il parle, dans ce sujet
    valeur: "FR76 …"          toujours entre guillemets, sur une ligne
    source: mail de … du …    d'où il vient

Il est **en vigueur** tant qu'il n'a pas de `remplace_par`. Quand un nouveau fait de même `cle` et de
valeur différente est écrit, l'ancien reçoit `remplace_par: <slug du nouveau>` et `remplace_le`, sans être
supprimé, et le nouveau reçoit `remplace: [<slug de l'ancien>]`. Un nouveau fait daté **avant** celui qui
est en vigueur ne le remplace pas : c'est une contradiction que l'agent ne sait pas trancher, rendue
telle quelle (elle va dans sa trace) ; les deux restent en vigueur et le chien de garde la compte.

Python 3 stdlib uniquement (compatible 3.9).
"""
import re
from pathlib import Path

from documente_lib import patch_frontmatter_file, split_frontmatter
from forge_lib import parse_simple_yaml

TYPE_FAIT = "fait"
SECTION = "## Faits en vigueur"
# En dessous, une valeur (« oui », « 12 ») se retrouve partout : on ne la cherche pas dans MEMORY.md.
LONGUEUR_MIN_RECHERCHE = 6
RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class FaitInvalide(ValueError):
    """Fait mal formé : rien ne doit être écrit."""


def normaliser(valeur):
    """Forme de comparaison : sans espaces, sans casse (« FR76 3000 » = « fr763000 »)."""
    return re.sub(r"\s+", "", str(valeur or "")).casefold()


def _liste(v):
    if v is None or v == "":
        return []
    if isinstance(v, list):
        return [str(x) for x in v if str(x).strip()]
    return [str(v)]


def _valeur_brute(fm_lines):
    """La valeur telle qu'écrite : parse_simple_yaml ferait de « 0612345678 » l'entier 612345678."""
    for ligne in fm_lines:
        if ligne.startswith("valeur:"):
            v = ligne[len("valeur:"):].strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            return v
    return None


def lire_fait(chemin):
    """Le fait d'un fichier events/, ou None si ce n'est pas un fait."""
    chemin = Path(chemin)
    try:
        contenu = chemin.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    fm_lines, _ = split_frontmatter(contenu)
    if fm_lines is None:
        return None
    try:
        fm = parse_simple_yaml("\n".join(fm_lines))
    except Exception:  # noqa: BLE001 — un frontmatter illisible n'est pas un fait
        return None
    if str(fm.get("type") or "") != TYPE_FAIT or not str(fm.get("cle") or "").strip():
        return None
    return {
        "slug": chemin.stem,
        "fichier": chemin,
        "date": str(fm.get("date") or "")[:10],
        "cle": str(fm.get("cle")).strip(),
        "valeur": _valeur_brute(fm_lines) or "",
        "source": fm.get("source"),
        "remplace_par": str(fm.get("remplace_par") or "").strip() or None,
        "remplace_le": str(fm.get("remplace_le") or "")[:10] or None,
        "remplace": _liste(fm.get("remplace")),
    }


def lire_faits(sujet):
    """Tous les faits d'un sujet (events/*.md de type fait), triés par date puis par slug."""
    dossier = Path(sujet) / "events"
    if not dossier.is_dir():
        return []
    faits = [f for f in (lire_fait(p) for p in sorted(dossier.glob("*.md"))) if f]
    return sorted(faits, key=lambda f: (f["date"], f["slug"]))


def en_vigueur(faits):
    return [f for f in faits if not f["remplace_par"]]


def contradictions(faits):
    """Les clés qui ont plusieurs faits en vigueur de valeurs différentes : [{cle, faits: [...]}]."""
    par_cle = {}
    for f in en_vigueur(faits):
        par_cle.setdefault(f["cle"], []).append(f)
    out = []
    for cle, liste in sorted(par_cle.items()):
        if len({normaliser(f["valeur"]) for f in liste}) > 1:
            out.append({"cle": cle, "faits": [pour_json(f) for f in liste]})
    return out


def pour_json(f):
    return {"slug": f["slug"], "date": f["date"], "cle": f["cle"], "valeur": f["valeur"], "source": f["source"],
            "remplace_par": f["remplace_par"], "remplace_le": f["remplace_le"], "remplace": list(f["remplace"]),
            "fichier": f"events/{f['slug']}.md"}


def valider(slug, fm):
    """Contrôle le frontmatter d'un fait avant écriture ; lève FaitInvalide."""
    if not slug or "/" in slug or slug.startswith("."):
        raise FaitInvalide(f"fait : slug invalide « {slug} »")
    manquants = [k for k in ("date", "cle", "valeur") if fm.get(k) in (None, "")]
    if manquants:
        raise FaitInvalide(f"fait {slug} : frontmatter sans {', '.join(manquants)}")
    if not RE_DATE.match(str(fm["date"])):
        raise FaitInvalide(f"fait {slug} : date attendue sous la forme AAAA-MM-JJ, reçu « {fm['date']} »")
    if "\n" in str(fm["valeur"]) or "\n" in str(fm["cle"]):
        raise FaitInvalide(f"fait {slug} : cle et valeur tiennent sur une ligne")
    if fm.get("type") not in (None, TYPE_FAIT):
        raise FaitInvalide(f"fait {slug} : type « {fm.get('type')} » (un fait est de type fait)")
    for cle in ("remplace_par", "remplace_le"):
        if fm.get(cle):
            raise FaitInvalide(f"fait {slug} : {cle} est posé par /documente, pas par le paquet")


def _scalaire(v):
    s = str(v)
    if any(c in s for c in (":", "#")) or s.strip() != s:
        return f'"{s}"'
    return s


def contenu(fm, corps):
    """Le fichier d'un fait : type, date, cle, valeur (toujours entre guillemets), source, puis le reste."""
    ordre = ["type", "date", "cle", "valeur", "source", "remplace"]
    fm = dict(fm)
    fm["type"] = TYPE_FAIT
    if "remplace" in fm:
        fm["remplace"] = _liste(fm["remplace"]) or None
    lignes = ["---"]
    for k in ordre + [k for k in fm if k not in ordre]:
        if k not in fm or fm[k] is None:
            continue
        v = fm[k]
        if k == "valeur":
            lignes.append(f'valeur: "{v}"')
        elif isinstance(v, list):
            if v:
                lignes.append(f"{k}:")
                lignes += [f"  - {_scalaire(x)}" for x in v]
        else:
            lignes.append(f"{k}: {_scalaire(v)}")
    lignes += ["---", ""]
    texte = "\n".join(lignes) + (corps or "").strip("\n")
    return texte.rstrip("\n") + "\n"


def a_marquer(faits, nouveaux):
    """Ce que l'écriture des `nouveaux` faits (slugs) remplace, et ce qu'elle contredit sans pouvoir trancher.

    Rend (marques, contradictions, avertissements) :
    - marques : [(ancien, nouveau)] — l'ancien reçoit remplace_par = nouveau ;
    - contradictions : [{cle, en_vigueur, nouveau, raison}] — rien n'est marqué ;
    - avertissements : textes (valeur déjà en vigueur, remplace explicite inconnu).
    Règle : `remplace` explicite d'abord ; sinon, même cle, valeur différente, en vigueur : remplacé si le
    nouveau est daté du même jour ou après, contradiction s'il est daté avant. Deux nouveaux faits de même
    cle se rangent par date puis par slug.
    """
    par_slug = {f["slug"]: f for f in faits}
    nouveaux = [par_slug[s] for s in nouveaux if s in par_slug]
    nouveaux.sort(key=lambda f: (f["date"], f["slug"]))
    remplaces = {f["slug"]: f["remplace_par"] for f in faits if f["remplace_par"]}
    marques, contra, avert = [], [], []

    def vivant(f):
        return f["slug"] not in remplaces

    for n in nouveaux:
        if not vivant(n):
            continue
        if n["remplace"]:
            for s in n["remplace"]:
                a = par_slug.get(s)
                if a is None:
                    avert.append(f"fait {n['slug']} : remplace « {s} », absent de events/")
                elif remplaces.get(s) == n["slug"]:
                    continue  # relance : la marque est déjà posée
                elif not vivant(a):
                    avert.append(f"fait {n['slug']} : {s} est déjà remplacé par {remplaces[s]}")
                elif a["slug"] != n["slug"]:
                    marques.append((a, n))
                    remplaces[a["slug"]] = n["slug"]
            continue
        for a in [f for f in faits if f["cle"] == n["cle"] and f["slug"] != n["slug"] and vivant(f)]:
            if normaliser(a["valeur"]) == normaliser(n["valeur"]):
                avert.append(f"fait {n['slug']} : même valeur que {a['slug']}, déjà en vigueur (rien à marquer)")
            elif a["date"] <= n["date"]:
                marques.append((a, n))
                remplaces[a["slug"]] = n["slug"]
            else:
                contra.append({
                    "cle": n["cle"], "en_vigueur": pour_json(a), "nouveau": pour_json(n),
                    "raison": (f"le nouveau fait ({n['date']}) est daté avant celui qui est en vigueur "
                               f"({a['date']}) : à trancher, rien n'est marqué"),
                })
    return marques, contra, avert


def marquer(ancien, nouveau, jour):
    """Pose la marque dans les deux fichiers ; l'ancien reste en place."""
    patch_frontmatter_file(ancien["fichier"], {"remplace_par": nouveau["slug"], "remplace_le": jour})
    if ancien["slug"] not in nouveau["remplace"]:
        patch_frontmatter_file(nouveau["fichier"], {"remplace": ["+" + ancien["slug"]]})
        nouveau["remplace"].append(ancien["slug"])
    ancien["remplace_par"], ancien["remplace_le"] = nouveau["slug"], jour


def valeurs_remplacees(faits):
    """Les faits remplacés dont la valeur n'est plus vraie nulle part dans le sujet (cherchables)."""
    vivantes = {normaliser(f["valeur"]) for f in en_vigueur(faits)}
    return [f for f in faits if f["remplace_par"] and normaliser(f["valeur"]) not in vivantes
            and len(normaliser(f["valeur"])) >= LONGUEUR_MIN_RECHERCHE]


def cites(texte, faits):
    """Les faits remplacés dont la valeur figure encore dans le texte (espaces et casse ignorés)."""
    t = normaliser(texte)
    return [pour_json(f) for f in valeurs_remplacees(faits) if normaliser(f["valeur"]) in t]


def section(faits):
    """Corps de la section « ## Faits en vigueur » : une ligne par fait en vigueur, rangée par cle."""
    lignes = []
    contra = {c["cle"] for c in contradictions(faits)}
    for f in sorted(en_vigueur(faits), key=lambda f: (f["cle"], f["date"], f["slug"])):
        source = f" ; source : {f['source']}" if f["source"] else ""
        alerte = " ⚠️ contradiction non tranchée" if f["cle"] in contra else ""
        lignes.append(f"- **{f['cle']}** : {f['valeur']} ({f['date']}{source}) → `events/{f['slug']}.md`{alerte}")
    if not lignes:
        return ""
    return ("Écrite par /documente à partir de `events/` : seuls les faits en vigueur, jamais un fait remplacé.\n\n"
            + "\n".join(lignes))
