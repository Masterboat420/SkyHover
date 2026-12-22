# Security

## Reporting a problem

Please don't open a public issue for a security problem. Use **Security > Report a vulnerability** in this repository. If that button isn't there, open an issue that only asks for a private way to reach the maintainer, without any details.

Never include your `keys.json`, `skyhover.log`, `memory.json`, `job.json` or screenshots with private information in a report or an issue.

Only the latest version gets fixes. This is a personal project, so replies can take a while.

## What to know before using it

- SkyHover moves your real mouse, types on your real keyboard and can use any program you can.
- Text on screen can try to give the model instructions. Confirmation prompts and the stop key lower that risk but don't remove it. Turning off **Ask before risky steps** removes the main protection.
- Screenshots are not redacted. Whatever is visible can reach the AI service you picked.
- The check on Autodesk Fusion scripts is a safeguard, not a sandbox.
- API keys are stored as plain text in `%USERPROFILE%\.skyhover\keys.json`.
- Only run a `SkyHover.exe` from this repository's Releases page, or one you built yourself.
