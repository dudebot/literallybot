"""Audit data: one entry per test function.

Each entry names the behaviour the test claims to protect, the natural source
breakages applied to check that claim (run_mutations.py), and the verdict with
its reason. render.py builds docs/TEST_AUDIT.md from this file plus results.json.
Verdict is one of keep / fix / delete; "result" columns come from results.json.
"""

T = "tests/"
MSG_DOC = '"""Discord message deletion, outbound text safety, and bounded splitting."""'
AUDIT = [
    # ---------------------------------------------------------------- architecture
    dict(test=T + "test_architecture.py::test_services_and_cogs_do_not_depend_on_cogs",
         behaviour="core/ and cogs/ never import a cog (AGENTS.md working rule).",
         mutations=[dict(file="core/messages.py", old=MSG_DOC, new=MSG_DOC + '\nimport cogs.rng  # noqa',
                         desc="add `import cogs.rng` to core/messages.py")],
         verdict="keep", reason="Enforces a documented ownership rule that nothing else checks; fails with file:line."),
    dict(test=T + "test_architecture.py::test_feature_declarations_belong_to_cogs",
         behaviour="Discord commands/listeners and @op live only on cogs, not in core/.",
         mutations=[dict(file="core/messages.py", old=MSG_DOC,
                         new=MSG_DOC + '\nfrom discord.ext import commands\n@commands.command()\nasync def stray(ctx):\n    pass',
                         desc="declare a @commands.command in core/messages.py"),
                    dict(file="core/messages.py", old=MSG_DOC,
                         new=MSG_DOC + '\nfrom core.ops import op\n@op("stray_op", "x")\nasync def stray_op(ctx):\n    pass',
                         desc="declare a behavioral @op as a module function in core/")],
         verdict="keep", reason="Same: documented rule, AST check, names the offending line."),
    # ---------------------------------------------------------------- bootstrap
    dict(test=T + "test_bootstrap.py::test_first_run_grants_real_team_owner_and_preserves_existing_owner",
         behaviour="A fresh team-owned app makes the human team owner superadmin; an existing list is never replaced.",
         mutations=[
             dict(file="core/bootstrap.py", old='        for attr in ("owner_id", "owner_user_id"):',
                  new='        for attr in ("owner_user_id",):', desc="read only the raw JSON key owner_user_id (the documented trap)"),
             dict(file="core/bootstrap.py", old="    if get_superadmins(bot.config):\n        return None\n\n    try:",
                  new="    if False:\n        return None\n\n    try:", desc="drop the empty-list gate before fetching app info"),
         ],
         verdict="keep", reason="Guards first-run ownership; a silent wrong grant or an overwrite of existing owners is a real outage."),
    dict(test=T + "test_bootstrap.py::test_rejected_prompted_token_exits_without_saving_or_rerunning",
         behaviour="A token Discord rejects is never saved and the process exits 1 instead of retrying.",
         mutations=[
             dict(file="core/bootstrap.py", old="    except discord.LoginFailure:\n        bot._pending_token = None\n",
                  new="    except discord.LoginFailure:\n", desc="keep the pending token after LoginFailure"),
             dict(file="core/bootstrap.py",
                  old="    except discord.LoginFailure:\n        bot._pending_token = None\n        if source == SOURCE_PROMPT:",
                  new="    except discord.LoginFailure:\n        bot._pending_token = None\n        persist_token(bot.config, token)\n        if source == SOURCE_PROMPT:",
                  desc="persist the token on LoginFailure"),
             dict(file="core/bootstrap.py", old="                  f\"Developer Portal and set it again.\", file=sys.stderr)\n        raise SystemExit(1)",
                  new="                  f\"Developer Portal and set it again.\", file=sys.stderr)\n        return",
                  desc="return instead of exiting on LoginFailure"),
         ],
         verdict="keep", reason="Guards 'never write an unverified token' and the nonzero exit the comment says once regressed."),
    # ---------------------------------------------------------------- cog ops
    dict(test=T + "test_cog_ops.py::test_danbooru_service_enforces_rating_on_query_and_response",
         behaviour="Outside NSFW channels Danbooru forces rating:general in the query and drops non-general posts.",
         mutations=[
             dict(file="cogs/danbooru.py", old='return [t for t in tags if not t.lower().startswith("rating:")] + ["rating:general"]',
                  new='return list(tags)', desc="apply_rating_policy passes tags through"),
             dict(file="cogs/danbooru.py", old='if not _channel_is_nsfw(channel) and post.get("rating") != "g":',
                  new='if False:', desc="drop the response-side rating filter"),
             dict(file="cogs/danbooru.py", old='if not _channel_is_nsfw(channel) and post.get("rating") != "g":',
                  new='if not _channel_is_nsfw(channel) and post.get("rating") in ("s", "q", "e"):', desc="treat a missing rating as safe"),
         ],
         verdict="keep", reason="Content-safety policy in SFW channels; both halves fail independently."),
    dict(test=T + "test_cog_ops.py::test_disabled_cogs_cannot_remove_the_recovery_surface",
         behaviour="disabled_cogs can never disable control/admin, and discovery does not import cogs.",
         mutations=[
             dict(file="core/cog_discovery.py", old="if name not in disabled or name in PROTECTED_COGS]",
                  new="if name not in disabled]", desc="let disabled_cogs remove protected cogs"),
             dict(file="core/cog_discovery.py", old='for prefix in ("cogs.optional.", "cogs.core.", "cogs."):',
                  new='for prefix in ("cogs.",):', desc="stop normalising historical qualified names"),
         ],
         verdict="keep", reason="Losing control/admin to a config value locks the operator out with no in-Discord recovery. The prefix-normalisation mutation survives because `cogs.core.admin` is protected either way; minor, not worth another case."),
    # ---------------------------------------------------------------- config
    dict(test=T + "test_config.py::test_mutating_a_loaded_list_then_setting_it_persists",
         behaviour="get-mutate-set on a list persists (no equality short-circuit in set).",
         mutations=[dict(file="core/config.py",
                         old="            cfg = self._configs.setdefault(config_id, {})\n            cfg[key] = value\n",
                         new="            cfg = self._configs.setdefault(config_id, {})\n            if cfg.get(key) == value:\n                return\n            cfg[key] = value\n",
                         desc="add an 'unchanged value, skip write' check to set")],
         verdict="keep", reason="Every cog does get/append/set on lists; a skip-if-equal optimisation would silently lose writes."),
    dict(test=T + "test_config.py::test_failed_replace_preserves_disk_and_pending_write",
         behaviour="A failed atomic write leaves the old file, no temp file, and the change still pending.",
         mutations=[
             dict(file="core/config.py", old="                self._immediate_save(config_id)\n                self._dirty_configs.discard(config_id)",
                  new="                self._dirty_configs.discard(config_id)\n                self._immediate_save(config_id)",
                  desc="clear the dirty flag before the write"),
             dict(file="core/config.py", old="            if os.path.exists(temp_path):\n                try:\n                    os.remove(temp_path)",
                  new="            if False:\n                try:\n                    os.remove(temp_path)", desc="skip temp-file cleanup on failure"),
         ],
         verdict="keep", reason="Config is the bot's only persistence; a disk error must not lose or corrupt it."),
    dict(test=T + "test_config.py::test_secret_modes_are_tightened_before_writing_even_a_stale_temp_file",
         behaviour="Config files holding the token are 0600 before any byte is written; directory 0700.",
         mutations=[
             dict(file="core/config.py", old="                    os.fchmod(f.fileno(), FILE_MODE)", new="                    pass",
                  desc="drop the pre-write fchmod"),
             dict(file="core/config.py", old="        _harden(self.config_dir, DIR_MODE)", new="        pass",
                  desc="do not tighten an existing config directory"),
         ],
         verdict="keep", reason="The Discord token and API keys live in global.json; this is the only check on its mode."),
    dict(test=T + "test_config.py::test_live_reload_survives_undecodable_file_and_picks_up_later_edit",
         behaviour="A non-UTF-8 config file does not break live reload; a later fix is picked up.",
         mutations=[dict(file="core/config.py", old="            except (OSError, ValueError) as e:\n                print(f\"[Config] Error reloading",
                         new="            except OSError as e:\n                print(f\"[Config] Error reloading",
                         desc="catch only OSError in the reload loop")],
         verdict="keep", reason="Guards a regression the comment records (UnicodeDecodeError escaping reload)."),
    # ---------------------------------------------------------------- error logging
    dict(test=T + "test_error_logging.py::test_real_command_exception_survives_regex_and_unknown_toggle",
         behaviour="A real command crash is reported to the log channel even when a shortcut regex matches the message and unknown-command logging is off.",
         mutations=[
             dict(file="core/error_handler.py", old="    if not isinstance(error, commands.CommandNotFound):\n        return False\n    for hook",
                  new="    for hook", desc="run suppression hooks on every error, not just CommandNotFound"),
             dict(file="core/error_handler.py", old="    if (category == ErrorCategory.COMMAND_NOT_FOUND\n            and not config.get(\"log_unknown_commands\", False)):",
                  new="    if (not config.get(\"log_unknown_commands\", False)):", desc="apply the unknown-command toggle to every category"),
         ],
         verdict="keep", reason="If either breaks, real crashes vanish from the operator's log channel."),
    # ---------------------------------------------------------------- honeypot
    dict(test=T + "test_honeypot.py::test_cleanup_bounds_threads_dedup_and_inaccessible_history",
         behaviour="Honeypot cleanup deletes only the trapped author's messages in the window, scans threads once, and reports channels it could not read.",
         mutations=[
             dict(file="cogs/honeypot.py", old="if candidate.author.id == message.author.id and candidate.id != message.id:",
                  new="if candidate.id != message.id:", desc="delete every author's messages"),
             dict(file="cogs/honeypot.py", old="            if channel.id in seen:\n                return\n",
                  new="", desc="drop thread/channel dedup"),
             dict(file="cogs/honeypot.py", old="            if not (perms.view_channel and perms.read_message_history and perms.manage_messages):\n                failures.append(f\"history {channel.id}: missing View Channel, Read Message History or Manage Messages\")\n                return\n",
                  new="", desc="drop the permission preflight (silent incomplete coverage)"),
             dict(file="cogs/honeypot.py", old="        after = message.created_at - timedelta(minutes=minutes)\n        failures = []",
                  new="        after = message.created_at - timedelta(minutes=minutes * 2)\n        failures = []", desc="widen the time window"),
             dict(file="cogs/honeypot.py", old="            await message.delete()\n            return 1", new="            return 1",
                  desc="count a deletion without deleting (no-op delete)"),
         ],
         verdict="fix", reason="Destructive bulk delete; deleting other members' messages is the worst failure this bot has. Its last assertion matched the archive-preflight message too, so dropping the history preflight survived; tightened to `history 10: missing`. Codex's plan review found that a no-op `message.delete()` (still counting 1) survived: nothing asserted that the right messages were deleted. Added awaited-once checks for the trigger, the author's message and the thread message."),
    # ---------------------------------------------------------------- mcp
    dict(test=T + "test_mcp_lan.py::test_concrete_lan_bind_allows_that_host_and_requires_bearer",
         behaviour="The MCP HTTP server needs the bearer token, accepts its bind address and loopback, and rejects other Host/Origin values.",
         mutations=[
             dict(file="core/mcp_server.py", old="        if not hmac.compare_digest(presented, self._token):\n            return JSONResponse",
                  new="        if False:\n            return JSONResponse", desc="accept any bearer token"),
             dict(file="core/mcp_server.py", old="        if scheme.lower() != \"bearer\" or not presented:",
                  new="        if False:", desc="accept a missing Authorization header"),
             dict(file="core/mcp_server.py", old="        enable_dns_rebinding_protection=True,", new="        enable_dns_rebinding_protection=False,",
                  desc="turn Host/Origin checking off"),
             dict(file="core/mcp_server.py", old="    else:\n        token = _client_host(bind)\n        if token not in names:\n            names.append(token)",
                  new="    else:\n        pass", desc="do not allow the concrete bind address"),
         ],
         verdict="fix", reason="The MCP server exposes Discord actions over the network. It never sent a wrong token, so removing compare_digest survived (any bearer value got in); added a wrong-token request. 'Accept a missing header' alone still survives because compare_digest then rejects the empty token: same behaviour, not a gap."),
    # ---------------------------------------------------------------- media
    dict(test=T + "test_media.py::test_unsafe_names_cannot_download_or_resolve_other_files",
         behaviour="Media names that are paths or yt-dlp templates are refused before any download.",
         mutations=[
             dict(file="cogs/media.py", old="or any(c in name for c in '/\\\\*?[]%')", new="or any(c in name for c in '*?[]')",
                  desc="allow / \\ and % in names"),
             dict(file="cogs/media.py", old="                or name in ('.', '..') or name.startswith('.')\n", new="\n",
                  desc="allow names starting with a dot"),
         ],
         verdict="keep", reason="Path traversal on the host filesystem from a Discord command. The leading-dot mutation survives because every dotted case also contains a separator: the separator check alone already blocks them."),
    # ---------------------------------------------------------------- permissions
    dict(test=T + "test_permissions.py::test_admin_and_superadmin_matrix",
         behaviour="is_admin/is_superadmin grant exactly the documented paths and deny the bot's own account and DMs.",
         mutations=[],  # filled below
         verdict="keep", reason="Every admin command depends on these two functions. The owner-grant mutation survives because discord.py already gives a real guild owner Administrator in guild_permissions; behaviour unchanged, so not a gap. The is_superadmin bot-self mutation survives because the bot's id is not in superadmins in the test; it only matters if an operator listed the bot itself, and is_admin's own bot-self check is killed."),
    # ---------------------------------------------------------------- reminders
    dict(test=T + "test_reminders.py::test_due_reminder_survives_transient_failure_and_is_dropped_on_forbidden",
         behaviour="A reminder is kept on a Discord 5xx and dropped when the user cannot be DMed.",
         mutations=[
             dict(file="cogs/reminders.py", old="                self.logger.warning(f\"Reminder for {user_id} not delivered, retrying next tick: {e}\")\n                updated_reminders.append(reminder)",
                  new="                self.logger.warning(f\"Reminder for {user_id} not delivered, retrying next tick: {e}\")",
                  desc="drop the reminder on any send error"),
             dict(file="cogs/reminders.py", old="            except (discord.Forbidden, discord.NotFound) as e:\n                self.logger.warning(f\"Dropping reminder for {user_id}: {e}\")\n",
                  new="", desc="retry forever on Forbidden"),
         ],
         verdict="keep", reason="Lost reminders are user-visible; the comment records the regression."),
    # ---------------------------------------------------------------- gpt / agent loop
    dict(test=T + "test_ops_frontends.py::test_provider_image_400_after_action_does_not_replay",
         behaviour="When the provider rejects an image after a tool already acted, the run is not replayed (no duplicate Discord action).",
         mutations=[dict(file="cogs/gpt.py", old="if tool_called or e.status_code != 400",
                         new="if e.status_code != 400", desc="retry without images even after a tool ran")],
         verdict="keep", reason="A replay repeats real Discord actions (double posts, double role grants)."),
    dict(test=T + "test_ops_frontends.py::test_full_settings_page_fits_discord_limits",
         behaviour="The op-listing /aisettings pages (server, agentops, mcp) render within Discord's 40-component and 25-option limits with the real op registry.",
         mutations=[
             dict(file="cogs/gpt.py", old="SELECT_MAX_OPTIONS = 25", new="SELECT_MAX_OPTIONS = 100", desc="raise the select chunk size past 25"),
             dict(file="cogs/gpt.py", old="        if self.total_children_count + cost + reserve > self._V2_CHILD_CAP:\n            return False",
                  new="        if False:\n            return False", desc="add components past the 40-child cap"),
         ],
         verdict="keep", reason="The comment records an outage (panel 400s); this renders the real registry, so it catches growth."),
    dict(test=T + "test_ops_frontends.py::test_oversized_parallel_batch_runs_up_to_budget_and_still_replies",
         behaviour="A batch of tool calls larger than the budget runs up to the budget, refuses the rest, and still replies.",
         mutations=[
             dict(file="core/agent_loop.py", old="        if remaining < 0:\n            logger.info(\n                \"agent-op %s actor=%s REFUSED (tool budget",
                  new="        if remaining <= 0:\n            logger.info(\n                \"agent-op %s actor=%s REFUSED (tool budget", desc="off-by-one budget"),
             dict(file="core/llm/client.py", old="usage_limits=UsageLimits(request_limit=max_tool_calls + 2),",
                  new="usage_limits=UsageLimits(request_limit=max_tool_calls + 2, tool_calls_limit=max_tool_calls),",
                  desc="reinstate pydantic-ai's whole-batch tool_calls_limit"),
         ],
         verdict="keep", reason="Guards the recorded regression (whole batch rejected) and the budget itself."),
    dict(test=T + "test_ops_frontends.py::test_only_tools_the_invoker_may_call_are_offered",
         behaviour="The model is offered only tools the invoking member may call (admin-gated tools hidden from non-admins).",
         mutations=[dict(file="core/agent_gate.py", old="    return gate == GATE_EVERYONE or (gate == GATE_ADMIN and is_admin(ctx))",
                         new="    return gate in (GATE_EVERYONE, GATE_ADMIN)", desc="treat admin-gated tools as open to everyone")],
         verdict="keep", reason="This is the access gate for the AI agent; AGENTS.md says tool offering is how access is enforced."),
    dict(test=T + "test_ops_frontends.py::test_chat_cannot_attach_host_files_outside_the_media_library",
         behaviour="In chat, send_message cannot attach a host file outside the guild's media library.",
         mutations=[dict(file="core/ops.py", old="            if not any(path.is_relative_to(root) for root in roots):",
                         new="            if False:", desc="skip the media-library root check")],
         verdict="keep", reason="Otherwise any member with send_message access can exfiltrate host files (tokens)."),
    dict(test=T + "test_ops_frontends.py::test_opening_a_marked_op_to_everyone_needs_confirmation",
         behaviour="Opening a confirm_everyone op to Everyone saves nothing until the operator confirms.",
         mutations=[dict(file="cogs/gpt.py", old="        if risky and not confirmed:", new="        if False:",
                         desc="save without asking")],
         verdict="keep", reason="AGENTS.md defines confirm_everyone as exactly this; it is the only check on it."),
    dict(test=T + "test_ops_frontends.py::test_cost_uses_operator_prices_for_a_model_the_table_does_not_know",
         behaviour="Usage cost uses operator-configured prices for a model the built-in table does not know.",
         mutations=[
             dict(file="core/llm/usage.py", old="    configured = _config_prices(model_info or {})\n",
                  new="    configured = None\n", desc="ignore operator prices"),
             dict(file="core/llm/client.py", old="model_info=_model_info(provider_info, model))\n                    for message in transcript\n                    if isinstance(message, PaiModelResponse) and message.run_id is not None\n                ]) from None",
                  new="model_info=None)\n                    for message in transcript\n                    if isinstance(message, PaiModelResponse) and message.run_id is not None\n                ]) from None",
                  desc="do not pass the model's configured prices on a capped run"),
         ],
         verdict="delete", reason="First pass: delete. Pure arithmetic check of one helper with hand-computed constants; it does not exercise whether real runs pass operator prices (second mutation survives). Cost is a telemetry estimate, not user-facing behaviour."),
    dict(test=T + "test_ops_frontends.py::test_model_that_never_stops_calling_gets_a_final_answer_and_full_usage",
         behaviour="A model that keeps calling tools past the cap still gets a plain-text final answer, and all requests are counted.",
         mutations=[
             dict(file="core/agent_loop.py", old="            for record in error.usage:\n                add_usage(record)\n",
                  new="", desc="drop the capped run's usage"),
             dict(file="core/agent_loop.py", old="], tools=[], metadata=metadata, **retry_options, output_type=output_type)",
                  new="], tools=tools, metadata=metadata, **retry_options, output_type=output_type)",
                  desc="give the fallback run the tools again"),
         ],
         verdict="keep", reason="Without it a runaway model ends in an error instead of a reply."),
    # ---------------------------------------------------------------- ops registry
    dict(test=T + "test_ops_registry.py::test_search_history_drops_hits_where_actor_lacks_history_perm",
         behaviour="search_history never returns hits, or the unfiltered total, from channels the member cannot read history in.",
         mutations=[
             dict(file="core/ops.py", old="            if (p.read_messages and p.read_message_history\n",
                  new="            if (p.read_messages\n", desc="check View Channel only"),
             dict(file="core/ops.py", old="        if len(hits) < pre:\n", new="        if False:\n",
                  desc="always include total_matches"),
         ],
         verdict="keep", reason="Privacy boundary: leaks messages from channels the member cannot read."),
    dict(test=T + "test_ops_registry.py::test_search_history_fallback_refuses_history_denied_actor",
         behaviour="When the search index is down, the fallback scan refuses a member without Read Message History.",
         mutations=[dict(file="core/ops.py", old="                if not scoped[0].permissions_for(actor).read_message_history:",
                         new="                if False:", desc="drop the fallback's actor check")],
         verdict="keep", reason="Same privacy boundary on the second code path."),
    dict(test=T + "test_ops_registry.py::test_read_history_refuses_history_denied_actor",
         behaviour="read_history refuses a member without Read Message History.",
         mutations=[dict(file="core/ops.py", old="    # (same #71 policy as search_history's fallback branch).\n    _require_actor_history_perm(ctx, channel)\n",
                         new="    # (same #71 policy as search_history's fallback branch).\n", desc="drop the history-permission check")],
         verdict="keep", reason="Same privacy boundary on read_history."),
    dict(test=T + "test_ops_registry.py::test_channel_resolution_cannot_escape_the_invoking_guild",
         behaviour="An id-based tool call cannot target a channel in another guild or a guild-less channel.",
         mutations=[
             dict(file="core/ops.py", old="    if allowed_guild_ids is not None and guild.id not in allowed_guild_ids:",
                  new="    if False:", desc="skip the allowed-guild check"),
             dict(file="core/ops.py", old="    if guild is None:\n        raise GuildNotAllowedError(",
                  new="    if False:\n        raise GuildNotAllowedError(", desc="allow guild-less channels"),
         ],
         verdict="keep", reason="Cross-guild confinement for the chat agent."),
    dict(test=T + "test_ops_registry.py::test_guild_bound_frontend_need_not_name_the_guild_and_cannot_pass_internals",
         behaviour="In-guild tools default to the invoking guild, and a model cannot supply INTERNAL params such as allowed_mentions.",
         mutations=[
             dict(file="core/ops.py", old="            if p.kind == ParamKind.INTERNAL:\n                # Live objects only, from in-process callers of `call`. An\n                # id-based frontend never supplies one: left in `raw`, it is\n                # rejected below as an unexpected parameter.\n                continue\n",
                  new="            if p.kind == ParamKind.INTERNAL:\n                if p.name in raw:\n                    kwargs[p.name] = raw.pop(p.name)\n                continue\n",
                  desc="pass a wire-supplied INTERNAL param through"),
             dict(file="core/ops.py", old="                    if p.required and guild is None:\n",
                  new="                    if p.required:\n", desc="require guild_id even inside a guild"),
         ],
         verdict="fix", reason="The INTERNAL half guards a real escalation (@everyone pings). The list_roles half asserts a payload shape and the fixture's role count (`len == 5`, 'permissions' absent), which is implementation detail; drop it."),
    dict(test=T + "test_ops_registry.py::test_add_reaction_reports_each_emoji_and_fails_only_when_none_land",
         behaviour="add_reaction reports per-emoji results and fails only when no emoji landed.",
         mutations=[
             dict(file="core/ops.py", old="    if not added:\n        # Nothing landed", new="    if False:\n        # Nothing landed",
                  desc="report success when nothing landed"),
         ],
         verdict="delete", reason="First pass: delete. Return-shape check of a small op; a wrong result here is a mislabelled tool reply, not a user-visible failure. Docs (testing.md) exclude 'payload' tests for ops."),
]

