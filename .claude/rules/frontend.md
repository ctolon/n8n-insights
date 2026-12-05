---
paths:
  - "app/templates/**"
  - "app/static/**"
---

# Templates, JavaScript and CSS

- The Content-Security-Policy allows no inline `<script>`, no `style="..."`, no `onclick="..."`. Behaviour
  is declared with `data-*` attributes and implemented in `app/static/js/app.js`; styling uses classes in
  `app/static/css/app.css`.
- Pages contain no data. Declare widgets with the macros in `_w.html`; `app.js` fetches
  `/api/data/<dataset>` and renders them.
- Plain JavaScript, no framework, no build step, no CDN. Chart.js is vendored in `static/vendor`.
- Use the existing CSS variables for colour so both themes work; do not hard-code colours. Status colours
  are reserved for status.
- Charts: one y-axis, a legend for two or more series, tooltips on by default, previous-period lines dashed
  and neutral.
- Every page must work at 375 px wide without horizontal scrolling of the page (wide tables scroll inside
  their card).
- All visible text is English. Labels are short and say what the number is.
- Escape everything that comes from data; build DOM with `textContent`, not `innerHTML`.
