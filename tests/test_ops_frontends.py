"""Agent replay and settings component-limit failures."""
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import discord
import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from cogs.gpt import AiSettingsView, Gpt


@pytest.fixture
def gpt_run(config, monkeypatch):
    """Real GPT routing and LLM client, with only model/Discord I/O replaced."""
    config.set_global('XAI_API_KEY', 'test-only')
    guild = NS(id=7, owner=None)
    author = NS(id=1, bot=False, display_name='User')
    message = NS(id=20, author=author, content='hello', reference=None,
                 mentions=[], created_at=datetime.now(timezone.utc))

    async def history(**kwargs):
        yield message

    @asynccontextmanager
    async def typing():
        yield

    channel = NS(id=10, guild=guild, history=history,
                 send=AsyncMock(return_value=NS(id=21, attachments=[])))
    bot = NS(config=config, logger=logging.getLogger('test.gpt'),
             user=NS(id=999, display_name='Bot'), get_channel=lambda cid: channel)
    ctx = NS(bot=bot, guild=guild, channel=channel, author=author,
             message=message, typing=typing, send=AsyncMock())
    gpt = Gpt(bot)
    return gpt, ctx


@pytest.mark.asyncio
async def test_provider_image_400_after_action_does_not_replay(config, gpt_run, monkeypatch):
    """Catches: an image-rejection retry replaying a run whose tool already acted."""
    from pydantic_ai.exceptions import ModelHTTPError
    gpt, ctx = gpt_run
    config.set_global('agent_ops_whitelist', {'send_message': True})
    config.set(7, 'agent_ops_gate', {'send_message': 'everyone'})
    messages = [{'role': 'user', 'content': 'send it',
                 'images': [{'data': b'jpeg', 'media_type': 'image/jpeg'}]}]
    monkeypatch.setattr(gpt, '_prepare_cached_history', AsyncMock(return_value=(messages, ('key',), 18, 0)))
    requests = 0

    def respond(messages, info):
        nonlocal requests
        requests += 1
        if requests == 2:
            assert ctx.channel.send.await_count == 1
            raise ModelHTTPError(400, 'test-model', 'invalid image')
        return ModelResponse(parts=[ToolCallPart('send_message', {'channel_id': '10', 'content': 'Done'})])

    monkeypatch.setattr(gpt.llm, '_build_model', lambda *args: FunctionModel(respond))
    await gpt.process_askgpt(ctx, 'send it')

    assert requests == 2
    ctx.channel.send.assert_awaited_once()
    assert 'Error calling' in ctx.send.await_args.args[0]
    assert not gpt._history_windows.states


def panel(config):
    bot = NS(config=config, logger=logging.getLogger('test.panel'), user=NS(id=999))
    guild, user = NS(id=7, name='Test', owner=None), NS(id=1)
    view = AiSettingsView(Gpt(bot), user, guild)
    view.rerender = AsyncMock()
    interaction = NS(client=bot, user=user, guild=guild, response=NS(send_message=AsyncMock()))
    return view, interaction


@pytest.mark.asyncio
@pytest.mark.parametrize('page', ['server', 'agentops', 'mcp'])
async def test_full_settings_page_fits_discord_limits(config, page):
    """Catches: an op-listing /aisettings page (server, agentops, mcp) over 40 components or a select over 25 options with the real registry."""
    # Render the actual registry, including every shipped cog's @op methods:
    # helper-only checks missed the 40-component outage.
    import importlib
    import inspect
    from discord.ext import commands
    from core.cog_discovery import list_cog_modules
    from core.ops import registry
    owners, view = [], None
    try:
        for module_name in list_cog_modules():
            module = importlib.import_module(module_name)
            for _, cls in inspect.getmembers(module, inspect.isclass):
                if issubclass(cls, commands.Cog) and cls.__module__ == module.__name__:
                    owner = cls.__new__(cls)  # registration only binds methods
                    registry.register_cog_ops(owner)
                    owners.append(owner)
        config.set_global('superadmins', [1])
        config.set_global('agent_ops_whitelist', {name: True for name in registry.names()})
        view, _ = panel(config)
        view.page = page
        view._build()
        assert view.total_children_count <= 40
        assert view.to_components()
        selects = [child for child in view.walk_children() if isinstance(child, discord.ui.Select)]
        assert all(1 <= len(select.options) <= 25 for select in selects)
    finally:
        if view is not None:
            view.stop()
        for owner in owners:
            registry.unregister_owner(owner)


