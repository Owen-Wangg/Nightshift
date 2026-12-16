### Repository AGENTS.md reaches both engines

- A root `AGENTS.md` is now passed to the agent like `CLAUDE.md`: as framed, untrusted project notes below the guard and git rules. Symbolic links are refused.
- `CLAUDE.md` comes first, then `AGENTS.md`; each has its own heading and marker, and both share the `KR_CLAUDE_NOTES_MAX` byte cap.
- The Kiro engine gets the same notes appended to the prompt for that job only. Nothing is written to the shared `~/.kiro/steering` folder, so one repository's notes cannot reach another job on the same microVM.
- The notes marker is now `<repository-notes file="NAME">`, and a closing marker inside the text is defused.
