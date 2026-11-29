# Development log

## 2026-11-25

- Started public AI Controls versioning at 1.0. Increment the version in the same commit as each subsequent change published to GitHub main, including documentation changes. Increment the minor number by default (1.1, 1.2, and so on). Tag the published commit with the matching version prefixed by v and verify the private Gitea pull mirror has the updated main commit.

### 2026-11-28

Added Google Search grounding with direct display and source labels, DuckDuckGo HTML fallback, and a setup dialog for installations without a Gemini credential. The credential stays outside version control.

## 2026-11-29 - Chat sidebar and review notices

- Ordered chats by visible activity, added name sorting and project assignment, and displayed saved message timestamps in the viewer timezone.
- Added Clear controls for repository and committed push notices using existing dismissal storage.
- Replaced the browser project-name prompt with an inline form for embedded browsers.
