# RsPanel Official App Store

Official declarative app-store repository and starter template for **RsPanel**.

This repository is both:

1. the **official RsPanel application store** (templates maintained by the RsPanel project), and
2. the **reference repository format / template** you can fork or copy to publish your own store.

RsPanel supports multiple app sources. A source is simply a Git repository over HTTPS that follows
this format. Users add their own repository URL in **RsPanel → App Store → Sources**; no central
store service is required.

> Format specification: see RsPanel docs `docs/app-store-repository.md` and ADR-0014.
> Repository format version: **v1**.

## Repository layout

```text
rspanel-store.yaml        store metadata, store_id, signing metadata, categories
index.json                generated catalog with per-file SHA-256 hashes (do not edit by hand)
rspanel-store.sig         detached Ed25519 signature over index.json (required for official store)
schema/                   JSON Schemas for store/index/manifest
scripts/                  validation and deterministic index generation
templates/<app_id>/<version>/
  manifest.yaml           app metadata + variables schema
  compose.yaml.tmpl       declarative Compose template with {{ variable }} placeholders only
  README.md               optional app documentation
  icon.svg                optional icon
  changelog.md            optional version notes
```

## Rules (v1)

- Templates are **data only**: no shell scripts, hooks, binaries, Dockerfiles/build contexts or
  arbitrary template code. Compose templates support only `{{ variable_key }}` placeholders.
- Published `<app_id>/<version>` directories are **immutable**. Publish a new version instead of
  editing an existing one.
- Secrets are declared as `type: secret`; they are never stored in templates or compose output and
  are injected by RsPanel as a `0600` `.env` file.
- Compose restrictions: prebuilt images only; no `privileged`, `cap_add`, `devices`, host network /
  PID / IPC, or dangerous host bind mounts. Use named volumes / managed data dirs.
- The generated `index.json` lists every template file with its SHA-256. The official store signs
  `index.json` with Ed25519 (`rspanel-store.sig`); RsPanel ships the pinned official fingerprint.
- Personal/company stores can use their own signing key (`pinned_key`), TOFU (trust on first use,
  confirmed by the administrator) or explicitly `allow_unsigned` (always warned).

## Official signing key

- `key_id`: `official-2026`
- `fingerprint`: `sha256:692a1a739107fd67e15a23de3a5d978fe64e00af27ddca58ee53288f418c2c8b`

The private key is kept out of this repository in a separate protected repository. Never commit
private key material here. Forked/custom stores must use their own key or explicitly run unsigned.

## Local validation / index generation

Requirements: Python 3.10+ and PyYAML (`pip install pyyaml`).

```bash
# Validate all manifests/templates and rebuild index.json in place
python3 scripts/build-index.py

# Validate only; fail if index.json is missing or out of date
python3 scripts/build-index.py --check

# Run all validations including index consistency
python3 scripts/validate.py
```

## Make it your own store

1. Fork this repository or use it as a GitHub template.
2. Edit `rspanel-store.yaml`: set a unique `store_id` (for example `acme-internal`) and `name`.
3. Replace/add applications under `templates/<app_id>/<version>/`.
4. Run `python3 scripts/build-index.py`.
5. For a signed store, sign `index.json` with your Ed25519 key and commit `rspanel-store.sig`
   (format described in the RsPanel specification). Remove the official signature if you publish
   unsigned.
6. In RsPanel, open **App Store → Sources → Add source**, enter your repository HTTPS URL and an
   optional branch/tag/commit ref, then click **Sync**. For TOFU/pinned-key stores confirm the
   displayed fingerprint before installing.

## Sample applications

| App | Version | Description |
|-----|---------|-------------|
| `nginx-static` | `1.0.0` | Nginx static website served from a managed volume |
| `redis` | `1.0.0` | Redis cache with optional generated password |
| `postgres` | `1.0.0` | PostgreSQL database with managed volume and secret password |

## License

MIT — see [LICENSE](LICENSE).
