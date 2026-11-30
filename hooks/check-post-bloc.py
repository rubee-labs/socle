#!/usr/bin/env python3
"""check-post-bloc.py — hook Stop de SOCLE : vérifie les items mécaniques de la checklist post-bloc.

Doctrine : `rules/post-bloc.md` (discussion → décision → memory → commit → push, ✅/⏭️ affichés).
Les items memory / commit / push sont vérifiés par code, pas par prose. Le hook ne synthétise
rien et ne committe rien : il lit l'état de git et des MEMORY.md et rend la main à Claude avec
une raison courte.

Pour chaque fichier modifié PENDANT la session (git status ∩ mtime ≥ début de session) :
  - non committé                                  → item commit/push manquant (bloque)
  - MEMORY.md de l'entité propriétaire (dossier ancêtre le plus proche qui contient un
    MEMORY.md) avec `derniere_maj` ≠ aujourd'hui  → item memory manquant (bloque)
  - MEMORY.md > plafond (`memory_max_kb` du frontmatter, défaut 8)
                                                  → avertissement ajouté à la raison

Travail hors du dépôt (0.7.4) : si le transcript montre que la session a écrit (Write, Edit,
NotebookEdit) ou committé/poussé (`git -C <dépôt> commit|push`, `cd <dépôt> && git commit`) dans
UN AUTRE dépôt git, et qu'elle n'a écrit aucun MEMORY.md du dépôt courant (`forge documente
patch-section|write-capture|commit-atomic`, ou Write/Edit d'un MEMORY.md) → item memory
manquant (bloque) : documenter le subject du THÈME dans ce dépôt, ou justifier ⏭️. Incident
CE du 29/10/2026 : code dans eaisy et todos, rien de documenté, le hook ne voyait rien.

Auteur des fichiers (0.7.5) : un fichier non committé ne bloque pas cette session s'il a été écrit
(Write, Edit, NotebookEdit) ou nommé (commande Bash) par les appels d'outils d'une AUTRE session du
même dossier projet, vivante (transcript modifié depuis moins de 24 h), et ni par cette session ni par
ses sous-agents : son auteur reste bloqué par son propre hook. Le doute bloque : auteur inconnu
(script, routine), auteur inactif, erreur de lecture ou budget de 6 s dépassé → le fichier compte.
Seules les entrées des appels d'outils valent attribution, jamais leurs résultats (`git status`).
Limite connue : un chemin écrit relativement à un sous-dossier (`cd services && … > finance/x.py`)
n'est pas reconnu comme celui de la session ; si une autre session le nomme, il est ignoré. Mesure du
30/11/2026 : 71 % des blocages de CE étaient des fichiers d'autres sessions.

ACTIVATION PAR DÉPÔT : le hook ne fait rien tant que le `.forge.yaml` à la racine du dépôt ne
contient pas `post_bloc: true` (ou que SOCLE_POST_BLOC=1). `forge init` l'écrit par défaut (0.6.0) :
adopter SOCLE dans un dépôt active la checklist. Un plugin installé pour l'utilisateur se charge dans
tous ses projets : un dépôt sans `.forge.yaml` n'est jamais bloqué.

Configuration `.forge.yaml` (toutes optionnelles) :
    post_bloc: true
    post_bloc_exclusions: ["entreprise/logs/", "data/cache/"]   # préfixes ignorés

Garde-fous :
  - `stop_hook_active` vrai → silence (pas de boucle : Claude a déjà été relancé une fois).
  - même ensemble de fichiers déjà signalé dans cette session → silence (bloque UNE fois).
  - jamais exit 2, jamais d'exception visible : toute erreur = silence.
  - exclus d'office : index du scanner (SUBJECTS-INDEX.md, SUBJECT-POOL-METRICS.md), logs,
    caches Python, .claude/settings.local.json.
  - noms de fichiers accentués lus tels quels (git status -z, core.quotepath=false).

Entrée : JSON hook Claude Code sur stdin (session_id, transcript_path, cwd, stop_hook_active).
Sortie : rien, ou `{"decision": "block", "reason": ...}`. Journal : entrées `block` (avec `ignores`,
chemin → session auteur) et `ignore` (rien à reprocher, fichiers laissés à leur auteur), une fois par empreinte.
Journal : <git-dir>/socle/post_bloc_hook.log (SOCLE_POST_BLOC_LOG ou CE_POST_BLOC_LOG pour le déplacer).
"""

