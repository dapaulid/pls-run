# Changelog

## 0.1.1 – Colors in cmd.exe

- Fix: colors in cmd.exe after git ran (showed as ←[32m)

## 0.1.0 – First version

- Tasks in `pls.yml`: `run`, `deps`, `desc`, `include`, strict checks against YAML traps
- Output only on failure (last 50 lines, full log in `.pls/logs/`), summary with time
- Arguments pass through without `--`
- Skips tasks whose `sources` did not change
- Built-in tasks `clean`, `clean-all` and `release`
