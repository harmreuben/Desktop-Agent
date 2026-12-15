# DeskAgent 20.0.3

These fixes come from task #87 (Kinyozi Bookings). It was asked for 6 hours and stopped after 3, with stages 7 and 8 barely done, yet its report listed ten problems as "solved another way".

| What happened | Fix |
|---|---|
| The job ended after 188 of 360 minutes. | How many times a timed job that says "done" early is sent back now depends on the time left: one send-back per half hour, at least 3 and at most 8 (it was always 3). Each send-back lists the request's own stages ("1. Setup; 2. Style; … EXTRAS") to check one by one. If the AI does nothing at all after two send-backs, it is let go. |
| The report didn't say it ended early. | The report now starts with "⏱ Ended early: 188 of the 360 minutes asked were used…" whenever that happens. |
| Ten problems were "solved another way", but the checkpoint had never worked. | A problem counts as solved only when a later step that worked shows it: the same tool, or the same file or page. The AI's word alone no longer closes it. Such a problem stays under "Not solved", noting that the AI claimed it but no step shows it. |
| VS Code was left open because a Windows pop-up covered its close button. | A Windows pop-up in front (a notification, or a taskbar or Start flyout) gets Escape, and the close is tried again. An app of yours in front is never touched. |
