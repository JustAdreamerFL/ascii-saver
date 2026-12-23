# Adwaita web kit

Shared base for the project pages, extracted from the nonsteam games site so
every page looks the same and a new one is assembled from the same pieces.

```text
shared/
├── adwaita.css   design tokens and components
├── adwaita.js    language switching and GitHub release lookup
└── README.md     this catalogue
```

## Using it in a page

Copy `shared/` next to the page (each site ships its own copy), then:

```html
<link rel="stylesheet" href="shared/adwaita.css">
...
<script src="shared/adwaita.js"></script>
```

Keep page-specific rules in an inline `<style>` after the shared stylesheet
and override tokens there, for example `--shot-width` to fit an image.

## Layout skeleton

```html
<body>
  <nav class="lang" aria-label="Language">
    <button type="button" data-lang="en" aria-pressed="true">EN</button>
    <button type="button" data-lang="sk" aria-pressed="false">SK</button>
  </nav>

  <main class="stage">
    <header class="identity">
      <img class="app-icon" src="assets/icon.svg" width="96" height="96" alt="app">
      <h1 class="title">app name</h1>
    </header>

    <!-- one hero: a window, a screenshot or anything else -->
    <figure class="window">
      <div class="window-bar">
        <span class="window-title">App name</span>
        <div class="window-controls">
          <span class="control minimize"><svg viewBox="0 0 12 12"><path d="M2.5 6h7"/></svg></span>
          <span class="control maximize"><svg viewBox="0 0 12 12"><rect x="2.75" y="2.75" width="6.5" height="6.5" rx="1"/></svg></span>
          <span class="control close"><svg viewBox="0 0 12 12"><path d="m3.25 3.25 5.5 5.5M8.75 3.25l-5.5 5.5"/></svg></span>
        </div>
      </div>
      <div class="window-body"><img src="assets/demo.gif" alt="..."></div>
    </figure>

    <p class="tagline" data-i18n="tagline">Short description.</p>

    <div class="actions">
      <div class="split">
        <a class="btn primary" id="download" role="button" aria-disabled="true">Download</a>
        <div class="mode-wrap">
          <button class="btn mode" id="mode-button" type="button" aria-haspopup="menu" aria-expanded="false" aria-controls="mode-menu">
            <span id="mode-label">Mode</span>
            <svg class="chevron" viewBox="0 0 12 12"><path d="m2.75 4.5 3.25 3.25L9.25 4.5"/></svg>
          </button>
          <div class="menu" id="mode-menu" role="menu" hidden>
            <button class="menu-item" type="button" role="menuitemradio" aria-checked="true" data-choice="a">
              <span>Choice A</span>
              <svg class="check" viewBox="0 0 16 16"><path d="m3.5 8.25 3 3 6-6.5"/></svg>
            </button>
          </div>
        </div>
      </div>
      <a class="all-releases" href="https://github.com/OWNER/REPO/releases">All releases</a>
    </div>
  </main>

  <footer class="footer">
    <a class="github-link" href="https://github.com/OWNER/REPO">
      <svg viewBox="0 0 16 16"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>
      <span>GitHub</span>
    </a>
  </footer>
</body>
```

## Components

| Class | What it is |
|---|---|
| `.stage` | main column, fills the space above the footer and centers its content |
| `.identity`, `.app-icon`, `.title` | icon above the page title |
| `.shot`, `.shot.plain` | screenshot frame; `.plain` drops the frame for images that already contain window chrome |
| `.scheme-swap`, `img.light-only`, `img.dark-only` | show a different image per light/dark colour scheme |
| `.window`, `.window-bar`, `.window-title`, `.window-controls`, `.window-body` | Adwaita window chrome around any content (GIF, screenshot, live demo) |
| `.tagline` | muted centered description |
| `.actions`, `.split`, `.btn`, `.btn.primary`, `.btn.mode`, `.mode-wrap`, `.chevron` | split download button |
| `.menu`, `.menu-item`, `.check` | dropdown attached to `.mode-wrap` |
| `.all-releases` | underlined secondary link under the button |
| `.lang` | fixed language pill in the top right corner |
| `.footer`, `.github-link` | GitHub link pinned to the bottom |

Tokens (`:root`) follow Adwaita colours in light and dark: `--window-bg`,
`--window-fg`, `--muted-fg`, `--accent`, `--menu-bg`, `--headerbar-bg`,
`--control-bg`, `--ring`, `--font`, `--mono` and `--shot-width`.

## JavaScript

```js
const I18N = Adwaita.createI18n({
  storageKey: "my-app-lang",
  strings: {
    en: { tagline: "Short description." },
    sk: { tagline: "Krátky popis." },
  },
  onApply: () => updateDynamicLabels(),
});
I18N.apply();                      // translate [data-i18n] and the .lang pill
I18N.t("tagline");                 // lookup, supports {0} placeholders
I18N.t("download_aria", name, os); // formatted

const release = await Adwaita.latestRelease("OWNER/REPO"); // GitHub API or null
```

`[data-i18n="key"]` elements get their text replaced on every language change.
The language buttons (`.lang button[data-lang]`) are wired by `createI18n`;
the choice is stored in `localStorage` under `storageKey`.

## Rules

- Keep `shared/` free of page-specific styles; each page adds its own inline
  block and may override tokens.
- New components go here only when a second page needs them.
- Both current pages (`ascii-saver`, `nonsteam games`) carry a copy of this
  kit; update them together when the kit changes.