# Permissions: several independent grants/denials; one mutation per branch.
_perm = next(e for e in AUDIT if e["test"].endswith("test_admin_and_superadmin_matrix"))
_perm["mutations"] = [
    dict(file="core/permissions.py", old="    bot_user = getattr(bot, \"user\", None)\n    if bot_user is not None and actor.id == bot_user.id:\n        return False\n\n    if is_superadmin(config, actor.id):",
         new="    if is_superadmin(config, actor.id):", desc="let the bot's own account pass is_admin"),
    dict(file="core/permissions.py", old="    if ctx.guild is None:\n        return False\n", new="", desc="skip the DM denial"),
    dict(file="core/permissions.py", old="    if actor == getattr(ctx.guild, \"owner\", None):\n        return True\n", new="",
         desc="drop the server-owner grant"),
    dict(file="core/permissions.py", old="    if actor.id in (admins or []):\n        return True\n", new="",
         desc="drop the listed-admin grant"),
    dict(file="core/permissions.py", old="        return actor.id in get_superadmins(config)\n    else:",
         new="        return actor.id in get_superadmins(config) or bool(getattr(getattr(actor, 'guild_permissions', None), 'administrator', False))\n    else:",
         desc="treat Discord Administrator as superadmin"),
    dict(file="core/permissions.py", old="        bot_user = getattr(bot, \"user\", None)\n        if bot_user is not None and actor.id == bot_user.id:\n            return False\n        return actor.id in get_superadmins(config)",
         new="        return actor.id in get_superadmins(config)", desc="let the bot's own account pass is_superadmin"),
    dict(file="core/permissions.py", old="    if actor == getattr(ctx.guild, \"owner\", None):\n        return True\n\n    return False",
         new="    if actor == getattr(ctx.guild, \"owner\", None):\n        return True\n\n    return True", desc="grant admin to any guild member"),
]

