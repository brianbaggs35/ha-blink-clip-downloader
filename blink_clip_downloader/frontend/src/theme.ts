import { definePreset } from '@primeuix/themes'
import Aura from '@primeuix/themes/aura'

const licenseKey = import.meta.env.VITE_PRIMEVUE_LICENSE_KEY

// Aura's own Card/InputText/Select/Textarea/FileUpload/Checkbox/Dialog
// presets reference semantic tokens (content.*, form.field.*,
// overlay.modal.*) directly on a single flat `root` (or `icon`) object,
// with no colorScheme.light/colorScheme.dark split of their own — unlike
// Button/Tag/Message/ToggleSwitch/Toast, which do define one. That flat
// object only ever gets generated once, under `:root, :host`, so its
// computed value is whatever e.g. content.background resolves to there
// (the light scheme, since darkModeSelector('.dark') is never applied to
// <html> — only <body>, see App.vue) — and because that computed value is
// then just *inherited* by descendants rather than re-evaluated against
// each element's own (correctly dark) semantic tokens, every instance of
// these seven components stayed permanently light-themed regardless of the
// active theme. Confirmed by hand, for each affected semantic category:
// --p-content-background/--p-form-field-background/--p-overlay-modal-
// background themselves correctly change under `.dark` at any element, but
// --p-card-background/--p-inputtext-background/--p-checkbox-background/
// --p-dialog-background etc. do not, and only ever have the one (light)
// declaration in the generated stylesheet. Re-declaring the exact same
// token references under an explicit colorScheme.light/dark here forces
// PrimeVue to emit a second, `.dark`-scoped declaration too, which is what
// actually makes the derived value re-evaluate correctly.
const contentColorScheme = {
  background: '{content.background}',
  color: '{content.color}',
}
const formFieldColorScheme = {
  background: '{form.field.background}',
  disabledBackground: '{form.field.disabled.background}',
  color: '{form.field.color}',
  disabledColor: '{form.field.disabled.color}',
}
// Same bug, same fix, for Checkbox (form.field.*) and Dialog (overlay.modal.*).
const checkboxIconColorScheme = {
  color: '{form.field.color}',
  disabledColor: '{form.field.disabled.color}',
}
const overlayModalColorScheme = {
  background: '{overlay.modal.background}',
  color: '{overlay.modal.color}',
}
// Same bug, same fix, for Select's dropdown panel (overlay.select.*) — its
// closed input box already re-evaluates correctly via formFieldColorScheme
// below, but the *opened* panel is a separate root-level token section
// (see node_modules/@primeuix/themes/.../select/index.d.ts: root, overlay,
// list, option, ... are siblings), so it needed its own explicit dark
// declaration too. Without this, every Select's dropdown list rendered
// with a permanently light background/text regardless of active theme.
const overlaySelectColorScheme = {
  background: '{overlay.select.background}',
  color: '{overlay.select.color}',
}
// Same bug again, for the individual option rows within that panel — a
// *third* sibling section (root/overlay/list/option/...), so the overlay
// fix above (panel background) didn't touch it. Confirmed against Aura's
// own semantic tokens: {list.option.color} genuinely differs between
// colorScheme.light/dark (resolves to {text.color}, itself correctly
// split), but the Select component's own `option.color` referencing it
// was declared on the same flat, unsplit object as before — so option
// text stayed permanently at its light-mode color, unreadably dim against
// the now-correctly-dark panel background from the fix above.
const selectOptionColorScheme = {
  focusBackground: '{list.option.focus.background}',
  selectedBackground: '{list.option.selected.background}',
  selectedFocusBackground: '{list.option.selected.focus.background}',
  color: '{list.option.color}',
  focusColor: '{list.option.focus.color}',
  selectedColor: '{list.option.selected.color}',
  selectedFocusColor: '{list.option.selected.focus.color}',
}
// Same bug, same fix, for Paginator's navButton (muted text.muted.color,
// plus the selected-page circle's highlight.* tokens) — root itself just
// reuses contentColorScheme below. See node_modules/@primeuix/themes/aura/
// paginator: root/navButton/currentPageReport are a third flat, unsplit
// token group in Aura's own preset. The only <Paginator> in the app today
// (SuspiciousFeed.vue's Suspicious Activity Feed) rendered a permanently
// light/white bar under body.dark as a result — its RowsPerPageDropdown
// segment looked correct already since that's a Select internally,
// already covered by overlaySelectColorScheme above.
const paginatorNavButtonColorScheme = {
  color: '{text.muted.color}',
  hoverColor: '{text.hover.muted.color}',
  selectedBackground: '{highlight.background}',
  selectedColor: '{highlight.color}',
}

