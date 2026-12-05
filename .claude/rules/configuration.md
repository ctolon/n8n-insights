---
paths:
  - "app/config.py"
  - "config/**"
  - "docs/configuration.md"
  - ".env.example"
---

# Configuration

- Two classes, two files: `Config` (non-secret) reads `config/config.json`; `Secrets` reads
  `config/secrets.json`. Anything that grants access is a `SecretStr` field on `Secrets`.
- Every field has a default unless the app cannot start without it.
- Field name = JSON key = environment variable without the `NI_` prefix. Do not add aliases.
- Adding, renaming or removing a field means updating `docs/configuration.md` in the same change
  (`tests/test_config.py` compares them), and the example files when operators usually set it.
- The loader rejects unknown keys and keys in the wrong file. Keep that strict.
- Do not read `os.environ` elsewhere in the app; add a field instead.
