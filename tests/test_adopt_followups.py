"""adopt_newt marks newt + handoff pending, and says what's left to run."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from charmer import state as state_mod
from charmer.phases.adopt_newt_phase import AdoptNewtPhase, followup_note, mark_followups
from charmer.phases.base import PhaseContext, run_phases
from charmer.state import State

PW = "correct horse battery"


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(state_mod, "SCRYPT_N", 2 ** 10)
    st = State(tmp_path / "state.json", "site", PW)
    st.unlock()
    for name in ("adopt_newt", "newt", "handoff"):
        st.mark_phase(name, "done")
    cfg = SimpleNamespace(name="site", environment="lab", newt_agents=[])
    fleet = SimpleNamespace(conns=[], current_phase=None, transcript=None)
    return PhaseContext(cfg=cfg, state=st, fleet=fleet, config_path=Path("config.site.yml"))


def test_mark_followups_persists(ctx):
    mark_followups(ctx)
    reloaded = State(ctx.state.path, "site", PW)
    assert reloaded.phase_status("newt") == "pending"
    assert reloaded.phase_status("handoff") == "pending"
    assert reloaded.phase_status("adopt_newt") == "done"


def test_note_after_only_adopt_newt(ctx):
    ctx.run_phase_names = ("adopt_newt",)
    note = followup_note(ctx, ["newt-x"])
    assert note.startswith("adopted newt-x: newt and handoff marked pending")
    assert "charm provision config.site.yml" in note


def test_note_in_full_run(ctx):
    ctx.run_phase_names = ("preflight", "restore", "adopt_newt", "newt", "handoff")
    assert followup_note(ctx, ["a", "b"]).endswith("they run next in this provision run")


def test_declined_adoption_marks_nothing(ctx, monkeypatch):
    """No host added: newt and handoff stay done."""
    import charmer.phases.adopt_newt_phase as mod
    monkeypatch.setattr(mod, "unmanaged_sites", lambda _ctx: [])
    monkeypatch.setattr(mod, "_ask_yn", lambda *_a, **_kw: False)
    phase = AdoptNewtPhase()
    phase.apply(ctx)
    assert ctx.state.phase_status("newt") == "done"
    assert ctx.state.phase_status("handoff") == "done"


def test_run_phases_records_names(ctx):
    class Noop(AdoptNewtPhase):
        def enabled(self, _ctx):
            return False

    run_phases([Noop()], ctx)
    assert ctx.run_phase_names == ("adopt_newt",)
