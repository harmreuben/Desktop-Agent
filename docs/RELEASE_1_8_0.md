# DeskAgent 1.8.0: ten fixes for what real use showed

1. **Time in your message is enforced.** "Work for 20 minutes" or "for 2 hours" becomes the task's limit (plus 3 minutes of grace, never more than Settings → Limits). Two minutes before the end the AI is told TIME IS UP: finish the current piece, then stop with a summary.
2. **Updates that can't leave files missing.** `scripts\update.ps1`:
   - unpacks into a fresh folder in TEMP
   - copies with robocopy
   - checks that every file arrived with the right size
   - stops before building, and lists any file that is missing or blocked
3. **`/demo`** on Telegram, or "Run the demo (no AI)" on the Live page, is a fixed 2-minute visible test that uses no AI service:
   - File Explorer opens and is closed with the cursor
   - a note with capitals, numbers and symbols is typed in Notepad, saved and checked
4. **Screenshot when a task fails.** The failure message on Telegram comes with a picture of the screen. `/failshots off` turns this off.
5. **Busy AI services are waited out.** If every service is busy in the middle of a task, it waits (checking each minute, up to 10 minutes) and carries on from the same place. Telegram says it is waiting.
6. **Cheaper requests.**
   - Only the latest screenshot is sent, at 1280 px.
   - The tool list is sent without padding.
   - `/ai tokens N` sets the longest reply (e.g. 1200 for free or low-credit services).
7. **Can the model see pictures?** "Test pictures" in Settings → AI providers, or `/ai test`, sends a tiny red-and-blue picture and checks the answer.
8. **`/ai` on Telegram** lists the services, their order and today's usage. `/ai default NAME`, `/ai backup NAME` and `/ai nobackup NAME` change them; only approvers can.
9. **Caps Lock.** If Caps Lock is on, it is pressed off (visibly) before anything is typed. If it cannot be turned off, nothing is typed.
10. **Windows left open.** A failed task's message lists the windows it opened and left open (nothing is closed for you).

681 automated tests pass. Must be checked on your PC: /demo (the quickest overall check), /ai test with your real services, and an update through the new updater.
