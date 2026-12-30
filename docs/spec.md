# What the bot must do

This is the behaviour people would miss if it broke. Code can be rewritten
freely as long as this stays true. Each section names the tests that prove it;
items marked *(untested)* are only written down.

When you change behaviour on purpose, change the line here and its test in the
same commit.

## Always

- A person who asks for something gets an answer or a visible error, never
  silence. Errors shown in chat contain no key, trace or private value.
- Settings, reminders, points and AI spend survive a restart. Unknown and older
  settings in a server's file are kept.
- One server's settings never affect another server. Points are the exception:
  they follow the person everywhere.
- One broken or disabled feature does not stop the others.

`test_features.py`: startup, disabled feature, crash, old settings.

## AI chat (`test_chat.py`)

- Mention the bot, reply to it, or use `!gpt`. Each gets exactly one answer in
  that channel. A picture or link with no words counts as a question.
- Replying to the bot works even when Discord no longer has the message cached.
  Replying to someone else does nothing.
- The model sees recent chat, who said what, who answered whom, an old message
  that was quoted, link previews, shared tweets, file names and pictures.
- A conversation keeps its starting point while it is active, so follow-ups
  have the same context and use the provider's cache.
- A model that cannot see gets the picture's name. If a provider rejects a
  picture, the bot tries once more without it, unless it has already acted.
- The model may act with tools, act and say nothing, or run out of tool calls;
  the last still ends in an answer.
- The model is offered only tools this person may use in this server.
- People cannot fake the bot's own instructions in their messages.
- Each server has its own personality. The default matches the room and signs
  off with Xiaohongshu and an emoji.
- Answers can ping a person, never everyone or a role. Long answers are split
  and code blocks stay formatted.
- One question at a time per person per server; the operator is exempt.
- When the budget is spent, members are told when to try again. The operator is
  still answered. Free models ignore the budget.
- Switched off means silent. Direct messages get no AI answer.
- Removing a model moves every server that used it to the provider's default.

## Reminders (`test_features.py`)

- `10 minutes`, `3h`, `1d12h` and `2 hours and 5 minutes` all work.
- They arrive by direct message, once, with snooze buttons for 10 minutes, the
  original wait and twice the original wait.
- Snooze buttons work after a restart. If Discord is down, delivery is retried.

## Counting

- The next number stays; anything else is deleted. Counting resumes from the
  channel's own history and can start at 0 or 1.
- Without permission to delete, wrong numbers get ❌ instead, and later counts
  skip them. Fixing the message by editing removes the ❌.

## Reaction roles

- Reacting gives the role, removing the reaction takes it away. A role with
  moderation permissions is never given.
- Settings from older versions still work. Missing bot reactions come back at
  startup. An emoji from another server is copied in *(untested)*.

## Auto-responses and clips

- The first matching entry wins, one of its replies is picked at random, and it
  can delete the trigger. Whole message, contains and regex modes ignore case.
- `!air` posts `airhorn.mp3`: any clip in this server's library by the start of
  its name.

## Toys and points

- `!2d20` works without a command name and shows each die and the sum.
- `!random tea, coffee or juice` understands commas and "or", and sometimes
  insults every option. `!should` and friends answer Yes or No.
- The leaderboard is per server and shows your own rank when you are below it.

## Mirrors and the honeypot

- A mirrored post shows who wrote it, where, and a link back, and pings nobody.
- Posting in the trap channel gives the role, deletes that person's recent
  messages and reports to the log channel.

## Admin

- `/help` lists only what you can run. Commands you may not use say so.
- Every control in every settings panel responds. (`test_panels.py` clicks two
  levels deep in each panel.)
- On first start the application's owner becomes the operator.
