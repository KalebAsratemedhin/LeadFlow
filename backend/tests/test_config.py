import pytest
from sqlalchemy.dialects.postgresql.asyncpg import dialect
from sqlalchemy.engine import make_url

from src.config import Settings, asyncpg_url

NEON = "postgresql://app:s3cr%40t@ep-cool-name-123.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"


def test_neon_url_works_with_asyncpg():
    url = asyncpg_url(NEON)
    assert (
        url
        == "postgresql+asyncpg://app:s3cr%40t@ep-cool-name-123.eu-central-1.aws.neon.tech/neondb?ssl=require"
    )
    # What SQLAlchemy actually hands asyncpg.connect(): only arguments asyncpg accepts.
    args = dialect().create_connect_args(make_url(url))[1]
    assert args == {
        "host": "ep-cool-name-123.eu-central-1.aws.neon.tech",
        "database": "neondb",
        "user": "app",
        "password": "s3cr@t",
        "ssl": "require",
    }


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgres://u:p@h:5432/db", "postgresql+asyncpg://u:p@h:5432/db"),
        ("postgresql+asyncpg://u:p@db:5432/intake", "postgresql+asyncpg://u:p@db:5432/intake"),
        (
            "postgresql://u:p@h/db?sslmode=disable&application_name=x",
            "postgresql+asyncpg://u:p@h/db?ssl=disable&application_name=x",
        ),
        ("sqlite+aiosqlite:///test.db", "sqlite+aiosqlite:///test.db"),
    ],
)
def test_other_urls(given, expected):
    assert asyncpg_url(given) == expected


def test_settings_apply_it():
    assert Settings(_env_file=None, database_url=NEON).database_url.startswith("postgresql+asyncpg://")
