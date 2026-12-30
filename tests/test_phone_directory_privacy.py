import pytest

from satory.overpass import _is_public_phone_poi


@pytest.mark.parametrize(
    "restriction",
    [
        {"access": "private"},
        {"access": "no"},
        {"disused": "yes"},
        {"abandoned": "yes"},
        {"demolished": "yes"},
        {"removed": "yes"},
    ],
)
def test_phone_directory_excludes_private_or_inactive_public_pois(restriction):
    element = {
        "id": 42,
        "tags": {
            "name": "Listed business",
            "amenity": "cafe",
            "phone": "+100",
            **restriction,
        },
    }

    assert _is_public_phone_poi(element) is False


def test_phone_directory_keeps_active_public_poi_with_permissive_access():
    element = {
        "id": 43,
        "tags": {
            "name": "Public library",
            "amenity": "library",
            "phone": "+101",
            "access": "yes",
        },
    }

    assert _is_public_phone_poi(element) is True
