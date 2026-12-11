# DeskAgent 1.8.1 — clean coding, no Copilot

Fixes from task #52 (the 4-hour expense tracker that stopped early).

1. **No AI help inside VS Code.** DeskAgent projects switch off GitHub Copilot, Copilot chat, inline chat, the agent
   panel and next-edit suggestions (`chat.disableAIFeatures` and friends in .vscode/settings.json). The agent is told
   never to use another AI's help, and desktop.click_text refuses to click Copilot / chat buttons.
2. **No more doubled indentation.** Code is typed one line at a time. After each Enter, Shift+Home selects whatever
   indentation VS Code added by itself and the line's own exact indentation is typed over it. Pylance auto-indent and
   language detection are off too. Existing projects get the new settings retyped automatically.
3. **A file the task made itself can be retyped without asking.** Replacing files that existed before the task still asks.
4. **Long tasks get more second chances:** one recovery per 20 minutes asked (at least 3).

Tip: close Loggy3 (or anything that moves the mouse) while DeskAgent works; any outside mouse move pauses it.

## 1.8.2

- **No more false "you used the mouse" pauses.** DeskAgent now pauses only when the pointer moved *and* Windows saw real
  hardware input (your mouse, touchpad or keyboard). When Windows moves the pointer itself, for example the
  "Snap To default button" mouse setting jumping onto a new dialog's button, DeskAgent carries on.

## 1.8.3

- Test fix: the real Windows input counter now comes from the real desktop only, so tests with a fake mouse
  behave the same on Windows and Linux (1.8.2 failed two tests on Windows).

## 1.8.4 (task #56)

- **Retyping an existing file in VS Code no longer uses Save As.** VS Code refuses to save a new file over one that
  is already open in a tab, which left an unsaved "Untitled-1" and failed the task. Now DeskAgent switches to the
  file's tab (or opens it), selects everything, types the new text over it and presses Ctrl+S.
- **The AI may not write .vscode/settings.json itself.** Opening the project does that; in task #56 the AI spent 17
  minutes typing its own version, which then clashed with DeskAgent's.
- **The settings check is fair:** extra settings are fine; it only checks DeskAgent's own, and says which differ.
- **More AI assistants blocked from being clicked:** Claude, Codeium, Tabnine, Windsurf, Supermaven, ChatGPT, Codex and others.
