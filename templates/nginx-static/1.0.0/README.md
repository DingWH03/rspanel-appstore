# Nginx Static Site

Serves a static website using the official `nginx` image and a managed named volume.

## Files

The managed stack directory provides a `site` named volume. Add your website files to that
volume, or place a custom `index.html` through the managed stack data directory.

## Ports

- `{{ port }}` on the host maps to container port `80`.
