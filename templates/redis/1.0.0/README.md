# Redis

Runs `redis:7.2-alpine` with AOF persistence and password authentication.

## Variables

- `port`: host port mapped to container port `6379`.
- `password` (secret): stored by RsPanel and injected as a protected env file; generate or provide
  your own 16+ character value.
- `maxmemory`: Redis memory limit (default `256mb`).

Data is stored in the managed `data` named volume and preserved on uninstall unless explicitly
removed by the administrator.
