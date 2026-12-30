import pytest

from conftest import OWNER, SERVER
from panels import choice, controls, filled, name_of, shown, ways_to_use

PANELS = ("aisettings", "autoresponse", "media", "logsettings", "cogs", "config", "chatmirror")
UNSAFE = ("restart",)


@pytest.mark.parametrize("panel", PANELS)
async def test_every_button_and_menu_in_the_panel_works(world, panel):
    world.config.set(SERVER, "auto_responses", [{"triggers": ["a"], "responses": ["b"]}])
    clicked, queue = set(), [()]
    while queue:
        path = queue.pop(0)
        page = shown(await world.slash(panel, user=OWNER))
        assert page, f"/{panel} showed no controls"
        for step, value in path:
            control = next((c for c in controls(page["components"]) if name_of(c) == step), None)
            if control is None:
                page = None
                break
            responses = await world.interact(3, choice(control, value), OWNER, message=page)
            assert responses, f"/{panel} {path}: no response"
            assert not world.problems.found, f"/{panel} {path}: {world.problems.found[0]}"
            modal = next((r["data"] for r in responses if r["type"] == 9), None)
            if modal:
                responses = await world.interact(5, filled(modal), OWNER, message=page)
                assert responses, f"/{panel} {path}: form got no response"
                assert not world.problems.found, f"/{panel} {path} form: {world.problems.found[0]}"
            page = shown(responses, page["id"]) or page
        if page is None or len(path) >= 2:
            continue
        for control in controls(page["components"]):
            for use in ways_to_use(control):
                if use not in clicked and not any(word in use[0].lower() for word in UNSAFE):
                    clicked.add(use)
                    queue.append((*path, use))
    assert clicked
