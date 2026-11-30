"""Installation extra requirements across supported Python versions."""

from packaging.requirements import Requirement

from tests.fixtures.extras import extras


def _fastembed_requirements(extra: str) -> list[Requirement]:
    requirements = [Requirement(item) for item in extras()[extra]]
    return [
        requirement for requirement in requirements if requirement.name == "fastembed"
    ]


def test_all_fastembed_marker() -> None:
    requirements = _fastembed_requirements("all")
    assert requirements
    for requirement in requirements:
        assert requirement.marker is not None
        for minor in range(11, 15):
            assert requirement.marker.evaluate(
                {"python_version": f"3.{minor}", "extra": "all"}
            )
        assert not requirement.marker.evaluate(
            {"python_version": "3.15", "extra": "all"}
        )


def test_embeddings_fastembed_is_unconditional() -> None:
    requirements = _fastembed_requirements("embeddings")
    assert requirements
    assert all(requirement.marker is None for requirement in requirements)
