# PostgreSQL

Runs `postgres:16-alpine` with a managed `data` volume. The database name, user and password are
validated by RsPanel; the password is a secret injected through a protected environment file.

Data is preserved on uninstall unless the administrator explicitly confirms volume removal.
