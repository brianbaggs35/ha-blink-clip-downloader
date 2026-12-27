#!/usr/bin/env node
// Playwright smoke check for the Blink Clip Downloader web UI.
//
// Loads the media server directly on its bare port (the same context
// scripts/smoke-test.sh boots it in) - there is no HA ingress/auth in front
// of it here, so no login flow to fake. Clicks through every nav tab and:
//   1. Confirms each tab's own Vue component actually mounted and rendered
//      real content (not just that the nav highlight moved) by waiting for
//      a tab-specific piece of text that only appears once that page's own
//      data fetch has resolved and its template branched into its actual
//      (here: no-data/not-connected, since this container boots with
//      placeholder Blink credentials) state.
//   2. Confirms the tab's loading spinners go away once that content has
//      appeared, catching a stuck/partial render.
//   3. Fails (with a timeout, not a silent pass) if a tab never settles.
// Also fails if the SPA throws a console/page error or a network request
// fails unexpectedly, catching JS-level breakage curl/jq checks can't see.
//
// Usage: node smoke.mjs <base-url>
//
// TAB_CHECKS is also imported by e2e/ha_integration_smoke.mjs (the real
// Home Assistant Supervisor/ingress integration test) so both stay in sync
// as tabs are added/removed - only the tab list/text below needs updating
// in one place, not two.

import { chromium } from "playwright";
import { fileURLToPath } from "node:url";

// Order matches the TABS array in frontend/src/components/layout/AppSidebar.vue.
// For each tab: `loadedText` is text that only appears once that page's own
// component has mounted and its data fetch (if any) has resolved into real
// content - not just boilerplate present before the fetch settles. This
// container has fake Blink credentials and no AI provider configured, so
// every data-driven tab is expected to land on its "no data yet" state, not
// populated content - that's still a real, meaningful render to prove.
// `loadingSelector`, when set, has to be gone soon after `loadedText`
// appears (scoped to that tab, since some tabs also nest independently
// loading child cards outside their own loading branch).
export const TAB_CHECKS = {
  dashboard: {
    // The page the app opens on. With no cameras and no clips there is
    // nothing to flag, and the line saying so waits for its figures.
    loadedText: "Nothing needs your attention",
    loadingSelector: ".dash-loading",
  },
  library: {
    // Always mounted (not v-if-gated) - its own fetch starts at app boot,
    // so by the time this tab is checked its content has very likely
    // already settled, but the wait below still holds it to the same bar.
    loadedText: "No clips found",
    loadingSelector: null,
  },
  liveview: {
    // No real Blink connection in this container, so the camera list comes
    // back empty - same "no data yet" bar as every other data-driven tab.
    loadedText: "No cameras found",
    loadingSelector: ".loading-indicator",
  },
  securityfeed: {
    // Same empty-state text as liveview, deliberately - no real Blink
    // connection in this container means no cameras either way.
    loadedText: "No cameras found",
    loadingSelector: ".loading-indicator",
  },
  automations: {
    // The builders generate their YAML client-side, so there is nothing to
    // wait on - but the recipe this lands on is rendered from the real
    // catalogue, so seeing it proves the component rendered its actual
    // template rather than nothing at all.
    loadedText: "Suspicious clip alert",
    loadingSelector: null,
  },
  insights: {
    // The camera table's heading, shown once everything has loaded, with or
    // without cameras.
    loadedText: "What each camera does",
    loadingSelector: ".loading-indicator",
  },
  syncmodule: {
    // No real Blink connection in this container, so blink.sync is empty -
    // same "no data yet" bar as every other data-driven tab.
    loadedText: "No sync modules found",
    loadingSelector: ".loading-indicator",
  },
  status: {
    loadedText: "Blink Connection",
    loadingSelector: ".loading-indicator",
  },
  ai: {
    loadedText: "AI Analysis Not Configured",
    loadingSelector: ".loading-indicator",
  },
  usage: {
    loadedText: "No AI Usage Data",
    loadingSelector: ".loading-indicator",
  },
  models: {
    loadedText: "AI Providers & Models",
    loadingSelector: null,
  },
  security: {
    // Nothing has been analyzed in this container (no AI provider), so the
    // timeline lands on its own "no data yet" state - same bar as the rest.
    loadedText: "No security events yet",
    loadingSelector: ".loading-indicator",
  },
  vehicles: {
    loadedText: "No cameras found",
    loadingSelector: ".loading-indicator",
  },
  assets: {
    // Same empty state as Vehicles: assets are marked on a camera's frame,
    // and this container has no cameras. Its loading state is a Skeleton,
    // not the shared spinner. Must follow AssetsPage.vue's wording.
    loadedText: "No cameras found",
    loadingSelector: ".p-skeleton",
  },
  biometrics: {
    // The Household members card's empty state. Must follow BiometricsPage.vue's
    // wording: frontend/e2e never sees it, since the standalone server seeds people.
    loadedText: "Nobody enrolled yet",
    loadingSelector: ".loading-indicator",
    // Hidden from the nav entirely on hosts where face recognition can't
    // run (see vision/runtime.py's torch_cpu_compatible()) - absence is correct
    // behavior there, not a failure, so this tab is allowed to not exist.
    optional: true,
  },
  storage: {
    loadedText: "No archived clips yet",
    loadingSelector: ".loading-indicator",
  },
  backup: {
    // The sentence that appears once the preview has loaded and reads the same
    // whatever the install holds, so it is true on this empty container and on
    // the seeded Home Assistant one alike: an empty-state line would not be,
    // because settings written by an earlier tab are part of a backup. Must
    // follow BackupCreateSection.vue's wording.
    loadedText: "Not included: the clip videos",
    loadingSelector: ".loading-indicator",
  },
  settings: {
    // The alert rules card, which appears once the saved rules have loaded and
    // reads the same with or without cameras or Home Assistant people.
    loadedText: "When to alert",
    loadingSelector: ".loading-indicator",
  },
};

