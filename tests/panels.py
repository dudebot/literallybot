from conftest import GENERAL, OWNER
from fake_services import BOT_ID, user_payload

PANEL_MESSAGE = {"channel_id": "0", "author": user_payload(BOT_ID, "literallybot", True), "content": "", "type": 0,
                "timestamp": "2026-01-01T00:00:00+00:00", "edited_timestamp": None, "tts": False, "pinned": False,
                "mention_everyone": False, "mentions": [], "mention_roles": [], "attachments": [], "embeds": []}


def controls(node):
    if isinstance(node, list):
        for item in node:
            yield from controls(item)
    elif isinstance(node, dict):
        if "custom_id" in node and node.get("type") in (2, 3, 5, 6, 7, 8) and not node.get("disabled"):
            yield node
        for key in ("components", "component", "accessory"):
            if key in node:
                yield from controls(node[key])


def shown(responses, message_id=None):
    for response in reversed(responses):
        if response["type"] in (4, 7) and (response.get("data") or {}).get("components"):
            return {**PANEL_MESSAGE, "id": response["message_id"] if response["type"] == 4 else message_id or "1",
                    "components": response["data"]["components"]}
    return None


def name_of(control):
    return control.get("label") or control.get("placeholder") or control["custom_id"]


def ways_to_use(control):
    options = control.get("options") or []
    picked = options if len(options) <= 6 else [options[0], options[-1]]
    return [(name_of(control), option["value"]) for option in picked] or [(name_of(control), None)]


def choice(control, value=None):
    data = {"custom_id": control["custom_id"], "component_type": control["type"]}
    if control["type"] == 3:
        options = control["options"]
        data["values"] = [value] if value else [next((o["value"] for o in options if not o.get("default")), options[0]["value"])]
    elif control["type"] == 8:
        data["values"] = [str(GENERAL)]
        data["resolved"] = {"channels": {str(GENERAL): {"id": str(GENERAL), "name": "general", "type": 0,
                                                       "permissions": "8"}}}
    elif control["type"] != 2:
        data["values"] = []
    return data


def filled(modal):
    def fill(node):
        if node["type"] == 18:
            return {"type": 18, "id": node.get("id", 1), "component": fill(node["component"])}
        if node["type"] == 1:
            return {"type": 1, "components": [fill(child) for child in node["components"]]}
        answer = {"type": node["type"], "custom_id": node.get("custom_id", "")}
        if node["type"] == 4:
            answer["value"] = node.get("value") or "1"
        elif "options" in node:
            answer["values"] = [o["value"] for o in node["options"] if o.get("default")] or [node["options"][0]["value"]]
            answer["value"] = answer["values"][0]
        else:
            answer["value"] = node.get("default", False)
        return answer
    return {"custom_id": modal["custom_id"], "components": [fill(n) for n in modal["components"] if n["type"] in (1, 18)]}


async def press(world, page, name, value=None, user=OWNER):
    control = next(c for c in controls(page["components"]) if name in name_of(c))
    return shown(await world.interact(3, choice(control, value), user, message=page), page["id"])
