#!/usr/bin/env python3
"""Validation and deterministic index generation for RsPanel app-store repositories (v1)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

SCHEMA_VERSION = 1
ALLOWED_TOP_FILES = {
    "manifest.yaml",
    "compose.yaml.tmpl",
    "README.md",
    "changelog.md",
    "icon.svg",
    "icon.png",
    "icon.webp",
    "icon.jpg",
}
MANIFEST_FIELDS = {
    "schema_version", "id", "name", "version", "summary", "description",
    "published_at", "categories", "maintainer", "license",
    "min_rspanel_version", "max_rspanel_version", "icon", "readme",
    "changelog", "variables", "compose", "healthcheck", "links",
}
VARIABLE_FIELDS = {
    "key", "label", "description", "type", "required", "default",
    "min", "max", "min_length", "max_length", "pattern", "options", "generate",
}
STORE_FIELDS = {
    "schema_version", "store_id", "name", "description", "maintainer",
    "homepage", "index", "signature", "signing", "categories", "limits",
}
STORE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
APP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
VAR_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?$")
CATEGORY_RE = re.compile(r"^[a-z][a-z0-9-]{1,32}$")
PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")


class StoreError(Exception):
    pass


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def semver_key(v: str) -> tuple:
    m = re.match(r"^([0-9]+)\.([0-9]+)\.([0-9]+)(?:-(.*))?$", v)
    if not m:
        raise StoreError(f"invalid semver: {v}")
    major, minor, patch = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    pre = m.group(4)
    # Release > prerelease for the same core version.
    return (major, minor, patch, 0 if pre else 1, pre or "")


def load_yaml(path: Path) -> Any:
    if path.is_symlink():
        raise StoreError(f"symlink not allowed: {path}")
    if not path.is_file():
        raise StoreError(f"missing file: {path}")
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise StoreError(f"invalid YAML in {path}: {e}") from e


def check_keys(obj: Any, allowed: set[str], where: str) -> None:
    if not isinstance(obj, dict):
        raise StoreError(f"{where}: must be an object")
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise StoreError(f"{where}: unknown fields: {', '.join(unknown)}")


def load_store(root: Path) -> dict:
    store = load_yaml(root / "rspanel-store.yaml")
    check_keys(store, STORE_FIELDS, "rspanel-store.yaml")
    if store.get("schema_version") != SCHEMA_VERSION:
        raise StoreError("rspanel-store.yaml: schema_version must be 1")
    if not isinstance(store.get("store_id"), str) or not STORE_ID_RE.match(store["store_id"]):
        raise StoreError("rspanel-store.yaml: invalid store_id")
    if not isinstance(store.get("name"), str) or not (1 <= len(store["name"]) <= 128):
        raise StoreError("rspanel-store.yaml: invalid name")
    if store.get("index") != "index.json":
        raise StoreError("rspanel-store.yaml: index must be index.json")
    sig = store.get("signature", "rspanel-store.sig")
    if not isinstance(sig, str) or "/" in sig or ".." in sig or not sig:
        raise StoreError("rspanel-store.yaml: invalid signature path")
    if "homepage" in store and not str(store["homepage"]).startswith("https://"):
        raise StoreError("rspanel-store.yaml: homepage must be https://")
    signing = store.get("signing")
    if signing is not None:
        check_keys(signing, {"algorithm", "key_id", "public_key", "fingerprint"}, "rspanel-store.yaml signing")
        if signing.get("algorithm") != "ed25519":
            raise StoreError("rspanel-store.yaml: signing.algorithm must be ed25519")
        if not isinstance(signing.get("key_id"), str) or not signing["key_id"]:
            raise StoreError("rspanel-store.yaml: signing.key_id is required")
        if "fingerprint" in signing and not re.match(r"^sha256:[0-9a-f]{64}$", str(signing["fingerprint"])):
            raise StoreError("rspanel-store.yaml: signing.fingerprint must be sha256:<64 hex>")
    cats = store.get("categories")
    if not isinstance(cats, list) or not cats or len(cats) > 32 or len(set(cats)) != len(cats):
        raise StoreError("rspanel-store.yaml: categories must be a non-empty unique list")
    for c in cats:
        if not isinstance(c, str) or not CATEGORY_RE.match(c):
            raise StoreError(f"rspanel-store.yaml: invalid category {c!r}")
    limits = store.get("limits", {})
    check_keys(limits, {"max_apps", "max_versions_per_app", "max_file_bytes", "max_template_bytes"}, "limits")
    return store


def effective_limits(store: dict) -> dict:
    lim = {"max_apps": 500, "max_versions_per_app": 100, "max_file_bytes": 524288, "max_template_bytes": 5242880}
    lim.update(store.get("limits", {}))
    return lim


def validate_variables(vars_: Any, where: str) -> dict[str, dict]:
    if not isinstance(vars_, list) or len(vars_) > 64:
        raise StoreError(f"{where}: variables must be a list (max 64)")
    out: dict[str, dict] = {}
    for i, v in enumerate(vars_):
        vw = f"{where}.variables[{i}]"
        check_keys(v, VARIABLE_FIELDS, vw)
        key = v.get("key")
        if not isinstance(key, str) or not VAR_KEY_RE.match(key):
            raise StoreError(f"{vw}: invalid key")
        if key in out:
            raise StoreError(f"{vw}: duplicate key {key}")
        if not isinstance(v.get("label"), str) or not v["label"]:
            raise StoreError(f"{vw}: label is required")
        typ = v.get("type")
        if typ not in {"string", "number", "boolean", "port", "select", "secret"}:
            raise StoreError(f"{vw}: invalid type {typ!r}")
        if "required" in v and not isinstance(v["required"], bool):
            raise StoreError(f"{vw}: required must be boolean")
        if "default" in v:
            default = v["default"]
            if typ == "secret":
                raise StoreError(f"{vw}: secret variables must not have a fixed default")
            if typ == "boolean" and not isinstance(default, bool):
                raise StoreError(f"{vw}: boolean default must be boolean")
            if typ == "number" and not isinstance(default, (int, float)):
                raise StoreError(f"{vw}: number default must be numeric")
            if typ == "port" and (not isinstance(default, int) or not (1 <= default <= 65535)):
                raise StoreError(f"{vw}: port default must be 1..65535")
            if typ == "select":
                options = v.get("options")
                if not isinstance(options, list) or not options or default not in options:
                    raise StoreError(f"{vw}: select default must be in options")
            if typ == "string" and not isinstance(default, str):
                raise StoreError(f"{vw}: string default must be string")
        if typ == "select":
            opts = v.get("options")
            if not isinstance(opts, list) or not opts or not all(isinstance(o, str) for o in opts):
                raise StoreError(f"{vw}: select requires non-empty options")
        if typ == "number":
            if "min" in v and not isinstance(v["min"], (int, float)):
                raise StoreError(f"{vw}: min must be numeric")
            if "max" in v and not isinstance(v["max"], (int, float)):
                raise StoreError(f"{vw}: max must be numeric")
        if "min_length" in v and (not isinstance(v["min_length"], int) or v["min_length"] < 0):
            raise StoreError(f"{vw}: invalid min_length")
        if "max_length" in v and (not isinstance(v["max_length"], int) or not (1 <= v["max_length"] <= 4096)):
            raise StoreError(f"{vw}: invalid max_length")
        if "pattern" in v:
            if not isinstance(v["pattern"], str) or len(v["pattern"]) > 256:
                raise StoreError(f"{vw}: invalid pattern")
            try:
                re.compile(v["pattern"])
            except re.error as e:
                raise StoreError(f"{vw}: invalid pattern: {e}") from e
        out[key] = v
    return out


def sample_value(v: dict) -> Any:
    if "default" in v:
        return v["default"]
    typ = v["type"]
    if typ == "boolean":
        return False
    if typ in ("number", "port"):
        return v.get("min", 1) if typ == "number" else 8080
    if typ == "select":
        return v["options"][0]
    return "sample-value"


def validate_compose_template(text: str, variables: dict[str, dict], primary_service: str, where: str) -> None:
    if len(text.encode("utf-8")) > 128 * 1024:
        raise StoreError(f"{where}: compose template too large")
    if "{%" in text or "{#" in text or "{{!" in text:
        raise StoreError(f"{where}: unsupported template syntax (only {{{{ var }}}} placeholders allowed)")
    keys = [m.group(1) for m in PLACEHOLDER_RE.finditer(text)]
    stripped = PLACEHOLDER_RE.sub("", text)
    if "{{" in stripped or "}}" in stripped:
        raise StoreError(f"{where}: malformed placeholder")
    for key in keys:
        if key not in variables:
            raise StoreError(f"{where}: placeholder {key!r} is not declared in variables")
        if variables[key]["type"] == "secret":
            for line in text.splitlines():
                if f"{{{{{key}}}}}" in line.replace(" ", "") or re.search(r"\{\{\s*"+re.escape(key)+r"\s*\}\}", line):
                    if ":" not in line:
                        raise StoreError(f"{where}: secret placeholder {key!r} must be used in an environment value")

    def repl(match: re.Match) -> str:
        key = match.group(1)
        v = variables[key]
        val = sample_value(v)
        if isinstance(val, bool):
            return "true" if val else "false"
        if isinstance(val, (int, float)):
            return str(val)
        return str(val)

    rendered = PLACEHOLDER_RE.sub(repl, text)
    try:
        doc = yaml.safe_load(rendered)
    except yaml.YAMLError as e:
        raise StoreError(f"{where}: rendered YAML is invalid: {e}") from e
    if not isinstance(doc, dict):
        raise StoreError(f"{where}: compose must be a mapping")
    allowed_top = {"services", "volumes", "networks"}
    unknown_top = set(doc.keys()) - allowed_top
    if unknown_top:
        raise StoreError(f"{where}: unsupported top-level compose keys: {', '.join(sorted(unknown_top))}")
    services = doc.get("services")
    if not isinstance(services, dict) or not services:
        raise StoreError(f"{where}: services must be a non-empty mapping")
    if primary_service not in services:
        raise StoreError(f"{where}: primary_service {primary_service!r} not found in services")
    allowed_svc = {
        "image", "restart", "ports", "environment", "volumes", "command", "entrypoint",
        "healthcheck", "depends_on", "labels", "hostname", "user", "working_dir",
        "tmpfs", "read_only", "stop_grace_period",
    }
    denied_svc = {
        "build", "privileged", "cap_add", "cap_drop", "devices", "pid", "ipc",
        "uts", "userns_mode", "sysctls", "security_opt", "cgroup_parent", "volumes_from",
        "external_links", "links", "extends",
    }
    named_volumes = set((doc.get("volumes") or {}).keys()) if isinstance(doc.get("volumes"), dict) else set()
    for svc_name, svc in services.items():
        if not isinstance(svc, dict):
            raise StoreError(f"{where}: service {svc_name} must be a mapping")
        bad = set(svc.keys()) & denied_svc
        if bad:
            raise StoreError(f"{where}: service {svc_name} uses forbidden keys: {', '.join(sorted(bad))}")
        extra = set(svc.keys()) - allowed_svc
        if extra:
            raise StoreError(f"{where}: service {svc_name} uses unsupported keys: {', '.join(sorted(extra))}")
        if not isinstance(svc.get("image"), str) or not svc["image"]:
            raise StoreError(f"{where}: service {svc_name} requires image")
        if svc.get("privileged"):
            raise StoreError(f"{where}: privileged is forbidden")
        nm = svc.get("network_mode")
        if isinstance(nm, str) and (nm == "host" or nm.startswith("container:") or nm.startswith("service:")):
            raise StoreError(f"{where}: unsafe network_mode is forbidden")
        for vol in svc.get("volumes", []) or []:
            if not isinstance(vol, str):
                raise StoreError(f"{where}: volumes entries must be strings")
            src = vol.split(":", 1)[0]
            if "docker.sock" in vol or src.startswith("/"):
                raise StoreError(f"{where}: host bind mount is forbidden: {vol}")
            if src not in named_volumes:
                raise StoreError(f"{where}: volume source must be a declared named volume: {src}")
        for port in svc.get("ports", []) or []:
            p = str(port).split(":")[0]
            if not re.match(r"^[0-9]+$", p) or not (1 <= int(p) <= 65535):
                raise StoreError(f"{where}: invalid port mapping {port!r}")


def validate_app_dir(root: Path, app_id: str, version: str, store: dict, limits: dict) -> tuple[dict, dict[str, bytes], str]:
    vdir = root / "templates" / app_id / version
    where = f"templates/{app_id}/{version}"
    if not vdir.is_dir() or vdir.is_symlink():
        raise StoreError(f"{where}: missing template directory")
    files: dict[str, bytes] = {}
    total = 0
    for p in sorted(vdir.iterdir()):
        if p.is_symlink():
            raise StoreError(f"{where}: symlinks are not allowed")
        if not p.is_file():
            raise StoreError(f"{where}: nested directories/files are not allowed: {p.name}")
        if p.name not in ALLOWED_TOP_FILES:
            raise StoreError(f"{where}: unexpected file {p.name}")
        data = p.read_bytes()
        if len(data) > limits["max_file_bytes"]:
            raise StoreError(f"{where}/{p.name}: file exceeds max_file_bytes")
        total += len(data)
        if total > limits["max_template_bytes"]:
            raise StoreError(f"{where}: template version exceeds max_template_bytes")
        files[p.name] = data
    manifest = load_yaml(vdir / "manifest.yaml")
    check_keys(manifest, MANIFEST_FIELDS, f"{where}/manifest.yaml")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise StoreError(f"{where}: manifest schema_version must be 1")
    if manifest.get("id") != app_id or not APP_ID_RE.match(app_id):
        raise StoreError(f"{where}: manifest id must match directory ({app_id})")
    if manifest.get("version") != version or not SEMVER_RE.match(version):
        raise StoreError(f"{where}: manifest version must match directory ({version})")
    if not isinstance(manifest.get("name"), str) or not (1 <= len(manifest["name"]) <= 96):
        raise StoreError(f"{where}: invalid name")
    if not isinstance(manifest.get("summary"), str) or not (1 <= len(manifest["summary"]) <= 200):
        raise StoreError(f"{where}: invalid summary")
    if not isinstance(manifest.get("min_rspanel_version"), str) or not SEMVER_RE.match(manifest["min_rspanel_version"]):
        raise StoreError(f"{where}: invalid min_rspanel_version")
    if "published_at" in manifest and not isinstance(manifest["published_at"], str):
        raise StoreError(f"{where}: published_at must be a quoted ISO timestamp string")
    cats = manifest.get("categories")
    if not isinstance(cats, list) or not cats or len(set(cats)) != len(cats):
        raise StoreError(f"{where}: categories must be a non-empty unique list")
    for c in cats:
        if c not in store["categories"]:
            raise StoreError(f"{where}: unknown category {c!r} (not in store categories)")
    variables = validate_variables(manifest.get("variables", []), f"{where}/manifest.yaml")
    compose = manifest.get("compose")
    check_keys(compose, {"template", "primary_service"}, f"{where} compose")
    if compose.get("template") != "compose.yaml.tmpl":
        raise StoreError(f"{where}: compose.template must be compose.yaml.tmpl")
    compose_name = "compose.yaml.tmpl"
    if compose_name not in files:
        raise StoreError(f"{where}: missing compose.yaml.tmpl")
    compose_text = files[compose_name].decode("utf-8")
    validate_compose_template(compose_text, variables, compose.get("primary_service", ""), f"{where}/compose.yaml.tmpl")
    if "readme" in manifest and manifest["readme"] != "README.md":
        raise StoreError(f"{where}: readme must be README.md")
    if "changelog" in manifest and manifest["changelog"] != "changelog.md":
        raise StoreError(f"{where}: changelog must be changelog.md")
    if "icon" in manifest:
        if manifest["icon"] not in {"icon.svg", "icon.png", "icon.webp", "icon.jpg"}:
            raise StoreError(f"{where}: invalid icon file")
        if manifest["icon"] not in files:
            raise StoreError(f"{where}: icon file missing: {manifest['icon']}")
    for link in manifest.get("links", []) or []:
        check_keys(link, {"title", "url"}, f"{where} links")
        if not isinstance(link.get("url"), str) or not link["url"].startswith("https://"):
            raise StoreError(f"{where}: link url must be https://")
    # Reject unreferenced README/changelog mismatch if present? Allowed files are fine.
    return manifest, files, where


def collect_repo(root: Path) -> tuple[dict, dict, dict]:
    store = load_store(root)
    limits = effective_limits(store)
    templates_root = root / "templates"
    if not templates_root.is_dir() or templates_root.is_symlink():
        raise StoreError("templates directory is missing")
    apps: dict[str, list[tuple[str, str]]] = {}
    for app_dir in sorted(templates_root.iterdir()):
        if app_dir.is_symlink() or not app_dir.is_dir():
            raise StoreError(f"templates/{app_dir.name}: expected app directory")
        if not APP_ID_RE.match(app_dir.name):
            raise StoreError(f"invalid app id directory: {app_dir.name}")
        versions = []
        for vdir in sorted(app_dir.iterdir()):
            if vdir.is_symlink() or not vdir.is_dir():
                raise StoreError(f"templates/{app_dir.name}/{vdir.name}: expected version directory")
            if not SEMVER_RE.match(vdir.name):
                raise StoreError(f"invalid version directory: {vdir.name}")
            versions.append((vdir.name, vdir))
        if not versions:
            raise StoreError(f"templates/{app_dir.name}: no versions")
        if len(versions) > limits["max_versions_per_app"]:
            raise StoreError(f"templates/{app_dir.name}: too many versions")
        apps[app_dir.name] = [v for v, _ in versions]
    if len(apps) > limits["max_apps"]:
        raise StoreError("too many apps in store")
    built_apps = []
    max_published = "1970-01-01T00:00:00Z"
    for app_id, versions in sorted(apps.items()):
        entries = []
        for version in versions:
            manifest, files, where = validate_app_dir(root, app_id, version, store, limits)
            if "published_at" in manifest and manifest["published_at"] > max_published:
                max_published = manifest["published_at"]
            file_hashes = {name: sha256_bytes(data) for name, data in sorted(files.items())}
            ventry = {
                "version": version,
                "min_rspanel_version": manifest["min_rspanel_version"],
                "manifest": f"templates/{app_id}/{version}/manifest.yaml",
                "compose_template": f"templates/{app_id}/{version}/compose.yaml.tmpl",
                "files": file_hashes,
                "manifest_sha256": file_hashes["manifest.yaml"],
                "compose_sha256": file_hashes["compose.yaml.tmpl"],
                "deprecated": bool(manifest.get("deprecated", False)),
            }
            if "published_at" in manifest:
                ventry["published_at"] = manifest["published_at"]
            if "README.md" in files:
                ventry["readme"] = f"templates/{app_id}/{version}/README.md"
            if "changelog.md" in files:
                ventry["changelog"] = f"templates/{app_id}/{version}/changelog.md"
            if "icon" in manifest:
                ventry["icon"] = f"templates/{app_id}/{version}/{manifest['icon']}"
            entries.append((version, ventry, manifest))
        entries.sort(key=lambda item: semver_key(item[0]))
        latest_manifest = entries[-1][2]
        index_app = {
            "id": app_id,
            "name": latest_manifest["name"],
            "summary": latest_manifest["summary"],
            "categories": latest_manifest["categories"],
            "latest_version": entries[-1][0],
            "versions": [e[1] for e in entries],
        }
        built_apps.append(index_app)
    generated_at = os.environ.get("SOURCE_DATE_EPOCH")
    if generated_at:
        import datetime
        generated_at = datetime.datetime.fromtimestamp(int(generated_at), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    else:
        generated_at = max_published
    index = {
        "schema_version": SCHEMA_VERSION,
        "store_id": store["store_id"],
        "generated_at": generated_at,
        "apps": built_apps,
    }
    return store, limits, index


def format_index(index: dict) -> str:
    return json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def sig_path_for(root: Path, store: dict) -> Path:
    return root / store.get("signature", "rspanel-store.sig")


def verify_ed25519(public_key_b64: str, data: bytes, signature: bytes) -> None:
    import subprocess
    import tempfile
    try:
        der = base64.b64decode(public_key_b64, validate=True)
    except Exception as e:
        raise StoreError("signing.public_key is not valid base64") from e
    pub_fp = "sha256:" + hashlib.sha256(der).hexdigest()
    body = base64.b64encode(der).decode("ascii")
    lines = [body[i:i + 64] for i in range(0, len(body), 64)]
    pem = "-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----\n"
    with tempfile.TemporaryDirectory(prefix="rspanel-sig-") as td:
        tmp = Path(td)
        (tmp / "pub.pem").write_text(pem, encoding="utf-8")
        (tmp / "index.bin").write_bytes(data)
        (tmp / "sig.bin").write_bytes(signature)
        try:
            proc = subprocess.run(
                [
                    "openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(tmp / "pub.pem"),
                    "-rawin", "-in", str(tmp / "index.bin"), "-sigfile", str(tmp / "sig.bin"),
                ],
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as e:
            raise StoreError("openssl is required to verify Ed25519 signatures") from e
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise StoreError(f"signature verification failed for public key {pub_fp}: {detail}")


def validate_signature_file(root: Path, store: dict, index_bytes: bytes) -> dict | None:
    sig_path = sig_path_for(root, store)
    if not sig_path.exists():
        return None
    try:
        sig = json.loads(sig_path.read_text(encoding="utf-8"))
    except Exception as e:
        raise StoreError(f"invalid signature JSON: {e}") from e
    if sig.get("schema_version") != 1 or sig.get("algorithm") != "ed25519":
        raise StoreError("signature: unsupported schema_version/algorithm")
    if not isinstance(sig.get("key_id"), str) or not sig["key_id"]:
        raise StoreError("signature: key_id required")
    if sig.get("index_sha256") != sha256_bytes(index_bytes):
        raise StoreError("signature: index_sha256 does not match index.json")
    try:
        raw = base64.b64decode(sig.get("signature", ""), validate=True)
    except Exception as e:
        raise StoreError("signature: invalid base64") from e
    if len(raw) != 64:
        raise StoreError("signature: Ed25519 signature must be 64 bytes")
    signing = store.get("signing")
    if not signing:
        raise StoreError("signature exists but rspanel-store.yaml has no signing metadata")
    pub = signing.get("public_key")
    if not isinstance(pub, str) or not pub or pub.startswith("base64:PENDING"):
        raise StoreError("signature exists but signing.public_key is not configured")
    if sig.get("key_id") != signing.get("key_id") and sig.get("key_id") not in (signing.get("key_ids") or []):
        raise StoreError("signature: key_id does not match rspanel-store.yaml signing metadata")
    if signing.get("fingerprint") and sig.get("fingerprint") and sig["fingerprint"] != signing["fingerprint"]:
        raise StoreError("signature: fingerprint does not match store metadata")
    verify_ed25519(pub, index_bytes, raw)
    return sig
