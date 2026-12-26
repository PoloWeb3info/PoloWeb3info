"""The coin list and scan summary only repeat what the rule already decided."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from test_analysis_lines import NONE, read
from test_two_hour import FOUR_HOURS, LONG, READY, TOO_FAR, TWO_HOURS

PAGE = Path("trend_bot/static/index.html").read_text()
SCRIPT = Path("trend_bot/static/app.js").read_text()
CSS = Path("trend_bot/static/app.css").read_text()


def test_list_is_left_of_the_chart_and_searchable():
    assert PAGE.index('id="coinPanel"') < PAGE.index('id="rows"') < PAGE.index('id="chart"') < PAGE.index('id="chartPlan"')
    assert 'id="coinSearch"' in PAGE
    assert "grid-template-columns: 312px minmax(0, 1fr)" in CSS
    for name in ("scanHead", "scanWhy", "nextFour", "nextTwo", "plansN", "coinsBtn", "coinsClose"):
        assert f'id="{name}"' in PAGE and f'$("{name}")' in SCRIPT


def test_every_element_the_script_uses_exists():
    import re

    missing = {name for name in re.findall(r'\$\("([A-Za-z]+)"\)', SCRIPT) if f'id="{name}"' not in PAGE}
    assert not missing


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_list_stage_matches_the_rule():
    four = [
        (read(NONE, FOUR_HOURS), "none"),
        (read(READY, FOUR_HOURS), "ready"),
        (read(TOO_FAR, FOUR_HOURS), "failed"),
        (read(LONG, FOUR_HOURS, gate="Auto is paused."), "unissued"),
        ({**read(LONG, FOUR_HOURS), "issue_state": "issued"}, "signal"),
        ({**read(READY, FOUR_HOURS), "stale": True}, "stale"),
    ]
    two = [(read(NONE, TWO_HOURS), "none"), (read(TOO_FAR, TWO_HOURS), "failed"), (read(READY, TWO_HOURS), "inside_ready")]
    source = "function planState(" + SCRIPT.split("function planState(")[1].split("\nfunction ")[0]
    source += "\nfunction stepOf(" + SCRIPT.split("function stepOf(")[1].split("\nfunction twoTag(")[0]
    source += f"\nconst four = {json.dumps([row for row, _ in four])}, two = {json.dumps([row for row, _ in two])};"
    source += "\nconsole.log(JSON.stringify([four.map((r) => fourStage(r)), two.map(twoStage), fourStage(four[0], {}), Object.keys(STAGES)]));"
    got = json.loads(subprocess.run(["node", "-e", source], capture_output=True, text=True, check=True).stdout)
    assert got[0] == [want for _, want in four]
    assert got[1] == [want for _, want in two]
    assert got[2] == "open"
    assert set(got[0]) <= set(got[3])