// Order matches the TABS array in frontend/src/components/layout/AppSidebar.vue.
const TABS = Object.keys(TAB_CHECKS);

// Playwright's own machinery (and page.goto's navigation) can trigger a
// benign ERR_ABORTED when a request is superseded; only report failures
// that indicate an actual broken fetch in the app.
const IGNORED_FAILURE_TEXT = new Set(["net::ERR_ABORTED"]);

// Only run the script body when invoked directly (`node smoke.mjs ...`),
// not when TAB_CHECKS is imported by e2e/ha_integration_smoke.mjs - that
// script drives its own browser/page through a login+ingress flow first
// and reuses waitForOwnTabContent below directly instead.
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const baseUrl = process.argv[2];
  if (!baseUrl) {
    console.error("Usage: node smoke.mjs <base-url>");
    process.exit(1);
  }

  const issues = [];

  const browser = await chromium.launch();
  const page = await browser.newPage();

  page.on("console", (msg) => {
    if (msg.type() === "error") {
      issues.push(`console error: ${msg.text()}`);
    }
  });
  page.on("pageerror", (err) => {
    issues.push(`page error: ${err.message}`);
  });
  page.on("requestfailed", (req) => {
    const failure = req.failure();
    if (failure && !IGNORED_FAILURE_TEXT.has(failure.errorText)) {
      issues.push(`request failed: ${req.url()} (${failure.errorText})`);
    }
  });

  // Waits for `loadedText` to actually render inside tab `name`'s own page
  // container (not merely present anywhere in the DOM - every page, active
  // or not, stays mounted-but-hidden via CSS, so an unscoped text search
  // could pass against a *different*, inactive tab's stale content). A
  // timeout here is a real failure, not a race to paper over: it means the
  // tab's data fetch never resolved into its expected UI within a generous
  // window, exactly the "still spinning" class of bug a fixed sleep would
  // silently let through.
  async function waitForTabContent(name, { loadedText, loadingSelector }) {
    const container = page.locator(`#page-${name}`);
    try {
      await container
        .getByText(loadedText, { exact: false })
        .first()
        .waitFor({ state: "visible", timeout: 12000 });
    } catch {
      issues.push(
        `[${name}] expected to see "${loadedText}" render, but it never appeared within 12s ` +
          `(tab may be stuck loading, or broken)`,
      );
      return;
    }
    if (loadingSelector) {
      // Other cards on the tab load on their own, so their spinners may
      // outlast the text above for a moment. One that stays is a failure.
      try {
        await container
          .locator(loadingSelector)
          .filter({ visible: true })
          .first()
          .waitFor({ state: "hidden", timeout: 12000 });
      } catch {
        issues.push(
          `[${name}] loading indicator is still visible 12s after its content rendered ` +
            `- possible partial/inconsistent render`,
        );
      }
    }
  }

  try {
    console.log(`Loading ${baseUrl} ...`);
    await page.goto(baseUrl, { waitUntil: "load", timeout: 15000 });

    await page.waitForSelector('.app-nav-tab.active[data-tab="dashboard"]', {
      timeout: 10000,
    });
    console.log("SPA shell loaded, dashboard tab active by default");

    // The smoke-test container boots with placeholder Blink credentials, so
    // real Blink auth always fails and the app shows its 2FA/error modal
    // (the auth store's polling in stores/auth.ts) - which intercepts clicks
    // on the rest of the page. That modal is real, correct behavior, not a
    // bug; a CSS override (rather than a one-off class removal) keeps it
    // hidden even as the poll keeps re-adding the "open" class, so the
    // nav-tab click loop below can still exercise the SPA. TwoFAOverlay,
    // HelpOverlay, PromptOverlay, and ConfirmDialog all share the same
    // ".modal-bg" root class with no per-component id, but only the
    // auth-triggered 2FA modal can be open unprompted here, so hiding all of
    // them is equivalent and avoids depending on an id that doesn't exist.
    await page.addStyleTag({ content: ".modal-bg{display:none!important}" });

    for (const tab of TABS) {
      const navBtn = page.locator(`.app-nav-tab[data-tab="${tab}"]`);
      if ((await navBtn.count()) === 0) {
        const check = TAB_CHECKS[tab];
        if (check.optional) {
          console.log(
            `Tab "${tab}" not present in nav (expected on hosts where its feature can't run) - skipping`,
          );
          continue;
        }
        issues.push(`[${tab}] nav tab is missing from the sidebar entirely`);
        continue;
      }

      console.log(`Clicking tab: ${tab}`);
      await navBtn.click();
      await page.waitForSelector(`.app-nav-tab.active[data-tab="${tab}"]`, {
        timeout: 5000,
      });

      await waitForTabContent(tab, TAB_CHECKS[tab]);
      console.log(`  content rendered: "${TAB_CHECKS[tab].loadedText}"`);
    }

    if (issues.length > 0) {
      console.error(`Found ${issues.length} issue(s) during e2e smoke check:`);
      for (const issue of issues) console.error(` - ${issue}`);
      process.exit(1);
    }

    console.log(
      "Playwright e2e smoke check passed: every tab rendered its real content with no console/page errors.",
    );
  } finally {
    await browser.close();
  }
}
