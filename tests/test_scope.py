import pytest

from veille.connectors.base import NormalizedLot, NormalizedNotice
from veille.pipeline.scope import decide_scope


def make(**kw) -> NormalizedNotice:
    return NormalizedNotice(source_notice_id="x", notice_type="contract_notice", **kw)


@pytest.mark.parametrize(
    ("kwargs", "in_scope", "reason", "rule"),
    [
        ({"contract_nature": ["services"]}, True, None, "nature_services"),
        ({"contract_nature": ["works", "services"]}, True, None, "nature_services"),
        (
            {
                "contract_nature": ["supplies"],
                "lots": [NormalizedLot(lot_key="2", nature="services")],
            },
            True,
            None,
            "lot_services",
        ),
        (
            {"contract_nature": ["works"], "cpv_main": "71000000"},
            True,
            None,
            "cpv_services_division",
        ),
        (
            {"contract_nature": ["supplies"], "cpv_main": "50110000"},
            True,
            None,
            "cpv_services_division",
        ),
        ({"contract_nature": ["works"], "cpv_main": "45233140"}, False, "nature_works", "excluded"),
        ({"contract_nature": ["supplies"]}, False, "nature_supplies", "excluded"),
        ({"cpv_main": "30192000"}, False, "cpv_out_of_range", "excluded"),
        ({"cpv_main": "98000000"}, True, None, "cpv_services_division"),
        ({"cpv_main": "49000000"}, False, "cpv_out_of_range", "excluded"),
        ({}, True, None, "unknown_kept"),
        (  # supplies + secondary services but a services CPV: kept by the CPV rule
            {
                "contract_nature": ["supplies"],
                "contract_nature_additional": ["services"],
                "cpv_main": "50313000",
            },
            True,
            None,
            "cpv_services_division",
        ),
        (
            {
                "contract_nature": ["supplies"],
                "contract_nature_additional": ["services"],
                "cpv_main": "30195200",
            },
            False,
            "nature_supplies_with_additional_services",
            "excluded",
        ),
    ],
)
def test_decide_scope(kwargs, in_scope, reason, rule):
    d = decide_scope(make(**kwargs))
    assert (d.in_scope, d.excluded_reason, d.rule) == (in_scope, reason, rule)
