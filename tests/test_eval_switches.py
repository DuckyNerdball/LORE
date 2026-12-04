"""run_eval.py --switch: a run can turn a lore.query module switch on or off."""
import importlib.util
from pathlib import Path

import pytest

from lore.query import decompose, storymap

RUNNER = Path(__file__).parents[1] / "evals" / "answer_quality" / "run_eval.py"


@pytest.fixture
def run_eval():
    spec = importlib.util.spec_from_file_location("run_eval_under_test", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_switch_is_found_by_name_and_set(run_eval, monkeypatch):
    monkeypatch.setattr(storymap, "STORY_MAP", False)
    monkeypatch.setattr(decompose, "POSITION_AWARE", False)
    got = run_eval.set_switches(["STORY_MAP=on", "decompose.POSITION_AWARE=true"])
    assert storymap.STORY_MAP is True and decompose.POSITION_AWARE is True
    assert got == {"storymap.STORY_MAP": True, "decompose.POSITION_AWARE": True}
    run_eval.set_switches(["STORY_MAP=off"])
    assert storymap.STORY_MAP is False


@pytest.mark.parametrize("bad", ["NO_SUCH_SWITCH=on", "STORY_MAP", "STORY_MAP=maybe",
                                 "MAP_TOKEN_BUDGET=on"])
def test_an_unknown_switch_or_value_is_refused(run_eval, bad):
    with pytest.raises(SystemExit):
        run_eval.set_switches([bad])
