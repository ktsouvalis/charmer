from types import SimpleNamespace as NS

from charmer.config import DEFAULT_NEWT_TAG, suggested_newt_tag
from charmer.phases.preflight import image_ref_name, image_refs, tag_check_verdict


def _cfg(database="postgres", agents=()):
    return NS(pangolin=NS(tag="1.28.3", database=database, gerbil_tag="1.6.0",
                          traefik_tag="v3.7.20", postgres_tag="17"),
              newt_agents=[NS(image_tag=t) for t in agents])


def test_image_refs_postgres_and_dedup_agents():
    refs = image_refs(_cfg(agents=["1.22.1", "1.22.1", "1.21.0"]))
    names = [image_ref_name(r) for r in refs]
    assert names[0] == "fosrl/pangolin:postgresql-1.28.3"
    assert "postgres:17" in names and "traefik:v3.7.20" in names
    assert names.count("fosrl/newt:1.22.1") == 1 and "fosrl/newt:1.21.0" in names


def test_image_refs_sqlite_has_no_postgres():
    names = [image_ref_name(r) for r in image_refs(_cfg(database="sqlite"))]
    assert names[0] == "fosrl/pangolin:1.28.3"
    assert not any(n.startswith("postgres:") for n in names)


def test_tag_check_verdict():
    assert tag_check_verdict("200") is True
    assert tag_check_verdict("404\n") is False
    assert tag_check_verdict("429") is None
    assert tag_check_verdict("") is None


def test_suggested_newt_tag():
    assert suggested_newt_tag([]) == DEFAULT_NEWT_TAG
    agents = [NS(image_tag="1.22.1"), NS(image_tag="1.21.0"), NS(image_tag="1.22.1")]
    assert suggested_newt_tag(agents) == "1.22.1"
    assert suggested_newt_tag([{"image_tag": "1.20.0"}]) == "1.20.0"