// Custom PrimeVue theme for the redesigned UI: a vivid violet accent on a
// refined near-black (dark) / soft neutral (light) surface scale, replacing
// Aura's default blue/slate palette. Kept in its own module (rather than
// inline in main.ts) so it can grow independently as more of the app adopts
// PrimeVue components.
export const AppTheme = definePreset(Aura, {
  semantic: {
    primary: {
      50: '#f4f2ff',
      100: '#e9e5ff',
      200: '#d3caff',
      300: '#b3a0ff',
      400: '#9575ff',
      500: '#7c5cff',
      600: '#6d47f5',
      700: '#5b39d1',
      800: '#4a2fa8',
      900: '#3c2985',
      950: '#241659',
      // Light mode only: Aura's light primary is the 500 shade, which on
      // white is 4.35:1 — under WCAG AA's 4.5 for every text button and
      // link — and a different violet from the rest of the app, whose own
      // light accent (base.css --accent) is already this 600. The dark
      // halves are Aura's own values, unchanged.
      color: 'light-dark({primary.600}, {primary.400})',
      hoverColor: 'light-dark({primary.700}, {primary.300})',
      activeColor: 'light-dark({primary.800}, {primary.200})',
    },
    // Same reasoning: Aura's light muted text (surface.500, 4.47:1 on white)
    // becomes base.css's own light --muted.
    text: {
      mutedColor: 'light-dark(#62626f, {surface.400})',
    },
    colorScheme: {
      light: {
        surface: {
          0: '#ffffff',
          50: '#f7f7fb',
          100: '#eeeef5',
          200: '#e2e2ec',
          300: '#cbcbdb',
          400: '#a3a3ba',
          500: '#75758f',
          600: '#54546b',
          700: '#3d3d52',
          800: '#26263a',
          900: '#17172a',
          950: '#0d0d1a',
        },
      },
      dark: {
        surface: {
          0: '#ffffff',
          50: '#eceef5',
          100: '#c8cadb',
          200: '#9a9db8',
          300: '#6b6f8f',
          400: '#454870',
          500: '#2b2d4d',
          600: '#1e2039',
          700: '#171829',
          800: '#121320',
          900: '#0c0d16',
          950: '#08090f',
        },
      },
    },
    // Button/InputText/Select/Textarea's size="small" variant all read
    // font size and padding from this one shared token (confirmed via
    // Aura's own preset: each component only sets a *root* font-size for
    // sm/lg, never the default size, which just inherits the ambient
    // 16px body font — so this is the one lever that actually shrinks
    // them). Default Aura sm (0.875rem/0.625rem/0.375rem) still reads
    // noticeably larger than this app's own pre-existing hand-rolled
    // small-button scale (see base.css's .btn.sm: 0.78rem font,
    // 0.68rem/0.32rem padding) — every PrimeVue form control added
    // going forward should pass size="small" and rely on this override
    // to match, rather than the unstyled default (~16px/0.75rem, closer
    // to 40px tall than the ~28-30px the rest of the app uses).
    formField: {
      sm: {
        fontSize: '0.78rem',
        paddingX: '0.68rem',
        paddingY: '0.32rem',
      },
      // Light mode only, for the reason text.mutedColor above changed: Aura's
      // surface.500 placeholder is 4.47:1 on a white field. Placeholders are
      // text someone has to read ("Choose what it is"), so they are held to
      // the same 4.5.
      placeholderColor: 'light-dark(#62626f, {surface.400})',
    },
  },
  components: {
    // Light-mode text colours Aura leaves under WCAG AA's 4.5:1 on their own
    // backgrounds: a danger text button's red.500 (3.3-3.8 — every "Remove"),
    // a secondary one's surface.500 (4.47 — "Cancel", "Clear selection"),
    // and the warn/error/success messages' 600 shades on their tinted fills
    // (warn 2.8). One shade darker passes (secondary takes base.css's own
    // --muted, as text.mutedColor above does); dark halves are Aura's own.
    button: {
      // White on Aura's light-mode red.500 is 3.76:1 (Disarm Entire System,
      // Clear Stats, every confirm dialog); one shade darker passes. The
      // dark halves are Aura's own.
      root: {
        danger: {
          background: 'light-dark({red.600}, {red.400})',
          hoverBackground: 'light-dark({red.700}, {red.300})',
          activeBackground: 'light-dark({red.800}, {red.200})',
          borderColor: 'light-dark({red.600}, {red.400})',
          hoverBorderColor: 'light-dark({red.700}, {red.300})',
          activeBorderColor: 'light-dark({red.800}, {red.200})',
        },
      },
      text: {
        danger: { color: 'light-dark({red.700}, {red.400})' },
        secondary: { color: 'light-dark(#62626f, {surface.400})' },
      },
      outlined: {
        danger: { color: 'light-dark({red.700}, {red.400})' },
        secondary: { color: 'light-dark(#62626f, {surface.400})' },
      },
    },
    // The unchosen options of every SelectButton (the Assets editor's
    // Rectangle/Freeform, Automations' pickers): surface.500 on the group's
    // surface.100 background is 3.87:1. Same fix as the secondary button.
    togglebutton: {
      root: { color: 'light-dark(#62626f, {surface.400})' },
      icon: { color: 'light-dark(#62626f, {surface.400})' },
    },
    message: {
      warn: {
        color: 'light-dark({yellow.700}, {yellow.500})',
        simple: { color: 'light-dark({yellow.700}, {yellow.500})' },
      },
      error: {
        color: 'light-dark({red.700}, {red.500})',
        simple: { color: 'light-dark({red.700}, {red.500})' },
      },
      success: {
        color: 'light-dark({green.700}, {green.500})',
        simple: { color: 'light-dark({green.700}, {green.500})' },
      },
    },
    card: {
      colorScheme: {
        light: { root: contentColorScheme },
        dark: { root: contentColorScheme },
      },
      // Aura's default Card #title (1.25rem/500) reads noticeably larger
      // than every hand-rolled heading elsewhere in the app (.auto-content
      // h3 is 0.9rem) — only affects cards that actually use the #title
      // slot (VehiclesPage's description-card/camera-card, Biometrics'
      // person-card); most existing cards use a plain <h3> in the default
      // slot instead and are unaffected either way.
      title: {
        fontSize: '1rem',
        fontWeight: '600',
      },
    },
    checkbox: {
      colorScheme: {
        light: { root: formFieldColorScheme, icon: checkboxIconColorScheme },
        dark: { root: formFieldColorScheme, icon: checkboxIconColorScheme },
      },
    },
    dialog: {
      colorScheme: {
        light: { root: overlayModalColorScheme },
        dark: { root: overlayModalColorScheme },
      },
      // Same reasoning as card.title above — Aura's default (1.25rem/600)
      // is the single biggest piece of text in e.g. the "Clear AI usage
      // stats?" confirm dialog, out of proportion with everything else in it.
      title: {
        fontSize: '1rem',
        fontWeight: '600',
      },
    },
    fileupload: {
      colorScheme: {
        light: { root: contentColorScheme },
        dark: { root: contentColorScheme },
      },
    },
    inputtext: {
      colorScheme: {
        light: { root: formFieldColorScheme },
        dark: { root: formFieldColorScheme },
      },
    },
    paginator: {
      colorScheme: {
        light: {
          root: contentColorScheme,
          navButton: paginatorNavButtonColorScheme,
          currentPageReport: { color: '{text.muted.color}' },
        },
        dark: {
          root: contentColorScheme,
          navButton: paginatorNavButtonColorScheme,
          currentPageReport: { color: '{text.muted.color}' },
        },
      },
    },
    // Aura's default ProgressSpinner cycles its stroke through 4 unrelated
    // colors (red/blue/green/yellow) via a 6s keyframe animation — reads as
    // a generic Material spinner, clashing with this app's single-accent
    // palette. Pointing all four color slots at the same accent shade
    // leaves the spin/dash animation intact but keeps the color constant.
    progressspinner: {
      colorScheme: {
        light: {
          root: {
            colorOne: '{primary.500}',
            colorTwo: '{primary.500}',
            colorThree: '{primary.500}',
            colorFour: '{primary.500}',
          },
        },
        dark: {
          root: {
            colorOne: '{primary.500}',
            colorTwo: '{primary.500}',
            colorThree: '{primary.500}',
            colorFour: '{primary.500}',
          },
        },
      },
    },
    select: {
      colorScheme: {
        light: {
          root: formFieldColorScheme,
          overlay: overlaySelectColorScheme,
          option: selectOptionColorScheme,
        },
        dark: {
          root: formFieldColorScheme,
          overlay: overlaySelectColorScheme,
          option: selectOptionColorScheme,
        },
      },
    },
    textarea: {
      colorScheme: {
        light: { root: formFieldColorScheme },
        dark: { root: formFieldColorScheme },
      },
    },
    // Tag has no size prop/variant to opt into (unlike the form controls
    // above) — its root.fontSize (0.875rem) and padding are hardcoded in
    // Aura's own preset, so the only way to bring it in line with the
    // app's existing small-badge scale (base.css's .badge: 0.72rem,
    // 0.14rem/0.6rem padding) is a direct root override here.
    tag: {
      root: {
        fontSize: '0.72rem',
        padding: '0.16rem 0.55rem',
      },
    },
    // Aura hardcodes root.width to a flat 25rem regardless of message
    // length, so a short detail like "Camera configs saved" leaves a wide
    // band of empty space between the text and the close button — reads as
    // misaligned/off-center rather than as a toast sized to its content.
    // fit-content with the old hand-rolled .toast class's own cap
    // (min(320px, 100vw - 3rem), see base.css) keeps short toasts tight
    // and long ones wrapping sanely instead of overflowing on mobile.
    toast: {
      root: {
        width: 'fit-content',
      },
    },
  },
})

export const primeVueOptions = {
  // PrimeVue 5.0.1 passes this value to @primeui/license-manager as the
  // `primeui` license string. It is intentionally not wrapped in `{ key }`;
  // that shape is treated as a malformed token by the installed manager.
  license: licenseKey,
  theme: {
    preset: AppTheme,
    options: {
      // Reuses the existing theme store's body.dark/body.light toggle
      // (see stores/theme.ts) instead of PrimeVue's own default
      // `.p-dark`/media-query strategy, so there's a single source of
      // truth for dark/light across hand-rolled and PrimeVue components.
      darkModeSelector: '.dark',
    },
  },
}
