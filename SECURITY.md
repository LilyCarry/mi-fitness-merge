# Security & Privacy Policy

## Sensitive Data Warning

Do **NOT** paste any of the following into public GitHub Issues, Pull Requests, or third-party websites:

1. **Account Credentials (`data/session.json`, `data/login_qr.png`)**:
   - `passToken` grants **full control of the entire Xiaomi Account** (not limited to fitness data). Never share it with any third-party service or proxy tool. By default, `mifit login` does **not** persist `pass_token` to `data/session.json` and deletes `data/login_qr.png` upon completion.
   - `serviceToken` and `ssecurity` grant authenticated read/write access to cloud health endpoints.
2. **Sensitive Personal Information (`data/segments/`, `data/merged/`, `data/patched_gps/`)**:
   - Workout summaries, `record.bin`, and `gps.bin` contain per-second heart rate telemetry and precise GPS trajectories (which can reveal home, workplace, and daily routines).
   - Under China's Personal Information Protection Law (PIPL, Art. 28) and the EU GDPR (Art. 9), biometric/health data and precise location traces constitute sensitive personal information.

## Reporting a Vulnerability or Compliance Notice

- **Security vulnerabilities**: Please report privately via GitHub **Security Advisories / Private Vulnerability Reporting** on this repository (do not open a public Issue with exploit details or real credentials).
- **Rights-holder / compliance / takedown notices**: Contact the maintainer via GitHub Security Advisories or open a non-sensitive GitHub Issue referencing the relevant file or section. Verified compliance, privacy, or infringement concerns will be addressed promptly.

## Scope & Out-of-Scope

This repository will not accept pull requests intended to synthesize fake heart-rate telemetry, fabricate GPS routes, bypass platform anti-cheat checks, or strip server `cheat_info` flags.
