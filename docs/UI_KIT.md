# Admin UI kit

One look for every admin page, kept in one place. A page uses the kit by
wrapping its content in `<div class="qt-page">` and building it from the `ui`
macros. It does not carry its own `<style>` block or inline styles.

| Part | File | What it holds |
|---|---|---|
| Styles | `app/web/static/css/theme.css` | Tokens (`--qt-*`) and every `qt-` class |
| Macros | `app/web/templates/macros/ui.html` | One macro per component |
| Behaviour | `app/web/static/js/theme.js` | On/off colors, form section menu, modals |
| Live samples | `/ui-kit` (Super Admin, Admin, Sub Admin) | Every component with sample data. Source: `templates/pages/ui_kit/index.html` |

`theme.css` and `theme.js` are loaded once in `partials/head.html`. After you
change either file, bump its `?v=N` there so browsers fetch the new copy.

## Look and rules

- **Brand:** the app's blue (`#4f6ef7`) is the one brand color. Cards are white
  and rounded (14px). Headings are upright Outfit in sentence case. Shadows are
  quiet.
- **Section colors:** every card and form section has its own color, which comes
  from its icon (`_ICON_TONES` in `ui.html`). The same section has the same color
  on every page. When you add a new kind of section, give its icon an entry so
  that no two sections on one page share a color. Ten tones are available:
  blue, indigo, violet, fuchsia, rose, orange, amber, green, teal, sky.
- **Light gaming touch:** glowing rounded icon badges, faint diagonal stripes on
  the right of card and section headers, and a glowing line under each header.
  Do not add slanted shapes, italic or uppercase headings, or shine effects.
- **Status is never color alone.** Use an icon or dot plus text: `ui.status`,
  `ui.flag`, `ui.badge`.
- **Editable and locked fields look different.** Editable fields are white with a
  solid border. Read-only, disabled and locked fields are grey and dashed, show a
  lock, and get a "Locked" tag on their label. This styling comes from the
  `readonly` and `disabled` attributes and `aria-disabled="true"`, so do not
  restyle these fields per page.
- **On/off dropdowns color themselves.** A select whose options are Enabled /
  Disabled, Allowed / Locked, Active / Inactive or Yes / No turns green for on
  and red for off. Nothing is needed in the template.
- **Copy:** sentence case, short labels, no full stop at the end of titles,
  subtitles, labels or buttons.
- **Text contrast:** at least 4.5:1. Use `--qt-text-faint` for decorative icons
  only, never for text.

## App shell (sidebar and top bar)

The sidebar (`partials/sidebar.html`) and top bar (`partials/topbar.html`) are on
every dashboard page. Their styles are in the "App shell" section at the end of
`theme.css`. Their behaviour (opening groups, collapsing to an icon rail, the
phone drawer, tooltips) stays in `app.main.js`.

- **Menu entries** come from `app/modules/dashboard/presentation/navigation.py`.
  Each group has a color (`general-group`, `mcc-group`, `dairy-group`,
  `config-group`, `payment-group`, `market-group`). A new group needs a color
  line at the top of the App shell section.
- **Active item:** a tinted row in the group's color, a filled glowing icon and a
  bar on the left. When collapsed to the icon rail, groups are separated by thin
  rules in their color.
- **Breadcrumb:** the top bar shows "group › page", taken from the menu item whose
  `match` path fits the current URL best. Sub-pages such as `/farmer/edit/…`
  therefore show their menu item. A page with no menu item shows Dashboard.
- **User menu:** a button with avatar, name and role that opens Profile and
  Logout. It closes with Esc or a click outside.

## Page recipes

Every admin page extends the single unified layout `layouts/page.html` (which wraps `.qt-page`, renders the header, renders `error` alerts, and provides `page_modals`):

```jinja
{% extends "layouts/page.html" %}
{% import "macros/ui.html" as ui %}

{% block title %}Farmers - VITCO{% endblock %}
{% block page_eyebrow %}Milk suppliers{% endblock %}
{% block page_title %}Farmers{% endblock %}
{% block page_actions %}
    {{ ui.button('New farmer', 'fa-plus', href='/farmer/create') }}
{% endblock %}

{% block page_body %}
    ...
{% endblock %}
```

| Page type | Build it from | Example in the code |
|---|---|---|
| List | `filter_bar` (with `date_filter` or `filter_select`), then `table_card` with `entity`, `badge` / `status`, `row_actions` and `empty_row` | `pages/ui_kit/index.html` ("Lists and tables" tab) |
| Profile / view | `hero` with 4 `kpi` tiles in one grid, then `card`s holding `field`, `panel`, `range`, `timeline` and `item` | `pages/farmer/view.html`, `pages/mcc/view.html` |
| Form | `form_layout` (sticky section menu), then `form_section` → `form_grid` → `form_field` + `input` / `password` / `select` / `file_input` / `textarea` / `switch` / `permission_item`, then `form_actions` | UI kit "Forms" tab |
| Small create / edit (item, unit, route) | A list page (`table_card`) plus a `modal` in `{% block page_modals %}` that holds the form | UI kit "Open modal" |
| Report / statement | `filter_bar` with `date_filter`s, `kpi_row` or `kpi` tiles for totals, `table_card` with `qt-num` columns and a `foot` totals row | UI kit "Lists and tables" tab |
| Several views of one thing | `tabs` above the content | UI kit tabs |

