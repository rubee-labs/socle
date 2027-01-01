#!/usr/bin/env python3
"""
documente_engine.py — Couche déterministe du skill /documente.

Frère de forge_engine.py. Extrait les phases mécaniques du skill
(infer-type, patch-frontmatter, scan, commit, etc.) pour économiser
des tokens LLM et éliminer le risque de corruption YAML.

Usage CLI :
  python3 documente_engine.py <command> [args]

Toutes les commandes retournent un JSON sur stdout au format :
  {"ok": true, "version": 1, ...}
ou
  {"ok": false, "version": 1, "error": "...", "code": "..."}

Exit code 0 toujours (sauf crash Python). Le skill teste `ok` du JSON.
"""

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from forge_lib import find_subjects, get_project_dir, iter_memory_files, load_forge_config, parse_frontmatter
from subject_lib import DEFAULT_CAPABILITIES, load_type_index, resolve_type, type_capabilities
from documente_lib import patch_frontmatter_file, parse_nested_dict_block
from convert_lib import convert_memory_text, new_memory_text

VERSION = 1

LOG_PATH = Path(__file__).resolve().parent / "documente_engine.log"


def _log_invocation(cmd, args_dict, duration_ms, ok, code=None):
    """Append-only log : 1 ligne JSON par invocation, pour mesurer perf."""
    try:
        entry = {
            "ts": _dt.datetime.now().isoformat(),
            "pid": os.getpid(),
            "cmd": cmd,
            "args": args_dict,
            "duration_ms": duration_ms,
            "ok": ok,
            "code": code,
        }
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


def _ok(**payload):
    return {"ok": True, "version": VERSION, **payload}


def _err(message, code="generic_error", **extra):
    return {"ok": False, "version": VERSION, "error": message, "code": code, **extra}


def cmd_list_subjects(args):
    """Liste tous les subjects du dépôt : MEMORY.md avec forging_state, où qu'il soit (0.7.0)."""
    project_dir = get_project_dir()
    subjects = []
    for memory_md, fm in find_subjects(project_dir):
        last_event = fm.get("last_event")
        last_event_date = last_event.get("date") if isinstance(last_event, dict) else None
        subjects.append({
            "path": str(memory_md.parent.relative_to(project_dir)),
            "forging_state": fm.get("forging_state"),
            "type": fm.get("type"),
            "last_event_date": last_event_date,
        })
    return _ok(subjects=sorted(subjects, key=lambda s: s["path"]))


def cmd_prepare(args):
    """Phase A (0.7.0) : un dossier est un subject si son MEMORY.md porte forging_state.

    Plus d'aiguillage par chemin. Rend l'état (subject, à convertir, à créer),
    le type (en-tête > type_by_path > choix de Claude) et ses capacités, qui
    disent quelles phases de /documente s'appliquent.
    """
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path
    rel_path = str(p.relative_to(project_dir)) if p.is_relative_to(project_dir) else str(p)
    memory_md = p / "MEMORY.md"
    exists = memory_md.is_file()
    fm = parse_frontmatter(memory_md) if exists else None
    is_subject = bool(fm) and "forging_state" in fm
    rt = resolve_type(p, project_dir)
    type_index = load_type_index(project_dir)
    if rt["type"]:
        caps, known = type_capabilities(rt["type"], type_index)
    else:
        caps, known = list(DEFAULT_CAPABILITIES), False
    out = _ok(
        path=rel_path,
        is_subject=is_subject,
        subject_exists=exists,
        needs_conversion=exists and not is_subject,
        needs_creation=not exists,
        type=rt["type"],
        type_source=rt["source"],
        type_known=known,
        capabilities=caps,
        known_types=sorted(type_index),
        name_pattern=(type_index.get(rt["type"]) or {}).get("name_pattern") if rt["type"] else None,
        default_name=p.name,
        current_frontmatter=fm,
    )
    if is_subject:
        out.update(_contexte_redaction(p, caps))
    return out


def _sections_texte(memory_md):
    """{'## Titre': corps} des sections d'un MEMORY.md, dans l'ordre du fichier."""
    _, body = _split_fm(memory_md.read_text(encoding="utf-8"))
    return {t: body[s:e].split("\n", 1)[1].strip("\n") if "\n" in body[s:e] else ""
            for t, s, e in _sections(body)}


def _contexte_redaction(subject, caps):
    """0.8.0 : tout ce qu'il faut à Claude pour rédiger sans relire les fichiers.

    forge_result (état), edges (capacité links), memoire (check-memory), sections actuelles,
    Quick actuel de chaque cible de cascade. Une erreur n'empêche pas prepare : elle va dans warnings.
    """
    from forge_engine import forge_subject
    from autolink_engine import extract_typed_edges

    ctx = {"warnings": [], "edges": [], "cascade_quick": []}
    try:
        ctx["forge_result"] = forge_subject(subject)
    except Exception as e:  # noqa: BLE001 — prepare ne doit jamais échouer pour ça
        ctx["forge_result"] = None
        ctx["warnings"].append(f"forge_subject : {e}")
    if "links" in caps:
        try:
            ctx["edges"] = (extract_typed_edges(subject) or {}).get("edges", [])
        except Exception as e:  # noqa: BLE001
            ctx["warnings"].append(f"autolink : {e}")
    mem = cmd_check_memory(argparse.Namespace(path=str(subject)))
    ctx["memoire"] = {k: v for k, v in mem.items() if k not in ("ok", "version")}
    ctx["sections"] = _sections_texte(subject / "MEMORY.md")
    ctx.update(_faits_pour_redaction(subject))
    for c in (ctx["forge_result"] or {}).get("cascade") or []:
        if not c.get("subject_path"):
            continue
        chemin = _abs(c["subject_path"])
        if (chemin / "MEMORY.md").is_file():
            ctx["cascade_quick"].append({
                "path": _rel(chemin),
                "quick": next((v for k, v in _sections_texte(chemin / "MEMORY.md").items() if "Quick" in k), ""),
            })
    return ctx


def _faits_pour_redaction(subject):
    """0.9.0 : les faits du sujet (events/ de type fait), pour ne citer que ceux qui sont en vigueur.

    Rien pour un sujet sans fait : sa sortie de prepare ne change pas.
    """
    import faits_lib

    faits = faits_lib.lire_faits(subject)
    if not faits:
        return {}
    return {"faits": {
        "en_vigueur": [faits_lib.pour_json(f) for f in faits_lib.en_vigueur(faits)],
        "remplaces": [faits_lib.pour_json(f) for f in faits if f["remplace_par"]],
        "contradictions": faits_lib.contradictions(faits),
        "cites_dans_memory": faits_lib.cites((subject / "MEMORY.md").read_text(encoding="utf-8"), faits),
        "consigne": ("Ne citer dans les sections que des faits en vigueur ; un fait remplacé ne se cite jamais. "
                     "La section « ## Faits en vigueur » est écrite par finalise. Un fait nouveau va dans un bloc "
                     "« @@@ fait <slug> » : finalise marque celui qu'il remplace."),
    }}


def _abs(chemin):
    """Chemin rendu par forge_engine (relatif au dossier projet) en chemin absolu, quel que soit le cwd."""
    chemin = Path(chemin)
    return (chemin if chemin.is_absolute() else get_project_dir() / chemin).resolve()


