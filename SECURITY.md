# Security

## Reporting a problem

Please don't open a public issue for a security problem. Use **Security > Report a vulnerability** in this repository. If that button isn't there, open an issue that only asks for a private way to reach the maintainer, without any details.

Never include your `keys.json`, `connectors.json`, `phones.json`, `skyhover.log`, `memory.json`, `job.json`, `joblist.json`, `schedules.json`, `watch.json` or screenshots with private information in a report or an issue.

Only the latest version gets fixes. This is a personal project, so replies can take a while.

## What to know before using it

- SkyHover moves your real mouse, types on your real keyboard and can use any program you can.
- Text on screen can try to give the model instructions. Confirmation prompts and the stop key lower that risk but don't remove it. Turning off **Ask before risky steps** removes the main protection.
- Screenshots are not redacted. Whatever is visible can reach the AI service you picked.
- The check on Autodesk Fusion scripts is a safeguard, not a sandbox.
- API keys are stored as plain text in `%USERPROFILE%\.skyhover\keys.json`, and keys for connectors in `connectors.json`.
- **Phone control** is off by default. Its page listens on the PC itself only and is meant to be reached through Tailscale Serve. Every phone is paired with a code that works once and is confirmed at the PC, and only a hash of its key is stored. A phone with touch switched on can do whatever you can, so remove a lost one in **Settings > Phone**. Never put the page behind Tailscale Funnel or another public address.
- **Watch and power mode** are off by default. They send pictures of windows to the AI service you picked without a request each time, but only from programs on your list, after a change, and never from password programs or private browser windows. What comes back is only shown, never carried out by itself.
- **Jobs at a set time** always ask before risky steps, even if you switched that question off, and no answer means no.
- **The wake word** keeps the microphone open. Speech is turned into text on this PC, and anything that doesn't begin with the name is dropped there.
- **An open microphone**, on the phone or after the wake word, takes what anyone nearby says as a request. Risky steps from it always ask first, even if you switched that question off.
- **Connectors** are programs by others that run with your rights. Add only ones you trust.
- Only run a `SkyHover.exe` from this repository's Releases page, or one you built yourself.