Edit pages can override `{% block page_header %}` or set `page_eyebrow` / `page_title` / `page_back_url` blocks:
`{% block page_eyebrow %}Editing MCC{% endblock %}{% block page_title %}{{ mcc.name }}{% endblock %}{% block page_back_url %}/mcc/{% endblock %}`.

## Components

| Macro | Use it for |
|---|---|
| `page_header(eyebrow, title, back_url)` | Top of every page (automatic when using `page_eyebrow`/`page_title` blocks in `layouts/page.html`) |
| `button(text, icon, href, variant, size)` | `primary` (one per area), `ghost` (secondary), `danger` (delete); `size='sm'` for compact bars |
| `tabs(items, active)` | Switching between views of one page. Items: `{key, label, href, icon?, count?}` |
| `section_title(title, icon, subtitle)` | A heading between blocks of a page |
| `alert(title, tone)` | Notices: `info`, `success`, `warn`, `danger`. The call body is the message |
| `hero(name, icon, image, watermark, span)` | Profile identity banner with `chips` and `fields` slots |
| `kpi(label, value, icon, tone, hint)` / `kpi_row()` | Key figures (`kpi_row` auto-fits 4–5 summary cards) |
| `card(title, icon, span, count, tone)` | A group of related details. `span` is 3 to 12 of the 12-column `qt-grid` |
| `table_card(title, icon, count, ..., request, page, total_pages)` | Card + `.qt-table` + `pager` with `top`, `head`, `body`, `foot` slots |
| `bulk_bar(...)` | Bulk selection bar in the `top` slot of `table_card` |
| `field(label, value, wide, mono)` | Label and value inside `qt-fields`. The call body replaces the value |
| `status(active)` / `flag(on)` / `lock(on)` | Active/Inactive, Enabled/Disabled, Allowed/Locked |
| `badge(text, tone, icon, dot)` | Any other status: `neutral`, `success`, `danger`, `warn`, `info`, `accent` |
| `tag(text)` | A highlighted marker on a list row, such as Default |
| `panel(title, icon, tone)` | A tinted sub-block inside a card: `warm`, `cool`, `neutral` |
| `range(label, lo, hi, scale)` / `timeline(segments)` | Min–max band, 24-hour shift bar |
| `item(label, meta)` | A list row inside `qt-list` |
| `progress(value, max)` | Progress towards a target |
| `empty(text, icon)` / `empty_row(colspan, text)` | Nothing to show |
| `filter_bar(action, search, ...)` + `date_filter(...)` + `filter_select(...)` | Search, dates, and auto-submitting dropdown filters |
| `entity(name, href, icon, image)` | Avatar plus linked name in a table cell. The call body adds chips |
| `row_actions(view_url, edit_url, delete_url, ...)` | View / edit / delete icon buttons on a row |
| `modal(id, title, icon, size, form_attrs)` | A dialog with `body` and `foot` slots. Open with `data-qt-modal-open="id"`, close with `data-qt-modal-close`, Esc or a click outside |
| `form_layout()` | A long form with a sticky section menu, built automatically from its sections |
| `form_section(title, icon, subtitle, badge)` | A form section with a colored header |
| `form_grid()` / `form_field(label, required, help, wide)` | Three-column field grid, label and help text |
| `input(...)` / `password(...)` / `textarea(...)` / `file_input(...)` / `select(...)` | Form controls with icon sockets, password eye toggle, max-KB check, and `locked=true` styling |
| `field_status(id)` | HTMX live-check feedback container under an input |
| `permission_item(name, title, help, options, selected)` | On/off permission toggle card (auto-colored by `js/theme.js`) |
| `switch(...)` / `checkbox(...)` | Real checkboxes, so they post like normal fields |
| `form_actions(cancel_url, submit_label)` | The sticky Cancel / Save bar |

Classes without a macro:

- `qt-num` for number columns in `table_card`
- `qt-cluster` for a wrapping row of buttons, badges or chips
- `qt-chip` and `qt-chip--dot`

## Moving a page onto the kit

1. Extend `layouts/page.html` and import `macros/ui.html as ui`.
2. Fill `page_eyebrow`, `page_title`, `page_back_url`, `page_actions` (or override `page_header`) and `page_body`.
3. Rebuild each block from the matching recipe above. Copy from `/ui-kit` or from
   a page that is already done.
4. Delete the page's `{% block styles %}`, its `<style>` tags, its `style=""`
   attributes, and any inline helper scripts (`togglePasswordVisibility`, `checkImageSize`, filter auto-submit). If something truly has no component yet, add it to `theme.css`
   and `ui.html` (and a sample to `/ui-kit`) rather than to the page. The one
   allowed inline style is a CSS variable that comes from data, such as
   `style="--qt-dot: {{ color }}"`.
5. Keep every field `name`, every `id` the page's script uses, and every `hx-*`
   attribute. Only the markup around them changes.
6. Fix copy as you go: sentence case, short labels, no trailing full stops.
7. Check the page on the isolated server (see `.claude/skills/verify`) with real
   data: the list, a record, the create and edit forms, a save, and an empty
   state.

## Rollout

| Folder | Status |
|---|---|
| mcc, vlcc, farmer, route, unit, item, sub_admin, recycle_bin, advance_item, auth (profile & login), vlcc_dispatch, mcc_collection, vlcc_collection, payments, ratechart, reports, dashboard | Done |
| marketplace_admin (excluded from main admin theme by scope) | Separate theme (`mk-*`) |
