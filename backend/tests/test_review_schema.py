from app.schemas import BoundaryReviewRally, BoundaryReviewUpdate


def test_review_rally_new_fields_optional():
    item = BoundaryReviewRally(desired_start=1.0, desired_end=2.0)
    assert item.end_type is None
    assert item.throwback_start is None
    assert item.not_a_rally is False


def test_review_rally_new_fields_roundtrip():
    payload = BoundaryReviewUpdate(
        rallies={
            "5": BoundaryReviewRally(
                desired_start=1.0,
                desired_end=2.0,
                end_type="net",
                throwback_start=2.4,
                not_a_rally=True,
            )
        }
    )
    item = payload.rallies["5"]
    assert (item.end_type, item.throwback_start, item.not_a_rally) == ("net", 2.4, True)
