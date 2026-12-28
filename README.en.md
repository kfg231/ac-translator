# AC Translator

[日本語](README.md)

A GUI tool that translates Ancient Cities language mods with an LLM without breaking keys or scripts.
After a game update it can translate only what changed (it includes the diff features of UG TransLoc).

The interface is available in English and Japanese. It follows the Windows display language; you can change it
with "表示言語 / Language" at the top of the **Settings** tab (takes effect on the next start).

## Run

1. Download `ACTranslator-<version>-win64.zip` from [Releases](https://github.com/kfg231/ac-translator/releases/latest).
2. Extract it to a writable folder (not under `Program Files`).
3. Run `ACTranslator.exe`. Keep the `_internal` folder next to it.

Windows only. Python is not required. The exe is not signed, so Windows may show "Windows protected your PC" the
first time; choose "More info", then "Run anyway".

## Usage

1. In **Settings**, check the game data folder (detected from Steam) and the translation mod.
2. Choose the API type (OpenAI-compatible / Anthropic-compatible), enter the Base URL and API key, press
   "Fetch models", pick a model, then "Save and load".
3. In **Translate**, select a few rows and press "Translate selected" to check quality and cost.
4. "Apply" writes into the mod. Restart the game and check the text and `Log.txt`.
5. If all is well, use "Translate what's needed" for the rest. "Translate everything" retranslates every entry from
   scratch, including existing and hand-edited translations.

### Extra JSON (Settings, the LLM connection group)

Add service-specific fields to requests, such as OpenRouter provider routing. The outer `{}` may be omitted.

```json
"provider": { "only": ["mistral/contributor"] }
```

Errors are shown with line and column as you type, and nothing is saved or translated while there is one. `model`,
`messages`, `system` and `stream` are set by the app and cannot be used. It applies to translation and the connection
test (not to fetching models).

### Speed (Settings, "Translation")

| Option | Default | Meaning |
|--------|---------|---------|
| Max parallel requests | 4 | Requests in flight at once |
| RPM limit | Unlimited | Safety limit on requests per minute. Parallelism is lowered near the limit and sending waits once it is reached. It never raises parallelism |
| Batch size | 40 | Maximum entries per request |
| Max source characters per request | 3000 | An entry is never cut; a longer one is sent on its own |

"Reset settings to defaults" resets everything except the connection settings (API type, Base URL, API key, model, extra JSON).
Nothing is saved until "Save and load".

"Delete all saved API keys" removes every key this app stored in Windows Credential Manager, for all servers.

The target language is detected from the mod. The tool translates from English, so English cannot be the target.

### After a game update

The current English text is saved per version every time the tool loads the game.

- **Update diff** compares versions and shows new, changed and removed entries with old and new English.
- Entries whose source changed become "Outdated" and are included in "Translate what's needed".
- Keys that no longer exist in the source can be deleted from "Removed keys…".
- UG TransLoc `Ancient_Cities_*` files can be imported (they only hold hashes, so no old English is shown).

## Safety

- Only translations that pass the checks are applied; the others stay in **Needs review**.
  - Text: type, count and order of `%lu`-style specifiers
  - Noun: gender / countability values and line count
  - Script: brackets, quotes, `Param*` declarations, allowed identifiers, missing variables,
    number of control statements, `;`
- A backup is made before writing; "Restore…" brings it back.
- Files changed outside the app are not overwritten without asking.
- Nothing is written into the game folder.
- The LLM receives the source text with short numbers and never rewrites keys. For strings of 3 words or fewer,
  the file name and key are also sent as context.

The script checks are simplified and do not guarantee that the script compiles in the game.

## Limitations

The tool cannot publish to the Workshop, edit `Mod.zip`, create a new language mod, or change `Language.h`.

## Data and updates

Settings, translations and history, the English text of each version, and backups are stored in the `data` folder
inside the app folder. API keys are stored in Windows Credential Manager, so copying the folder does not copy them.

> [!IMPORTANT]
> Do not delete the `data` folder when updating. It cannot be recovered.

1. Close the app.
2. Delete the `_internal` folder in your current folder.
3. Copy the contents of the new version into your current folder, overwriting.

## Development

```
uv sync
uv run ac-translator
uv run pytest
uv run pyinstaller --noconfirm --clean ac-translator.spec
```

## License

[MIT License](LICENSE)

Licenses of the components bundled in the packaged build are in its `licenses\` folder.
