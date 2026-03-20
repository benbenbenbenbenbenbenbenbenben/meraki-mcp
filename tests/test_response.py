from meraki_mcp.response import Flag, Insight, build_response


def test_build_response_applies_limit():
    payload = build_response(
        scope={"organization_id": "123"},
        metrics={"total": 3},
        top_entities=[
            {"id": "n1"},
            {"id": "n2"},
            {"id": "n3"},
        ],
        flags=[Flag(code="results_truncated", severity="info", summary="Results were truncated.")],
        insights=[Insight(code="sample", summary="Sample insight.", confidence=1.0)],
        limit=2,
    )

    assert payload.scope["organization_id"] == "123"
    assert payload.metrics["total"] == 3
    assert len(payload.top_entities) == 2
    assert payload.flags[0].code == "results_truncated"
    assert payload.insights[0].code == "sample"