def _use_model(gpt, config, monkeypatch, respond):
    config.set_global('agent_ops_whitelist', {'send_message': True, 'add_role': True})
    monkeypatch.setattr(gpt, '_prepare_cached_history', AsyncMock(
        return_value=([{'role': 'user', 'content': 'go'}], ('key',), 18, 0)))
    monkeypatch.setattr(gpt.llm, '_build_model', lambda *args: FunctionModel(respond))
    monkeypatch.setattr(gpt, '_check_cooldown', lambda ctx: None)


@pytest.mark.asyncio
async def test_oversized_parallel_batch_runs_up_to_budget_and_still_replies(
        config, gpt_run, monkeypatch, tool_telemetry_dir):
    """Catches: a batch over the tool budget rejected whole, an off-by-one budget, or refused calls reported to the model as successes."""
    # A tool-call limit used to reject the whole batch before any call ran.
    import json
    gpt, ctx = gpt_run
    config.set(7, 'agent_ops_gate', {'send_message': 'everyone'})
    returned = []

    def respond(messages, info):
        if len(messages) > 1 and messages[-1].parts[0].part_kind == 'tool-return':
            returned.extend(part.content for part in messages[-1].parts)
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[
            ToolCallPart('send_message', {'channel_id': '10', 'content': str(n)})
            for n in range(10)])

    _use_model(gpt, config, monkeypatch, respond)
    await gpt.process_askgpt(ctx, 'go')

    assert ctx.channel.send.await_count == 8
    assert [result['ok'] for result in returned].count(False) == 2
    assert ctx.send.await_args.args[0] == 'done'
    row = json.loads(next(tool_telemetry_dir.glob('*.jsonl')).read_text())
    assert [c['status'] for c in row['calls']].count('refused_budget') == 2
    assert row['requests'] == 2 and row['outcome'] == 'reply'


@pytest.mark.asyncio
async def test_only_tools_the_invoker_may_call_are_offered(config, gpt_run, monkeypatch):
    """Catches: admin-gated tools offered to a non-admin, or a tool offered past the global whitelist."""
    # Admin-gated tools were sent to everyone and refused when called.
    gpt, ctx = gpt_run
    # add_reaction is open in this guild but not in the global whitelist.
    config.set(7, 'agent_ops_gate', {'send_message': 'everyone', 'add_role': 'admin',
                                     'add_reaction': 'everyone'})
    offered = []

    def respond(messages, info):
        offered.append(sorted(tool.name for tool in info.function_tools))
        return ModelResponse(parts=[TextPart('hi')])

    _use_model(gpt, config, monkeypatch, respond)
    await gpt.process_askgpt(ctx, 'go')
    config.set(7, 'admins', [1])
    await gpt.process_askgpt(ctx, 'go')

    assert offered == [['send_message'], ['add_role', 'send_message']]


@pytest.mark.asyncio
async def test_chat_cannot_attach_host_files_outside_the_media_library(
        config, gpt_run, monkeypatch, tmp_path):
    """Catches: chat send_message attaching a host file outside this guild's media library (including another guild's)."""
    # Configured access says who may send, not which host files they may read.
    gpt, ctx = gpt_run
    monkeypatch.chdir(tmp_path)
    config.set(7, 'agent_ops_gate', {'send_message': 'everyone'})
    secret = tmp_path / 'notes.txt'
    secret.write_text('private')
    other_guild = tmp_path / 'media' / '8' / 'clip.mp3'  # chat runs in guild 7
    other_guild.parent.mkdir(parents=True)
    other_guild.write_bytes(b'other server')
    results = []

    def respond(messages, info):
        last = messages[-1].parts
        if last[0].part_kind == 'tool-return':
            results.extend(part.content for part in last)
            return ModelResponse(parts=[TextPart('no')])
        return ModelResponse(parts=[
            ToolCallPart('send_message', {'channel_id': '10', 'file_paths': [str(path)]})
            for path in (secret, other_guild)])

    _use_model(gpt, config, monkeypatch, respond)
    await gpt.process_askgpt(ctx, 'go')

    ctx.channel.send.assert_not_awaited()
    assert len(results) == 2
    assert all(r['ok'] is False and 'media library' in r['error'] for r in results)