import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_MAX_KB = 8
VIE_AUTEUR_H = 24          # une autre session est vivante si son transcript a bougé depuis moins de 24 h
BUDGET_ATTRIBUTION_S = 5   # au-delà, aucun fichier n'est ignoré (le hook a 10 s ; SOCLE_POST_BLOC_BUDGET_S le change)
MAX_CIBLES_ATTRIBUTION = 40  # au-delà, on ne cherche pas d'auteur : le hook bloque comme en 0.7.4
EXCLUDED_BASENAMES = {"SUBJECTS-INDEX.md", "SUBJECT-POOL-METRICS.md"}
EXCLUDED_FILES = {".claude/settings.local.json"}
EXCLUDED_PARTS = ("__pycache__", ".git")
EXCLUDED_SUFFIXES = (".pyc", ".log")

RE_DERNIERE_MAJ = re.compile(r"^derniere_maj:\s*[\"']?(\d{4}-\d{2}-\d{2})", re.M)
RE_MAX_KB = re.compile(r"^memory_max_kb:\s*(\d+)", re.M)
RE_ACTIF = re.compile(r"^post_bloc:\s*(true|yes|oui)\s*(#.*)?$", re.M | re.I)
RE_EXCLUSIONS = re.compile(r"^post_bloc_exclusions:\s*\[(.*?)\]", re.M)

OUTILS_ECRITURE = ("Write", "Edit", "NotebookEdit")
_CHEMIN = r"""("[^"]+"|'[^']+'|\S+)"""
RE_GIT_C = re.compile(r"\bgit\s+(?:-c\s+\S+\s+)*-C\s+" + _CHEMIN + r"(?:\s+-c\s+\S+)*\s+(?:commit|push)\b")
RE_CD = re.compile(r"(?:^|[;&|(]\s*)cd\s+" + _CHEMIN)
RE_GIT_ECRIT = re.compile(r"\bgit\s+(?:-c\s+\S+\s+)*(?:commit|push)\b")
RE_DOCUMENTE = re.compile(r"\bforge\s+documente\s+(?:patch-section|write-capture|commit-atomic|finalise)\b")


