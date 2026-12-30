import asyncio
import json
import re
import threading
import time

from aiohttp import web

BOT_ID = 100000000000000999
OWNER_ID = 100000000000000001
APP_ID = 900
EPOCH = 1420070400000


def user_payload(user_id, name=None, bot=False):
    return {"id": str(user_id), "username": name or f"user{int(user_id) % 1000}", "global_name": None,
            "discriminator": "0", "avatar": None, "bot": bot}


def as_json(data, status=200):
    return web.Response(body=json.dumps(data).encode(), status=status, headers={"Content-Type": "application/json"})


class FakeServices:
    def __init__(self):
        self.messages = {}
        self.dms = {}
        self.calls = []
        self.denials = []
        self.model_script = []
        self.model_requests = []
        self.model_delay = 0
        self.published_commands = None
        self.responses = {}
        self._next_id = ((int(time.time() * 1000) - EPOCH) << 22)
        self._ready = threading.Event()

    def __enter__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        assert self._ready.wait(10)
        return self

    def __exit__(self, *_):
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)

    def _serve(self):
        asyncio.set_event_loop(self._loop)

        async def start():
            app = web.Application(client_max_size=64 * 1024 * 1024)
            app.router.add_route("*", "/{path:.*}", self._handle)
            self._runner = web.AppRunner(app, shutdown_timeout=0.1)
            await self._runner.setup()
            site = web.TCPSite(self._runner, "127.0.0.1", 0)
            await site.start()
            self.url = f"http://127.0.0.1:{self._runner.addresses[0][1]}"
            self._ready.set()

        self._loop.run_until_complete(start())
        self._loop.run_forever()
        self._loop.run_until_complete(self._runner.cleanup())
        self._loop.close()

    def new_id(self):
        self._next_id += 1
        return self._next_id

    def deny(self, method, path, status=403, code=50013):
        self.denials.append((method, re.compile(path), status, code))

    def store(self, channel_id, author, content="", **fields):
        message = {
            "id": str(self.new_id()), "channel_id": str(channel_id), "author": author,
            "content": content, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
            "edited_timestamp": None, "tts": False, "mention_everyone": False, "mentions": [],
            "mention_roles": [], "attachments": [], "embeds": [], "pinned": False, "type": 0,
            "components": [], "reactions": [], **fields}
        self.messages.setdefault(int(channel_id), []).append(message)
        return message

    def sent(self, channel_id):
        return [m for m in self.messages.get(int(channel_id), []) if m["author"]["id"] == str(BOT_ID)]

    def find(self, channel_id, message_id):
        return next((m for m in self.messages.get(int(channel_id), []) if m["id"] == str(message_id)), None)

    async def _handle(self, request):
        path = "/" + request.match_info["path"]
        if path.endswith("/chat/completions"):
            return await self._model(request)
        body = {}
        files = []
        if request.content_type == "multipart/form-data":
            form = await request.post()
            body = json.loads(form.get("payload_json") or "{}")
            files = [value.filename for value in form.values() if hasattr(value, "filename")]
        elif request.can_read_body:
            body = await request.json()
        self.calls.append((request.method, path, body))
        for method, pattern, status, code in self.denials:
            if method == request.method and pattern.search(path):
                return as_json({"code": code, "message": "denied by test"}, status=status)
        for method, pattern, handler in ROUTES:
            match = method == request.method and re.fullmatch(pattern, path)
            if match:
                result = handler(self, request, body, files, *match.groups())
                return web.Response(status=204) if result is None else (
                    result if isinstance(result, web.Response) else as_json(result))
        return as_json({"code": 0, "message": f"no fake for {request.method} {path}"}, status=501)

    async def _model(self, request):
        body = await request.json()
        self.model_requests.append(body)
        if self.model_delay:
            await asyncio.sleep(self.model_delay)
        reply = self.model_script.pop(0) if self.model_script else "model answer"
        if callable(reply):
            reply = reply(body)
        if isinstance(reply, int):
            return as_json({"error": {"message": "refused by test"}}, status=reply)
        message = {"role": "assistant", "content": reply}
        if isinstance(reply, tuple):
            name, arguments = reply
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": f"call_{self.new_id()}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)}}]}
        return as_json({
            "id": "completion", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if isinstance(reply, tuple) else "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110,
                      "cost_in_usd_ticks": 20_000_000}})


def missing():
    return as_json({"code": 10008, "message": "Unknown Message"}, status=404)


def post_message(self, request, body, files, channel_id):
    fields = {key: body[key] for key in ("embeds", "components", "message_reference", "flags") if body.get(key)}
    fields["attachments"] = [{"id": str(self.new_id()), "filename": name, "size": 1, "url": "https://x/" + name,
                              "proxy_url": "https://x/" + name} for name in files]
    message = self.store(channel_id, user_payload(BOT_ID, "literallybot", True), body.get("content") or "", **fields)
    message["allowed_mentions"] = body.get("allowed_mentions")
    return message


