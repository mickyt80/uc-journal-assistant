# Accessibility checks

Target: WCAG 2.2 AA (PLAN.md section 8). The screens are built from GOV.UK Frontend components, which
the Design System team tests; these checks cover how this project puts them together.

## Automated: `tests/test_accessibility.py`

```bash
python -m pytest tests/test_accessibility.py -q
```

Runs in the normal test suite and in CI. No browser and no extra packages: the pages are rendered
with FastAPI's test client and fake models, and parsed with Python's standard `html.parser`.

**Pages checked (16), in every state a case manager can see:** sign-in (and its error), the queue
(empty, with messages, filtered, after a decision), a message (payment draft, rent change with a
proposed change, handed off, failed, posted, both form errors, already decided), metrics, and 404.

**Rules, on every page:**

| Rule | WCAG |
|---|---|
| `<html lang="en">` | 3.1.1 |
| One meaningful `<title>`, different per screen, starting "Error: " when the page shows errors | 2.4.2, 3.3.1 |
| Skip link is the first focusable element and leads to the one `<main>` | 2.4.1 |
| One `h1`, inside `<main>`, no skipped heading levels (the error summary and notification banner may sit above the `h1`, as GOV.UK places them) | 1.3.1, 2.4.6 |
| Unique `id`s; every `for`, `aria-describedby`, `aria-labelledby`, `aria-controls` and `#` link points to one | 4.1.2 |
| Every input, select and textarea has a label | 1.3.1, 3.3.2 |
| Radios and checkboxes sit in a fieldset with a legend | 1.3.1 |
| Links and buttons have a name, and no "click here" | 2.4.4, 4.1.2 |
| Links opening a new tab say so | 3.2.5 (advisory) |
| Images have `alt`; SVGs are hidden or named | 1.1.1 |
| Tables have a caption and header cells with `scope` | 1.3.1 |
| Nothing `aria-hidden` can take focus; no positive `tabindex` | 2.4.3, 4.1.2 |
| Zoom not blocked; no automatic refresh | 1.4.4, 2.2.1 |
| Coloured status tags always have words | 1.4.1 |
| Error summary links go to the field, and the field is described by the matching error message | 3.3.1, 3.3.3 |

The suite also feeds every rule a deliberately broken page (`test_each_rule_catches_a_broken_page`),
so a rule that stops working fails the tests instead of passing silently.

## By hand (automated tools catch only part of WCAG)

Still to do; it needs a browser and a person:

1. **Keyboard only:** Tab from the top. The skip link appears first; every link, radio and button can
   be reached in a sensible order and shows the yellow focus; the conditional textareas open with
   the arrow keys.
2. **Zoom to 400%** (Ctrl and +): nothing is cut off; the service navigation becomes a "Menu" button.
3. **axe DevTools** browser extension on `/` and on a message page: expect no violations. This also
   checks colour contrast, which the tests above can't.
4. **JavaScript off:** both textareas show under their radios and the form still works.
5. **Screen reader** (NVDA or VoiceOver): the error summary is read out after a form error, and the
   status tags and the highlighted message text make sense when heard.