# Mutations proposed and run by Codex (strict review, 2026-12-15); replayed by run_mutations.py.
CODEX = {
 "test_services_and_cogs_do_not_depend_on_cogs": [
  {
   "file": "cogs/rng.py",
   "old": "import random",
   "new": "import random\nfrom . import admin",
   "desc": "Codex: cogs/rng.py:2 → `from . import admin`"
  }
 ],
 "test_feature_declarations_belong_to_cogs": [
  {
   "file": "core/messages.py",
   "old": "import discord",
   "new": "import discord\nfrom discord.ext import commands as cmd\nclass Stray(cmd.Cog):\n    @cmd.Cog.listener()\n    async def on_ready(self): pass",
   "desc": "Codex: core/messages.py:5 → `from discord.ext import commands as cmd`"
  },
  {
   "file": "bot.py",
   "old": "@bot.event\nasync def on_ready():",
   "new": "@bot.command()\nasync def stray(ctx): pass\n\n@bot.event\nasync def on_ready():",
   "desc": "Codex: bot.py:143 → `@bot.command()`"
  }
 ],
 "test_first_run_grants_real_team_owner_and_preserves_existing_owner": [
  {
   "file": "core/bootstrap.py",
   "old": "if get_superadmins(bot.config):\n        logger.info",
   "new": "if False:\n        logger.info",
   "desc": "Codex: core/bootstrap.py:253 → `if False:`"
  },
  {
   "file": "core/bootstrap.py",
   "old": "owner_id = _application_owner_id(info)",
   "new": "owner_id = info.owner.id",
   "desc": "Codex: core/bootstrap.py:242 → `owner_id = info.owner.id`"
  }
 ],
 "test_rejected_prompted_token_exits_without_saving_or_rerunning": [
  {
   "file": "core/bootstrap.py",
   "old": "except discord.LoginFailure:\n        bot._pending_token = None",
   "new": "except discord.LoginFailure:\n        bot._pending_token = None\n        try: run(token)\n        except discord.LoginFailure: pass",
   "desc": "Codex: core/bootstrap.py:202 → `try: run(token)`"
  }
 ],
 "test_danbooru_service_enforces_rating_on_query_and_response": [
  {
   "file": "cogs/danbooru.py",
   "old": "post.get(\"rating\") != \"g\"",
   "new": "post.get(\"rating\") not in (\"g\", \"s\")",
   "desc": "Codex: cogs/danbooru.py:112 → `post.get(\"rating\") not in (\"g\", \"s\")`"
  }
 ],
 "test_disabled_cogs_cannot_remove_the_recovery_surface": [
  {
   "file": "core/cog_discovery.py",
   "old": "or name in PROTECTED_COGS]",
   "new": "or name == \"control\"]",
   "desc": "Codex: core/cog_discovery.py:43 → `or name == \"control\"]`"
  }
 ],
 "test_mutating_a_loaded_list_then_setting_it_persists": [
  {
   "file": "core/config.py",
   "old": "cfg[key] = value",
   "new": "if cfg.get(key) is value: return\n            cfg[key] = value",
   "desc": "Codex: core/config.py:184 → `if cfg.get(key) is value: return`"
  }
 ],
 "test_failed_replace_preserves_disk_and_pending_write": [
  {
   "file": "core/config.py",
   "old": "os.replace(temp_path, path)",
   "new": "if os.path.exists(path): os.remove(path)\n            os.replace(temp_path, path)",
   "desc": "Codex: core/config.py:110 → `if os.path.exists(path): os.remove(path)`"
  }
 ],
 "test_secret_modes_are_tightened_before_writing_even_a_stale_temp_file": [
  {
   "file": "core/config.py",
   "old": "_harden(path, FILE_MODE)",
   "new": "_harden(path, 0o644)",
   "desc": "Codex: core/config.py:111 → `_harden(path, 0o644)`"
  }
 ],
 "test_live_reload_survives_undecodable_file_and_picks_up_later_edit": [
  {
   "file": "core/config.py",
   "old": "if is_new or is_modified:",
   "new": "if is_new:",
   "desc": "Codex: core/config.py:306 → `if is_new:`"
  },
  {
   "file": "core/config.py",
   "old": "            self._reload_timer.start()",
   "new": "            pass",
   "desc": "Codex: core/config.py:274 → `pass`"
  }
 ],
 "test_real_command_exception_survives_regex_and_unknown_toggle": [
  {
   "file": "core/error_handler.py",
   "old": "await channel.send(embed=embed)",
   "new": "channel.send(embed=embed)",
   "desc": "Codex: core/error_handler.py:266 → `channel.send(embed=embed)`"
  }
 ],
 "test_cleanup_bounds_threads_dedup_and_inaccessible_history": [
  {
   "file": "cogs/honeypot.py",
   "old": "for thread in await message.guild.active_threads():",
   "new": "for thread in ():",
   "desc": "Codex: cogs/honeypot.py:173 → `for thread in ():`"
  },
  {
   "file": "cogs/honeypot.py",
   "old": "await clean(thread)\n                except discord.HTTPException",
   "new": "pass\n                except discord.HTTPException",
   "desc": "Codex: cogs/honeypot.py:169 → `pass`"
  }
 ],
 "test_concrete_lan_bind_allows_that_host_and_requires_bearer": [
  {
   "file": "core/mcp_server.py",
   "old": "if scheme.lower() != \"bearer\" or not presented:",
   "new": "if not presented:",
   "desc": "Codex: core/mcp_server.py:376 → `if not presented:`"
  },
  {
   "file": "core/mcp_server.py",
   "old": "[f\"http://{name}:*\" for name in names]",
   "new": "[\"http://localhost:*\"]",
   "desc": "Codex: core/mcp_server.py:554 → `[\"http://localhost:*\"]`"
  }
 ],
 "test_unsafe_names_cannot_download_or_resolve_other_files": [
  {
   "file": "cogs/media.py",
   "old": "self._validate_name(name)\n        except ValueError:",
   "new": "pass\n        except ValueError:",
   "desc": "Codex: cogs/media.py:130 → `pass`"
  },
  {
   "file": "cogs/media.py",
   "old": "        try:\n            self._validate_name(name)\n        except ValueError:\n            return None\n        for file in self._guild_files(guild):\n            if file.startswith(name):",
   "new": "        from fnmatch import fnmatch\n        for file in self._guild_files(guild):\n            if fnmatch(file, name + '*'):",
   "desc": "Codex: cogs/media.py:129 → `from fnmatch import fnmatch`"
  },
  {
   "file": "cogs/media.py",
   "old": "name = str(name).lower()",
   "new": "name = str(name).lower()\n        if os.path.isfile(os.path.join(self._guild_dir(guild), name + '.mp3')): return name + '.mp3'",
   "desc": "Codex: cogs/media.py:128 → `if os.path.isfile(os.path.join(self._guild_dir(guild), name + '.mp3'))`"
  }
 ],
 "test_admin_and_superadmin_matrix": [
  {
   "file": "core/permissions.py",
   "old": "return getattr(ctx_or_interaction, \"user\", None)",
   "new": "return None",
   "desc": "Codex: core/permissions.py:13 → `return None`"
  },
  {
   "file": "core/permissions.py",
   "old": "return actor.id in get_superadmins(config)",
   "new": "return actor.id in get_superadmins(config) or actor == getattr(ctx.guild, \"owner\", None)",
   "desc": "Codex: core/permissions.py:71 → `return actor.id in get_superadmins(config) or actor == getattr(ctx.gui`"
  }
 ],
 "test_due_reminder_survives_transient_failure_and_is_dropped_on_forbidden": [
  {
   "file": "cogs/reminders.py",
   "old": "except (discord.Forbidden, discord.NotFound) as e:",
   "new": "except discord.HTTPException as e:",
   "desc": "Codex: cogs/reminders.py:240 → `except discord.HTTPException as e:`"
  }
 ],
 "test_provider_image_400_after_action_does_not_replay": [
  {
   "file": "core/agent_loop.py",
   "old": "            on_tool_call()",
   "new": "            pass",
   "desc": "Codex: core/agent_loop.py:119 → `pass`"
  }
 ],
 "test_full_settings_page_fits_discord_limits": [
  {
   "file": "cogs/gpt.py",
   "old": "for label, ops in behavioral:\n        yield from emit",
   "new": "for label, ops in behavioral:\n        for op in ops: yield \"heading\", op.name\n        yield from emit",
   "desc": "Codex: cogs/gpt.py:1272 → `for op in ops: yield \"heading\", op.name`"
  }
 ],
 "test_oversized_parallel_batch_runs_up_to_budget_and_still_replies": [
  {
   "file": "core/agent_loop.py",
   "old": "budget[\"used\"] += 1",
   "new": "budget[\"used\"] = 1",
   "desc": "Codex: core/agent_loop.py:147 → `budget[\"used\"] = 1`"
  },
  {
   "file": "core/agent_loop.py",
   "old": "return {\"ok\": False, \"error\": BUDGET_EXHAUSTED_ERROR}",
   "new": "return {\"ok\": True}",
   "desc": "Codex: core/agent_loop.py:155 → `return {\"ok\": True}`"
  }
 ],
 "test_only_tools_the_invoker_may_call_are_offered": [
  {
   "file": "core/agent_gate.py",
   "old": "if not is_whitelisted(op.name, whitelist):",
   "new": "if False:",
   "desc": "Codex: core/agent_gate.py:51 → `if False:`"
  },
  {
   "file": "core/agent_gate.py",
   "old": "if not guild_call_denied(ctx, name)]",
   "new": "if True]",
   "desc": "Codex: core/agent_gate.py:89 → `if True]`"
  }
 ],
 "test_chat_cannot_attach_host_files_outside_the_media_library": [
  {
   "file": "core/ops.py",
   "old": "(MEDIA_ROOT / str(guild.id)).resolve()",
   "new": "MEDIA_ROOT.resolve()",
   "desc": "Codex: core/ops.py:1320 → `MEDIA_ROOT.resolve()`"
  }
 ],
 "test_opening_a_marked_op_to_everyone_needs_confirmation": [
  {
   "file": "cogs/gpt.py",
   "old": "if str(self.confirm.value).strip().lower() != \"yes\":",
   "new": "if False:",
   "desc": "Codex: cogs/gpt.py:1695 → `if False:`"
  }
 ],
 "test_model_that_never_stops_calling_gets_a_final_answer_and_full_usage": [
  {
   "file": "core/agent_loop.py",
   "old": "usage[key] += getattr(record, key)",
   "new": "if key == \"requests\": usage[key] += getattr(record, key)",
   "desc": "Codex: core/agent_loop.py:269 → `if key == \"requests\": usage[key] += getattr(record, key)`"
  },
  {
   "file": "core/agent_loop.py",
   "old": "            count_usage(fallback)",
   "new": "            pass",
   "desc": "Codex: core/agent_loop.py:311 → `pass`"
  }
 ],
 "test_search_history_drops_hits_where_actor_lacks_history_perm": [
  {
   "file": "core/ops.py",
   "old": "if access_by_channel[channel_id]:",
   "new": "if channel_id in access_by_channel:",
   "desc": "Codex: core/ops.py:1637 → `if channel_id in access_by_channel:`"
  },
  {
   "file": "core/ops.py",
   "old": "if (p.read_messages and p.read_message_history",
   "new": "if (p.read_message_history",
   "desc": "Codex: core/ops.py:1651 → `if (p.read_message_history`"
  },
  {
   "file": "core/ops.py",
   "old": "if access_by_channel[channel_id]:",
   "new": "if True:",
   "desc": "Codex: core/ops.py:1637 → `if True:`"
  }
 ],
 "test_search_history_fallback_refuses_history_denied_actor": [
  {
   "file": "core/ops.py",
   "old": "if not scoped[0].permissions_for(actor).read_message_history:",
   "new": "if not scoped[0].permissions_for(actor).read_messages:",
   "desc": "Codex: core/ops.py:1800 → `if not scoped[0].permissions_for(actor).read_messages:`"
  },
  {
   "file": "core/ops.py",
   "old": "if not scoped[0].permissions_for(actor).read_message_history:",
   "new": "if not scoped[0].permissions_for(actor).read_message_history:\n                    async for _ in scoped[0].history(limit=limit): pass",
   "desc": "Codex: core/ops.py:1800 → `async for _ in scoped[0].history(limit=limit): pass`"
  },
  {
   "file": "core/ops.py",
   "old": "        actor = getattr(ctx, \"author\", None)\n        if actor is not None and hasattr(actor, \"guild_permissions\"):\n            try:\n                if not scoped[0].permissions_for(actor).read_message_history:",
   "new": "        _require_actor_history_perm(ctx, scoped[0])\n        actor = getattr(ctx, \"author\", None)\n        if actor is not None and hasattr(actor, \"guild_permissions\"):\n            try:\n                if not scoped[0].permissions_for(actor).read_message_history:",
   "desc": "Codex: core/ops.py:1797 → `_require_actor_history_perm(ctx, scoped[0])`"
  }
 ],
 "test_read_history_refuses_history_denied_actor": [
  {
   "file": "core/ops.py",
   "old": "allowed = bool(channel.permissions_for(actor).read_message_history)",
   "new": "allowed = bool(channel.permissions_for(actor).read_messages)",
   "desc": "Codex: core/ops.py:1672 → `allowed = bool(channel.permissions_for(actor).read_messages)`"
  },
  {
   "file": "core/ops.py",
   "old": "    _require_actor_history_perm(ctx, channel)\n    before =",
   "new": "    async for _ in channel.history(limit=limit): pass\n    _require_actor_history_perm(ctx, channel)\n    before =",
   "desc": "Codex: core/ops.py:1898 → `async for _ in channel.history(limit=limit): pass`"
  }
 ],
 "test_channel_resolution_cannot_escape_the_invoking_guild": [
  {
   "file": "core/ops.py",
   "old": "        except Exception as exc:  # noqa: BLE001 - surfaced to the caller as a tool error",
   "new": "            return channel\n        except Exception as exc:  # noqa: BLE001 - surfaced to the caller as a tool error",
   "desc": "Codex: core/ops.py:327 → `return channel`"
  }
 ],
 "test_guild_bound_frontend_need_not_name_the_guild_and_cannot_pass_internals": [
  {
   "file": "core/ops.py",
   "old": "raw = dict(raw)",
   "new": "raw = {k:v for k,v in raw.items() if k != \"allowed_mentions\"}",
   "desc": "Codex: core/ops.py:697 → `raw = {k:v for k,v in raw.items() if k != \"allowed_mentions\"}`"
  },
  {
   "file": "core/ops.py",
   "old": "if in_guild and wp.name == \"guild_id\":",
   "new": "if False:",
   "desc": "Codex: core/ops.py:663 → `if False:`"
  },
  {
   "file": "core/ops.py",
   "old": "row.pop(\"permissions\", None)",
   "new": "pass",
   "desc": "Codex: core/ops.py:2931 → `pass`"
  },
  {
   "file": "core/ops.py",
   "old": "kwargs[p.name] = guild if p.required else None",
   "new": "kwargs[p.name] = bot.guilds[0] if p.required else None",
   "desc": "Codex: core/ops.py:801 → `kwargs[p.name] = bot.guilds[0] if p.required else None`"
  }
 ],
 "test_cost_uses_operator_prices_for_a_model_the_table_does_not_know": [
  {
   "file": "core/llm/usage.py",
   "old": "return prompt, prompt * ratio, completion",
   "new": "return prompt, prompt, completion",
   "desc": "Codex: core/llm/usage.py:111 → `return prompt, prompt, completion`"
  }
 ],
 "test_add_reaction_reports_each_emoji_and_fails_only_when_none_land": [
  {
   "file": "core/ops.py",
   "old": "            await message.add_reaction(item)",
   "new": "            pass",
   "desc": "Codex: core/ops.py:1529 → `pass`"
  },
  {
   "file": "core/ops.py",
   "old": "            failed.append({\"emoji\": item, \"error\": f\"{type(exc).__name__}: {exc}\"})",
   "new": "            raise",
   "desc": "Codex: core/ops.py:1532 → `raise`"
  },
  {
   "file": "core/ops.py",
   "old": "            await message.add_reaction(item)",
   "new": "            if item.isascii(): await message.add_reaction(item)",
   "desc": "Codex: core/ops.py:1529 → `if item.isascii(): await message.add_reaction(item)`"
  },
  {
   "file": "core/ops.py",
   "old": "            failed.append({\"emoji\": item, \"error\": f\"{type(exc).__name__}: {exc}\"})",
   "new": "            failed.append({\"emoji\": item, \"error\": f\"{type(exc).__name__}: {exc}\"})\n            break",
   "desc": "Codex: core/ops.py:1532 → `break`"
  }
 ]
}

