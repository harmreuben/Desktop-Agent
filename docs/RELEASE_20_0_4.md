# DeskAgent 20.0.4: self-update fixed on GitHub's side

The PCs were not updating themselves because GitHub never published a release they could install.

- A pushed tag (v20.0.0, v20.0.2) makes GitHub build DeskAgent on its own Windows server and publish a release with the installer. The PCs look for that release, not for the tag.
- The build's last check ran DeskAgent's full health check: a screenshot of the desktop, Windows Credential Manager, and starting a browser. GitHub's build server has none of these the way your PC does, so the check failed, the build stopped, and nothing was published.
- Now the build server skips that one check (`build_release.ps1 -OnBuildServer`). On your PC the full check still runs as before.

Nothing in the DeskAgent app itself has changed.
