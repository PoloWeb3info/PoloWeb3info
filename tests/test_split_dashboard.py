"""The coin list stays left of the chart and searchable."""

import re
from pathlib import Path

PAGE = Path("trend_bot/static/index.html").read_text()
SCRIPT = Path("trend_bot/static/app.js").read_text()
CSS = Path("trend_bot/static/app.css").read_text()


def test_list_is_left_of_the_chart_and_searchable():
    assert PAGE.index('id="coinPanel"') < PAGE.index('id="rows"') < PAGE.index('id="chart"')
    assert 'id="coinSearch"' in PAGE
    assert "grid-template-columns: 312px minmax(0, 1fr)" in CSS
    for name in ("scanHead", "scanWhy", "coinsBtn", "coinsClose"):
        assert f'id="{name}"' in PAGE and f'$("{name}")' in SCRIPT


def test_every_element_the_script_uses_exists():
    missing = {name for name in re.findall(r'\$\("([A-Za-z]+)"\)', SCRIPT) if f'id="{name}"' not in PAGE}
    assert not missing