def read_history(self, request, body, files, channel_id):
    before, after = (int(request.query.get(key, default)) for key, default in (("before", 1 << 63), ("after", 0)))
    found = [m for m in self.messages.get(int(channel_id), []) if after < int(m["id"]) < before]
    limit = int(request.query.get("limit", 50))
    if "after" in request.query:
        return found[:limit][::-1]
    return found[::-1][:limit]


def read_message(self, request, body, files, channel_id, message_id):
    return self.find(channel_id, message_id) or missing()


def edit_message(self, request, body, files, channel_id, message_id):
    message = self.find(channel_id, message_id)
    if message is None:
        return missing()
    message.update({key: value for key, value in body.items() if value is not None})
    return message


def delete_message(self, request, body, files, channel_id, message_id):
    message = self.find(channel_id, message_id)
    if message is None:
        return missing()
    self.messages[int(channel_id)].remove(message)


def add_reaction(self, request, body, files, channel_id, message_id, emoji):
    message = self.find(channel_id, message_id)
    if message is None:
        return missing()
    message["reactions"].append({"emoji": {"id": None, "name": emoji}, "count": 1, "me": True,
                                 "count_details": {"normal": 1, "burst": 0}, "me_burst": False, "burst_colors": []})


def remove_reaction(self, request, body, files, channel_id, message_id, emoji):
    message = self.find(channel_id, message_id)
    if message is None:
        return missing()
    message["reactions"] = [r for r in message["reactions"] if r["emoji"]["name"] != emoji]


def open_dm(self, request, body, files):
    user_id = int(body["recipient_id"])
    channel_id = self.dms.setdefault(user_id, user_id + 7000)
    return {"id": str(channel_id), "type": 1, "last_message_id": None, "recipients": [user_payload(user_id)]}


def publish_commands(self, request, body, files, *_):
    self.published_commands = body
    return [{**command, "id": str(self.new_id()), "application_id": str(APP_ID), "version": "1",
             "default_member_permissions": None} for command in body]


def answer_interaction(self, request, body, files, interaction_id, token):
    data = body.get("data") or {}
    message_id = str(self.new_id())
    self.responses.setdefault(token, []).append({**body, "message_id": message_id})
    return {"interaction": {"id": interaction_id, "type": 2, "response_message_id": message_id,
                            "response_message_loading": False, "response_message_ephemeral": True},
            "resource": {"type": body["type"], "message": {
                **self.store(0, user_payload(BOT_ID, "literallybot", True), data.get("content") or "",
                             components=data.get("components") or []), "id": message_id}}}


def interaction_message(self, request, body, files, token):
    if request.method != "GET":
        self.responses.setdefault(token, []).append({"type": 7, "data": body})
    return self.store(0, user_payload(BOT_ID, "literallybot", True), body.get("content") or "")


ROUTES = [
    ("GET", r"/v1/models", lambda *_: {"object": "list", "data": [
        {"id": "grok-test", "object": "model", "created": 0, "owned_by": "test"}]}),
    ("GET", r"/users/@me", lambda self, *_: user_payload(BOT_ID, "literallybot", True)),
    ("GET", r"/users/(\d+)", lambda self, r, b, f, uid: user_payload(uid)),
    ("GET", r"/oauth2/applications/@me", lambda self, *_: {
        "id": str(APP_ID), "name": "literallybot", "icon": None, "description": "", "bot_public": True,
        "bot_require_code_grant": False, "verify_key": "", "flags": 0, "owner": user_payload(OWNER_ID)}),
    ("GET", r"/applications/@me", lambda self, *_: {
        "id": str(APP_ID), "name": "literallybot", "icon": None, "description": "", "bot_public": True,
        "bot_require_code_grant": False, "verify_key": "", "flags": 0, "owner": user_payload(OWNER_ID)}),
    ("PUT", r"/applications/\d+/commands", publish_commands),
    ("PUT", r"/applications/\d+/guilds/(\d+)/commands", publish_commands),
    ("POST", r"/users/@me/channels", open_dm),
    ("POST", r"/channels/(\d+)/typing", lambda *_: None),
    ("POST", r"/channels/(\d+)/messages", post_message),
    ("GET", r"/channels/(\d+)/messages", read_history),
    ("GET", r"/channels/(\d+)/messages/(\d+)", read_message),
    ("PATCH", r"/channels/(\d+)/messages/(\d+)", edit_message),
    ("DELETE", r"/channels/(\d+)/messages/(\d+)", delete_message),
    ("PUT", r"/channels/(\d+)/messages/(\d+)/reactions/([^/]+)/@me", add_reaction),
    ("DELETE", r"/channels/(\d+)/messages/(\d+)/reactions/([^/]+)/@me", remove_reaction),
    ("PUT", r"/guilds/(\d+)/members/(\d+)/roles/(\d+)", lambda *_: None),
    ("DELETE", r"/guilds/(\d+)/members/(\d+)/roles/(\d+)", lambda *_: None),
    ("POST", r"/interactions/(\d+)/([^/]+)/callback", answer_interaction),
    ("GET", r"/webhooks/\d+/([^/]+)/messages/@original", interaction_message),
    ("PATCH", r"/webhooks/\d+/([^/]+)/messages/[^/]+", interaction_message),
    ("POST", r"/webhooks/\d+/([^/]+)", interaction_message),
]
