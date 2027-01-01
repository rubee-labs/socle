#!/usr/bin/env python3
"""verrou_lib.py — un seul /documente à la fois régénère un MEMORY.md (SOCLE 0.9.0).

Pourquoi (brique 13 du bureau des agents, ARCHITECTURE-CIBLE 4.8) : aucun sujet n'a de propriétaire, et
plusieurs agents écrivent dans la même mémoire, chacun depuis son clone. Deux régénérations simultanées du
même MEMORY.md donneraient deux synthèses concurrentes, la seconde écrasant la première.

Deux modes, choisis par l'environnement :
- **bureau** : `SOCLE_VERROU_MCP` donne le `mcp.json` du passage (le répartiteur du bureau le pose). Le verrou
  est demandé à la porte MCP du bureau (`memoire__verrouiller`, puis `memoire__liberer`), sous l'identité du
  jeton du passage ; le serveur est `eaisy` (`SOCLE_VERROU_SERVEUR` pour un autre). Tenu par un autre agent :
  on attend, au plus `SOCLE_VERROU_ATTENTE_S` secondes (défaut 180). Porte injoignable : refus, rien n'est
  écrit. Sous ce verrou, finalise se remet d'abord à jour de l'origine (`git pull --rebase --autostash`),
  pour régénérer sur ce que l'agent précédent a poussé ;
- **local** (sans bureau : sessions de Benjamin et des salariés) : un `flock` dans le dossier git du clone.
  Deux /documente du même clone passent l'un après l'autre ; rien d'autre ne change.

Python 3 stdlib uniquement (compatible 3.9).
"""
import contextlib
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ENV_MCP = "SOCLE_VERROU_MCP"
ENV_SERVEUR = "SOCLE_VERROU_SERVEUR"
ENV_ATTENTE = "SOCLE_VERROU_ATTENTE_S"
ATTENTE_S = 180.0
DUREE_S = 600  # le verrou du bureau expire seul : un /documente tué ne bloque pas le sujet
PAS_S = 0.5


class VerrouRefuse(RuntimeError):
    """Le verrou n'a pas été obtenu : rien ne doit être écrit."""


def _git(chemin, *args):
    return subprocess.run(["git", "-C", str(chemin), *args], capture_output=True, text=True)


def _depot(origine, racine):
    """rubee-labs/claude-enterprise pour git@github.com:rubee-labs/claude-enterprise.git, pour l'alias SSH d'un poste
    (git@github-claude-enterprise:…) comme pour https://github.com/… : l'hôte change d'un clone à l'autre, pas le
    dépôt. Le chemin absolu pour une origine locale (relative au clone : deux clones la nomment autrement)."""
    o = origine.strip()
    m = re.match(r"^[\w.-]+@[\w.-]+:(.+)$", o)
    if m:
        o = m.group(1)
    elif o.startswith("file://"):
        o = str(Path(o[len("file://"):]).resolve())
    elif "://" in o:
        o = re.sub(r"^[a-z+]+://[^/]+/", "", o)
    else:
        o = str((Path(racine) / o).resolve())
    return re.sub(r"\.git$", "", o.rstrip("/"))


def identifiant(sujet):
    """Le même nom pour le même MEMORY.md dans tous les clones : <dépôt d'origine>:<chemin dans le dépôt>."""
    sujet = Path(sujet).resolve()
    racine = _git(sujet, "rev-parse", "--show-toplevel")
    if racine.returncode != 0:
        return f"local:{sujet}"
    racine = Path(racine.stdout.strip())
    origine = _git(racine, "remote", "get-url", "origin")
    depot = _depot(origine.stdout, racine) if origine.returncode == 0 and origine.stdout.strip() else f"local:{racine}"
    rel = sujet.relative_to(racine).as_posix() if sujet != racine else "."
    return f"{depot}:{rel}"


def _attente():
    try:
        v = float(os.environ.get(ENV_ATTENTE, ATTENTE_S))
    except ValueError:
        return ATTENTE_S
    return v if v >= 0 else ATTENTE_S


def mode():
    return "bureau" if os.environ.get(ENV_MCP) else "local"


# ------------------------------------------------------------------ local

@contextlib.contextmanager
def _verrou_local(cle, sujet):
    import fcntl

    # --git-common-dir : le même dossier pour un clone et ses worktrees ; relatif au sujet selon la version de git.
    commun = _git(sujet, "rev-parse", "--git-common-dir")
    if commun.returncode == 0 and commun.stdout.strip():
        dossier = (Path(sujet) / commun.stdout.strip()).resolve() / "socle-verrous"
    else:
        dossier = Path(tempfile.gettempdir()) / "socle-verrous"
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / (hashlib.sha256(cle.encode("utf-8")).hexdigest()[:16] + ".lock")
    fin = time.monotonic() + _attente()
    f = open(chemin, "a+", encoding="utf-8")
    try:
        attendu = False
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                attendu = True
                if time.monotonic() >= fin:
                    raise VerrouRefuse(f"MEMORY.md de {cle} en cours de régénération par un autre /documente de ce "
                                       f"clone depuis plus de {_attente():.0f} s ; relancer finalise plus tard")
                time.sleep(PAS_S)
        f.seek(0)
        f.truncate()
        f.write(json.dumps({"sujet": cle, "pid": os.getpid(), "depuis": time.time()}) + "\n")
        f.flush()
        yield {"mode": "local", "sujet": cle, "attendu": attendu}
    finally:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()


