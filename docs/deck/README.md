# Presentation source

`build.js` generates `docs/uc-journal-assistant-overview.pptx` (24 slides: a cover, 7 section dividers and 16 content slides, all with speaker notes).

| File | What it is |
|---|---|
| `build.js` | The deck: theme, layouts, helpers (`box`, `arrow`, `table`, `shot`) and every slide in order |
| `notes.js` | Speaker notes: `slides` has one entry per content slide, `dividers` one per section divider. Each says what to say, plus optional jokes |
| `shots/` | App screenshots used on slides 3, 4, 11 and 12; `sizes.json` holds their pixel sizes |
| `apply_theme.js` | Writes the theme colours and fonts into the file after pptxgenjs saves it |

The LangGraph diagram is read from `docs/graph.png`.

## Rebuild

```bash
cd docs/deck
npm install        # once; node_modules/ is git-ignored
npm run build      # overwrites docs/uc-journal-assistant-overview.pptx
```

Pass another path to write somewhere else: `node build.js /tmp/test.pptx`.

Edits made by hand in PowerPoint are lost when the deck is rebuilt: make changes here instead.
`notes.js` must have one `slides` entry per non-divider slide (cover included) and one `dividers` entry per section, or the build stops with an error. Dividers are added by `divider(section, n)` after each `pres.addSection`.