def _rel(chemin):
    project_dir = get_project_dir()
    chemin = Path(chemin)
    return str(chemin.relative_to(project_dir)) if chemin.is_relative_to(project_dir) else str(chemin)


def cmd_migrate(args):
    """Liste les MEMORY.md à l'ancien format et le type que chacun recevrait.

    Lecture seule : il n'y a pas de conversion en masse (design 2026-10-10 §3),
    /documente convertit au fil de l'eau.
    """
    if not args.dry_run:
        return _err(
            "forge migrate n'écrit rien : relancer avec --dry-run. "
            "La conversion se fait au fil de l'eau par /documente.",
            code="dry_run_required",
        )
    project_dir = get_project_dir()
    config = load_forge_config(project_dir)
    pending = []
    for memory in iter_memory_files(project_dir):
        fm = parse_frontmatter(memory)
        if fm and "forging_state" in fm:
            continue
        rt = resolve_type(memory.parent, project_dir, config)
        pending.append({
            "path": str(memory.parent.relative_to(project_dir)),
            "type": rt["type"],
            "type_source": rt["source"],
        })
    by_source = {}
    for item in pending:
        by_source[item["type_source"]] = by_source.get(item["type_source"], 0) + 1
    return _ok(pending=pending, total=len(pending), by_source=by_source)


def cmd_infer_type(args):
    """Phase 0c : inférer le type d'un subject selon 4 stratégies."""
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path

    # Stratégie 1 : type explicite dans MEMORY.md
    memory_md = p / "MEMORY.md"
    if memory_md.is_file():
        fm = parse_frontmatter(memory_md) or {}
        if fm.get("type"):
            return _ok(
                type=fm["type"],
                strategy="from_frontmatter",
                type_exists=_type_exists(p, fm["type"]),
            )

    # Stratégie 2 : 1 seul type dans <parent>/types/
    parent = _subject_parent(p)
    if parent:
        types_dir = parent / "types"
        if types_dir.is_dir():
            existing_types = sorted(d.name for d in types_dir.iterdir() if d.is_dir())
            if len(existing_types) == 1:
                return _ok(
                    type=existing_types[0],
                    strategy="single_parent_type",
                    type_exists=True,
                )

            # Stratégie 3 : naming convention <type>-<rest>
            # Chercher le type LE PLUS LONG qui matche (sinon "supplier-order" matche aussi pour un subject "supplier-x")
            name = p.name
            best_match = None
            for t in existing_types:
                if name == t or name.startswith(t + "-"):
                    if best_match is None or len(t) > len(best_match):
                        best_match = t
            if best_match:
                return _ok(
                    type=best_match,
                    strategy="from_naming",
                    type_exists=True,
                )

            # Stratégie 4 : plusieurs candidats
            return _ok(
                type=None,
                strategy="ambiguous",
                candidates=existing_types,
                type_exists=False,
            )

    # Stratégie 5 : aucun type trouvable
    return _ok(
        type=None,
        strategy="none",
        candidates=[],
        type_exists=False,
    )


def _subject_parent(subject_path):
    """Retourne le parent qui contient subjects/ et types/. Ex: services/achats/."""
    p = subject_path.resolve() if subject_path.exists() else subject_path
    # Si le path n'existe pas, on remonte quand même via les parts
    parts = p.parts
    for i, part in enumerate(parts):
        if part == "subjects" and i > 0:
            return Path(*parts[:i])
    return None


def _type_exists(subject_path, type_name):
    parent = _subject_parent(subject_path)
    if not parent:
        return False
    return (parent / "types" / type_name).is_dir()


def cmd_patch_frontmatter(args):
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path
    memory_md = p / "MEMORY.md" if p.is_dir() else p
    if not memory_md.is_file():
        return _err(f"MEMORY.md not found at {memory_md}", code="missing_file")
    try:
        patch = json.loads(args.patch)
    except json.JSONDecodeError as e:
        return _err(f"invalid JSON patch: {e}", code="invalid_patch")
    if not isinstance(patch, dict):
        return _err("patch must be a JSON object", code="invalid_patch")
    try:
        result = patch_frontmatter_file(
            memory_md, patch,
            dry_run=args.dry_run,
            expected_hash=args.expected_hash,
        )
    except (ValueError, OSError) as e:
        return _err(str(e), code="patch_failed")
    rel_path = str(memory_md.relative_to(project_dir)) if memory_md.is_relative_to(project_dir) else str(memory_md)
    if result.get("stale_hash"):
        return _err(
            f"stale hash: expected {result['expected_hash']}, got {result['before_hash']}",
            code="stale_hash",
            path=rel_path,
            **result,
        )
    return _ok(path=rel_path, **result)


def cmd_compute_hash(args):
    """Calcule le sha256[:12] d'un MEMORY.md. À utiliser avant un patch concurrent.

    Workflow type :
      1. h=$(forge documente compute-hash path/to/subject)
      2. ... autres opérations ...
      3. forge documente patch-frontmatter path/to/subject '{"k":"v"}' --expected-hash $h

    Si quelqu'un (autre session, hook scanner, /documente concurrent) a touché
    le fichier entre 1 et 3, l'étape 3 fail avec `stale_hash` plutôt que d'écraser.
    """
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path
    memory_md = p / "MEMORY.md" if p.is_dir() else p
    if not memory_md.is_file():
        return _err(f"MEMORY.md not found at {memory_md}", code="missing_file")
    content = memory_md.read_text(encoding="utf-8")
    h = hashlib.sha256(content.encode()).hexdigest()[:12]
    rel_path = str(memory_md.relative_to(project_dir)) if memory_md.is_relative_to(project_dir) else str(memory_md)
    return _ok(path=rel_path, hash=h)


