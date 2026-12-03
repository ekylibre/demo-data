from datetime import date, datetime

import pytest

from demodata import dates


@pytest.mark.parametrize("case", dates.cases(), ids=lambda c: c["name"])
def test_cases(case):
    today = date.fromisoformat(case["today"])
    delta = dates.delta_for(today)
    assert delta == case["delta"]
    if "T" in case["source"]:
        got = dates.shift_datetime(datetime.fromisoformat(case["source"]), delta).isoformat()
    else:
        got = dates.shift_date(date.fromisoformat(case["source"]), delta).isoformat()
    assert got == case["expected"]
    if "future" in case:
        now = datetime.combine(today, datetime.max.time())
        shifted = datetime.fromisoformat(got) if "T" in got else date.fromisoformat(got)
        if isinstance(shifted, datetime):
            now = now.replace(tzinfo=shifted.tzinfo)
        assert dates.is_future(shifted, now) == case["future"]