# ------------------------------------------------------------------ bureau

def _serveur():
    chemin = os.environ[ENV_MCP]
    nom = os.environ.get(ENV_SERVEUR) or "eaisy"
    try:
        with open(chemin, encoding="utf-8") as f:
            serveur = json.load(f)["mcpServers"][nom]
    except (OSError, ValueError, KeyError) as e:
        raise VerrouRefuse(f"{ENV_MCP}={chemin} : serveur {nom} illisible ({type(e).__name__})") from None
    entetes = dict(serveur.get("headers") or {})
    if serveur.get("headersHelper"):  # même forme que Claude Code : une commande qui écrit les en-têtes en JSON
        sortie = subprocess.run(serveur["headersHelper"], shell=True, capture_output=True, text=True, timeout=30)
        try:
            entetes.update(json.loads(sortie.stdout or "{}"))
        except ValueError:
            raise VerrouRefuse("headersHelper du serveur : sortie qui n'est pas du JSON") from None
    if not serveur.get("url"):
        raise VerrouRefuse(f"serveur {nom} de {chemin} sans url")
    return serveur["url"], entetes


def _appeler(url, entetes, outil, arguments):
    corps = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": outil, "arguments": arguments}}).encode("utf-8")
    tete = {**entetes, "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18"}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=corps, headers=tete), timeout=30) as r:
            reponse = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise VerrouRefuse(f"porte du bureau : HTTP {e.code} sur {outil}") from None
    except (OSError, ValueError) as e:
        raise VerrouRefuse(f"porte du bureau injoignable ({type(e).__name__}) sur {outil}") from None
    if reponse.get("error"):
        raise VerrouRefuse(f"porte du bureau : {reponse['error'].get('message')} sur {outil}")
    try:
        return json.loads(reponse["result"]["content"][0]["text"])
    except (KeyError, IndexError, TypeError, ValueError):
        raise VerrouRefuse(f"porte du bureau : réponse illisible sur {outil}") from None


@contextlib.contextmanager
def _verrou_bureau(cle):
    url, entetes = _serveur()
    fin = time.monotonic() + _attente()
    attendu, tenu_par = False, None
    while True:
        r = _appeler(url, entetes, "memoire__verrouiller", {"sujet": cle, "duree_s": DUREE_S})
        if r.get("ok"):
            break
        if r.get("statut_http") != 423:
            raise VerrouRefuse(f"verrou refusé par le bureau : {r.get('erreur') or r}")
        attendu, tenu_par = True, r.get("tenu_par")
        if time.monotonic() >= fin:
            raise VerrouRefuse(f"MEMORY.md de {cle} tenu par {tenu_par} (jusqu'à {r.get('expire_le')}) depuis plus "
                               f"de {_attente():.0f} s ; relancer finalise plus tard")
        time.sleep(PAS_S)
    info = {"mode": "bureau", "sujet": cle, "verrou": r.get("verrou"), "attendu": attendu, "tenu_par": tenu_par,
            "liberation": None}
    try:
        yield info
    finally:
        try:
            lib = _appeler(url, entetes, "memoire__liberer", {"sujet": cle, "verrou": r.get("verrou")})
            info["liberation"] = "ok" if lib.get("ok") else (lib.get("erreur") or "refusée")
        except VerrouRefuse as e:  # il expirera seul
            info["liberation"] = str(e)


@contextlib.contextmanager
def verrou(sujet):
    """Tient le verrou de régénération du MEMORY.md de `sujet` ; lève VerrouRefuse s'il n'est pas obtenu."""
    cle = identifiant(sujet)
    if mode() == "bureau":
        with _verrou_bureau(cle) as info:
            yield info
    else:
        with _verrou_local(cle, sujet) as info:
            yield info


def se_remettre_a_jour(sujet):
    """Sous le verrou du bureau : rejoue les commits locaux sur l'origine. Rend None, ou l'erreur."""
    racine = _git(sujet, "rev-parse", "--show-toplevel")
    if racine.returncode != 0:
        return None
    racine = racine.stdout.strip()
    if _git(racine, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").returncode != 0:
        return None  # pas de branche suivie : rien à rejoindre
    r = _git(racine, "pull", "--rebase", "--autostash", "-q")
    if r.returncode != 0:
        _git(racine, "rebase", "--abort")
        return (r.stderr or r.stdout).strip()[-1000:] or "git pull --rebase en échec"
    return None