def cmd_commit_atomic(args):
    """Stage les paths, commit (ces paths seulement), et push optionnellement.

    Chemins relatifs résolus depuis le dossier projet (`CLAUDE_FORGE_PROJECT_DIR`,
    sinon la racine git) — les mêmes chemins que `prepare`, `write-capture`, etc. ;
    à défaut depuis la racine git (0.7.2). Le message est committé tel quel : les
    trailers (Co-Authored-By…) sont à la charge de l'appelant.
    """
    raw = [p.strip() for p in args.paths.split(",") if p.strip()]
    if not raw:
        return _err("no paths provided", code="invalid_args")

    project_dir = get_project_dir()
    try:
        repo_root_out = subprocess.run(
            ["git", "-C", str(project_dir), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        repo_root = repo_root_out.stdout.strip()
    except subprocess.CalledProcessError:
        return _err("not a git repository", code="not_git")

    paths = []
    for p in raw:
        cand = Path(p)
        if not cand.is_absolute():
            depuis_projet = project_dir / p
            depuis_racine = Path(repo_root) / p
            cand = depuis_projet if (depuis_projet.exists() or not depuis_racine.exists()) else depuis_racine
        paths.append(str(cand))

    try:
        subprocess.run(
            ["git", "-C", repo_root, "add", "--", *paths],
            capture_output=True, text=True, check=True,
        )
    except subprocess.CalledProcessError as e:
        return _err(f"git add failed: {e.stderr}", code="git_add_failed")

    diff = subprocess.run(
        ["git", "-C", repo_root, "diff", "--cached", "--name-only", "--", *paths],
        capture_output=True, text=True, check=True,
    )
    if not diff.stdout.strip():
        return _ok(noop=True, commit_sha=None, paths=paths, repo=repo_root)

    try:
        # `-- paths` : seuls ces chemins entrent dans le commit, même si d'autres
        # fichiers étaient déjà indexés (commit atomique au sens strict).
        subprocess.run(
            ["git", "-C", repo_root, "commit", "-m", args.message, "--", *paths],
            capture_output=True, text=True, check=True,
        )
    except subprocess.CalledProcessError as e:
        return _err(f"git commit failed: {e.stderr or e.stdout}", code="git_commit_failed")

    sha = subprocess.run(
        ["git", "-C", repo_root, "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    pushed = False
    if args.push:
        try:
            subprocess.run(
                ["git", "-C", repo_root, "push"],
                capture_output=True, text=True, check=True,
            )
            pushed = True
        except subprocess.CalledProcessError as e:
            return _err(f"git push failed: {e.stderr}", code="git_push_failed", commit_sha=sha)

    return _ok(noop=False, commit_sha=sha, pushed=pushed, paths=paths, repo=repo_root)


def cmd_scan_impacted(args):
    """Scanne les fichiers exécutants potentiellement impactés.

    Remonte les parents du subject jusqu'au repo root, et liste pour chaque parent
    les fichiers qui pourraient être affectés (skills, agents, configs).
    """
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path

    candidates = []
    seen = set()

    KIND_BY_NAME = {
        "SKILL.md": "skill",
        "agent.yaml": "agent",
        "brief.yaml": "brief",
        "config.yaml": "config",
    }

    cursor = p.resolve() if p.exists() else p
    project_parent = project_dir.parent
    while cursor != cursor.parent:
        if cursor.is_dir():
            for entry in cursor.iterdir():
                if entry.is_file() and entry.name in KIND_BY_NAME:
                    resolved = entry.resolve()
                    if resolved in seen:
                        continue
                    seen.add(resolved)
                    rel = str(entry.relative_to(project_dir)) if entry.is_relative_to(project_dir) else str(entry)
                    candidates.append({"path": rel, "kind": KIND_BY_NAME[entry.name]})
        if cursor == project_dir or cursor == project_parent:
            break
        cursor = cursor.parent

    rel_scanned = str(p.relative_to(project_dir)) if p.is_relative_to(project_dir) else str(p)
    return _ok(candidates=candidates, scanned_from=rel_scanned)


def cmd_check_coherence(args):
    """Compare les paramètres d'une nouvelle décision aux active_decisions actuelles."""
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path

    try:
        new_params = json.loads(args.decision_yaml)
    except json.JSONDecodeError as e:
        return _err(f"invalid JSON: {e}", code="invalid_args")
    if not isinstance(new_params, dict):
        return _err("decision-yaml must be a JSON object", code="invalid_args")

    memory_md = p / "MEMORY.md"
    if not memory_md.is_file():
        return _err(f"MEMORY.md not found at {memory_md}", code="missing_file")

    fm = parse_frontmatter(memory_md) or {}
    active = fm.get("active_decisions") or []

    conflicts = []
    for slug in active:
        decision_path = p / "decisions" / f"{slug}.yaml"
        if not decision_path.is_file():
            continue
        old_params = parse_nested_dict_block(decision_path, "parameters")
        if not old_params:
            continue
        conflicting_fields = []
        for k, v in new_params.items():
            if k in old_params and old_params[k] != v:
                conflicting_fields.append({
                    "field": k,
                    "old_value": old_params[k],
                    "new_value": v,
                })
        if conflicting_fields:
            conflicts.append({
                "old_decision": slug,
                "fields": conflicting_fields,
            })

    return _ok(conflicts=conflicts, active_count=len(active))


def cmd_write_capture(args):
    """Écrit un fichier discussion (.md) ou decision (.yaml) avec frontmatter composé côté Python."""
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path

    try:
        fm = json.loads(args.frontmatter)
    except json.JSONDecodeError as e:
        return _err(f"invalid JSON frontmatter: {e}", code="invalid_args")
    if not isinstance(fm, dict):
        return _err("frontmatter must be a JSON object", code="invalid_args")

    body_file = Path(args.body_file)
    if not body_file.is_file():
        return _err(f"body file not found: {body_file}", code="missing_file")
    body = body_file.read_text(encoding="utf-8")

    if args.kind == "discussion":
        target_dir = p / "discussions"
        ext = ".md"
    else:
        target_dir = p / "decisions"
        ext = ".yaml"
    target_dir.mkdir(parents=True, exist_ok=True)

    target = target_dir / f"{args.slug}{ext}"
    if target.exists():
        return _err(f"file already exists: {target}", code="exists")

    target.write_text(_contenu_capture(fm, body), encoding="utf-8")
    rel = str(target.relative_to(project_dir)) if target.is_relative_to(project_dir) else str(target)
    if args.kind == "decision":
        missing = madr_missing(body)
        warnings = []
        if missing:
            warnings.append(
                "champs MADR absents du corps de la décision : " + ", ".join(missing)
                + " — une décision documente les options écartées (options_considerees)"
                " et la preuve qui confirmera son application (confirmation)"
            )
        return _ok(written=rel, madr_missing=missing, warnings=warnings)
    return _ok(written=rel)


def _cible_capture(subject, kind, slug):
    return subject / ("discussions" if kind == "discussion" else "decisions") / (
        f"{slug}.md" if kind == "discussion" else f"{slug}.yaml")


def _contenu_capture(fm, body):
    """Contenu exact d'une capture : frontmatter composé par Python, puis le corps."""
    fm_lines = ["---"]
    for k, v in fm.items():
        if isinstance(v, dict):
            fm_lines.append(f"{k}:")
            for subk, subv in v.items():
                fm_lines.append(f"  {subk}: {_yaml_scalar(subv)}")
        elif isinstance(v, list):
            if not v:
                fm_lines.append(f"{k}: []")
            else:
                fm_lines.append(f"{k}:")
                for item in v:
                    fm_lines.append(f"  - {_yaml_scalar(item)}")
        else:
            fm_lines.append(f"{k}: {_yaml_scalar(v)}")
    fm_lines.append("---")
    fm_lines.append("")

    content = "\n".join(fm_lines) + body
    if not content.endswith("\n"):
        content += "\n"
    return content


MADR_KEYS = ("options_considerees", "confirmation")


def madr_missing(body):
    """Clés MADR attendues à la racine du corps YAML d'une décision (décision CE 2026-09-07).

    Une clé indentée (imbriquée) ne compte pas : le lecteur cherche `options_considerees:`
    et `confirmation:` en colonne 0.
    """
    present = set()
    for line in body.splitlines():
        for key in MADR_KEYS:
            if line.startswith(key + ":"):
                present.add(key)
    return [k for k in MADR_KEYS if k not in present]


def _yaml_scalar(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if any(c in s for c in [":", "#"]) and not (s.startswith('"') and s.endswith('"')):
        return f'"{s}"'
    return s


def cmd_cascade_last_event(args):
    """Met à jour le frontmatter `last_event` d'un linked subject."""
    project_dir = get_project_dir()
    root = Path(args.root_path)
    linked = Path(args.linked_path)
    if not root.is_absolute():
        root = project_dir / args.root_path
    if not linked.is_absolute():
        linked = project_dir / args.linked_path

    linked_memory = linked / "MEMORY.md"
    if not linked_memory.is_file():
        return _err(f"linked MEMORY.md not found at {linked_memory}", code="missing_file")

    today = _dt.date.today().isoformat()
    new_event = {
        "date": today,
        "type": f"cascaded_from_{root.name}",
        "ref": args.event_ref,
    }
    patch = {"last_event": new_event}
    try:
        result = patch_frontmatter_file(linked_memory, patch, dry_run=False)
    except (ValueError, OSError) as e:
        return _err(str(e), code="patch_failed")
    rel = str(linked.relative_to(project_dir)) if linked.is_relative_to(project_dir) else str(linked)
    return _ok(linked_path=rel, **result)


# ---------------------------------------------------------------------------
# MEMORY.md borné (décision CE 2026-09-06 — re-synthèse bornée, jamais append)
# ---------------------------------------------------------------------------

DEFAULT_MEMORY_MAX_KB = 8
RE_SECTION = re.compile(r"^## .*$", re.M)
RE_JOURNAL_LINE = re.compile(r"^\s*-\s+\**\d{4}-\d{2}-\d{2}", re.M)
# Titres de sous-section datés (« ### Décision du 2026-08-04 … », « ### Exécution du … ») :
# l'autre forme de journal, celle qui avait gonflé un subject à 66 Ko (incident 2026-10-10).
# 0.7.2 : seulement un titre qui COMMENCE par une date ou par un mot de journal
# (Décision, Exécution, Checkpoint, Run, Session, Journal, Bilan, Point) suivi d'une date.
# Un titre thématique daté (« ### Vague 3 P4 — bench_engine (2026-05-24) ») n'est pas un journal.
RE_JOURNAL_HEADING = re.compile(
    r"^###+\s+(?:\d{4}-\d{2}-\d{2}"
    r"|(?:D[ée]cision|Ex[ée]cution|Checkpoint|Run|Session|Journal|Bilan|Point)\b[^\n]*?\d{4}-\d{2}-\d{2})",
    re.M | re.I,
)
RE_DERNIERE_MAJ = re.compile(r"^(derniere_maj:\s*).*$", re.M)
RE_MAX_KB = re.compile(r"^memory_max_kb:\s*(\d+)", re.M)


def _memory_path(args_path):
    project_dir = get_project_dir()
    p = Path(args_path)
    if not p.is_absolute():
        p = project_dir / args_path
    if p.is_dir():
        p = p / "MEMORY.md"
    return p


def _split_fm(content):
    """Retourne (frontmatter_text_ou_'', body). Le frontmatter inclut ses deux '---'."""
    if content.startswith("---"):
        m = re.match(r"^---\n.*?\n---\n?", content, re.DOTALL)
        if m:
            return content[: m.end()], content[m.end():]
    return "", content


def _sections(body):
    """Liste [(titre, start, end)] des sections '## ' du corps (end exclusif)."""
    heads = list(RE_SECTION.finditer(body))
    out = []
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(body)
        out.append((h.group(0).strip(), h.start(), end))
    return out


def cmd_check_memory(args):
    """Diagnostic déterministe d'un MEMORY.md : taille vs plafond, sections, lignes de journal, derniere_maj."""
    md = _memory_path(args.path)
    if not md.is_file():
        return _err(f"MEMORY.md not found: {md}", code="missing_file")
    content = md.read_text(encoding="utf-8")
    fm, body = _split_fm(content)
    size_kb = round(len(content.encode("utf-8")) / 1024, 1)
    m_kb = RE_MAX_KB.search(fm)
    max_kb = int(m_kb.group(1)) if m_kb else DEFAULT_MEMORY_MAX_KB
    m_maj = re.search(r"^derniere_maj:\s*[\"']?(\d{4}-\d{2}-\d{2})", fm, re.M)
    sections = _sections(body)
    journal = {}
    journal_headings = {}
    for title, s, e in sections:
        n = len(RE_JOURNAL_LINE.findall(body[s:e]))
        if n:
            journal[title] = n
        h = len(RE_JOURNAL_HEADING.findall(body[s:e]))
        if h:
            journal_headings[title] = h
    decisions = 0
    for title, s, e in sections:
        if re.match(r"^## D[ée]cisions actives", title):
            decisions = len(re.findall(r"^\s*(?:-|\d+\.)\s+", body[s:e], re.M))
    return _ok(
        path=str(md),
        size_kb=size_kb,
        max_kb=max_kb,
        over=size_kb > max_kb,
        derniere_maj=m_maj.group(1) if m_maj else None,
        derniere_maj_today=(m_maj.group(1) == _dt.date.today().isoformat()) if m_maj else False,
        sections=[title for title, _, _ in sections],
        journal_lines=journal,
        journal_headings=journal_headings,
        decisions_actives=decisions,
        has_quick=any(re.match(r"^## (⚡ )?Quick", title) for title, _, _ in sections),
    )


def cmd_patch_section(args):
    """Remplace (ou crée) le corps d'une section '## X' d'un MEMORY.md par le contenu d'un fichier.

    Ne touche à rien d'autre : les autres sections et le frontmatter sont conservés octet pour
    octet. Option --touch-derniere-maj : met derniere_maj à aujourd'hui (créé s'il manque).
    Option --expected-hash : refus si le fichier a changé depuis (stale_hash).
    """
    md = _memory_path(args.path)
    if not md.is_file():
        return _err(f"MEMORY.md not found: {md}", code="missing_file")
    body_file = Path(args.body_file)
    if not body_file.is_file():
        return _err(f"body file not found: {body_file}", code="missing_file")
    content = md.read_text(encoding="utf-8")
    if args.expected_hash:
        actual = hashlib.sha256(content.encode("utf-8")).hexdigest()[:12]
        if actual != args.expected_hash:
            return _err("file changed since expected hash", code="stale_hash", actual_hash=actual)

    title = args.section.strip()
    if not title.startswith("## "):
        title = "## " + title
    new_body = body_file.read_text(encoding="utf-8").strip("\n")
    block = f"{title}\n\n{new_body}\n\n" if new_body else f"{title}\n\n"

    fm, body = _split_fm(content)
    action = "created"
    for sec_title, s, e in _sections(body):
        if sec_title == title:
            body = body[:s] + block + body[e:]
            action = "replaced"
            break
    if action == "created":
        body = body.rstrip("\n") + "\n\n" + block

    if args.touch_derniere_maj:
        today = _dt.date.today().isoformat()
        if RE_DERNIERE_MAJ.search(fm):
            fm = RE_DERNIERE_MAJ.sub(lambda m: m.group(1) + today, fm, count=1)
        elif fm:
            fm = fm.replace("\n---", f"\nderniere_maj: {today}\n---", 1)
        else:
            fm = f"---\nderniere_maj: {today}\n---\n"

    new_content = fm + body.rstrip("\n") + "\n"
    if args.dry_run:
        return _ok(action=action, dry_run=True, size_kb_after=round(len(new_content.encode("utf-8")) / 1024, 1))
    md.write_text(new_content, encoding="utf-8")
    size_kb = round(len(new_content.encode("utf-8")) / 1024, 1)
    m_kb = RE_MAX_KB.search(fm)
    max_kb = int(m_kb.group(1)) if m_kb else DEFAULT_MEMORY_MAX_KB
    return _ok(action=action, path=str(md), size_kb_after=size_kb, max_kb=max_kb, over=size_kb > max_kb)


# ---------------------------------------------------------------------------
# finalise (0.8.0) — du paquet au commit en un appel, arrêts avant commit dès qu'il faut juger
# Spec : docs/superpowers/specs/2026-11-30-documente-en-trois-appels-design.md
# ---------------------------------------------------------------------------

def _ns(**kw):
    return argparse.Namespace(**kw)


def _ecrire_temp(texte):
    import tempfile
    fd, chemin = tempfile.mkstemp(prefix="documente-finalise-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(texte)
    return chemin


def _patch_section_si_change(memory_md, titre, corps):
    """Écrit la section seulement si son texte change ; rend True si écrit."""
    if _sections_texte(memory_md).get(titre, None) == corps.strip("\n"):
        return False
    tmp = _ecrire_temp(corps)
    try:
        r = cmd_patch_section(_ns(path=str(memory_md), section=titre, body_file=tmp, expected_hash=None,
                                  touch_derniere_maj=False, dry_run=False))
    finally:
        os.unlink(tmp)
    if not r.get("ok"):
        raise RuntimeError(f"patch-section {titre} : {r.get('error')}")
    return True


OKF = ("<!-- okf-links:start -->", "<!-- okf-links:end -->")


def _git_projet(*a):
    return subprocess.run(["git", "-C", str(get_project_dir()), *a], capture_output=True, text=True)


def _suivi(chemin):
    """Vrai si le fichier est connu de git (committé) ; un fichier non suivi vient d'un passage précédent."""
    return _git_projet("ls-files", "--error-unmatch", "--", str(chemin)).returncode == 0


def _differe_de_head(chemin):
    """Vrai si le fichier diffère de sa version committée (ou n'est pas committé)."""
    r = _git_projet("show", f"HEAD:{_rel(chemin)}")
    return r.returncode != 0 or r.stdout != Path(chemin).read_text(encoding="utf-8")


def cmd_finalise(args):
    """Enveloppe : verrou de régénération du MEMORY.md (0.9.0), puis toute erreur imprévue rend un JSON
    (contrat des commandes), jamais une trace.

    Un seul /documente à la fois régénère un MEMORY.md : verrou du bureau quand SOCLE_VERROU_MCP est posé (passage
    d'un poste), flock du clone sinon (verrou_lib). Verrou non obtenu : arrêt « verrou », rien n'est écrit.
    """
    from verrou_lib import VerrouRefuse, se_remettre_a_jour, verrou

    p = Path(args.path)
    if not p.is_absolute():
        p = get_project_dir() / args.path
    vide = {"etapes": [], "avertissements": [], "candidats": [], "fichiers": [], "sha": None}
    try:
        with verrou(p) as info:
            if info["mode"] == "bureau" and args.push:
                erreur = se_remettre_a_jour(p)
                if erreur:
                    r = _ok(statut="arret", arret={"raison": "synchro", "detail": erreur}, **vide)
                else:
                    r = _finalise_sous_verrou(args)
            else:
                r = _finalise_sous_verrou(args)
    except VerrouRefuse as e:
        return _ok(statut="arret", arret={"raison": "verrou", "detail": str(e)}, **vide)
    if isinstance(r, dict):
        r["verrou"] = {k: info.get(k) for k in ("mode", "sujet", "attendu", "tenu_par", "liberation")
                       if info.get(k) is not None}
    return r


def _finalise_sous_verrou(args):
    try:
        return _finalise(args)
    except Exception as e:  # noqa: BLE001
        return _err(f"{type(e).__name__}: {e}", code="erreur_interne")


def _finalise(args):
    """Applique le paquet rédigé par Claude, puis enchaîne cascade, frontmatter, contrôles et commit.

    Arrêts (statut "arret", rien n'est committé) : conflits (avant toute écriture), borne,
    quick_lies_manquants. Paquet invalide ou capture divergente : ok false, rien n'est écrit.
    """
    from paquet_lib import PaquetInvalide, lire_paquet
    from forge_engine import forge_subject
    from autolink_engine import extract_typed_edges

    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path
    md = p / "MEMORY.md"
    if not md.is_file():
        return _err(f"MEMORY.md not found at {md}", code="missing_file")
    try:
        paquet = lire_paquet(Path(args.paquet).read_text(encoding="utf-8"))
    except (OSError, PaquetInvalide) as e:
        return _err(str(e), code="paquet_invalide")

    rt = resolve_type(p, project_dir)
    caps, _ = type_capabilities(rt["type"], load_type_index(project_dir))
    etapes, avert, ecrits = [], [], []
    avant = md.read_text(encoding="utf-8")
    fm0 = parse_frontmatter(md) or {}

    def arret(raison, detail):
        return _ok(statut="arret", arret={"raison": raison, "detail": detail}, etapes=etapes,
                   avertissements=avert, candidats=[], fichiers=ecrits, sha=None)

    # 1-2. Tout ce qui peut refuser passe avant la première écriture.
    captures = [("discussion", c) for c in paquet["discussions"]] + [("decision", c) for c in paquet["decisions"]]
    for kind, c in captures:
        cible = _cible_capture(p, kind, c["slug"])
        if (cible.exists() and cible.read_text(encoding="utf-8") != _contenu_capture(c["frontmatter"], c["body"])
                and _suivi(cible)):
            return _err(f"file already exists: {cible}", code="exists")
    for r in paquet["rapports"]:
        cible = p / "rapports" / f"{r['slug']}.md"
        if cible.exists() and cible.read_text(encoding="utf-8") != r["body"].rstrip("\n") + "\n" and _suivi(cible):
            return _err(f"file already exists: {cible}", code="exists")
    import faits_lib
    if faits_lib.SECTION in paquet["sections"]:
        return _err(f"{faits_lib.SECTION} est écrite par finalise à partir de events/ : l'ôter du paquet",
                    code="paquet_invalide")
    for f in paquet["faits"]:
        try:
            faits_lib.valider(f["slug"], f["frontmatter"])
        except faits_lib.FaitInvalide as e:
            return _err(str(e), code="paquet_invalide")
        cible = p / "events" / f"{f['slug']}.md"
        if cible.exists() and _suivi(cible):
            deja_la = faits_lib.lire_fait(cible)
            if not deja_la or deja_la["cle"] != str(f["frontmatter"]["cle"]) \
                    or deja_la["valeur"] != str(f["frontmatter"]["valeur"]):
                return _err(f"file already exists: {cible}", code="exists")
    actuelles = _sections_texte(md)
    for titre, corps in paquet["sections"].items():
        if any(actuelles.get(titre, "").count(b) != corps.count(b) for b in OKF):
            return _err(f"{titre} : les balises {OKF[0]} / {OKF[1]} doivent être conservées telles quelles",
                        code="okf_links")
    retirees = {str(x)[1:] for x in ((paquet["frontmatter"] or {}).get("active_decisions") or [])
                if str(x).startswith("-")}
    for _, c in [x for x in captures if x[0] == "decision"]:
        params = c["frontmatter"].get("parameters")
        if isinstance(params, dict) and params and not _cible_capture(p, "decision", c["slug"]).exists():
            r = cmd_check_coherence(_ns(path=str(p), decision_yaml=json.dumps(params)))
            # Une ancienne décision archivée (fichier non active) ou retirée par le bloc frontmatter ne compte plus.
            conflits = [x for x in r.get("conflicts") or [] if x["old_decision"] not in retirees
                        and (parse_frontmatter(p / "decisions" / f"{x['old_decision']}.yaml") or {}).get("status") == "active"]
            r["conflicts"] = conflits
            if r.get("ok") and r.get("conflicts"):
                etapes.append(f"▸ C capture  (conflit avec {', '.join(x['old_decision'] for x in r['conflicts'])})")
                return arret("conflits", r["conflicts"])

    # 3. Captures (une capture identique déjà écrite est sautée : relance après un arrêt).
    nouvelles, deja = [], []   # deja : écrits par un passage précédent (arrêt puis relance), à committer aussi
    for kind, c in captures:
        cible = _cible_capture(p, kind, c["slug"])
        if cible.exists() and cible.read_text(encoding="utf-8") == _contenu_capture(c["frontmatter"], c["body"]):
            deja.append((kind, _rel(cible)))
            continue
        if cible.exists():
            cible.unlink()  # version non committée d'un passage précédent, corrigée par Claude
        tmp = _ecrire_temp(c["body"])
        try:
            r = cmd_write_capture(_ns(path=str(p), kind=kind, slug=c["slug"], body_file=tmp,
                                      frontmatter=json.dumps(c["frontmatter"], ensure_ascii=False)))
        finally:
            os.unlink(tmp)
        if not r.get("ok"):
            return _err(r.get("error"), code=r.get("code", "write_failed"))
        avert += r.get("warnings") or []
        ecrits.append(r["written"])
        nouvelles.append((kind, c))
    if nouvelles:
        etapes.append("▸ D write-capture  (" + " + ".join(f"1 {k}" for k, _ in nouvelles) + ")")

    # 3 bis (0.9.0). Faits : écrits dans events/, puis marque « remplacé par » sur ceux qu'ils remplacent.
    bilan_faits = _ecrire_faits(p, paquet["faits"], ecrits, deja, avert)
    if bilan_faits["ecrits"] or bilan_faits["marques"]:
        etapes.append(f"▸ D bis faits  ({len(bilan_faits['ecrits'])} écrit(s), {len(bilan_faits['marques'])} "
                      f"remplacé(s), {len(bilan_faits['contradictions'])} contradiction(s))")

    # 4. Sections et rapports.
    for titre, corps in paquet["sections"].items():
        _patch_section_si_change(md, titre, corps)
    for r in paquet["rapports"]:
        cible = p / "rapports" / f"{r['slug']}.md"
        if cible.exists() and cible.read_text(encoding="utf-8") == r["body"].rstrip("\n") + "\n":
            deja.append(("rapport", _rel(cible)))
        else:
            cible.parent.mkdir(parents=True, exist_ok=True)
            cible.write_text(r["body"].rstrip("\n") + "\n", encoding="utf-8")
            ecrits.append(_rel(cible))
    if paquet["sections"]:
        etapes.append(f"▸ F quick+détails  ({len(paquet['sections'])} section(s))")
    faits = faits_lib.lire_faits(p)
    if faits and _ecrire_section_faits(md, faits_lib.section(faits)):
        etapes.append("▸ F bis faits en vigueur")
    cites = faits_lib.cites(md.read_text(encoding="utf-8"), faits) if faits else []
    if cites:
        par_section = _sections_texte(md)
        detail = [dict(c, sections=[t for t, corps in par_section.items()
                                    if faits_lib.normaliser(c["valeur"]) in faits_lib.normaliser(corps)])
                  for c in cites]
        etapes.append(f"▸ F ter faits remplacés encore cités  ({len(cites)})")
        r = arret("fait_remplace_cite", detail)
        r["faits"] = bilan_faits
        return r

    # 5. Borne : MEMORY.md trop gros ou titres datés, sauf si Claude a déjà fourni le ## Détails.
    mem = cmd_check_memory(_ns(path=str(p)))
    if (mem.get("over") or mem.get("journal_headings")) and "## Détails" not in paquet["sections"]:
        etapes.append(f"▸ F.3 check-memory  ({mem.get('size_kb')}/{mem.get('max_kb')} Ko)")
        return arret("borne", {k: mem.get(k) for k in ("size_kb", "max_kb", "over", "journal_headings")})
    if mem.get("over"):
        avert.append(f"MEMORY.md {mem.get('size_kb')} Ko > {mem.get('max_kb')} Ko après réécriture du ## Détails")

    # 6. Cascade, sur l'état recalculé après les écritures.
    fr = forge_subject(p)
    lies = []
    if "links" in caps:
        quick_lies = {str((project_dir / k).resolve()) if not Path(k).is_absolute() else str(Path(k).resolve()): v
                      for k, v in paquet["quick_lies"].items()}
        cibles = [_abs(c["subject_path"]) for c in fr.get("cascade") or [] if c.get("subject_path")]
        manquants = [_rel(c) for c in cibles if str(c) not in quick_lies]
        if manquants:
            return arret("quick_lies_manquants", manquants)
        le = fr.get("last_event") or {}
        ref = f"{le.get('ref') or 'documente'} du subject {p.name}"
        for c in cibles:
            cmd_cascade_last_event(_ns(root_path=str(p), linked_path=str(c), event_ref=ref))
            _patch_section_si_change(c / "MEMORY.md", "## Quick", quick_lies[str(c)])
            lies.append(_rel(c / "MEMORY.md"))
        if lies:
            etapes.append(f"▸ H cascade  ({len(lies)} sujet(s) lié(s))")
    elif paquet["quick_lies"]:
        avert.append("blocs quick-lie ignorés : le type n'a pas la capacité links")

    # 7. Frontmatter : composé par Python, puis le bloc frontmatter du paquet, puis derniere_maj.
    fm = parse_frontmatter(md) or {}
    patch = {}
    if fr.get("last_event") and "events" in caps:
        patch["last_event"] = fr["last_event"]
    od = [c["slug"] for k, c in captures if k == "discussion" and c["frontmatter"].get("status") == "open"
          and c["slug"] not in (fm.get("open_discussions") or [])]
    ad = [c["slug"] for k, c in captures if k == "decision" and c["frontmatter"].get("status") == "active"
          and c["slug"] not in (fm.get("active_decisions") or [])]
    if od:
        patch["open_discussions"] = [f"+{s}" for s in od]
    if ad:
        patch["active_decisions"] = [f"+{s}" for s in ad]
    if fr.get("current_state_was_legacy"):
        patch["forging_state"] = fr.get("current_state")
    for pt in (patch, paquet["frontmatter"]):
        if pt:
            r = cmd_patch_frontmatter(_ns(path=str(p), patch=json.dumps(pt, ensure_ascii=False), dry_run=False,
                                          expected_hash=None))
            if not r.get("ok"):
                return _err(r.get("error"), code=r.get("code", "patch_failed"))
    # derniere_maj suit un vrai changement : ce passage, un passage précédent non committé (arrêt), jamais un rejeu.
    if md.read_text(encoding="utf-8") != avant or nouvelles or _differe_de_head(md) \
            or any(not _suivi(project_dir / x) for _, x in deja):
        cmd_patch_frontmatter(_ns(path=str(p), patch=json.dumps({"derniere_maj": _dt.date.today().isoformat()}),
                                  dry_run=False, expected_hash=None))
        etapes.append("▸ G patch-frontmatter  (" + ", ".join(sorted(patch) + ["derniere_maj"]) + ")")

    # 8-9. Signaux non bloquants.
    if "links" in caps:
        try:
            avert += (extract_typed_edges(p) or {}).get("warnings") or []
        except Exception as e:  # noqa: BLE001
            avert.append(f"autolink : {e}")
    candidats = []
    if any(k == "decision" for k, _ in nouvelles) or any(k == "decision" for k, _ in deja):
        sc = cmd_scan_impacted(_ns(path=str(p)))
        candidats = sc.get("candidates") or []
        etapes.append(f"▸ I scan-impacted  ({len(candidats)} candidat(s) à juger)")

    # 10. Commit atomique de tout ce que finalise a écrit.
    chemins = [_rel(md)] + ecrits + [x for _, x in deja] + lies + [x.strip() for x in (args.paths_en_plus or "").split(",") if x.strip()]
    message = paquet["message"] or f"docs({p.name}): /documente"
    c = cmd_commit_atomic(_ns(paths=",".join(dict.fromkeys(chemins)), message=message, push=args.push))
    if not c.get("ok"):
        if c.get("code") == "git_push_failed":
            avert.append(f"push en échec, commit local gardé : {c.get('error')}")
            etapes.append(f"▸ J commit  ({str(c.get('commit_sha'))[:7]}, push en échec)")
            return _ok(statut="commite", arret=None, etapes=etapes, avertissements=avert, candidats=candidats,
                       fichiers=chemins, sha=c.get("commit_sha"), **_sortie_faits(bilan_faits))
        return _err(c.get("error"), code=c.get("code", "commit_failed"))
    if c.get("noop"):
        return _ok(statut="noop", arret=None, etapes=etapes, avertissements=avert, candidats=candidats,
                   fichiers=[], sha=None, **_sortie_faits(bilan_faits))
    etapes.append(("▸ J commit+push" if c.get("pushed") else "▸ J commit")
                  + f"  ({len(c.get('paths') or [])} fichier(s), {str(c.get('commit_sha'))[:7]}"
                  + (", poussé)" if c.get("pushed") else ")"))
    return _ok(statut="commite", arret=None, etapes=etapes, avertissements=avert, candidats=candidats,
               fichiers=c.get("paths") or chemins, sha=c.get("commit_sha"), **_sortie_faits(bilan_faits))


def _sortie_faits(bilan):
    """Le bilan des faits dans la sortie de finalise, seulement s'il s'est passé quelque chose (0.9.0)."""
    return {"faits": bilan} if any(bilan.values()) else {}


def _nouveaux_faits_du_dossier(p):
    """Slugs des faits de events/ absents de HEAD : écrits à la main par l'agent depuis le dernier commit."""
    import faits_lib

    out = []
    for f in faits_lib.lire_faits(p):
        r = _git_projet("cat-file", "-e", f"HEAD:./{_rel(f['fichier'])}")  # ./ : relatif au dossier projet
        if r.returncode != 0:
            out.append(f["slug"])
    return out


def _ecrire_faits(p, blocs, ecrits, deja, avert):
    """Écrit les faits du paquet, puis marque ce que les faits nouveaux remplacent (faits_lib.a_marquer).

    Faits nouveaux : ceux du paquet, et ceux de events/ qui ne sont pas encore committés. Une contradiction que
    la règle ne tranche pas (nouveau fait daté avant celui qui est en vigueur) n'est pas marquée : elle est rendue
    dans la sortie et dans les avertissements, pour la trace de l'agent.
    """
    import faits_lib

    bilan = {"ecrits": [], "marques": [], "contradictions": []}
    for b in blocs:
        cible = p / "events" / f"{b['slug']}.md"
        texte = faits_lib.contenu(b["frontmatter"], b["body"])
        actuel = faits_lib.lire_fait(cible) if cible.exists() else None
        if actuel and actuel["cle"] == str(b["frontmatter"]["cle"]) \
                and actuel["valeur"] == str(b["frontmatter"]["valeur"]):
            deja.append(("fait", _rel(cible)))  # relance après un arrêt : le fait est déjà là, marques comprises
            if not _suivi(cible):
                bilan["ecrits"].append(_rel(cible))  # pas encore committé : ce commit l'écrit
            continue
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(texte, encoding="utf-8")
        ecrits.append(_rel(cible))
        bilan["ecrits"].append(_rel(cible))
        if not b["frontmatter"].get("source"):
            avert.append(f"fait {b['slug']} sans source : d'où vient-il ? (un fait garde sa source et sa date)")
    nouveaux = _nouveaux_faits_du_dossier(p)  # ceux du paquet compris ; un fait déjà committé n'est pas nouveau
    if not nouveaux:
        return bilan
    faits = faits_lib.lire_faits(p)
    marques, contra, av = faits_lib.a_marquer(faits, nouveaux)
    jour = _dt.date.today().isoformat()
    for ancien, nouveau in marques:
        faits_lib.marquer(ancien, nouveau, jour)
        for chemin in (ancien["fichier"], nouveau["fichier"]):
            if _rel(chemin) not in ecrits:
                ecrits.append(_rel(chemin))
        bilan["marques"].append({"ancien": ancien["slug"], "remplace_par": nouveau["slug"], "cle": ancien["cle"]})
    # Committés avec la régénération : les faits nouveaux (écrits à la main compris) et les fichiers marqués, y
    # compris ceux d'un passage précédent arrêté avant son commit (la marque est déjà posée, pas le commit) : la
    # sortie les déclare comme les marques de ce passage, puisque c'est ce commit qui les porte.
    notees = {m["ancien"] for m in bilan["marques"]}
    for f in faits_lib.lire_faits(p):
        if (f["slug"] in nouveaux or f["remplace_par"] in nouveaux) and _differe_de_head(f["fichier"]):
            if _rel(f["fichier"]) not in ecrits:
                ecrits.append(_rel(f["fichier"]))
            if f["remplace_par"] in nouveaux and f["slug"] not in notees:
                bilan["marques"].append({"ancien": f["slug"], "remplace_par": f["remplace_par"], "cle": f["cle"]})
    bilan["contradictions"] = contra
    avert += av
    for c in contra:
        avert.append(f"contradiction non tranchée sur « {c['cle']} » : {c['nouveau']['slug']} contre "
                     f"{c['en_vigueur']['slug']} ({c['raison']}) — à noter dans la trace du passage")
    return bilan


def _ecrire_section_faits(md, corps):
    """Écrit « ## Faits en vigueur » (après ## Quick quand elle est neuve) ; rend True si le fichier change."""
    import faits_lib

    if faits_lib.SECTION in _sections_texte(md):
        return _patch_section_si_change(md, faits_lib.SECTION, corps)
    if not corps:
        return False
    contenu = md.read_text(encoding="utf-8")
    fm, body = _split_fm(contenu)
    bloc = f"{faits_lib.SECTION}\n\n{corps.strip()}\n\n"
    quick = next(((s, e) for t, s, e in _sections(body) if re.match(r"^## (⚡ )?Quick", t)), None)
    if quick is None:
        body = body.rstrip("\n") + "\n\n" + bloc
    else:
        fin = quick[1]
        avant = body[:fin].rstrip("\n") + "\n\n"
        body = avant + bloc + body[fin:].lstrip("\n")
    md.write_text(fm + body.rstrip("\n") + "\n", encoding="utf-8")
    return True


def cmd_convert(args):
    """Convertit (ou crée) le MEMORY.md d'un dossier au format unique (0.7.0).

    Déjà subject (forging_state présent) → noop, rien n'est écrit. Absent →
    MEMORY.md minimal. Ancien format → en-tête complété, sections rangées,
    rien de supprimé (convert_lib).
    """
    project_dir = get_project_dir()
    p = Path(args.path)
    if not p.is_absolute():
        p = project_dir / args.path
    md = p / "MEMORY.md"
    name = args.name or p.name
    today = _dt.date.today().isoformat()
    rel = str(p.relative_to(project_dir)) if p.is_relative_to(project_dir) else str(p)
    if md.is_file():
        old = md.read_text(encoding="utf-8")
        fm = parse_frontmatter(md) or {}
        if "forging_state" in fm:
            return _ok(action="noop", path=rel, type=fm.get("type"), name=fm.get("name") or name)
        new = convert_memory_text(old, name=name, type_name=args.type, today=today)
        action = "converted"
        type_used = fm.get("type") or args.type
    else:
        new = new_memory_text(name=name, type_name=args.type, today=today)
        action = "created"
        type_used = args.type
    size_kb = round(len(new.encode("utf-8")) / 1024, 1)
    if args.dry_run:
        return _ok(action=action, dry_run=True, path=rel, type=type_used, name=name, size_kb_after=size_kb)
    p.mkdir(parents=True, exist_ok=True)
    md.write_text(new, encoding="utf-8")
    return _ok(action=action, dry_run=False, path=rel, type=type_used, name=name, size_kb_after=size_kb)


def main():
    parser = argparse.ArgumentParser(prog="documente_engine.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-subjects")

    p_prepare = sub.add_parser("prepare")
    p_prepare.add_argument("path")

    p_infer = sub.add_parser("infer-type")
    p_infer.add_argument("path")

    p_patch = sub.add_parser("patch-frontmatter")
    p_patch.add_argument("path")
    p_patch.add_argument("--patch", required=True, help="JSON patch object")
    p_patch.add_argument("--dry-run", action="store_true")
    p_patch.add_argument(
        "--expected-hash",
        default=None,
        help="Expected sha256[:12] of the current file content. If provided "
             "and the actual hash differs, the patch is refused (stale_hash). "
             "Pattern adopté depuis Optimike Obsidian MCP `expectedHash` "
             "(analyse Forge-Lab #7 2026-05-26). À utiliser pour éviter les "
             "overwrites stale en présence de sessions concurrentes.",
    )

    p_hash = sub.add_parser("compute-hash",
                            help="Calcule le sha256[:12] d'un MEMORY.md pour un "
                                 "workflow patch ultérieur avec --expected-hash")
    p_hash.add_argument("path")

    p_commit = sub.add_parser("commit-atomic")
    p_commit.add_argument("--paths", required=True, help="comma-separated paths")
    p_commit.add_argument("--message", required=True)
    p_commit.add_argument("--push", action="store_true")

    p_scan = sub.add_parser("scan-impacted")
    p_scan.add_argument("path")

    p_check = sub.add_parser("check-coherence")
    p_check.add_argument("path")
    p_check.add_argument("--decision-yaml", required=True, help="JSON of new decision parameters")

    p_write = sub.add_parser("write-capture")
    p_write.add_argument("path")
    p_write.add_argument("--kind", required=True, choices=["discussion", "decision"])
    p_write.add_argument("--slug", required=True)
    p_write.add_argument("--body-file", required=True, help="path to file containing body markdown/yaml")
    p_write.add_argument("--frontmatter", required=True, help="JSON object of frontmatter fields")

    p_cascade = sub.add_parser("cascade-last-event")
    p_cascade.add_argument("root_path")
    p_cascade.add_argument("linked_path")
    p_cascade.add_argument("--event-ref", required=True)

    p_chkmem = sub.add_parser("check-memory", help="Diagnostic d'un MEMORY.md (taille, sections, journal, derniere_maj)")
    p_chkmem.add_argument("path", help="dossier de l'entité ou chemin du MEMORY.md")

    p_sect = sub.add_parser("patch-section", help="Remplace/crée le corps d'une section '## X' d'un MEMORY.md")
    p_sect.add_argument("path")
    p_sect.add_argument("--section", required=True, help="titre de section, ex. '## Quick'")
    p_sect.add_argument("--body-file", required=True)
    p_sect.add_argument("--touch-derniere-maj", action="store_true")
    p_sect.add_argument("--expected-hash", default=None)
    p_sect.add_argument("--dry-run", action="store_true")

    p_fin = sub.add_parser("finalise", help="0.8.0 : applique le paquet de /documente et committe (arrêts avant commit)")
    p_fin.add_argument("path")
    p_fin.add_argument("--paquet", required=True, help="fichier paquet (blocs @@@)")
    p_fin.add_argument("--push", action="store_true")
    p_fin.add_argument("--paths-en-plus", default="", help="chemins à committer en plus, séparés par des virgules")

    p_conv = sub.add_parser("convert", help="Convertit ou crée le MEMORY.md d'un dossier au format unique (0.7.0)")
    p_conv.add_argument("path")
    p_conv.add_argument("--type", required=True, help="type si l'en-tête n'en a pas")
    p_conv.add_argument("--name", default=None, help="name si l'en-tête n'en a pas (défaut : nom du dossier)")
    p_conv.add_argument("--dry-run", action="store_true")

    p_mig = sub.add_parser("migrate", help="Liste les MEMORY.md à convertir (lecture seule)")
    p_mig.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    handlers = {
        "list-subjects": cmd_list_subjects,
        "prepare": cmd_prepare,
        "infer-type": cmd_infer_type,
        "patch-frontmatter": cmd_patch_frontmatter,
        "compute-hash": cmd_compute_hash,
        "commit-atomic": cmd_commit_atomic,
        "scan-impacted": cmd_scan_impacted,
        "check-coherence": cmd_check_coherence,
        "write-capture": cmd_write_capture,
        "cascade-last-event": cmd_cascade_last_event,
        "check-memory": cmd_check_memory,
        "patch-section": cmd_patch_section,
        "convert": cmd_convert,
        "finalise": cmd_finalise,
        "migrate": cmd_migrate,
    }

    t_start = time.perf_counter()
    result = handlers[args.cmd](args)
    duration_ms = int((time.perf_counter() - t_start) * 1000)
    args_summary = {k: (str(v)[:80] if not isinstance(v, bool) else v)
                    for k, v in vars(args).items() if k != "cmd" and v is not None}
    _log_invocation(
        cmd=args.cmd,
        args_dict=args_summary,
        duration_ms=duration_ms,
        ok=result.get("ok", False),
        code=result.get("code"),
    )
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    sys.exit(0)


if __name__ == "__main__":
    main()
