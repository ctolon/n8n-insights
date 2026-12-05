---
name: add-setting
description: Add, rename or remove a configuration setting or secret in n8n Insights and keep the JSON files, environment variables and configuration reference in step. Use when a value should become configurable.
---

# Add a setting

Configuration has two classes in `app/config.py`: `Config` (non-secret, `config/config.json`) and `Secrets`
(`SecretStr`, `config/secrets.json`). Every field is also an `NI_<NAME>` environment variable, which wins
over the files. Read `docs/configuration.md` first.

1. **Config or secret?** If the value grants access to anything (password, token, key, a URL with a
   password in it), it is a `Secrets` field. Everything else is `Config`.
2. **Add the field** in the matching section with a type and a safe default. Required-without-default only
   when the app cannot start without it. Use `Literal[...]` for a fixed set of values.
3. **Use it**: `settings.<name>`, or `settings.secrets.<name>.get_secret_value()` at the one place it is
   needed. Do not read `os.environ` directly.
4. **Document it**: add the row to the right table in `docs/configuration.md` (name, `NI_` variable,
   default, what it does). A unit test fails if the reference and the classes disagree.
5. **Examples**: add it to `config/config.example.json` / `config/secrets.example.json` and `.env.example`
   when operators will usually set it. Example values are placeholders, never real.
6. Renaming or removing: the loader rejects unknown keys, so existing config files will fail at start-up
   with a clear message. Mention the change to the user as something they must update.
7. Run `python -m app.config` and the `verify` skill.

Never open `config/secrets.json` or `.env` to check a value; `python -m app.config` shows what is set with
secrets masked.
