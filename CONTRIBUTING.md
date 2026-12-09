# Contributing to AtelierOS（工坊台）

AtelierOS (`atelier-os`) is a local AI creative workstation and Studio Plugin Host. Contributions to the host, plugins, tests, and documentation are welcome.

## Fork and clone

Fork `atelier-os` on GitHub. Replace `YOUR_GITHUB_USER` with the owner of your fork, then create a branch for your change.

```sh
git clone https://github.com/YOUR_GITHUB_USER/atelier-os.git
cd atelier-os
git switch -c fix/describe-your-change
```

Open a pull request against the project's default branch. Describe the behavior change and the checks you ran. For bug reports, include reproduction steps, expected and actual behavior, and relevant version information.

## Set up local development

Install Python 3.12 and Node.js 18 or later. From the repository root in PowerShell, create the backend virtual environment and install the root and frontend dependencies.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.lock
npm ci
npm --prefix frontend ci
```

On macOS or Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate` to create and activate the environment. See the [README](README_EN.md#local-development) for launch commands and local configuration.

## Verify a Studio Plugin

From the repository root with `.venv` active, run the verifier with the path to the plugin directory. Quote the path if it contains spaces.

```text
python docs/skills/comfyui-to-st-plugin/scripts/verify_st_plugin.py <plugin_dir>
```

For host changes, run the relevant backend checks in [Backend CI](.github/workflows/backend-ci.yml) and any frontend checks that cover your change. Use isolated test directories and synthetic projects, assets, and credentials.

## Privacy and blank packages

- Keep real credentials, provider addresses and settings, local machine paths, user projects, logs, and media out of commits, issues, and pull requests. Share sanitized examples and diagnostics.
- Fresh distribution packages ship with empty user data. They may include sanitized ComfyUI workflow definitions. Projects, series, assets, generated media, job history, chats, provider settings, credentials, and browser state stay out of fresh packages.
- Preserve existing user data during development and upgrades. Upgrade packages replace application files and bundled static resources while preserving user workspaces, workflows, configuration, and browser data.

## License and attribution

Contributions are licensed under the [MIT License](LICENSE). AtelierOS builds on LumenX and retains the upstream `Copyright (c) 2026 Alibaba` notice alongside the AtelierOS contributors' notice. Preserve both copyright notices and the MIT permission notice in copies or substantial portions of the software.