for _entry in AUDIT:
    _entry["mutations"] = _entry["mutations"] + CODEX.get(_entry["test"].split("::")[1], [])

# Strict Codex review (2026-12-15): what each finding changed. Text is appended
# to the reason; a verdict here replaces the first-pass verdict.
CODEX_OUTCOME = {
    "test_feature_declarations_belong_to_cogs": (None,
        "Codex: `@bot.command()` added in bot.py survives. Declined: bot.py is the composition root, and catching instance-bound decorators (`@bot.command`, `@client.event`) needs name heuristics that would also hit bot.py's legitimate `@bot.event` handlers. Recorded, not fixed."),
    "test_first_run_grants_real_team_owner_and_preserves_existing_owner": ("fix",
        "Codex: dropping the post-await re-check survived; docs/security.md requires it. Added a claim made while application_info() is in flight."),
    "test_live_reload_survives_undecodable_file_and_picks_up_later_edit": ("fix",
        "Codex: `if is_new:` only survived because 7.json was never loaded before. Now loads valid data, corrupts it, repairs it. Codex's `Timer.start()` → pass survives by design (conftest's ManualTimer)."),
    "test_real_command_exception_survives_regex_and_unknown_toggle": ("fix",
        "Codex: an unawaited `channel.send` survived (call_args, not await_args). Now asserts the send was awaited."),
    "test_cleanup_bounds_threads_dedup_and_inaccessible_history": (None,
        "Codex: removing either active-thread or archived-thread discovery survived because the one thread was in both lists. Added an archive-only and an active-only thread."),
    "test_concrete_lan_bind_allows_that_host_and_requires_bearer": (None,
        "Codex: `if not presented:` (any scheme with the right token) survives. Declined: the correct token is still required, so nothing is exposed. Codex's localhost-only Origin mutation survives on the original suite; a refused LAN Origin is an availability issue, not a security one."),
    "test_unsafe_names_cannot_download_or_resolve_other_files": ("fix",
        "Codex: the 'outside' file sat where no traversal lands (tmp/keep.mp3; '../keep' from media/17 is media/keep). Moved it to media/keep.mp3; Codex's join-based lookup mutation is now killed. Its no-validation and fnmatch mutations of _find_file survive: _find_file only matches names listed in the guild's own directory, so a path or glob there still cannot reach another file. Equivalent for these inputs."),
    "test_admin_and_superadmin_matrix": ("fix",
        "Codex: the owner-as-superadmin and Interaction-actor (`_actor` ignoring `.user`, which breaks every slash admin check) mutations survived. Added both assertions."),
    "test_full_settings_page_fits_discord_limits": ("fix",
        "Codex: the 'real registry' had no cog @op methods, so growth from cogs could not be seen. Now registers every shipped cog's ops (checked: stock pages fit). Codex's extra-heading mutation now overflows and fails."),
    "test_oversized_parallel_batch_runs_up_to_budget_and_still_replies": ("fix",
        "Codex: refusals returned to the model as `{'ok': True}` survived (only telemetry was checked). Now asserts the model sees two failures."),
    "test_only_tools_the_invoker_may_call_are_offered": ("fix",
        "Codex: removing the global whitelist ceiling survived. Added a guild-open tool missing from the whitelist."),
    "test_chat_cannot_attach_host_files_outside_the_media_library": ("fix",
        "Codex: allowing the whole media root (another guild's files) survived. Added another guild's file."),
    "test_opening_a_marked_op_to_everyone_needs_confirmation": ("fix",
        "Codex: accepting any modal text survived. Added a wrong answer that must save nothing."),
    "test_model_that_never_stops_calling_gets_a_final_answer_and_full_usage": ("fix",
        "Codex: dropping token accounting (requests still counted) survived. Now asserts prompt and completion tokens are counted. Final review: losing only part of the tokens (capped run or fallback) still survives; catching it needs hand-computed token constants for the fake model, so the docstring now claims only that usage is not dropped entirely."),
    "test_search_history_drops_hits_where_actor_lacks_history_perm": ("fix",
        "Codex: a per-channel cache bug leaking a second hit from a denied channel survived. Added a second denied hit. Its drop-View-Channel mutation (history allowed without View) survives; Discord does not grant history without View, so not pursued."),
    "test_search_history_fallback_refuses_history_denied_actor": ("fix",
        "Codex: asserted one refusal representation (`ok` with a note); an equally safe hard refusal failed it. Now accepts either, as long as it names the missing Read Message History permission (final review: an unrelated crash must not pass as a refusal), and keeps the no-read check. The hard-refusal mutation therefore survives, as it should: it is not a breakage."),
    "test_channel_resolution_cannot_escape_the_invoking_guild": ("fix",
        "Codex: returning a fetched (cache-miss) channel unchecked survived. Added the fetch path."),
    "test_guild_bound_frontend_need_not_name_the_guild_and_cannot_pass_internals": (None,
        "Codex agreed the schema/payload asserts stay deleted (their mutations survive by design). Its `bot.guilds[0]` mutation survives because the fixture bot has one guild; declined: a second guild in the shared fixture for a contrived mutation."),
    "test_cost_uses_operator_prices_for_a_model_the_table_does_not_know": ("keep",
        "Codex: README and docs/ai-caching.md promise operator prices, and natural mutations (ignore operator prices; ignore the cache ratio) kill it, so it fails none of the mechanical delete criteria. Restored. The capped-run wiring mutation still survives; noted."),
    "test_add_reaction_reports_each_emoji_and_fails_only_when_none_land": ("fix",
        "Codex: it checks real side effects (which emoji were added), and dropping the call kills it. Restored, with the rejected emoji first so stopping at the first failure is also caught."),
}
for _entry in AUDIT:
    _name = _entry["test"].split("::")[1]
    if _name in CODEX_OUTCOME:
        _verdict, _note = CODEX_OUTCOME[_name]
        if _verdict:
            _entry["verdict"] = _verdict
        _entry["reason"] = _entry["reason"] + " " + _note
