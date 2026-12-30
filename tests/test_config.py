import pytest
from pydantic import ValidationError

from satory.core.config import Settings


def test_cors_origins_are_exact_and_normalized():
    settings = Settings(
        _env_file=None,
        cors_allowed_origins=[
            "https://app.example.com/",
            "https://app.example.com",
            "http://localhost:5173",
        ],
    )
    assert settings.cors_allowed_origins == [
        "https://app.example.com",
        "http://localhost:5173",
    ]


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "https://*.example.com",
        "https://app.example.com/path",
        "https://user:password@app.example.com",
        "file:///tmp",
    ],
)
def test_cors_rejects_wildcard_and_non_origin_values(origin):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, cors_allowed_origins=[origin])
