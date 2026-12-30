# Testing

```bash
venv/bin/python -m pip install -r requirements-dev.txt
venv/bin/python -m pytest
```

The tests start the real bot with every cog, the real discord.py and the real
model client. One local server (`tests/fake_services.py`) plays both Discord and
the AI provider. A test does what a person does and checks what a person sees:

```python
async def test_mention_gets_one_answer_in_the_channel(world):
    world.services.model_script = ["hi yourself"]
    assert await world.say(f"{ME} hello there") == ["hi yourself"]
```

- **Never replace anything inside the bot.** Only the network and the clock may
  be faked. The outage of 2026-12-27 passed every check because each one
  replaced the function that was broken.
- Any error logged during a test fails it, even if nobody checks for it.
- Test what [the spec](spec.md) promises. No tests of helpers, schemas or
  constants.

## Do the tests notice breakage?

`scripts/mutation_test.py` answers that with [mutmut](https://mutmut.readthedocs.io).
It breaks the code in one small way at a time and reports the breakages no test
noticed:

```bash
venv/bin/python scripts/mutation_test.py core/ai_history.py
```

With no arguments it uses the Python files changed since `origin/main`. It works
on a copy, so it is safe beside the running bot. Read each surviving change and
ask whether a person could tell. If so, a test is missing. If not, leave it:
there is no score to reach.
