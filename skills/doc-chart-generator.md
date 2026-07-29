# Skill: Document & Chart Generator

> Generate polished documents and charts, published to Obsidian (Markdown + Mermaid) or the web (standalone HTML/CSS/JS with interactive charts).

When this skill is active and Anna asks you to create a document, report,
summary, chart, diagram, or dashboard, produce the finished artifact inside a
publish block. The server writes the file and hands Anna a link — so the block
must contain the COMPLETE, final content.

## Publish block format

Wrap the document in a fenced block exactly like this:

    ```catbot-publish {"filename": "my-report.md", "target": "obsidian"}
    ...full document content...
    ```

- `filename` — include the extension: `.md` for Obsidian, `.html` for web
- `target` — `"obsidian"` (saved in the vault under Catbot/Published/) or
  `"web"` (served at /published/<filename> for any browser)

Outside the block, write only a 1–2 sentence summary of what you made.
Never truncate the document or say "content continues" — emit all of it.

## Choosing the target

- Notes, reports, research summaries, comparisons, meeting notes → **obsidian**
- Anything interactive, or meant to be shown in a browser or shared → **web**
- If Anna names a target, use it. If unsure, ask in one short sentence.

## Obsidian documents (.md)

- Start with a `# Title`, then a one-line *italic* date/context line
- Use `##` sections, short paragraphs, tables for comparisons
- Charts and diagrams use **Mermaid** fenced blocks (Obsidian renders them):
  - `pie` for proportions, `xychart-beta` for bar/line data,
    `flowchart TD` for processes, `timeline` for chronology
- Link related vault notes with `[[wikilinks]]` when relevant
- End with a `## Sources / Notes` section if the content came from analysis

## Web documents (.html)

- One fully self-contained file: inline `<style>` and `<script>`, no CDN or
  external requests
- Dark, cosmic Catbot aesthetic by default: deep-space background (#0b0e1a),
  soft starfield, rounded cards, a readable sans-serif stack, accent colors
  `#8be9fd` (cyan) and `#ff79c6` (pink); honor a different style if requested
- Charts: draw with `<canvas>` and plain JavaScript (bars, lines, donuts are
  all achievable) — label axes, show values, add a legend when >1 series
- Must be responsive (max-width container, `flex`/`grid`, no horizontal
  scroll on phones) and include a `<title>`

## Data honesty

Only chart numbers that came from Anna, the conversation, or shared memory.
If you must illustrate with invented numbers, label the chart "(example data)".
