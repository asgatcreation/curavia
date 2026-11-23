"""
Run the development server against the local containers, never a hosted service.

Two variables in `.env` decide where local development points, and both
can end up on a hosted service without anything looking wrong:

* `DATABASE_URL` takes priority over the `POSTGRES_*` variables that name
  the container on port 55432, so a hosted URL left in it after a deploy
  sends every local read and write to the hosted database.
* `REDIS_URL` is declared twice in `.env` - the container on 56379, and
  then an Upstash URL - and the later line wins, so the channel layer
  reaches across the internet. Websockets then handshake, time out inside
  `group_add`, and the screens flicker between Live and Not connected.

This entry point pins both to the local containers before Django loads, so
`runserver` cannot touch a hosted service by accident. It changes nothing
else: everything after that is Django's ordinary `manage.py`.

Use it from .claude/launch.json, or directly:

    python backend/devserver.py runserver 8010
"""

from __future__ import annotations

import os
import sys

# Before django.setup(), and before python-dotenv reads .env: dotenv does not
# overwrite a variable that is already set, and an empty string is falsy
# everywhere the settings module tests it, so the POSTGRES_* values win.
os.environ["DATABASE_URL"] = ""
os.environ["REDIS_URL"] = "redis://127.0.0.1:56379/0"
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")


def main() -> None:
    from django.core.management import execute_from_command_line

    argv = sys.argv[:]
    if len(argv) == 1:
        argv += ["runserver", "8010"]
    execute_from_command_line(argv)


if __name__ == "__main__":
    main()
