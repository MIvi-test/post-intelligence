"""Read-only adapter for the illustrative ECO-03 examples and archive LED evidence."""

from collections.abc import Iterable
from decimal import Decimal

from backend.analytics.archive import DemoArchive
from backend.savings.case_studies import CaseStudies
from demo.workflow_bridge import archive_rows


# The amounts are illustrative examples from docs/07_SAVINGS_PORTFOLIO.md.
_CANDIDATES = (
    ("heating", "DEMO-OPS-0001", "heat", "Настройка отопления", 15_000, 120_000),
    ("leak", "DEMO-OPS-0015", "water", "Устранение утечки", 12_000, 72_000),
    ("lighting", "DEMO-OPS-0012", "electricity", "Автоматизация освещения", 30_000, 90_000),
    ("led", "DEMO-OPS-0020", "electricity", "LED", 45_000, 108_000),
    ("insulation", "DEMO-OPS-0027", "heat", "Утепление", 350_000, 140_000),
)
_LED_OFFICE = "DEMO-OPS-0021"
_LED_MEASURE = f"{_LED_OFFICE}/led"


def portfolio_candidates(office_ids: Iterable[str]) -> list[dict]:
    scope = set(office_ids)
    return [
        {
            "id": candidate_id,
            "office_id": office_id,
            "resource": resource,
            "title": title,
            "capex_rub": capex,
            "annual_net_savings_rub": annual_savings,
            "overlap_key": f"{office_id}/{resource}",
        }
        for candidate_id, office_id, resource, title, capex, annual_savings in _CANDIDATES
        if office_id in scope
    ]


def archive_portfolio_candidates(archive, office_ids):
    scope = set(office_ids)
    if not archive.has_table("portfolio_catalog"):
        return portfolio_candidates(scope)
    candidates = []
    for row in archive_rows(archive, "portfolio_catalog"):
        if row["office_id"] not in scope:
            continue
        gross = Decimal(row["annual_gross_savings_rub"])
        opex = Decimal(row["annual_incremental_opex_rub"])
        candidates.append({**row, "capex_rub": Decimal(row["capex_rub"]),
                           "annual_net_savings_rub": gross - opex, "mandatory": row["mandatory"] == "true"})
    return candidates


def portfolio_evidence(archive: DemoArchive, office_ids: Iterable[str]) -> list[dict]:
    if _LED_OFFICE not in office_ids or not archive.has_table("measures"):
        return []
    if not any(
        row["id"] == _LED_MEASURE and row["office_id"] == _LED_OFFICE
        for row in archive_rows(archive, "measures")
    ):
        return []

    case = CaseStudies(archive).led(_LED_MEASURE)
    impact = case["impact"]
    return [{
        "id": case["measure_id"],
        "office_id": case["office_id"],
        "title": "LED",
        "period_start": impact["start"].isoformat(),
        "period_end": impact["end"].isoformat(),
        "expected_kwh": case["archive_reference"]["expected_scenario_kwh"],
        "paired_kwh": impact["quantity_savings"],
        "paired_rub": case["variable_savings_display_rub"],
        "covered_days": impact["coverage"]["paired_days"],
        "total_days": impact["coverage"]["expected_days"],
        "capex_rub": case["economics"]["capex_rub"],
        "origin": case["post_value_origin"],
    }]
