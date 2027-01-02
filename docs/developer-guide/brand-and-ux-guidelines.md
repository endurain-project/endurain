# Brand & UX guidelines

This page is the source of truth for Endurain's visual design, the brand
palette, typography, spacing, component primitives, and the UX patterns that
keep screens consistent. Every component built or migrated for the frontend
must follow it.

The design tokens described here are defined once, in
`frontend/src/assets/main.css`, using Tailwind CSS v4 `@theme` blocks. Never
hardcode hex values, font sizes, or radii in components, reference the tokens
(via Tailwind utilities) instead.

!!! info "Clients"
    This doc covers two clients. The **color, typography scale, spacing and
    radii tokens are platform-neutral** and shared by both. Web specifics live
    inline below; the [Mobile](#mobile) section records where mobile mirrors
    the brand and where it deliberately diverges to respect platform
    conventions. The current mobile client is Flutter (mirror in
    `lib/core/theme/`), but these rules apply to any mobile stack (native,
    Flutter, React Native). Bring what makes sense; do not port web-only
    patterns.

!!! note "Stack"
    Vue 3 (`<script setup lang="ts">`) · Tailwind CSS v4 (CSS-first, no
    `tailwind.config.js`) · shadcn-vue / reka-ui primitives · Lucide icons ·
    Chart.js · MapLibre. Avoid PrimeVue / Vuetify / Quasar, they impose a
    design system that conflicts with this one.

## Design philosophy

- **Data density is a feature.** Athletes want pace, HR, power, elevation, and
  time visible at once. Lay data out with clear hierarchy instead of hiding it
  in accordions.
- **Flat and calm.** No gradients, no drop shadows on cards, no decorative
  effects. Hierarchy comes from spacing, weight, and color, not elevation.
  The one gradient is the dark scrim over the login photo (and its preview in
  the server settings), which keeps the taglines legible over any picture.
  The one blur stands for data the server does not send: `LockedPlaceholder`
  in place of a whole chart, map or table, and the first days of a chart that is
  served in part. Its shape is made up and the same for everyone, except that
  a line ends at the first value that is served: never blur real values,
  because whatever reaches the browser can be read there.
- **Dark mode first.** Users check stats after a workout, often outdoors or in
  low light. Every color decision must work on dark backgrounds.
- **Athlete-grade precision.** Numbers are the hero. Units are secondary.
  Labels are tertiary. Never let chrome compete with data.

## Color system

Two layers of tokens cohabit in `main.css`:

1. **Brand `@theme` tokens** (`--color-brand`, `--color-hr`, …), used for
   accents, data-visualization, and activity badges. Exposed as utilities like
   `bg-brand`, `text-hr`, `text-effort`.
2. **shadcn-vue semantic tokens** (`--background`, `--foreground`, `--primary`,
   `--muted-foreground`, …), used for general chrome (surfaces, text,
   borders, buttons). These are what most components consume day to day, and
   they are dark-aware automatically.

!!! tip "Which token do I use?"
    Reach for the **semantic** tokens (`bg-background`, `bg-card`,
    `text-foreground`, `text-muted-foreground`, `bg-primary`, `border`) for
    layout and chrome. Reach for the **brand** tokens (`text-hr`,
    `text-effort`, `text-info`, `text-goal`, `bg-brand`) only for data and
    semantic accents. Never hardcode a hex outside data-viz code.

### Brand - teal

The brand anchor. Reads as "health, outdoors, forward motion".

| Token | Hex | Usage |
|---|---|---|
| `--color-brand-light` | `#E1F5EE` | Badge backgrounds, active nav tints, hover fills |
| `--color-brand` | `#1D9E75` | Primary buttons, active states, chart fills |
| `--color-brand-mid` | `#0F6E56` | Hover on primary button, icon on light tint |
| `--color-brand-dark` | `#085041` | Dark-mode active states |
| `--color-brand-dark-foreground` | `#5DCAA5` | Teal text/icon on dark surfaces |
| `--color-brand-dark-surface` | `#04342C` | Teal active tint on dark surfaces |

### Semantic accents

Each accent maps to a specific data domain. Never swap them.

| Token | Hex | Domain |
|---|---|---|
| `--color-effort` | `#EF9F27` | Effort level, calories, intensity zones |
| `--color-hr` | `#E24B4A` | Heart rate, HR zone 5, warnings |
| `--color-info` | `#378ADD` | Distance, speed, informational states |
| `--color-goal` | `#639922` | Goal completion, PRs, streaks |
| `--color-hr-zone-4` | `#F97316` | Heart rate zone 4 in charts |
| `--color-cadence` | `#A855F7` | Cadence stream in charts |
| `--color-temperature` | `#F97316` | Temperature stream in charts |

### Neutrals - warm gray

Slightly warm grays feel more organic and less "SaaS dashboard".

| Token | Hex | Usage |
|---|---|---|
| `--color-surface` | `#F1EFE8` | Page background (light mode) |
| `--color-surface-card` | `#FFFFFF` | Card background (light mode) |
| `--color-ink` | `#2C2C2A` | Primary text (light mode) |

### Activity badge colors

Each sport gets a consistent badge color so activities are recognizable when
scanning a list. Endurain uses **conventional sport colors** (running red,
cycling green, swimming blue), apply them through the
[`ActivityTypeBadge`](#activity-primitives) primitive rather than by hand.

| Activity | Background | Text |
|---|---|---|
| Running | `--color-activity-running-bg` `#FBE9E8` | `--color-activity-running-text` `#B42318` |
| Cycling | `--color-activity-cycling-bg` `#E9F4DC` | `--color-activity-cycling-text` `#466E15` |
| Swimming | `--color-activity-swimming-bg` `#E6F1FB` | `--color-activity-swimming-text` `#185FA5` |
| Hiking | `--color-activity-hiking-bg` `#FAEEDA` | `--color-activity-hiking-text` `#854F0B` |
| Multisport | `--color-activity-multisport-bg` `#E1F5EE` (brand light) | `--color-activity-multisport-text` `#0F6E56` (brand mid) |
| Other | `--color-activity-other-bg` `#F1EFE8` | `--color-activity-other-text` `#5F5E5A` |

### shadcn-vue semantic layer

These resolve to the brand palette and flip automatically in dark mode, so a
component written with them needs no per-element `dark:` variant.

| Utility | Light | Dark |
|---|---|---|
| `bg-background` / `text-foreground` | `#F1EFE8` / `#2C2C2A` | `#18181B` / `#F4F4F5` |
| `bg-card` / `text-card-foreground` | `#FFFFFF` / `#2C2C2A` | `#27272A` / `#F4F4F5` |
| `bg-primary` / `text-primary-foreground` | `#1D9E75` / `#FFFFFF` | `#5DCAA5` / `#04342C` |
| `bg-secondary` / `text-secondary-foreground` | `#E1F5EE` / `#0F6E56` | `#04342C` / `#5DCAA5` |
| `text-muted-foreground` | `#888780` | `#A1A1AA` |
| `bg-destructive` | `#E24B4A` | `#E24B4A` |
| `border` | `rgba(0,0,0,0.08)` | `rgba(255,255,255,0.08)` |

## Typography

The UI font is **Inter** (variable), loaded via `@fontsource-variable/inter`
in `src/main.ts` and exposed as `--font-sans`. Use only two weights,
**400 regular** and **500 medium**. Never 600/700; they read as heavy in a
data-dense UI. The one exception is the `CRITICAL` level in the server log
viewer, which is semibold.

Apply type through the **semantic typography utilities** defined in `main.css`
(`@utility`), not ad-hoc `text-[..]` sizes. The role utilities also bake in the
correct token color, so they stay dark-aware:

| Utility | Size / weight | Role |
|---|---|---|
| `text-page-title` | 26px / 500 | Page title |
| `text-section-heading` | 22px / 500 | Heading above a group of cards |
| `text-card-heading` | 18px / 500 | Card and dialog title |
| `text-item-title` | 15px / 500 | List item title |
| `text-body` | 14px / 400, muted | Body / metadata |
| `text-caption` | 11px / 500, uppercase, tracked, muted | Section labels, metric captions |
| `text-hint` | 12px / 400, muted | Unit labels, hints |
| `text-field-error` | 12px / 400, destructive | Form validation messages |

Size-only completions (compose with any weight/color) for recurring roles
across multiple colors:

| Utility | Size | Typical use |
|---|---|---|
| `text-display` | 44px | Hero numbers |
| `text-metric` | 22px | Metric values |
| `text-meta` | 13px | Dense chrome |
| `text-micro` | 11px | Smallest labels |

**Rules**

- Metric values are the hero, make them visually dominant.
- Unit labels (km, bpm, min/km) never compete with the number, keep them
  small and muted (`text-hint`).
- A heading is never smaller than the headings under it: page, then group, then card.
- Use `text-caption` for metadata sections (date, sync source, zone label).
- Sentence case everywhere, never Title Case or ALL CAPS in headings.

## Spacing, radii & borders

- **Vertical rhythm:** the blocks of a page, and the blocks inside a card, are
  `12px` apart (`gap-3`).
- **Card padding:** `16px` standard, `20px` for detail views.
- **Radii** come from tokens: `rounded-card` (12px), `rounded-input` (8px,
  inputs & buttons), `rounded-badge` (20px). shadcn primitives also use the
  `--radius` scale (`rounded-sm/md/lg/xl`).
- **No box shadows on cards.** Use a hairline border instead,
  `border border-border` (resolves to `rgba(0,0,0,0.08)` light /
  `rgba(255,255,255,0.08)` dark).

## Component primitives

Build UI by composing the shared primitives in
`frontend/src/components/ui/`, do not re-implement them. Notable building
blocks include `button`, `card`, `input`, `label`, `select`, `switch`,
`dialog`, `dropdown-menu`, `tabs`, `popover`, `badge`, plus the Endurain
specific primitives below.

### Activity primitives

**`MetricPill`**, a single summary number (distance, pace, time, HR).

| Prop | Type | Notes |
|---|---|---|
| `label` | `string` | Short uppercase caption, e.g. "Distance" |
| `value` | `string \| number` | Formatted primary value |
| `unit` | `string?` | Optional unit suffix (km, bpm, …) |
| `accent` | `ink \| hr \| effort \| info \| goal \| brand` | Value color (default `ink`) |

```vue
<MetricPill label="Avg pace" :value="'5:12'" unit="/ km" />
<MetricPill label="Avg HR" :value="148" unit="bpm" accent="hr" />
```

- Group 3–4 metric pills in a flex row; never more than 4 per row (wrap or use
  a 2×N grid for detail views).

**`ActivityTypeBadge`**, the sport tag, colored from the activity palette.

| Prop | Type | Notes |
|---|---|---|
| `type` | `running \| cycling \| swimming \| hiking \| multisport \| other` | Drives the badge color |
| `icon` | `LucideIcon?` | Optional leading icon |

```vue
<ActivityTypeBadge type="running">Running</ActivityTypeBadge>
```

### Page primitives

| Primitive | Use |
|---|---|
| `PageHeader` | The page title (its only `h1`), description and main action |
| `SectionCard` | A titled card: title, description and the section's own actions |
| `ListPanel` | A page's one list: header, loading, error and empty states, paging |
| `LoadMoreButton` | Reads the next page of a list that grows instead of paging |
| `BackLink` | The link above the title of a page opened from another one |
| `SubmitButton` | The save button of a form on a page; `FormDialog` has its own |
| `ErrorState` | A failed read, with a retry button (`retry-label`) |
| `EmptyState` | First-time and filtered empty states (see UX patterns) |

### Buttons

- **Primary:** `bg-primary text-primary-foreground` (brand teal).
- **Outline / ghost / secondary:** `variant="outline"` is bordered with
  `hover:bg-accent`; `ghost` has no border; `secondary` uses `bg-secondary`.
- **Destructive:** `variant="destructive"` is a filled destructive button;
  `outlineDestructive` and `ghostDestructive` are the quieter forms.

Compose these via the `button` primitive rather than re-styling raw `<button>`
elements.

### Touch targets

Below `lg`, controls are 44px high (`h-11`, `size-11` or `min-h-11`); from `lg` up
they take their compact size (`lg:h-9`). The `ui/` primitives do this, so a raw
control follows the same pattern.

## Dark mode

Dark mode is driven by a `dark` class on `<html>`, toggled by the `useTheme`
composable (`@custom-variant dark` in `main.css`).

- Prefer **semantic tokens** (`bg-background`, `bg-card`, `text-foreground`,
  `text-muted-foreground`, `border`), they flip automatically, so most
  components need **no** `dark:` variants at all.
- Only reach for explicit `dark:` utilities when styling with raw colors. For
  teal on dark surfaces use `dark:text-brand-dark-foreground` and
  `dark:bg-brand-dark-surface` (the base `#1D9E75` is too dark to read there).
- Semantic accents (`hr`, `effort`, `info`, `goal`) keep the same hex in both
  modes, they're designed to work on either background.

## Page layouts

Every page starts with a `PageHeader`, except those with a layout of their own: on an
activity or a user's profile the `h1` is its name in the first card, and on Home it is
for screen readers only. Below the header, a page follows one of these:

| Layout | When | Structure |
|---|---|---|
| One list | The page manages one kind of thing (users, gear) | Main action in the `PageHeader`, then a `ListPanel` |
| Several sections | The page has more than one subject (goals and streak, security) | One `SectionCard` per subject, each with its own actions; tabs when there are too many to scan |
| Connections | The page links outside services (integrations, import) | One `SectionCard` per service: logo (`media`), title, state (`badge`), description, action on the right |

Home, activity detail, user profile, calendar and the maps have a layout of
their own. They still follow the rules below.

**Headings and actions**

- One `h1` per page. A section's title is always inside its card; only a group of
  several cards has a heading above it (`text-section-heading`).
- An action sits with what it acts on: in the `PageHeader` when that is the whole
  page, else in the header of its `SectionCard` (`variant="outline"`, `size="sm"`).
- A time range or filter sits next to the content it changes: a card of visible
  filters on pages for browsing, a popover on lists for managing. When it changes
  several cards, it has a row of its own above them.
- An action that deletes, clears or disconnects uses a destructive variant.

**Text**

- Page and card descriptions use `text-body`. `text-hint` is for help under a
  field or switch and for details in a row.
- An `Alert` is for a warning or an outcome, not for explaining a setting.

**Loading, errors and lists**

- The title stays in place while a section loads or fails; its `Skeleton`,
  `ErrorState` or `EmptyState` goes in the card, below the title.
- An error is shown inside a card and always offers a retry.
- A list inside a `SectionCard` has a hairline border and dividers.

## UX patterns

**Activity list**, paginated, with server-side filters (activity type and
date range). Each row shows its core stats inline (no "expand to see stats");
selecting a row opens the detail view.

**Activity detail**, a summary card at the top (title, athlete, the metric
grid, the personal record banner and the likes and comments bar), then the map and gallery, the legs of a
multisport activity, the gear card (for the owner, not on a multisport
activity), the stream charts in a two-column grid with the HR zones beside the
HR chart and the pool lengths across both columns, the climbs/laps/sets table and the comments. Each block is hidden when the
activity's privacy settings hide it from the viewer.

**Home**, a profile card and week and month distance stats in a side column,
and a centre feed of activity cards with a scope toggle (mine or following).
A card shows a banner between its metrics and its map when the activity took a
place in the athlete's records: a flat `goal` tint with a trophy for a personal
record, and a neutral one with a medal for a second or third best.
A completed goal has a banner below it in the same `goal` tint, with a target.
A round mark with the same icon sits on the map where the effort was, and the
activity page marks every place. Pointing at a mark or at a row of the best
efforts card draws that stretch over the faded route and shades it on the
charts; the section in the row is a button, so the keyboard reaches it too.
The feed loads more cards with infinite scroll and a "load more" button as the
accessible fallback. It is not a draggable widget grid.

**Empty states**

- First-time: large teal icon, friendly headline, single CTA button.
- Filtered: muted text only, no illustration, e.g. "No running activities
  yet".

**Forms & settings**, labels above inputs (never placeholder-as-label), built
with `FormField`. A single field is `narrow`, which caps its control and leaves
the help and error text under it at full width; URLs and long text take the full
width, and related short fields share a grid unless their help is long. Each
card saves with its own `SubmitButton`, which shows a spinner and keeps its label;
only the server settings, whose tabs share one form, use the unsaved changes bar.
Destructive settings (delete account, delete activity) always require a
confirmation dialog. Validation messages use `text-field-error` and
`aria-live="polite"`.

**Charts**, charts reuse the accents by series, so a chart color does not
always follow the accent's domain above:

- Health charts draw their data in a single `brand-mid` teal (bars for sleep,
  steps, water and bowel movements, a line for weight, resting heart rate and
  HRV) and the user's target as a dashed `goal` line.
- Activity stream charts are lines: heart rate `hr`, power `effort`, cadence
  `cadence`, elevation `goal`, speed `info`, pace `brand`, temperature
  `temperature`. The lengths of a pool swim are bars, time `brand` and strokes
  `cadence` stacked, so a bar's height is its SWOLF, with a dashed line where a
  lap starts.
- A line chart is filled below the line with a flat 15% tint of its color,
  never a gradient.
- Heart-rate, power and pace zones are horizontal bars on a blue → green →
  amber → orange → red ramp. Five zones use the five ramp tokens: zone 1
  `info`, zone 2 `goal`, zone 3 `effort`, zone 4 `hr-zone-4`, zone 5 `hr`.
  Any other zone count is interpolated with `color-mix(in oklch, …)` between
  the two neighbouring ramp tokens, so the first zone is always `info` and the
  last `hr`.
- The daily load bars are stacked by sport in series colors of their own,
  `--chart-sport-*`, not in the badge colors. The badge text colors share one
  lightness, and their red reads almost black in some red-green color-blind
  vision. No series color is red. Running, cycling, swimming and hiking have
  one value for both themes; multisport and other have a dark value:

    | Sport | Token | Light | Dark |
    |---|---|---|---|
    | Running | `--chart-sport-running` | `#1D9E75` | `#1D9E75` |
    | Cycling | `--chart-sport-cycling` | `#EF9F27` | `#EF9F27` |
    | Swimming | `--chart-sport-swimming` | `#378ADD` | `#378ADD` |
    | Hiking | `--chart-sport-hiking` | `#A855F7` | `#A855F7` |
    | Multisport | `--chart-sport-multisport` | `#0F6E56` | `#7FD9BB` |
    | Other | `--chart-sport-other` | `#8A8A86` | `#8F8F8A` |

- Charts keep the Chart.js legend, shown only when a chart has more than one
  series, and the Chart.js grid lines.

## Mobile

Mobile apps share the **brand** (palette, accents, type scale, weights, radii,
spacing) with the web. They do **not** copy the web's chrome: they use native
UI (Material on Android, UIKit/Cupertino on iOS) so each screen feels at home on
its platform. The web `main.css` hex values stay canonical; mobile mirrors the
same hex. The current client is Flutter (mirror in `lib/core/theme/`), but the
guidance below applies to any stack (native, Flutter, React Native).

### What maps directly

| Brand concept | Mobile mapping |
|---|---|
| Brand teal + accents (`hr`/`effort`/`info`/`goal`) | A theme-token file + a brand color helper. Accents identical in both modes; base teal → `#5DCAA5` on dark surfaces. (Flutter: `AppThemeTokens` + `BrandColors`.) |
| shadcn semantic layer | Native color roles (Material `ColorScheme` / iOS semantic colors). Pin dialogs/sheets/menus to the card surface color. |
| Warm neutrals, dark mode | Light/dark themes that follow the system setting. |
| Type roles & sizes (400/500 only) | Native text styles at the same sizes: display 44, page-title 26, section 22, card 18, item 15, body 14, hint 12, caption 11. |
| Radii (card 12 / input 8 / badge 20) | Same radii on cards, inputs, buttons. |
| Hairline borders | Thin card borders; cards stay flat. |

### Where mobile deliberately diverges

- **Font: system, not Inter.** SF (iOS) / Roboto (Android) are the platform
  norm, ship free, and integrate with Dynamic Type. The brand signal is teal +
  the type scale, so mobile keeps the sizes/weights but not the web font.
- **Elevation: flat cards, subtle on transient surfaces.** Cards/app bars are
  flat (web parity), but dialogs/sheets/menus keep a small elevation (depth is
  a real mobile affordance).
- **Native chrome.** Nav bars, dialogs, switches use platform components, not
  web primitives. Brand color/type only.
- **No hover/focus-ring states.** Use pressed/ripple feedback instead.

### Mobile-only rules

- **Tap targets ≥ 48dp.** Don't shrink interactive rows to web density.
- **Resolve brand colors through one platform-neutral helper** so both Android
  and iOS get the same palette.
- **Respect OS text scaling.** Never disable it; verify the 11px caption stays
  legible at large sizes.
- **Theme/status bars** should match the surface.

### Open / shared decisions

- **Dark-mode activity badges** are undefined here — define them in this doc
  first, then all clients mirror. Mobile holds the light tints as constants
  until then.
- Primitives (`MetricPill`, `ActivityTypeBadge`, `EmptyState`) are built per
  platform from the shared tokens, not ported from web markup.

## What to avoid

| ❌ Avoid | ✓ Use instead |
|---|---|
| Box shadows on cards | `border border-border` hairline |
| Gradients (the login photo scrim aside) | Flat fills with opacity variants |
| Cool gray neutrals | Warm gray (`surface` / `background` family) |
| Collapsing stats into accordions | Inline metric rows (`MetricPill`) |
| Hardcoded hex / `text-[..]` sizes | Tokens + typography utilities |
| 600 / 700 font weight | 400 / 500 only |
| PrimeVue / Vuetify / Quasar | shadcn-vue + Tailwind utilities |
| Title Case headings | Sentence case always |