def _git(root, *args, timeout=5):
    return subprocess.run(
        ["git", "-C", str(root), "-c", "core.quotepath=false", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _config(root):
    """(actif, exclusions) lus dans le .forge.yaml racine."""
    force = os.environ.get("SOCLE_POST_BLOC", "").strip().lower() in ("1", "true", "yes", "oui")
    try:
        texte = (root / ".forge.yaml").read_text(encoding="utf-8")
    except OSError:
        return force, ()
    exclusions = ()
    m = RE_EXCLUSIONS.search(texte)
    if m:
        exclusions = tuple(e.strip().strip("\"'") for e in m.group(1).split(",") if e.strip().strip("\"'"))
    return force or bool(RE_ACTIF.search(texte)), exclusions


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------

def _log_path(root):
    custom = os.environ.get("SOCLE_POST_BLOC_LOG") or os.environ.get("CE_POST_BLOC_LOG")
    if custom:
        return Path(custom)
    try:
        git_dir = _git(root, "rev-parse", "--absolute-git-dir").stdout.strip()
    except Exception:
        git_dir = ""
    return Path(git_dir or (root / ".git")) / "socle" / "post_bloc_hook.log"


def _journal(root, entry):
    try:
        p = _log_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        entry["ts"] = _dt.datetime.now().isoformat(timespec="seconds")
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _deja_signale(root, session, empreinte, event="block"):
    try:
        p = _log_path(root)
        if not p.is_file():
            return False
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("event") == event and e.get("session_id") == session and e.get("empreinte") == empreinte:
                return True
    except Exception:
        return False
    return False


# ---------------------------------------------------------------------------
# Git et session
# ---------------------------------------------------------------------------

def _repo_root(payload):
    for c in (os.environ.get("CLAUDE_PROJECT_DIR"), payload.get("cwd"), os.getcwd()):
        if not c:
            continue
        try:
            out = _git(c, "rev-parse", "--show-toplevel", timeout=3)
        except Exception:
            continue
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    return None


def _fichiers_non_commites(root):
    """Chemins non committés, accents compris (sortie -z : séparateur NUL, aucun échappement)."""
    out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
    if out.returncode != 0:
        return []
    jetons = out.stdout.split("\0")
    files, i = [], 0
    while i < len(jetons):
        entree = jetons[i]
        i += 1
        if len(entree) < 4:
            continue
        statut, chemin = entree[:2], entree[3:]
        if statut[0] in "RC":  # renommage / copie : le jeton suivant est l'ancien chemin
            i += 1
        files.append(chemin)
    return files


def _exclu(rel, exclusions):
    if rel in EXCLUDED_FILES or rel.rsplit("/", 1)[-1] in EXCLUDED_BASENAMES:
        return True
    if exclusions and rel.startswith(exclusions):
        return True
    if any(part in rel.split("/") for part in EXCLUDED_PARTS):
        return True
    return rel.endswith(EXCLUDED_SUFFIXES)


def _debut_session(payload):
    """Timestamp (epoch) du début de session : 1re ligne du transcript, sinon sa date de création."""
    chemin = payload.get("transcript_path")
    if not chemin or not os.path.isfile(chemin):
        return None
    try:
        with open(chemin, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    break
                ts = e.get("timestamp")
                if ts:
                    return _dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
                break
    except Exception:
        pass
    try:
        st = os.stat(chemin)
        return getattr(st, "st_birthtime", st.st_ctime)
    except Exception:
        return None


def _appels_outils(payload):
    """(nom, entrée) de chaque appel d'outil de la session principale, lus dans le transcript."""
    chemin = payload.get("transcript_path")
    if not chemin or not os.path.isfile(chemin):
        return
    with open(chemin, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            yield from _outils_de(e)


def _outils_de(e):
    """(nom, entrée) des appels d'outils d'un événement de transcript ; jamais leurs résultats."""
    contenu = (e.get("message") or {}).get("content") if isinstance(e, dict) else None
    if not isinstance(contenu, list):
        return
    for c in contenu:
        if isinstance(c, dict) and c.get("type") == "tool_use" and isinstance(c.get("input"), dict):
            yield c.get("name"), c["input"]


def _depot_de(chemin):
    """Racine git (dossier qui contient .git) d'un chemin absolu, ou None."""
    try:
        p = Path(chemin).expanduser()
    except Exception:
        return None
    if not p.is_absolute():
        return None
    for d in (p, *p.parents):
        if (d / ".git").exists():
            return d
    return None


def _travail_hors_depot(root, payload):
    """Dépôts git autres que root où la session a écrit ou committé, si aucun MEMORY.md de root
    n'a été écrit pendant la session ; sinon liste vide."""
    racine = root.resolve()
    autres, documente = set(), False
    for nom, entree in _appels_outils(payload):
        chemins = []
        if nom in OUTILS_ECRITURE:
            fp = entree.get("file_path") or entree.get("notebook_path") or ""
            try:
                if Path(fp).name == "MEMORY.md" and Path(fp).resolve().is_relative_to(racine):
                    documente = True
            except Exception:
                pass
            chemins.append(fp)
        elif nom == "Bash":
            cmd = str(entree.get("command") or "")
            if RE_DOCUMENTE.search(cmd):
                documente = True
            chemins += [m.group(1).strip("\"'") for m in RE_GIT_C.finditer(cmd)]
            # Un `cd` vaut pour toute la suite de la commande, jusqu'au `cd` suivant.
            cds = list(RE_CD.finditer(cmd))
            for i, m in enumerate(cds):
                fin = cds[i + 1].start() if i + 1 < len(cds) else len(cmd)
                if RE_GIT_ECRIT.search(cmd, m.end(), fin):
                    chemins.append(m.group(1).strip("\"'"))
        for c in chemins:
            d = _depot_de(c) if c else None
            if d is not None and d.resolve() != racine:
                autres.add(d.name)
    return [] if documente else sorted(autres)


def _budget():
    try:
        return float(os.environ.get("SOCLE_POST_BLOC_BUDGET_S", BUDGET_ATTRIBUTION_S))
    except ValueError:
        return BUDGET_ATTRIBUTION_S


def _motif_strict(cible, racines):
    """Une commande nomme la cible si elle l'écrit en chemin absolu sous une racine du dépôt, ou en
    chemin relatif précédé d'un séparateur de mot : jamais comme fin d'un chemin d'un autre dépôt."""
    avant = "|".join([r"(?:^|(?<=[\s'\"=<>(]))"] + [re.escape(r.rstrip("/") + "/") for r in racines])
    return re.compile(f"(?:{avant}){re.escape(cible)}(?=$|[\\s'\";|&)<>])")


RE_TS = re.compile(rb'"timestamp":\s*"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)')
FENETRE_AUTEUR_S = 600     # l'auteur a cité le fichier au plus 10 min avant sa dernière modification


def _iso_utc(epoch):
    return _dt.datetime.fromtimestamp(epoch, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _lire_depuis(chemin, depuis):
    """Octets du transcript (append-only, horodaté en UTC) à partir d'un point antérieur à `depuis`,
    trouvé par dichotomie sur le fichier sans le lire en entier. Dans le doute, lit plus tôt."""
    iso = _iso_utc(depuis).encode()
    with open(chemin, "rb") as f:
        lo, hi = 0, f.seek(0, 2)
        while hi - lo > 1_000_000:
            mid = (lo + hi) // 2
            f.seek(mid)
            f.readline()
            m = RE_TS.search(f.read(262144))
            if m is not None and m.group(1) < iso:
                lo = mid
            else:
                hi = mid
        f.seek(lo)
        return f.read()


def _nommes(chemin_transcript, cibles, echeance, racines=None, depuis=None):
    """Cibles citées par les appels d'outils du transcript (jamais par leurs résultats).

    racines None (la session et ses sous-agents) : large, toute entrée de tout outil qui contient la
    cible compte — la session s'attribue au moindre doute, donc le fichier bloque.
    racines données (les autres sessions) : strict, Write/Edit/NotebookEdit sur le chemin absolu exact
    dans ce dépôt, ou commande Bash qui le nomme (`_motif_strict`).
    depuis (epoch, avec racines) : seuls les appels datés après comptent, et seule la fin du transcript
    est lue. Préfiltre en octets ; TimeoutError dès l'échéance (time.monotonic) dépassée."""
    if time.monotonic() > echeance:
        raise TimeoutError
    if depuis is not None:
        brut = _lire_depuis(chemin_transcript, depuis)
    else:
        with open(chemin_transcript, "rb") as f:
            brut = f.read()
    presentes = []
    for c in cibles:
        if time.monotonic() > echeance:
            raise TimeoutError
        if c.encode("utf-8") in brut:
            presentes.append(c)
    if not presentes:
        return set()
    # Seules les lignes qui citent une cible peuvent l'attribuer : on les repère par recherche
    # d'octets, sans découper ni décoder tout le transcript (plusieurs centaines de Mo dans CE).
    lignes = set()
    for o in (c.encode("utf-8") for c in presentes):
        i = brut.find(o)
        while i != -1:
            if time.monotonic() > echeance:
                raise TimeoutError
            fin = brut.find(b"\n", i)
            fin = len(brut) if fin == -1 else fin
            lignes.add((brut.rfind(b"\n", 0, i) + 1, fin))
            i = brut.find(o, fin)
    if racines is not None:
        absolus = {c: {r.rstrip("/") + "/" + c for r in racines} for c in presentes}
        motifs = {c: _motif_strict(c, racines) for c in presentes}
    trouves = set()
    for a, b in lignes:
        ligne = brut[a:b]
        if b'"tool_use"' not in ligne:
            continue
        try:
            e = json.loads(ligne)
        except ValueError:
            continue
        if depuis is not None and str(e.get("timestamp") or "9")[:19] < _iso_utc(depuis):
            continue  # citation antérieure à la dernière modification : pas l'auteur de cette version
        for nom, entree in _outils_de(e):
            if racines is None:
                texte = json.dumps(entree, ensure_ascii=False)
                trouves.update(c for c in presentes if c in texte)
            elif nom in OUTILS_ECRITURE:
                fp = str(entree.get("file_path") or entree.get("notebook_path") or "")
                trouves.update(c for c in presentes if fp in absolus[c])
            elif nom == "Bash":
                cmd = str(entree.get("command") or "")
                trouves.update(c for c in presentes if motifs[c].search(cmd))
    return trouves


def _attribuer(payload, debut, cibles, root):
    """{cible: session auteur} des fichiers à ignorer. cibles : {chemin relatif: mtime du fichier}.

    Un fichier est ignoré s'il est cité (strict) par une AUTRE session du même dossier projet dont le
    transcript a bougé après le fichier et depuis moins de 24 h, et cité (large) ni par cette session
    ni par ses sous-agents (workflows compris). Le doute bloque : plus de MAX_CIBLES_ATTRIBUTION
    fichiers, toute erreur ou un budget dépassé rendent {}."""
    chemin = payload.get("transcript_path")
    if not cibles or len(cibles) > MAX_CIBLES_ATTRIBUTION or not chemin or not os.path.isfile(chemin):
        return {}
    try:
        echeance = time.monotonic() + _budget()
        moi = Path(chemin).resolve()
        restantes = list(cibles)
        for p in [moi, *sorted(moi.with_suffix("").rglob("*.jsonl"))]:
            siennes = _nommes(p, restantes, echeance)
            restantes = [c for c in restantes if c not in siennes]
            if not restantes:
                return {}
        racines = sorted({str(root), str(Path(root).resolve())})
        seuil = max(debut, time.time() - VIE_AUTEUR_H * 3600)
        dossier = moi.parent
        autres = [(p.stem, p) for p in dossier.glob("*.jsonl")]
        autres += [(p.relative_to(dossier).parts[0], p) for p in dossier.glob("*/**/*.jsonl")]
        ignores = {}
        for auteur, p in autres:
            if auteur == moi.stem:
                continue
            vu = p.stat().st_mtime
            if vu < seuil:
                continue
            # L'auteur doit avoir été actif après la dernière modification du fichier.
            candidates = [c for c in restantes if c not in ignores and vu + 1 >= cibles[c]]
            if not candidates:
                continue
            depuis = min(cibles[c] for c in candidates) - FENETRE_AUTEUR_S
            for c in _nommes(p, candidates, echeance, racines, depuis):
                ignores[c] = auteur
            if len(ignores) == len(restantes):
                break
        return ignores
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Entités et MEMORY.md
# ---------------------------------------------------------------------------

def _entite(root, rel):
    """Dossier ancêtre le plus proche contenant un MEMORY.md (relatif à root), ou None."""
    p = (root / rel).parent
    while True:
        try:
            p.relative_to(root)
        except ValueError:
            return None
        if (p / "MEMORY.md").is_file():
            return p.relative_to(root).as_posix() or "."
        if p == root:
            return None
        p = p.parent


def _analyser_memory(root, entite, aujourd_hui):
    """Retourne (derniere_maj_ok, taille_kb, max_kb, derniere_maj)."""
    md = root / entite / "MEMORY.md"
    try:
        raw = md.read_bytes()
    except OSError:
        return True, 0, DEFAULT_MAX_KB, None
    taille_kb = len(raw) / 1024
    head = raw[:4000].decode("utf-8", errors="ignore")
    m_kb = RE_MAX_KB.search(head)
    max_kb = int(m_kb.group(1)) if m_kb else DEFAULT_MAX_KB
    m_maj = RE_DERNIERE_MAJ.search(head)
    derniere_maj = m_maj.group(1) if m_maj else None
    ok = derniere_maj is None or derniere_maj == aujourd_hui
    return ok, taille_kb, max_kb, derniere_maj


# ---------------------------------------------------------------------------
# Cœur
# ---------------------------------------------------------------------------

def evaluer(payload, aujourd_hui=None):
    """Calcule la sortie du hook (dict) ou None. Pur : ne journalise pas."""
    if payload.get("stop_hook_active"):
        return None
    root = _repo_root(payload)
    if root is None:
        return None
    actif, exclusions = _config(root)
    if not actif:
        return None
    debut = _debut_session(payload)
    if debut is None:
        return None
    aujourd_hui = aujourd_hui or _dt.date.today().isoformat()

    touches, mtimes = [], {}
    for rel in _fichiers_non_commites(root):
        if _exclu(rel, exclusions):
            continue
        try:
            mtime = (root / rel).stat().st_mtime
        except OSError:
            continue
        if mtime + 1 < debut:
            continue  # modifié avant la session : pas à cette session de le committer
        touches.append(rel)
        mtimes[rel] = mtime
    ignores = _attribuer(payload, debut, mtimes, root) if touches else {}
    touches = [rel for rel in touches if rel not in ignores]
    try:
        hors_depot = _travail_hors_depot(root, payload)
    except Exception:
        hors_depot = []
    if not touches and not hors_depot:
        if not ignores:
            return None
        empreinte = hashlib.sha1("\n".join(sorted(ignores)).encode("utf-8")).hexdigest()[:12]
        return {"decision": None, "ignores": ignores, "empreinte": empreinte, "fichiers": [], "root": root}

    par_entite, hors_entite = {}, []
    for rel in touches:
        ent = _entite(root, rel)
        if ent is None:
            hors_entite.append(rel)
        else:
            par_entite.setdefault(ent, []).append(rel)

    blocs, avertissements = [], []
    for ent, fichiers in sorted(par_entite.items()):
        maj_ok, taille_kb, max_kb, derniere_maj = _analyser_memory(root, ent, aujourd_hui)
        details = [f"{len(fichiers)} fichier(s) non committé(s)"]
        if not maj_ok:
            details.append(f"MEMORY.md derniere_maj {derniere_maj} ≠ {aujourd_hui}")
        if taille_kb > max_kb:
            avertissements.append(f"{ent}/MEMORY.md {taille_kb:.1f} Ko > {max_kb} Ko → re-synthèse bornée via /documente {ent}")
        blocs.append(f"{ent} ({' ; '.join(details)})")
    if hors_entite:
        apercu = ", ".join(hors_entite[:3]) + (" …" if len(hors_entite) > 3 else "")
        blocs.append(f"hors entité : {len(hors_entite)} fichier(s) non committé(s) ({apercu})")

    if hors_depot:
        blocs.append(
            f"travail dans {', '.join(hors_depot)} sans /documente : documenter le subject du thème "
            f"dans ce dépôt (grep -rl --include=MEMORY.md '<thème>' .), pas le MEMORY.md du dépôt du code"
        )

    cle = sorted(touches) + [f"hors-depot:{d}" for d in hors_depot]
    empreinte = hashlib.sha1("\n".join(cle).encode("utf-8")).hexdigest()[:12]
    reason = (
        "Checklist post-bloc incomplète — " + " ; ".join(blocs)
        + ". Terminer memory (/documente <path>) → commit ciblé → push, ou justifier ⏭️ en 1 ligne."
    )
    if avertissements:
        reason += " Avertissement : " + " ; ".join(avertissements) + "."
    return {"decision": "block", "reason": reason, "empreinte": empreinte, "fichiers": touches,
            "ignores": ignores, "root": root}


def main():
    try:
        brut = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        payload = json.loads(brut) if brut and brut.strip() else {}
    except Exception:
        return
    if not isinstance(payload, dict):
        return
    try:
        resultat = evaluer(payload)
    except Exception:
        return
    if not resultat:
        return
    root = resultat["root"]
    session = payload.get("session_id")
    if resultat.get("decision") is None:
        # Rien à reprocher à cette session : trace d'audit des fichiers laissés à leur auteur, une fois.
        if not _deja_signale(root, session, resultat["empreinte"], event="ignore"):
            _journal(root, {"event": "ignore", "session_id": session, "empreinte": resultat["empreinte"],
                            "ignores": resultat["ignores"], "cwd": payload.get("cwd") or ""})
        return
    if _deja_signale(root, session, resultat["empreinte"]):
        return
    _journal(root, {
        "event": "block",
        "session_id": session,
        "empreinte": resultat["empreinte"],
        "fichiers": resultat["fichiers"],
        "ignores": resultat.get("ignores") or {},
        "cwd": payload.get("cwd") or "",
    })
    sys.stdout.write(json.dumps({"decision": "block", "reason": resultat["reason"]}, ensure_ascii=True))


if __name__ == "__main__":
    main()
    sys.exit(0)