@pytest.mark.asyncio
async def test_opening_a_marked_op_to_everyone_needs_confirmation(config):
    """Catches: a confirm_everyone op opened to Everyone without the modal, or with any answer but yes."""
    # Operators may open anything; a stray click must not be enough.
    config.set_global('agent_ops_whitelist', {'add_role': True, 'send_message': True})
    view, interaction = panel(config)
    config.set(7, 'admins', [1])
    interaction.response.send_modal = AsyncMock()
    try:
        await view._save_gate_bucket(interaction, 'everyone', ['add_role', 'send_message'])
        assert not config.get(7, 'agent_ops_gate')
        modal = interaction.response.send_modal.await_args.args[0]
        modal.confirm._value = 'sure'
        await modal.on_submit(interaction)
        modal.stop()  # Discord closes a modal once it is submitted
        assert not config.get(7, 'agent_ops_gate')
        await view._save_gate_bucket(interaction, 'everyone', ['add_role', 'send_message'])
        modal = interaction.response.send_modal.await_args.args[0]
        modal.confirm._value = 'yes'
        await modal.on_submit(interaction)
        assert config.get(7, 'agent_ops_gate') == {
            'add_role': 'everyone', 'send_message': 'everyone'}
        modal.stop()
    finally:
        view.stop()


def test_cost_uses_operator_prices_for_a_model_the_table_does_not_know():
    """Catches: operator-configured prices (or the cached-input ratio) ignored for a model the built-in table lacks."""
    # Cost was null for every run on a model newer than the built-in table.
    from core.llm.usage import UsageRecord, estimate_cost
    record = UsageRecord('xai', 'not-in-any-table', 1_000_000, 1_000_000, 2_000_000,
                         cached_prompt_tokens=500_000)
    assert estimate_cost(record) is None
    # 0.5M uncached at $2 + 0.5M cached at $2 x 0.25 + 1M output at $10.
    assert estimate_cost(record, {'cost_per_mtok_input': 2, 'cost_per_mtok_output': 10,
                                  'cache_input_ratio': 0.25}) == 11.25


@pytest.mark.asyncio
async def test_model_that_never_stops_calling_gets_a_final_answer_and_full_usage(
        config, gpt_run, monkeypatch, tool_telemetry_dir):
    """Catches: a capped run ending without a reply, the fallback getting tools again, or its usage dropped entirely (requests and tokens)."""
    # The fallback used to repeat "call a tool" guidance to a run with no tools.
    import json
    gpt, ctx = gpt_run
    config.set(7, 'agent_ops_gate', {'send_message': 'everyone'})
    config.set(7, 'ai_tool_budget', 4)

    def respond(messages, info):
        if not info.function_tools:
            return ModelResponse(parts=[TextPart('here is what happened')])
        return ModelResponse(parts=[ToolCallPart('send_message', {'channel_id': '10', 'content': 'x'})])

    _use_model(gpt, config, monkeypatch, respond)
    await gpt.process_askgpt(ctx, 'go')

    assert ctx.channel.send.await_count == 4
    assert ctx.send.await_args.args[0] == 'here is what happened'
    row = json.loads(next(tool_telemetry_dir.glob('*.jsonl')).read_text())
    assert row['outcome'] == 'hard_cap' and row['requests'] == 7
    assert row['prompt_tokens'] > 0 and row['completion_tokens'] > 0


@pytest.mark.asyncio
async def test_stale_access_menu_preserves_revocations(config):
    """Catches: changing one tool from an old menu silently restores another tool's revoked access."""
    config.set(7, 'admins', [1])
    config.set_global('agent_ops_whitelist', {'add_reaction': True, 'send_message': True})
    config.set(7, 'agent_ops_gate', {'send_message': 'admin'})
    view, interaction = panel(config)
    try:
        menu = next(item for item in view.walk_children()
                    if isinstance(item, discord.ui.Select)
                    and any(o.value == 'send_message' and o.default for o in item.options))
        config.set(7, 'agent_ops_gate', {'send_message': 'off'})
        menu._values = ['send_message', 'add_reaction']
        await menu.callback(interaction)
        access = config.get(7, 'agent_ops_gate')
        assert access['add_reaction'] == 'admin'
        assert access['send_message'] == 'off'
    finally:
        view.stop()
