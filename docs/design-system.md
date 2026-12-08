# EchoLens design system

EchoLens should feel like a calm, focused tool for reading answers and jumping into recordings. The interface stays out of the way ("AI-native", minimal chrome); color carries meaning, never decoration. The direction came from the `ui-ux-pro-max` skill's design system for an AI search tool, adapted to a neutral slate base so long answers and transcripts stay easy to read.

The tokens live in [`frontend/src/app/globals.css`](../frontend/src/app/globals.css), the shared pieces in [`frontend/src/components/ui.tsx`](../frontend/src/components/ui.tsx). Components use the semantic token names below (`bg-surface`, `text-fg-muted`, `text-accent`, …), never raw Tailwind palette colors, so light and dark mode stay in step. The one exception is the black behind the embedded video.

## Color

Two colors have a job; everything else is neutral or a status.

| Token | Light | Dark | Use |
|---|---|---|---|
| `primary` | `#6d28d9` | `#7c3aed` | Actions: the main button of a screen, the user's own question. One per area. |
| `accent` | `#0e7490` | `#22d3ee` | Time: Timestamps, Citation markers, quotes, anything that jumps into a recording. |
| `bg` | `#f8fafc` | `#0b1120` | The page. |
| `surface` | `#ffffff` | `#111827` | Panels, cards, fields. |
| `surface-muted` | `#f1f5f9` | `#1e293b` | Icon tiles, chips, hover, skeletons. |
| `fg` / `fg-muted` | `#0f172a` / `#475569` | `#f1f5f9` / `#a3b0c2` | Text / secondary text. |
| `border` / `border-strong` | `#e2e8f0` / `#cbd5e1` | `#273449` / `#3b4a61` | Dividers / field and button outlines. |
| `success`, `warning`, `danger`, `info` | each with a `-soft` background | | Ingestion status, license warnings, errors, notices. |
| `highlight` | `#fef3c7` | `#422006` | The transcript segment a Citation opened. |
| `ring` | `#7c3aed` | `#a78bfa` | The focus ring. |

Every text color meets WCAG AA (4.5:1) on the surfaces it is used on, in both modes; `e2e/design.spec.ts` checks every screen with axe in light and dark mode. Status is never told by color alone: each badge also has a word and an icon.

## Typography

- **Geist Sans** for everything, **Geist Mono** for Timestamps (they line up as they change).
- Body text is 16px with a 1.75 line height for answers, quotes and transcripts; fields are 16px on phones so iOS doesn't zoom.
- Page titles: `text-2xl`–`text-4xl`, `font-semibold`, `tracking-tight`, balanced.
- Panel titles: the `EYEBROW` style, small uppercase, `fg-muted`.

## Spacing and shape

- A 4px base (Tailwind's scale). Panels pad 20px (24px from `sm`), screens gap 24px between panels.
- Radius: 8px for buttons and fields, 12px for cards inside a panel, 16px for panels and the composer, full for badges and Timestamps.
- Shadows are small (`shadow-sm`) and only on surfaces that sit above the page; the composer, which floats over the conversation, gets `shadow-lg`.

## Layout

- A sticky header on every screen: the name, and **Sources** / **Ask** with the current one marked (`aria-current`). A "Skip to content" link comes first for keyboard users.
- **Library** (`/`): on wide screens a 22rem column of forms, Collections and system status beside the Sources list; on phones one column, Sources before the system status.
- **Ask** (`/ask`): one 48rem reading column. The question composer sticks to the bottom of the screen. Questions are right-aligned bubbles in `primary`; answers are plain text, followed by the player (when a Timestamp was played) and Citation cards.
- **Transcript** (`/sources/[id]`): one reading column; Timestamps sit beside each segment on wide screens and above it on phones.
- Nothing scrolls sideways at 375px; long titles and URLs wrap.

## Components

| Piece | Where | Notes |
|---|---|---|
| `buttonClass(variant, size)` | every button | `primary` (one per area), `secondary`, `ghost` (row actions), `danger` (Delete). `sm` is 40px tall on touch screens, 32px with a pointer; `md` is 44px / 40px. |
| `FIELD` | inputs, selects | 44px on phones, 40px with a pointer; focus turns the border `ring`. |
| `Panel` / `PANEL` | each part of a screen | A titled `section`; forms use the bare class so their label is the title. |
| `ErrorMessage` | failed requests | `role="alert"`, danger-soft background, an icon, next to what failed. |
| `EmptyState` | no Sources, a new conversation | A dashed box with an icon, a title and what to do next. |
| `Skeleton`, `Spinner` | loading | Skeletons in the shape of what is loading; spinners inside the button whose action is running. Both decorative, with the state said in text. |
| Status badge | each Source | Word + icon: a dot for queued, a spinner while downloading, transcribing or indexing, a check for ready, an alert for failed. |
| Timestamp | Citations, player, transcript | An `accent` pill with a play icon and a monospaced span, 40px tall on touch screens. Playing one scrolls the player into view. |
| Citation marker | answers | `[n]`, a small `accent` chip that links to its Citation card. |
| Icons | everywhere | Lucide outlines, inlined as SVG, decorative (`aria-hidden`): no emoji as icons. |

## States

- **Loading:** skeleton rows for Sources and transcripts; "Checking backend…" with a spinner; "Searching the archive…" with pulsing dots until the answer starts streaming, then a blinking caret at its end.
- **Empty:** the library, Collections, a new conversation and an empty transcript each say what is (not) there and what to do next.
- **Errors:** next to what failed, announced to screen readers; a Source that failed to ingest shows why and a Retry button.

## Motion and accessibility

- Transitions are color-only and 150ms; nothing moves layout. `prefers-reduced-motion` turns animations and transitions off.
- One visible focus ring (`ring`, 2px, offset 2px) on everything a keyboard can reach.
- Every control has a label (visible, or `sr-only` / `aria-label` when the context shows it); links that open YouTube say so to screen readers.
- Colors follow the system's light or dark setting.
