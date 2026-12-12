"""Create private development configuration without replacing existing files.

Run with the existing python/.venv interpreter. Credentials are never printed.
"""

from pathlib import Path
import secrets
import sys
from urllib.parse import quote, urlsplit

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]


def write_new(path: Path, content: str) -> None:
    """Exclusive creation also protects against an accidental concurrent run."""
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
    except FileExistsError:
        print(f"Preserved {path.relative_to(ROOT)}")
    else:
        print(f"Created {path.relative_to(ROOT)} (values hidden)")


def ensure_auth_settings(path: Path) -> None:
    """Append missing auth settings; never rotate an existing signing key."""
    existing = dotenv_values(path, interpolate=False)
    key = existing.get("JWT_SECRET_KEY")
    if "JWT_SECRET_KEY" in existing and (
        not key or len(key.encode("utf-8")) < 32 or "replace_with" in key
    ):
        raise ValueError("Set a random JWT_SECRET_KEY of at least 32 bytes in python/.env")
    additions = []
    if "JWT_SECRET_KEY" not in existing:
        additions.append(f"JWT_SECRET_KEY={secrets.token_urlsafe(64)}")
    if "JWT_ACCESS_TOKEN_MINUTES" not in existing:
        additions.append("JWT_ACCESS_TOKEN_MINUTES=30")
    if additions:
        prefix = "" if path.read_bytes().endswith(b"\n") else "\n"
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(prefix + "\n".join(additions) + "\n")
        print("Added missing Python authentication settings (values hidden).")


def main() -> None:
    root_env = ROOT / ".env"
    if not root_env.exists():
        if (ROOT / "python/.env").exists():
            raise ValueError(
                "python/.env already exists but root .env is missing. "
                "Create root .env with matching credentials; existing files were preserved."
            )
        write_new(
            root_env,
            "MYSQL_DATABASE=smartstock\nMYSQL_USER=smartstock\n"
            f"MYSQL_PASSWORD={secrets.token_hex(24)}\n"
            f"MYSQL_ROOT_PASSWORD={secrets.token_hex(24)}\n"
            "MYSQL_HOST_PORT=23306\nREDIS_HOST_PORT=6379\n",
        )

    values = dotenv_values(root_env, interpolate=False)
    for key in ("MYSQL_USER", "MYSQL_DATABASE", "MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD"):
        value = values.get(key)
        if not value or "replace_with" in value:
            raise ValueError(f"Set a valid {key} in root .env; values are never printed.")
    ports = {}
    for key, default in (("MYSQL_HOST_PORT", "23306"), ("REDIS_HOST_PORT", "6379")):
        value = values.get(key, default)
        if not value or not value.isdecimal() or not 1 <= int(value) <= 65535:
            raise ValueError(f"{key} must be a valid TCP port.")
        ports[key] = int(value)

    database_url = (
        f"mysql+pymysql://{quote(values['MYSQL_USER'], safe='')}:"
        f"{quote(values['MYSQL_PASSWORD'], safe='')}@127.0.0.1:"
        f"{ports['MYSQL_HOST_PORT']}/{quote(values['MYSQL_DATABASE'], safe='')}"
    )
    redis_url = f"redis://127.0.0.1:{ports['REDIS_HOST_PORT']}/0"
    python_env = ROOT / "python/.env"
    if python_env.exists():
        existing = dotenv_values(python_env, interpolate=False)
        # Compare authority and database, allowing harmless URL query options.
        actual = urlsplit(existing.get("DATABASE_URL") or "")
        expected = urlsplit(database_url)
        if (actual.scheme, actual.netloc, actual.path) != (
            expected.scheme, expected.netloc, expected.path
        ) or existing.get("REDIS_URL") != redis_url:
            raise ValueError(
                "Existing python/.env differs from root .env. Align DATABASE_URL "
                "and REDIS_URL manually; no credentials or files were replaced."
            )
    write_new(
        python_env,
        "APP_ENV=development\nBACKEND_HOST=127.0.0.1\nBACKEND_PORT=8000\n"
        f"DATABASE_URL={database_url}\nREDIS_URL={redis_url}\n"
        'FRONTEND_ORIGINS=["http://localhost:5173","http://127.0.0.1:5173"]\n',
    )
    ensure_auth_settings(python_env)
    for folder in ("nodejs", "frontend"):
        template = ROOT / folder / ".env.example"
        if not template.exists():
            raise ValueError(f"Missing {folder}/.env.example; finish setup before running this helper.")
        write_new(ROOT / folder / ".env", template.read_text(encoding="utf-8"))
    print("Local configuration ready. Keep all .env files private.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError):
        # Error text from filesystem/URL parsing can contain private values.
        print(
            "Configuration could not be completed. Check existing .env files for "
            "matching, non-placeholder credentials, valid ports and DATABASE_URL. "
            "Existing files were preserved; no secrets were printed.",
            file=sys.stderr,
        )
        sys.exit(1)
