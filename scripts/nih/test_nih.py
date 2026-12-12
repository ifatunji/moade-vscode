#!/usr/bin/env python3
"""Live integration tests for NIH API client.

Run with:
  pytest test_nih.py -v --run-integration
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterator

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from nih import NIHClient
from nih.exceptions import NIHRangeError

pytestmark = pytest.mark.integration


@pytest.fixture
def client() -> Iterator[NIHClient]:
    with NIHClient() as nih:
        yield nih


def _unfiltered_total(client: NIHClient) -> int:
    response = client.reporter.search_projects(
        criteria={},
        include_fields=["ApplId"],
        limit=1,
    )
    total = int((response.get("meta") or {}).get("total") or 0)
    assert total > 0
    return total


def test_reporter_basic_search(client: NIHClient) -> None:
    baseline = _unfiltered_total(client)
    response = client.reporter.search_projects(
        criteria={"fiscal_years": [2024]},
        include_fields=["ApplId", "ProjectNum", "ProjectTitle", "FiscalYear"],
        limit=5,
    )
    assert isinstance(response, dict)
    assert "meta" in response and "results" in response
    total = int(response["meta"]["total"])
    assert total > 0
    assert total < baseline, f"fiscal_years filter ignored ({total} vs baseline {baseline})"
    assert len(response["results"]) == 5
    assert {r.get("fiscal_year") for r in response["results"]} == {2024}


def test_reporter_pi_search(client: NIHClient) -> None:
    baseline = _unfiltered_total(client)
    response = client.reporter.search_by_pi_name(
        last_name="Smith",
        fiscal_years=[2024],
        include_fields=[
            "ApplId",
            "ProjectNum",
            "ContactPiName",
            "PrincipalInvestigators",
            "FiscalYear",
        ],
        limit=3,
    )
    assert response["results"]
    assert int(response["meta"]["total"]) < baseline
    haystacks = []
    for row in response["results"]:
        haystacks.append(str(row.get("contact_pi_name") or "").lower())
        for pi in row.get("principal_investigators") or []:
            haystacks.append(str(pi.get("last_name") or "").lower())
            haystacks.append(str(pi.get("full_name") or "").lower())
    assert any("smith" in h for h in haystacks), haystacks


def test_reporter_org_search(client: NIHClient) -> None:
    baseline = _unfiltered_total(client)
    response = client.reporter.search_by_organization(
        org_name="University",
        fiscal_years=[2024],
        include_fields=["ApplId", "Organization", "FiscalYear"],
        limit=3,
    )
    total = int(response["meta"]["total"])
    assert total > 0
    assert total < baseline

    def _org_name(row: dict) -> str:
        org = row.get("organization") or {}
        if isinstance(org, dict):
            return str(org.get("org_name") or "")
        return str(row.get("org_name") or "")

    assert any("university" in _org_name(r).lower() for r in response["results"])


def test_reporter_text_search(client: NIHClient) -> None:
    baseline = _unfiltered_total(client)
    response = client.reporter.search_by_text(
        query="cancer",
        search_field="projecttitle",
        fiscal_years=[2024],
        limit=3,
    )
    total = int(response["meta"]["total"])
    assert total > 0
    assert total < baseline


def test_reporter_publications(client: NIHClient) -> None:
    response = client.reporter.search_publications(criteria={}, limit=5)
    assert "results" in response
    assert isinstance(response["results"], list)


def test_reporter_pagination(client: NIHClient) -> None:
    count = 0
    for _project in client.reporter.iter_projects(
        criteria={"fiscal_years": [2024]},
        page_size=100,
        max_records=250,
        include_fields=["ProjectNum"],
    ):
        count += 1
    assert count == 250


def test_reporter_error_handling(client: NIHClient) -> None:
    with pytest.raises(NIHRangeError):
        client.reporter.search_projects(criteria={}, limit=1000)
    with pytest.raises(NIHRangeError):
        client.reporter.search_projects(criteria={}, offset=20000)
    with pytest.raises(NIHRangeError):
        client.reporter.search_by_pi_name()
    with pytest.raises(NIHRangeError):
        client.reporter.search_by_text(query="test", search_field="invalid_field")
    with pytest.raises(NIHRangeError):
        client.reporter.search_by_project_numbers(project_numbers=[])

    miss = client.reporter.search_by_project_numbers(
        project_numbers=["5R01CA000000-01"],
        limit=1,
    )
    assert int(miss["meta"]["total"]) == 0


def test_reporter_rejects_camel_raw_payload_live(client: NIHClient) -> None:
    with pytest.raises(NIHRangeError, match="snake_case"):
        client.reporter.search_projects(
            raw_payload={
                "criteria": {"fiscalYears": [2024]},
                "offset": 0,
                "limit": 1,
            }
        )


def test_ods_fact_sheet(client: NIHClient) -> None:
    xml = client.ods.get_fact_sheet(
        resource_name="VitaminD",
        reading_level="Consumer",
        output_format="XML",
    )
    assert isinstance(xml, str)
    assert len(xml) > 100
    assert "<" in xml and ">" in xml


def test_ods_list_fact_sheets(client: NIHClient) -> None:
    fact_sheets = client.ods.list_fact_sheets()
    assert isinstance(fact_sheets, list)
    assert len(fact_sheets) > 50
    fs = fact_sheets[0]
    assert fs.title and fs.resource_name and fs.reading_level


def test_ods_chunk_search(client: NIHClient) -> None:
    search_result = client.ods.search_chunks("vitamin D")
    assert search_result["keyword"] == "vitamin D"
    assert search_result["total"] > 0
    assert search_result["results"]


def test_ods_get_chunk(client: NIHClient) -> None:
    search_result = client.ods.search_chunks("vitamin C")
    assert search_result["results"], "expected chunk hits for vitamin C"
    slug = search_result["results"][0]["slug"]
    chunk_html = client.ods.get_chunk(slug)
    assert isinstance(chunk_html, str)
    assert len(chunk_html) > 50


def test_ods_error_handling(client: NIHClient) -> None:
    with pytest.raises(NIHRangeError):
        client.ods.search_chunks("")
    with pytest.raises(NIHRangeError):
        client.ods.get_chunk("")
    with pytest.raises(NIHRangeError):
        client.ods.get_fact_sheet(
            resource_name="VitaminD",
            reading_level="Consumer",
            output_format="INVALID",
        )


def test_client_context_manager() -> None:
    with NIHClient() as client:
        response = client.reporter.search_projects(
            criteria={"fiscal_years": [2024]},
            limit=1,
        )
        assert isinstance(response, dict)
        assert int(response["meta"]["total"]) > 0
